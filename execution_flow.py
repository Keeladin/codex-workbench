"""Transport-independent launch and recovery transactions for both supervisors.

One flow owns one thread on one connection. The adapters apply the returned
effects to drafts, assignments, controls and persistence. No callback here
submits a prompt or authorizes a decision.
"""
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum, auto

from execution_evidence import TERMINAL, unresolved_events, validate_turns
from reconciliation import classify_history, disputed_outcomes, execution_identity, inspect_turn_history
from rpc_protocol import ProtocolError

START = "turn/started"
END = "turn/completed"
RUNTIME = "thread/status/changed"
LIFECYCLE = {START, END, RUNTIME}
REVIEW_EVENTS = {START, "item/started", "item/completed", "item/fileChange/patchUpdated"}
INTEGRATIONS = {"skills/changed", "mcpServer/oauthLogin/completed", "mcpServer/startupStatus/updated"}
MAX_ATTEMPTS = 3


class Phase(Enum):
    LAUNCH = auto()
    RESUME = auto()


class Launch(Enum):
    BIND = auto()
    INSPECT = auto()
    RECHECK = auto()
    DISPUTED = auto()


def event_turn(event):
    params = event.get("params") or {}
    if event.get("method") in (START, END):
        return (params.get("turn") or {}).get("id")
    return params.get("turnId")


def validate_lifecycle(method, thread, turn, params):
    validate_turns([turn], thread)
    if ((method == END) != (turn["status"] in TERMINAL)
            or params.get("turnId", turn["id"]) != turn["id"]):
        raise ProtocolError("Conflicting lifecycle event")


def observe_review_event(previews, event, thread, ident, *, checking=False):
    """Fold a matching notification into review evidence without claiming a turn.

    A repeated start can carry new operations even after acknowledgement.
    Validate the whole snapshot before applying any item, then refresh only
    affected pending decisions. A notification cannot settle a dispute.
    """
    method, params = event.get("method"), event.get("params") or {}
    if (not thread or not ident or "id" in event or method not in REVIEW_EVENTS
            or params.get("threadId") != thread or event_turn(event) != ident):
        return ()
    before = previews.review_limits
    if method == START:
        turn = params["turn"]
        validate_lifecycle(method, thread, turn, params)
        touched = previews.observe_turn(thread, turn, checking=checking)
    else:
        key = previews.observe(method, params, checking=checking)
        touched = (key,) if key else ()
    return previews.affected_reviews(before, touched)


def validated_ack(result, thread, retired):
    """Reject malformed or foreign acknowledgements before changing ownership."""
    if not isinstance(result, dict) or not thread or result.get("threadId", thread) != thread:
        raise ValueError("Launch returned a different conversation")
    turn = result.get("turn")
    validate_turns([turn], thread)
    if turn["id"] in retired:
        raise ValueError("Launch returned a retired execution")
    return turn


def candidates(thread, ident, events, retired):
    return {seen for e in events if (e.get("params") or {}).get("threadId") == thread
            and (seen := execution_identity(e)) and seen != ident and seen not in retired}


def assignment_status(ident, history, required):
    """Only the newest execution can own a new capture."""
    if not history.turns or history.turns[0]["id"] != ident:
        return "mixed"
    if any(t["status"] not in TERMINAL for t in history.turns[1:]):
        return "mixed"
    if required - history.ids:
        return "scan" if history.cursor else "incomplete"
    return "verified"


def classify_launch(thread, turn, events, history, pending, outcomes):
    ident = turn["id"]
    required = candidates(thread, ident, events, outcomes) | set(pending) | {ident}
    state = assignment_status(ident, history, required)
    if state != "verified":
        return state, None
    retained = dict(outcomes)
    if turn["status"] in TERMINAL:
        retained[ident] = turn["status"]
    if disputed_outcomes(history.turns, events, retained):
        return "retry", None
    head = history.turns[0]
    return "verified", head if head["status"] in TERMINAL else turn


@dataclass(frozen=True, slots=True)
class Replay:
    """Requests go through decision policy. Only exact non-retired events replay."""
    request: bool
    event: dict


