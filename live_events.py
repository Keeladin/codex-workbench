"""Single ingress for app-server envelopes and drained supervision windows.

Normalization and planning are pure. Adapters own the effects on the session
or job, including persistence, GTK updates and transport callbacks. A drained
event is a second delivery of existing evidence, never a new RPC binding.
"""
from contextlib import contextmanager, ExitStack
from dataclasses import dataclass, field
from enum import Enum, auto

from execution_evidence import Admission, valid_live_item
from execution_flow import (END, RUNTIME, START, Phase, REVIEW_EVENTS,
                            event_turn, observe_review_event)
from reconciliation import execution_identity
from rpc_protocol import ProtocolError


class Kind(Enum):
    REPLY = auto()
    REQUEST = auto()
    RESOLUTION = auto()
    NOTIFICATION = auto()


@dataclass(frozen=True)
class LiveEvent:
    """Borrow the envelope for this synchronous delivery. Never log its contents."""
    message: dict = field(repr=False)
    params: dict = field(repr=False)
    kind: Kind
    method: str
    ident: int | str | None
    thread: str | None
    turn: str | None
    identity: str | None
    completed: str | None
    runtime: str | None
    valid: bool
    replayed: bool

    @property
    def request(self):
        return self.kind is Kind.REQUEST

    @property
    def reply(self):
        return self.kind is Kind.REPLY

    @property
    def active_notice(self):
        return self.runtime == "active"

    @property
    def activity(self):
        return bool(self.turn or self.method in (START, END) or self.active_notice)


def normalize(message, *, replayed=False):
    """Extract distinct activity and execution facts from a parsed envelope."""
    method = message.get("method", "")
    if not method:
        kind = Kind.REPLY
    elif "id" in message:
        kind = Kind.REQUEST
    elif method == "serverRequest/resolved":
        kind = Kind.RESOLUTION
    else:
        kind = Kind.NOTIFICATION
    params = {} if kind is Kind.REPLY else (message.get("params") or {})
    # In particular, MCP startup has a string status and no execution authority.
    runtime = None
    if method == RUNTIME:
        status = params.get("status") or {}
        if not isinstance(status, dict):
            raise ProtocolError("Invalid thread status")
        runtime = status.get("type")
    turn = event_turn(message) if method else None
    return LiveEvent(message, params, kind, method, message.get("id"), params.get("threadId"),
                     turn, execution_identity(message), turn if method == END else None,
                     runtime, valid_live_item(method, params), replayed)


class Action(Enum):
    REPLY = auto()
    INVALIDATE = auto()
    RESOLVE = auto()
    RETIRED = auto()
    LAUNCH = auto()
    RESUME = auto()
    DELIVER = auto()


def plan(event, *, phase=None, retired=False, delegated=False):
    """A notification can be execution evidence even if its decision is final."""
    if event.reply:
        return Action.REPLY
    if not event.valid:
        return Action.INVALIDATE
    if event.kind is Kind.RESOLUTION:
        return Action.RESOLVE
    if delegated and retired and event.identity:
        return Action.RETIRED
    if phase is Phase.RESUME:
        return Action.RESUME
    if phase is Phase.LAUNCH:
        # A delegated launch owns a fresh conversation. A foreground one can
        # share a conversation with earlier, already retired executions.
        if delegated or (event.turn and not retired) or event.method == RUNTIME:
            return Action.LAUNCH
    return Action.DELIVER


def resolve_decision(ledger, params, thread, turn):
    """Remember a resolution before touching the card or changing the window."""
    if thread and thread == params.get("threadId") and turn and not params.get("turnId"):
        params = dict(params, turnId=turn)
    ledger.remember(params)
    return bool(thread and ledger.matches(params.get("requestId"),
                                          dict(threadId=thread, turnId=turn)))


def _agent(owner, pool, event):
    if pool is None:
        return None
    if event.reply:
        ticket = pool.pending.get(event.ident)
        return ticket[0] if ticket else None
    if event.thread:
        for job in pool.jobs.values():
            if job.data["thread"] == event.thread:
                # An inactive delegated thread can be reopened in main chat.
                return job if job.active or event.thread != owner.thread_id else None
    return None


@contextmanager
def _tracked(owner, job, event):
    # Recording is optional. A recorder error cannot suppress, retry or replace
    # an incoming operation, even if the error happened on context exit.
    stack = ExitStack()
    try:
        import event_trace
        stack.enter_context(event_trace.track_event(owner, job, event.message, replayed=event.replayed))
    except Exception:
        pass
    outcome = (None, None, None)
    try:
        yield
    except BaseException as exc:
        outcome = (type(exc), exc, exc.__traceback__)
        raise
    finally:
        try:
            stack.__exit__(*outcome)
        except Exception:
            pass


def _window(owner, job, event):
    if job is None:
        session = owner.session
        flow = session.flow
        if not flow or not flow.matches(event.thread, owner.transport_generation):
            return None
        if flow.phase is Phase.RESUME and session.operation in ("resume", "reconcile"):
            return flow
        if flow.phase is Phase.LAUNCH and session.awaiting_launch and owner.pending_submission:
            return flow
    elif job.launch_pending or job.reconciling:
        flow = job.flow
        if not flow or not flow.matches(event.thread, owner.transport_generation):
            raise ProtocolError("Event outside the agent connection")
        return flow
    return None


