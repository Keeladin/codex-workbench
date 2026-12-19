"""Execution decisions shared by chat, Agents and workflow capture.

Adapters provide facts about one conversation. No GTK, transport, storage, or
mutable global supervisor. Recompute a snapshot for each action, including
after a dialog. An old snapshot is suitable for presentation only.
"""
from dataclasses import dataclass
from enum import Enum, auto

from execution_evidence import ExecutionEvidence, ExecutionRecord, TERMINAL
from permission_policy import FILE_APPROVAL, REVIEWABLE

# The registry includes past jobs. Only occupied jobs use concurrency slots.
DEFAULT_AGENT_LIMIT = 4
MAX_ROSTER = 100


def agent_limit(preferences):
    """Read the owner setting, including profiles saved before it existed."""
    value = preferences.get("agent_limit", DEFAULT_AGENT_LIMIT)
    if type(value) is not int or not 1 <= value <= MAX_ROSTER:
        raise ValueError("Invalid concurrent agent limit")
    return value


# Both adapters use the same phases. Only quiescent states release occupancy.
QUIESCENT = TERMINAL | {"idle", "not-started", "idle-unconfirmed"}


@dataclass(frozen=True, slots=True, kw_only=True)
class ExecutionState:
    thread: str | None
    turn: str | None
    phase: str
    live: bool
    checking: bool
    launching: bool
    unresolved: bool
    policy_verified: bool
    activity_complete: bool
    assignment: str | None
    # A foreground thread opened mid-turn may be supervised. That does not
    # assign its results to a task or give a delegated job the same right.
    adopted: bool = False
    disputed: bool = False
    superseded: bool = False
    linked_task: bool = False

    def decide(self, evidence: ExecutionEvidence):
        same = self.thread == evidence.thread_id
        settled = not (self.unresolved or self.launching or self.checking or evidence.interrupt)
        terminal = self.phase in TERMINAL
        occupied = not settled or self.phase not in QUIESCENT or not same
        exact = bool(same and self.turn and self.thread and self.turn not in evidence.excluded)
        owns = exact and self.assignment == self.turn and not self.disputed and not self.superseded
        running = self.phase in {"running", "unverified"}
        identified = same and settled and (terminal or (running and self.live))
        interactive = ((owns or (self.adopted and exact and not self.disputed and not self.superseded))
                       and self.phase == "running" and self.policy_verified)
        record = evidence.record(self.turn, self.phase if terminal else "inProgress",
                                 verified=identified,
                                 assigned=self.activity_complete and (owns if terminal else interactive))
        recheck = not same or self.unresolved or self.phase in {"unverified", "archived"} or (
            self.phase == "running" and not record.can_interact and settled)
        # Holding an unanswered request never grants permission to reply.
        held = bool((record.can_stop and interactive and not self.activity_complete)
                    or (owns and recheck and (not self.live or not self.activity_complete)
                        and self.turn not in evidence.outcomes))
        pending = (terminal and owns and self.linked_task and not occupied
                   and not self.activity_complete and record.verified)
        return Authority(record, occupied, recheck, bool(pending), held,
                         bool(same and self.thread and not (
                             self.checking or self.launching or evidence.interrupt)),
                         bool(recheck or self.checking or evidence.interrupt))


class Capture(Enum):
    WITHHOLD = auto()
    PENDING = auto()
    SAVE = auto()


@dataclass(frozen=True, slots=True)
class Authority:
    execution: ExecutionRecord
    occupied: bool
    needs_recheck: bool
    checkpoint_pending: bool
    hold_request: bool
    recheck_available: bool
    blocks_parallel_launch: bool

    def matches(self, thread, turn):
        return bool(thread and turn and (thread, turn) == (
            self.execution.thread_id, self.execution.turn_id))

    def checkpoint(self, thread, turn, task, *, activity, complete):
        """Activity must describe the same execution as the task capture.

        Missing activity allows retry. Foreign evidence never becomes a
        placeholder with a misleading zero command count.
        """
        if (not task or self.occupied or not self.matches(thread, turn.get("id"))
                or self.execution.status != turn.get("status")
                or turn.get("threadId", thread) != thread
                or not (self.execution.can_checkpoint or self.checkpoint_pending)):
            return Capture.WITHHOLD
        if activity is not None and not self.matches(*activity):
            return Capture.WITHHOLD
        if self.checkpoint_pending or not complete or activity is None:
            return Capture.PENDING
        return Capture.SAVE


@dataclass(frozen=True, slots=True, kw_only=True)
class Controls:
    """Immediate UI and dispatch decisions for one connection."""
    authority: Authority
    connected: bool
    generation: int
    sandbox: str
    approval: str
    steering: bool
    blocked: bool

    @property
    def target(self):
        record = self.authority.execution
        return self.generation, record.thread_id, record.turn_id

    @property
    def can_stop(self):
        return self.connected and self.authority.execution.can_stop

    @property
    def interactive(self):
        return self.connected and self.sandbox != "unknown" and self.authority.execution.can_interact

    @property
    def can_steer(self):
        return self.interactive and not self.steering and not self.blocked

    def can_queue(self, params):
        return (self.connected and self.sandbox != "unknown"
                and self.authority.matches(params.get("threadId"), params.get("turnId"))
                and (self.interactive or self.authority.hold_request))

    def can_answer(self, thread, turn, *, held=False):
        return not held and self.interactive and self.authority.matches(thread, turn)

    def allows_decision(self, evidence, method, params, decision, shown, token, current, *, held=False):
        """Apply the same scope, policy, preview and callback checks at both endpoints."""
        if method not in REVIEWABLE or decision not in ("accept", "decline", "cancel"):
            return False
        if not self.can_answer(params.get("threadId"), params.get("turnId"), held=held):
            return False
        if token is not None and token is not current:
            return False
        if decision != "accept":
            return True
        return (self.approval in ("untrusted", "on-request")
                and evidence.can_accept(method, params, evidence.command(params), shown, token, current))

    def can_recheck(self, *, pending=False, missing=False, reading=False):
        a = self.authority
        return (self.connected and a.recheck_available and not reading
                and (a.needs_recheck or a.checkpoint_pending or pending or missing))


def missing_review(evidence, records):
    return any(r["method"] in REVIEWABLE and (
        evidence.blocked(r["params"]) or
        (r["method"] == FILE_APPROVAL and not evidence.available(r["params"])))
        for r in records)


@dataclass(frozen=True, slots=True)
class Workspace:
    """A busy primary workspace and an available independent worktree can coexist."""
    primary: bool
    agents: tuple[Authority, ...]
    managing: bool
    finalizing: bool

    @property
    def blocked_by_agents(self):
        return self.managing or self.finalizing or any(a.occupied for a in self.agents)

    @property
    def busy(self):
        return self.primary or self.blocked_by_agents

    def allows_launch(self, *, connected, capacity, roster_limit, error):
        return bool(connected and not self.primary and not self.managing and not self.finalizing
                    and not error and len(self.agents) < roster_limit
                    and sum(a.occupied for a in self.agents) < capacity
                    and not any(a.blocks_parallel_launch for a in self.agents))
