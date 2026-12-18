"""Sanitised point-in-time inputs to the live supervision rules.

A recording has no authority. Neither projections nor their decisions may be
used to dispatch, restore an execution, approve a real request or write a task.
"""
from copy import copy

from execution_evidence import ExecutionEvidence, PendingInterrupt, TERMINAL
from permission_policy import (APPROVAL_POLICIES, COMMAND_APPROVAL, FILE_APPROVAL,
                               SANDBOX_MODES)
from supervision import Controls, ExecutionState, QUIESCENT, Workspace

# Keep the offline policy independent of the agent registry and its storage.
# Test the recorded limits against the corresponding production constants.
_CAPACITY, _ROSTER = 4, 100
_METHODS = {"file": FILE_APPROVAL, "command": COMMAND_APPROVAL}
_PHASES = QUIESCENT | {"creating", "starting", "running", "interrupting", "unverified", "archived"}
_STATE_FLAGS = ("live", "checking", "launching", "unresolved", "policy_verified",
                "activity_complete", "adopted", "disputed", "superseded", "linked_task")
_OUTCOME_FLAGS = ("occupied", "can_stop", "can_steer", "can_interact", "can_recheck",
                  "can_checkpoint", "checkpoint_pending", "can_launch", "busy",
                  "hold_request", "needs_recheck")


def _identifier(n):
    return type(n) is int and 1 <= n <= 65535


def _optional(n):
    return n is None or _identifier(n)


def _count(n):
    return type(n) is int and 0 <= n <= _ROSTER


def _enum(values):
    return lambda s: type(s) is str and len(s) <= 32 and s in values


def _record(flags=(), **fields):
    """Exact closed schema. Reject extra fields even in nested objects."""
    keys = fields.keys() | set(flags)

    def valid(row):
        return (type(row) is dict and len(row) == len(keys)
                and all(type(k) is str and len(k) <= 32 and k in keys for k in row)
                and all(type(row[k]) is bool for k in flags)
                and all(test(row[k]) for k, test in fields.items()))
    return valid


def _requests(valid):
    def bounded(rows):
        if type(rows) is not list or len(rows) > 16 or not all(map(valid, rows)):
            return False
        questions = sum(row["kind"] == "question" for row in rows)
        return (max(questions, len(rows) - questions) <= 8
                and len({r["request"] for r in rows}) == len(rows))
    return bounded


_kind = _enum(("command", "file", "question"))
_valid_facts = _record(
    surface=_enum(("agent", "chat")),
    state=_record(_STATE_FLAGS, thread=_optional, turn=_optional, assignment=_optional,
                  phase=_enum(_PHASES)),
    evidence=_record(("excluded",), thread=_optional, interrupt=_optional,
                     outcome=lambda s: s is None or _enum(TERMINAL)(s)),
    controls=_record(("connected", "steering", "blocked", "pending", "reading"),
                     connection=_identifier, sandbox=_enum((*SANDBOX_MODES, "unknown")),
                     approval=_enum(APPROVAL_POLICIES)),
    workspace=_record(("connected", "primary", "unavailable", "error", "managing",
                       "finalizing", "blocked"), peers=_count, occupied=_count),
    requests=_requests(_record(("held", "retired", "missing", "shown", "matches", "token"),
                               request=_identifier, thread=_optional, turn=_optional,
                               item=_optional, kind=_kind)))


def _target(value):
    return value is None or (type(value) is list and len(value) == 3 and all(map(_identifier, value)))


_valid_decision = _record(
    _OUTCOME_FLAGS, stop_target=_target,
    decisions=_requests(_record(("can_accept", "can_decline", "can_answer"),
                                request=_identifier, kind=_kind)))


def check_decision(d):
    """Validate recorded expectations too, before comparing them with replay."""
    if not _valid_decision(d) or d["can_stop"] != (d["stop_target"] is not None):
        raise ValueError("Invalid replay decision")
    return d


def _check(data):
    if not _valid_facts(data):
        raise ValueError("Invalid supervision facts")
    w = data["workspace"]
    if (w["occupied"] > w["peers"] or
            (data["surface"] == "agent" and (len(data["requests"]) > 8 or w["peers"] >= _ROSTER))):
        raise ValueError("Invalid supervision bounds")
    return data


def _reviews(owner, job, alias):
    # Looking at an approval must never change what the user can do. Review
    # can pin an expectation or mark a conflict, so isolate both mutable maps.
    previews = job.file_previews if job is not None else owner.file_previews
    rows = job.requests.items() if job is not None else (
        *owner.approvals.items(), *owner.questions.items())
    for ident, record in rows:
        p = record.get("params")
        if p is None:
            scope = ({"threadId": job.data["thread"], "turnId": record["turn"]}
                     if job is not None else record)
            kind = "question"
            missing = shown = matches = token = False
        else:
            scope = p
            method = record["method"]
            if method not in (COMMAND_APPROVAL, FILE_APPROVAL):
                raise ValueError("Invalid approval type")
            kind = "file" if method == FILE_APPROVAL else "command"
            missing = previews.blocked(p) or (kind == "file" and not previews.available(p))
            view = record["preview"] if job is not None else (
                record["title"], record["preview"], record["accept"], record["warning"])
            shown, token = bool(view[2]), record.get("token") is not None
            matches = False
            if shown and not missing:
                isolated = copy(previews)
                isolated.expected = previews.expected.copy()
                isolated.conflicts = previews.conflicts.copy()
                current = record.get("token")
                matches = isolated.can_accept(method, p, isolated.command(p), view, current, current)
        yield dict(request=alias("request", ident), kind=kind,
                   thread=alias("thread", scope.get("threadId")),
                   turn=alias("turn", scope.get("turnId")),
                   item=alias("item", p.get("itemId")) if p else None,
                   held=bool(record.get("held")), retired=owner.resolved_requests.matches(ident, scope),
                   missing=missing, shown=shown, matches=matches, token=token)


