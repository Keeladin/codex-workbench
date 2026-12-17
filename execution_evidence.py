"""Thread-scoped execution evidence. Requests and transcript pages never assign work."""
from dataclasses import dataclass
from rpc_protocol import valid_id

TERMINAL = {"completed", "interrupted", "failed"}
TURN_STATES = TERMINAL | {"inProgress"}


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


class ExecutionEvidence:
    """One conversation per supervisor. No prompts, items or RPC payloads are stored."""

    def __init__(self, thread_id):
        self.thread_id = thread_id
        self.outcomes = {}
        self.excluded = set()
        self.requests = set()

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
        valid = bool(verified and self.thread_id and ident and (not outcome or outcome == status))
        return ExecutionRecord(self.thread_id, ident, outcome or status, valid,
                               bool(assigned and ident not in self.excluded))


def unresolved_events(events, reviewed=None):
    """Do not show or answer an already resolved server request."""
    resolved = {(e["params"].get("requestId"), e["params"].get("turnId"))
                for e in events if e.get("method") == "serverRequest/resolved" and e.get("params")}
    for event in events:
        if "id" in event and "method" in event:
            turn = (event.get("params") or {}).get("turnId")
            if (event["id"], turn) in resolved or (event["id"], None) in resolved:
                if reviewed is not None:
                    reviewed.add(event["id"])
                continue
        yield event
