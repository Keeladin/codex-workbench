"""Thread-scoped execution evidence. Requests and transcript pages never assign work."""
from dataclasses import dataclass
from enum import Enum, auto
from hashlib import sha256
import json
import event_trace
from rpc_protocol import valid_id

TERMINAL = {"completed", "interrupted", "failed"}
TURN_STATES = TERMINAL | {"inProgress"}


def validate_item(item, thread_id, turn_id, seen):
    """Accept the same activity identity from a turn or an item page."""
    if (not isinstance(item, dict) or not isinstance(item.get("type"), str)
            or not item["type"] or not isinstance(item.get("id"), str)
            or not valid_id(item["id"]) or item["id"] in seen
            or item.get("turnId", turn_id) != turn_id
            or (thread_id is not None and item.get("threadId", thread_id) != thread_id)):
        raise ValueError("Invalid activity identity or scope")
    seen.add(item["id"])


def valid_live_item(method, params):
    """Check an item before any consumer buffers or interprets its contents."""
    if method not in ("item/started", "item/completed") and not (
            isinstance(method, str) and method.startswith("item/") and "item" in params):
        return True
    thread, turn = params.get("threadId"), params.get("turnId")
    if not all(isinstance(key, str) and valid_id(key) for key in (thread, turn)):
        return False
    item = params.get("item")
    try:
        validate_item(item, thread, turn, set())
    except ValueError:
        return False
    return params.get("itemId", item["id"]) == item["id"]


def validate_activity(turn, thread_id):
    """Validate the whole inline batch before the first item reaches an inspector."""
    items = turn.get("items", [])
    if (not isinstance(items, list) or turn.get("itemsView") not in (None, "full", "notLoaded", "summary")
            or (turn.get("itemsView") == "notLoaded" and items)
            or (thread_id and turn.get("threadId", thread_id) != thread_id)):
        raise ValueError("Invalid activity list")
    seen = set()
    for item in items:
        validate_item(item, thread_id or turn.get("threadId"), turn["id"], seen)


def complete_activity(turn, thread_id):
    """Missing details cannot attest to zero commands. An explicit empty list can."""
    if turn.get("itemsView", "full") != "full" or not isinstance(turn.get("items"), list):
        return False
    try:
        validate_turns([turn], thread_id)
    except ValueError:
        return False
    return True


def validate_turns(turns, thread_id=None):
    """Validate the whole batch before consuming any of its identities."""
    if not isinstance(turns, list):
        raise ValueError("Invalid history data")
    ids = set()
    for turn in turns:
        if not isinstance(turn, dict):
            raise ValueError("Invalid history turn")
        ident, status = turn.get("id"), turn.get("status")
        if (not isinstance(ident, str) or not valid_id(ident) or len(ident) > 256
                or ident in ids or not isinstance(status, str) or status not in TURN_STATES
                or (thread_id and turn.get("threadId", thread_id) != thread_id)):
            raise ValueError("Invalid turn identity, scope or status")
        validate_activity(turn, thread_id)
        ids.add(ident)
    return ids


def validated_page(result, thread_id, limit):
    if not isinstance(result, dict) or (thread_id and result.get("threadId", thread_id) != thread_id):
        raise ValueError("Invalid history scope")
    data, cursor = result.get("data"), result.get("nextCursor")
    if (not isinstance(data, list) or len(data) > limit
            or (cursor is not None and (not isinstance(cursor, str) or not cursor or len(cursor) > 4096))
            or (not data and cursor is not None)):
        raise ValueError("Invalid turn history page")
    return data, cursor, validate_turns(data, thread_id)


@dataclass(frozen=True)
class ExecutionRecord:
    thread_id: str
    turn_id: str
    status: str
    verified: bool
    assigned: bool

    @property
    def can_stop(self):
        return self.verified and self.status == "inProgress"

    @property
    def can_interact(self):
        return self.can_stop and self.assigned

    @property
    def can_checkpoint(self):
        return self.verified and self.assigned and self.status in TERMINAL


class InterruptResult(Enum):
    STALE = auto()
    RECHECK = auto()
    COMPLETE = auto()
    WAIT = auto()


@dataclass(eq=False)
class PendingInterrupt:
    """One local RPC attempt. Never serialize the buffered notification."""
    generation: int
    thread_id: str
    turn_id: str
    completion: dict | None = None
    conflict: bool = False