def _invalidate(owner, pool, job, event, window):
    if job is None:
        current = (event.thread and event.thread == owner.thread_id and
                   (event.turn == owner.turn_id or owner.session.awaiting_launch))
        if not current and not window:
            return
        previews = window.previews if window and window.phase is Phase.RESUME else owner.file_previews
        model = owner.agent_activity
    else:
        if not window and not job.event_scope(event.params):
            return
        previews, model = job.file_previews, job.activity
    for key in previews.invalidate(event.params):
        if job is None:
            owner.refresh_item_reviews(key)
        else:
            pool.refresh_item_reviews(job, key)
    if model and model.context[1] == event.thread and model.turn_id == event.turn:
        model.checkpoint_details_pending = True


def _reviews(owner, pool, job, event, window):
    # Launch operations are folded into the acknowledged revision by
    # prepare_reviews. A resumed read observes live revisions before buffering.
    if event.replayed or event.method not in REVIEW_EVENTS:
        return
    if window is not None:
        keys = window.observe_resume(event.message)
    else:
        if job is None:
            cache = owner.file_previews
            thread, turn = owner.thread_id, owner.turn_id
            checking = not owner.session.execution.can_interact
        else:
            cache = job.file_previews
            thread, turn = job.data["thread"], job.data["turn"]
            checking = not job.assignment_verified
        keys = observe_review_event(cache, event.message, thread, turn, checking=checking)
    for key in keys:
        if job is None:
            owner.refresh_item_reviews(key)
        else:
            pool.refresh_item_reviews(job, key)


def _route(event, *, phase=None, retired=False, delegated=False):
    action = plan(event, phase=phase, retired=retired, delegated=delegated)
    try:
        import event_trace
        event_trace.route(action.name, event, phase=phase, retired=retired, delegated=delegated)
    except Exception:
        # Diagnostics must not change the result of the decision.
        pass
    return action


def _deliver(owner, pool, job, event):
    if event.request and not event.replayed:
        # The lookup for tracing has no effects. Bind once, connection-wide,
        # before any adapter can queue, present or reject this request.
        admission = owner.resolved_requests.admit(event.ident, event.method, event.params)
        if admission is Admission.REPEATED:
            return
        if admission is Admission.CONFLICT:
            owner.withdraw_disputed_request(event.ident)
        # Retired and disputed IDs still supply independent execution evidence.

    window = None if event.reply else _window(owner, job, event)
    retired = bool(event.turn and event.turn in (
        owner.session.finished if job is None else job.evidence.outcomes))
    action = _route(event, phase=window.phase if window else None,
                    retired=retired, delegated=job is not None)
    if action is Action.REPLY:
        if job is None:
            owner.apply_chat_reply(event.message)
        else:
            pool.apply_agent_reply(event.message)
        return
    if action is Action.INVALIDATE:
        _invalidate(owner, pool, job, event, window)
        return
    if action is Action.RESOLVE:
        if job is None:
            if event.thread and (window or event.thread == owner.thread_id):
                owner.resolve_server_request(event.params)
        elif not pool.resolve_agent_request(job, event.params) and window:
            window.collect(event.message)
        return
    if action is Action.RETIRED:
        if event.request:
            pool.server_request(job, event.message)
        return

    if job is None:
        if event.thread and event.thread != owner.thread_id and event.activity:
            owner.discard_draft_recovery(event.thread)
        if event.request and owner.known_request(event.ident, event.params):
            return
        if action is not Action.LAUNCH:
            _reviews(owner, pool, None, event, window)
        if not owner.observe_chat_delivery(event, action):
            return
    else:
        was_active, changed = pool.observe_agent_delivery(job, event)
        if action is not Action.LAUNCH and job.active:
            _reviews(owner, pool, job, event, window)

    if action in (Action.LAUNCH, Action.RESUME):
        window.collect(event.message)
        if job is not None and changed:
            pool.changed()
    elif job is None:
        owner.apply_chat_event(event)
    else:
        pool.apply_agent_event(job, event, was_active, changed)


def dispatch(owner, message, *, replayed=False, pool=None, agents_only=False):
    """Route once. True means the Agents adapter consumed this envelope."""
    event = normalize(message, replayed=replayed)
    if pool is None:
        pool = getattr(owner, "agents", None)
    job = _agent(owner, pool, event)
    if job is None and (agents_only or (event.reply and event.ident not in owner.pending)):
        return False
    with _tracked(owner, job, event):
        _deliver(owner, pool, job, event)
    return job is not None


def replay_decision(owner, message, *, pool=None, job=None):
    """Deliver a decision already observed by its original supervision window.

    The binding and execution identity have already been applied. In particular
    an old request being declined after a failed launch cannot claim that launch.
    """
    event = normalize(message, replayed=True)
    if not event.request or not event.valid:
        raise ProtocolError("Invalid buffered request")
    if job is not None and event.thread != job.data["thread"]:
        raise ProtocolError("Buffered request outside the agent conversation")
    with _tracked(owner, job, event):
        _route(event, delegated=job is not None)
        if job is None:
            owner.handle_server_request(message)
        else:
            pool.server_request(job, message)