@dataclass(frozen=True, slots=True)
class ResumePlan:
    active: frozenset
    retired: frozenset
    mixed: bool
    inspect: bool


@dataclass(frozen=True, slots=True)
class Attempt:
    flow: "ExecutionFlow"
    number: int
    offset: int
    epoch: int
    valid: Callable[[], bool]

    def current(self):
        return self.flow.open and self.flow.attempt == self.number and self.valid()

    def scoped(self, request):
        """Every read gets one result or failure on exactly this attempt."""
        def read(method, params, done, failed):
            if self.current():
                return request(method, params, *once(self.current, done, failed))
        return read

    def classify(self, history, status, epoch, known, pending, *, outcomes=None,
                 withheld=(), awaiting=(), retired=(), overflow=False, dispute):
        """Re-read the entire evidence window at each page and head recheck."""
        events = self.flow.events
        if not self.current() or epoch != self.epoch or overflow:
            return "retry", None
        conflicts = disputed_outcomes(history.turns, events, outcomes, withheld=withheld)
        if conflicts:
            dispute(conflicts)
            return "retry", None
        if set(awaiting) - history.ids:
            return ("scan" if history.cursor else "retry"), None
        return classify_history(status, history.turns, history.cursor, events,
                                self.offset, known, pending, retired)