def facts(owner, job, alias):
    """Only aliases, closed enums, counters and booleans cross the boundary."""
    pool = owner.agents
    agent = job is not None
    subject = job if agent else owner.session
    state, evidence = subject.state, subject.evidence
    controls = pool.controls(job) if agent else owner.controls()
    ticket = evidence.interrupt
    pending = bool(not agent and state.thread and owner.workflow.pending_outcomes(state.thread))
    peers = [peer.authority for peer in pool.jobs.values() if peer is not job]
    primary = bool((agent and owner.session.busy) or owner.pending_steer is not None
                   or owner.integrations.blocking or owner.workflow.blocking)
    return _check(dict(
        surface="agent" if agent else "chat",
        state=dict(thread=alias("thread", state.thread or None),
                   turn=alias("turn", state.turn or None), phase=state.phase,
                   assignment=alias("turn", state.assignment or None),
                   **{k: getattr(state, k) for k in _STATE_FLAGS}),
        evidence=dict(thread=alias("thread", evidence.thread_id or None),
                      outcome=evidence.outcomes.get(state.turn),
                      excluded=state.turn in evidence.excluded,
                      interrupt=alias("turn", ticket.turn_id) if ticket else None),
        controls=dict(connection=alias("connection", controls.generation),
                      connected=controls.connected, steering=controls.steering,
                      blocked=controls.blocked, sandbox=controls.sandbox, approval=controls.approval,
                      pending=pending, reading=bool(agent and (job.checkpoint_read or job.reconciling))),
        workspace=dict(connected=pool.connected(), primary=primary,
                       unavailable=bool(not owner.workspace_selected or owner.git_inspector.operation),
                       managing=bool(pool.working or any(j.reconciling for j in pool.jobs.values())),
                       finalizing=bool(pool.finalizing), error=bool(pool.error), peers=len(peers),
                       occupied=sum(a.occupied for a in peers),
                       blocked=any(a.blocks_parallel_launch for a in peers)),
        requests=list(_reviews(owner, job, alias))))


class _ReviewEvidence:
    """Only equality with the current reviewed evidence survives sanitisation."""

    def __init__(self, row):
        self.row = row

    def command(self, params):
        return None

    def can_accept(self, method, params, command, shown, token, current):
        return bool(token is not None and token is current and shown and self.row["item"]
                    and self.row["matches"] and not self.row["missing"])


def _decision(c, r):
    question = r["kind"] == "question"
    held = r["held"] or r["retired"]

    def allows(action):
        if question:
            return False
        token = object() if r["token"] else None
        params = dict(threadId=r["thread"], turnId=r["turn"], itemId=r["item"])
        return c.allows_decision(_ReviewEvidence(r), _METHODS[r["kind"]], params,
                                 action, r["shown"], token, token, held=held)

    return dict(request=r["request"], kind=r["kind"], can_accept=allows("accept"),
                can_decline=allows("decline"),
                can_answer=question and c.can_answer(r["thread"], r["turn"], held=held))


def decide(data):
    """Re-evaluate one projection, without importing any live adapter."""
    _check(data)
    s = ExecutionState(**data["state"])
    e, c, w = data["evidence"], data["controls"], data["workspace"]
    evidence = ExecutionEvidence(e["thread"])
    evidence.remember(s.turn, e["outcome"])
    if e["excluded"]:
        evidence.excluded.add(s.turn)
    if e["interrupt"] is not None:
        evidence.interrupt = PendingInterrupt(c["connection"], e["thread"], e["interrupt"])
    a = s.decide(evidence)
    controls = Controls(authority=a, generation=c["connection"], connected=c["connected"],
                        sandbox=c["sandbox"], approval=c["approval"],
                        steering=c["steering"], blocked=c["blocked"])
    agent = data["surface"] == "agent"
    # Peers only consume slots or block launch. Keep their identifiers, paths
    # and unrelated jobs' private state entirely out of the recording.
    ws = Workspace(w["primary"] or (not agent and a.occupied), (a,) if agent else (),
                   w["managing"], w["finalizing"])
    launch = ws.allows_launch(connected=w["connected"] and not w["unavailable"],
                              capacity=_CAPACITY - w["occupied"], roster_limit=_ROSTER - w["peers"],
                              error=w["blocked"] or w["error"])
    pending = c["pending"] and not a.occupied
    missing = any(r["missing"] for r in data["requests"])
    return check_decision(dict(
        occupied=a.occupied, can_stop=controls.can_stop,
        stop_target=list(controls.target) if controls.can_stop else None,
        can_steer=controls.can_steer, can_interact=controls.interactive,
        can_recheck=controls.can_recheck(pending=pending, missing=missing, reading=c["reading"]),
        needs_recheck=a.needs_recheck, hold_request=a.hold_request,
        can_checkpoint=a.execution.can_checkpoint, checkpoint_pending=a.checkpoint_pending or pending,
        busy=ws.busy or w["occupied"] > 0, can_launch=launch,
        decisions=[_decision(controls, r) for r in data["requests"]]))


def request_allowed(d, request, action):
    """Query a simulated response only. Never dispatch anything from a trace."""
    check_decision(d)
    fields = {"accept": "can_accept", "decline": "can_decline",
              "cancel": "can_decline", "answer": "can_answer"}
    if not _identifier(request) or type(action) is not str or action not in fields:
        raise ValueError("Invalid replay action")
    return any(r["request"] == request and r[fields[action]] for r in d["decisions"])