class ExecutionEvidence:
    """One conversation per supervisor. Only identity and outcome survive a disconnect."""

    def __init__(self, thread_id):
        self.thread_id = thread_id
        self.outcomes = {}
        self.excluded = set()
        self.requests = set()
        self.interrupt = None

    def begin_interrupt(self, ident, generation):
        if self.interrupt or not self.thread_id or not ident or ident in self.outcomes:
            raise ValueError("Interrupt target is not available")
        self.interrupt = PendingInterrupt(generation, self.thread_id, ident)
        return self.interrupt

    def defer_completion(self, turn):
        pending = self.interrupt
        if not pending or turn.get("id") != pending.turn_id:
            return False
        validate_turns([turn], self.thread_id)
        if turn["status"] not in TERMINAL:
            raise ValueError("Expected a terminal interrupt result")
        if pending.completion is None:
            pending.completion = turn
        elif pending.completion["status"] != turn["status"]:
            pending.conflict = True
            self.excluded.add(pending.turn_id)
        return True

    def finish_interrupt(self, pending, generation):
        # The callback belongs to one specific request, even across retries
        # of Stop for the same turn. Display state is not a correlation key.
        if (pending is not self.interrupt or pending.generation != generation
                or pending.thread_id != self.thread_id):
            return False
        self.interrupt = None
        return True

    def settle_interrupt(self, ticket, generation, accepted, *, target, unresolved):
        """Consume one callback. Acknowledgement alone never ends execution."""
        if not self.finish_interrupt(ticket, generation):
            return InterruptResult.STALE
        if not accepted or ticket.conflict or unresolved or target != ticket.turn_id:
            return InterruptResult.RECHECK
        if ticket.completion:
            return InterruptResult.COMPLETE
        return InterruptResult.WAIT

    def remember(self, ident, status):
        """A different terminal label never overwrites the first observation."""
        if not ident or status not in TERMINAL:
            return
        self.requests.discard(ident)
        if self.outcomes.setdefault(ident, status) != status:
            self.excluded.add(ident)

    def history(self, thread_id, turns, protected=()):
        """A transcript page may retire old IDs, never bind or release a live turn."""
        if not thread_id or thread_id != self.thread_id:
            return False
        validate_turns(turns, thread_id)
        for turn in turns:
            if turn["id"] not in protected and turn["status"] in TERMINAL:
                self.remember(turn["id"], turn["status"])
        return True

    def record(self, ident, status, *, verified, assigned):
        # Project the current binding/assignment onto retained evidence. Never
        # cache privileges across a disconnect, interruption or policy change.
        outcome = self.outcomes.get(ident)
        valid = bool(verified and not self.interrupt and self.thread_id and ident
                     and (not outcome or outcome == status))
        return ExecutionRecord(self.thread_id, ident, outcome or status, valid,
                               bool(assigned and ident not in self.excluded))


class Admission(Enum):
    NEW = auto()
    REPEATED = auto()
    CONFLICT = auto()
    RETIRED = auto()


class RequestLedger:
    """One connection, one binding per outstanding server RPC ID.

    A response carries only the RPC ID. Compare the complete method and JSON
    parameters before routing, including during launch or history verification.
    Keep a digest, never the original command, question, response or attachment.
    """

    def __init__(self):
        self.keys = set()
        self._pending = {}
        self._ambiguous = set()

    def admit(self, ident, method, params):
        if self.matches(ident, params):
            return Admission.RETIRED
        encoded = json.dumps([method, params], sort_keys=True, separators=(",", ":"),
                             allow_nan=False, ensure_ascii=True)
        binding = (params.get("threadId"), params.get("turnId"),
                   sha256(encoded.encode("ascii")).digest())
        prior = self._pending.get(ident)
        if prior is None:
            self._pending[ident] = binding
            return Admission.NEW
        if prior == binding:
            return Admission.REPEATED
        # Invalidate both old and new callbacks BEFORE asking the adapter
        # to reject. Delivery may be uncertain or may re-enter the UI.
        del self._pending[ident]
        self._ambiguous.add(ident)
        event_trace.conflict(ident)
        return Admission.CONFLICT

    def _retire(self, thread, turn, ident):
        self.keys.add((thread, turn, ident))
        binding = self._pending.get(ident)
        if binding and binding[0] == thread and (turn is None or binding[1] == turn):
            del self._pending[ident]

    def remember(self, params):
        thread, turn, ident = params.get("threadId"), params.get("turnId"), params.get("requestId")
        if thread and valid_id(ident):
            self._retire(thread, turn, ident)

    def reply_once(self, rpc, ident, params, payload=None, *, user=False):
        """Reserve a response before sending. A send error can mean delivery was uncertain."""
        if self.matches(ident, params):
            return False
        self._retire(params.get("threadId"), params.get("turnId"), ident)
        event_trace.reserve(ident, payload, user=user)
        self.dispatch_reserved(rpc, ident, payload)
        return True

    @staticmethod
    def dispatch_reserved(rpc, ident, payload=None):
        """One observation point for replies already reserved by admit or reply_once.

        A conflict already invalidated the binding. Reserving it again would
        suppress the only rejection. Record attempts even if delivery fails.
        """
        event_trace.response(ident, payload)
        if payload is None:
            rpc.reject(ident)
        else:
            rpc.respond(ident, payload)

    def matches(self, ident, params):
        thread, turn = params.get("threadId"), params.get("turnId")
        # The server may omit turnId. Request IDs then apply within this
        # connection and thread, never to a different conversation.
        return (ident in self._ambiguous or (thread, turn, ident) in self.keys
                or (thread, None, ident) in self.keys)


# The archived independent fixtures construct the original public name.
ResolvedRequests = RequestLedger


def unresolved_events(events, reviewed=None, *, resolutions=None):
    """Skip resolved requests regardless of arrival order or verification outcome."""
    if resolutions is None:
        resolutions = ResolvedRequests()
    for event in events:
        if event.get("method") == "serverRequest/resolved":
            resolutions.remember(event.get("params") or {})
    for event in events:
        if ("id" in event and "method" in event
                and resolutions.matches(event["id"], event.get("params") or {})):
            if reviewed is not None:
                reviewed.add(event["id"])
            continue
        yield event