class ExecutionFlow:
    """Bounded, single-use event window. Rechecks share evidence, never callbacks."""

    def __init__(self, phase, thread, connection, limit, *, previews=None):
        self.phase = phase
        self.thread = thread
        self.connection = connection
        self.limit = limit
        # Capture operation evidence once, before reducing resume events to
        # lifecycle headers. A pending thread switch owns a separate cache.
        self.previews = previews
        self.attempt = 0
        self.open = True
        self._events = []

    @property
    def events(self):
        return tuple(self._events)

    def matches(self, thread, connection):
        return self.open and self.thread == thread and self.connection == connection

    def observe_resume(self, event):
        if self.phase is not Phase.RESUME or not self.open or self.previews is None:
            return ()
        return observe_review_event(self.previews, event, self.thread, event_turn(event), checking=True)

    def collect(self, event):
        p = event.get("params") or {}
        method = event.get("method")
        if not self.open or not method or p.get("threadId") != self.thread:
            raise ProtocolError("Event outside the active operation")
        if len(self._events) >= self.limit:
            raise ProtocolError("Execution event limit reached")
        if method in (START, END):
            turn = p.get("turn")
            if self.phase is Phase.RESUME and isinstance(turn, dict):
                # During verification a notification is lifecycle evidence
                # only. Activity comes from independently verified history.
                turn = dict(id=turn.get("id"), status=turn.get("status"),
                            threadId=turn.get("threadId", self.thread), itemsView="notLoaded")
                event = dict(event, params=dict(p, turn=turn))
            validate_lifecycle(method, self.thread, turn, p)
        self._events.append(event)

    def close(self):
        events, self._events = self._events, []
        self.open = False
        return events

    def drain(self, resolutions, *, turn=None, verified=False, terminal=False):
        """Detach before applying any effect. Never replay a runtime edge."""
        events = self.close()
        effects = []
        for event in unresolved_events(events, resolutions=resolutions):
            method = event.get("method")
            if "id" in event and method:
                effects.append(Replay(True, event))
            elif verified and method in INTEGRATIONS and not event_turn(event):
                # Connection notifications have no execution or approval rights.
                effects.append(Replay(False, event))
            elif (verified and turn and event_turn(event) == turn
                  and (method not in LIFECYCLE or
                       (self.phase is Phase.LAUNCH and method == END and not terminal))):
                effects.append(Replay(False, event))
        return effects

    def launch_plan(self, turn, *, retired, pending=(), uncertain=False, fresh_thread=False):
        ident = turn["id"]
        if ident in disputed_outcomes([turn], self._events, fresh=False):
            return Launch.DISPUTED
        # An active edge following idle or completion cannot safely be
        # consumed by a delayed acknowledgement of the previous execution.
        if uncertain or self.launch_runtime(ident)[1]:
            return Launch.RECHECK
        other = candidates(self.thread, ident, self._events, retired) | (set(pending) - {ident})
        if fresh_thread:
            # A delegated launch has a brand new, single-assignment thread.
            if other or any(e["method"] == END and event_turn(e) != ident for e in self._events):
                return Launch.RECHECK
        return Launch.INSPECT if other else Launch.BIND

    def launch_runtime(self, ident):
        """Fold starts, scoped requests and runtime activity before replay.

        Resolution retires the decision, not the evidence that work ran.
        Only idle before the first observation can be initialisation.
        """
        seen = finished = went_idle = False
        latest = "active"
        for event in self._events:
            if execution_identity(event) == ident:
                seen = True
            elif event["method"] == END and event_turn(event) == ident:
                finished = True
            elif event["method"] == RUNTIME:
                status = ((event.get("params") or {}).get("status") or {}).get("type")
                if status == "active":
                    if finished or went_idle:
                        return "active", True
                    seen = True
                elif status in ("idle", "systemError") and seen:
                    went_idle = True
                    latest = status
        return latest, False

    def prepare_reviews(self, turn, previews):
        """Apply operation evidence for a bound launch before the first decision.

        The acknowledgement is a baseline. Fold scoped notifications over
        it in arrival order, including any explicit patch revisions. Activity
        replay must not feed earlier versions through the approval model again.
        """
        if not self.open or self.phase is not Phase.LAUNCH:
            raise ProtocolError("No active launch")
        previews.observe_turn(self.thread, turn)
        for event in self._events:
            observe_review_event(previews, event, self.thread, turn["id"])

    def resume_plan(self, inline, status, *, known=None, retired=(), unbound=False,
                    guarded=False, needs_details=False):
        finished = set(retired) | {t["id"] for t in inline if t["status"] in TERMINAL}
        live = {t["id"] for t in inline if t["status"] == "inProgress"}
        active = live | ({known} if known else set())
        active.update(event_turn(e) for e in self._events
                      if e["method"] == START and event_turn(e) not in finished)
        mixed = bool(unbound or disputed_outcomes(inline, self._events)
                     or (len(active) > 1 and not guarded))
        inspect = (needs_details or mixed or (status == "active") != bool(live)
                   or bool(live & finished) or len(live) > 1
                   or any(e["method"] in LIFECYCLE or
                          ("id" in e and execution_identity(e) not in finished) for e in self._events))
        return ResumePlan(frozenset(active), frozenset(finished), mixed, inspect)

    def rounds(self, valid, epoch, start, failed):
        """Bound retries and retire a previous attempt before starting the next."""
        def check():
            if not self.open or not valid():
                return
            self.attempt += 1
            if self.attempt > MAX_ATTEMPTS:
                failed("conflict")
                return
            attempt = Attempt(self, self.attempt, len(self._events), epoch(), valid)

            def retry():
                if attempt.current():
                    check()

            def error(reason):
                if attempt.current():
                    failed(reason)

            start(attempt, retry, error)
        check()

    def resume(self, valid, epoch, request, resumed, failed):
        """Join one thread. Each response belongs to one round on this connection."""
        def join(attempt, retry, error):
            def received(result):
                if (not isinstance(result, dict) or not isinstance(result.get("thread"), dict)
                        or result.get("threadId", self.thread) != self.thread
                        or result["thread"].get("id") != self.thread):
                    error("response")
                    return
                validate_turns(result["thread"].get("turns", []), self.thread)
                resumed(result, attempt, retry, error)
            request("thread/resume", {"threadId": self.thread, "excludeTurns": True},
                    *once(attempt.current, received, error))
        self.rounds(valid, epoch, join, failed)


def once(current, done, failed):
    """A late error cannot undo success, even within the same connection."""
    pending = True

    def accept(success, value):
        nonlocal pending
        if not pending or not current():
            return
        pending = False
        if success:
            try:
                done(value)
            except Exception:
                if current():
                    failed("response")
                raise
        else:
            failed(value)
    return lambda value: accept(True, value), lambda kind: accept(False, kind)
