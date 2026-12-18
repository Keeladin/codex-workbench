"""Sanitised point-in-time inputs to the live supervision rules.

A recording has no authority. Neither projections nor their decisions may be
used to dispatch, restore an execution, approve a real request or write a task.
"""
from copy import copy
from dataclasses import replace

from execution_evidence import ExecutionEvidence, PendingInterrupt, TERMINAL
from permission_policy import (APPROVAL_POLICIES, COMMAND_APPROVAL, FILE_APPROVAL,
                               SANDBOX_MODES)
from supervision import Capture, Controls, ExecutionState, QUIESCENT, Workspace, agent_limit

# Keep the v3/v4 wire bounds independent of future agent registry changes.
_ROSTER = 100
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
_valid_state = _record(_STATE_FLAGS, thread=_optional, turn=_optional, assignment=_optional,
                  phase=_enum(_PHASES))
_valid_evidence = _record(("excluded",), thread=_optional, interrupt=_optional,
                     outcome=lambda s: s is None or _enum(TERMINAL)(s))

_valid_facts = _record(
    surface=_enum(("agent", "chat")),
    state=_valid_state,
    evidence=_valid_evidence,
    controls=_record(("connected", "steering", "blocked", "pending", "reading"),
                     connection=_identifier, sandbox=_enum((*SANDBOX_MODES, "unknown")),
                     approval=_enum(APPROVAL_POLICIES)),
    workspace=_record(("connected", "primary", "unavailable", "error", "managing",
                       "finalizing", "blocked"), peers=_count, occupied=_count,
                      capacity=lambda n: _count(n) and n > 0),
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


def execution_facts(state, evidence, alias):
    """Project the precise authority inputs used at one decision boundary."""
    ticket = evidence.interrupt
    return dict(
        state=dict(thread=alias("thread", state.thread or None),
                   turn=alias("turn", state.turn or None), phase=state.phase,
                   assignment=alias("turn", state.assignment or None),
                   **{k: getattr(state, k) for k in _STATE_FLAGS}),
        evidence=dict(thread=alias("thread", evidence.thread_id or None),
                      outcome=evidence.outcomes.get(state.turn),
                      excluded=state.turn in evidence.excluded,
                      interrupt=alias("turn", ticket.turn_id) if ticket else None))


def assignments(owner, job, alias, limit):
    """Freeze scoped task links before a handler can clear live state.

    A resumed chat may have no live turn yet. Only its original pending
    assignments count, never the currently selected task or newest message.
    """
    rows = {}

    def add(thread, turn, task):
        if not (thread and turn and task):
            return
        if rows.setdefault((thread, turn), task) != task or len(rows) > limit:
            raise ValueError("Ambiguous or excessive checkpoint associations")

    if job is not None:
        data = job.data
        add(data.get("thread"), data.get("assignment_turn"), data.get("task"))
    else:
        workflow = owner.workflow
        thread = owner.session.state.thread
        if thread:
            for (key, turn), task in getattr(workflow, "capture", {}).items():
                if key == thread:
                    add(thread, turn, task["id"])
            board = getattr(workflow, "board", None)
            for task in board["tasks"] if board else ():
                pending = task.get("pending")
                if pending and pending["thread"] == thread:
                    add(thread, pending["turn"], task["id"])
    return [dict(thread=alias("thread", thread), turn=alias("turn", turn), task=alias("task", task))
            for (thread, turn), task in rows.items()]


def facts(owner, job, alias):
    """Only aliases, closed enums, counters and booleans cross the boundary."""
    pool = owner.agents
    agent = job is not None
    subject = job if agent else owner.session
    state, evidence = subject.state, subject.evidence
    # The session alone cannot see task ownership held by the workflow.
    # Bind the live observation to its exact capture or persisted assignment.
    if not agent and state.thread and state.turn:
        workflow = owner.workflow
        captured = getattr(workflow, "capture", {})
        pending_task = getattr(workflow, "pending_task", None)
        # An adopted turn has no live assignment. Its link must survive a
        # reload from the task board, independently of any in-memory capture.
        captured_here = not state.adopted and (state.thread, state.turn) in captured
        linked = captured_here or bool(pending_task and pending_task(state.turn))
        state = replace(state, linked_task=linked)
    controls = pool.controls(job) if agent else owner.controls()
    pending = bool(not agent and state.thread and owner.workflow.pending_outcomes(state.thread))
    peers = [peer.authority for peer in pool.jobs.values() if peer is not job]
    primary = bool((agent and owner.session.busy) or owner.pending_steer is not None
                   or owner.integrations.blocking or owner.workflow.blocking)
    return _check(dict(
        surface="agent" if agent else "chat",
        **execution_facts(state, evidence, alias),
        controls=dict(connection=alias("connection", controls.generation),
                      connected=controls.connected, steering=controls.steering,
                      blocked=controls.blocked, sandbox=controls.sandbox, approval=controls.approval,
                      pending=pending, reading=bool(agent and (job.checkpoint_read or job.reconciling))),
        workspace=dict(connected=pool.connected(), primary=primary,
                       capacity=agent_limit(getattr(owner, "preferences", {})),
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


def _authority(data, connection):
    s = ExecutionState(**data["state"])
    e = data["evidence"]
    evidence = ExecutionEvidence(e["thread"])
    evidence.remember(s.turn, e["outcome"])
    if e["excluded"]:
        evidence.excluded.add(s.turn)
    if e["interrupt"] is not None:
        evidence.interrupt = PendingInterrupt(connection, e["thread"], e["interrupt"])
    return s.decide(evidence)


_valid_checkpoint = _record(
    surface=_enum(("chat", "agent")), mode=_enum(("create", "refresh")),
    task=_identifier, thread=_identifier, turn=_identifier, outcome=_enum(TERMINAL),
    activity=lambda v: type(v) is list and len(v) == 2 and all(map(_identifier, v)),
    state=lambda v: v is None or _valid_state(v),
    evidence=lambda v: v is None or _valid_evidence(v))


def owns_checkpoint(before, effect, links, launch):
    """Verify task provenance at entry separately from terminal eligibility."""
    state, evidence = before["state"], before["evidence"]
    binding = {key: effect[key] for key in ("thread", "turn", "task")}
    if state["thread"] != effect["thread"]:
        return False
    linked = binding == launch if state["launching"] else binding in links
    if not linked or state["disputed"] or state["superseded"]:
        return False
    turn = effect["turn"]
    if state["assignment"] not in (None, turn):
        return False
    if state["turn"] is None:
        # Passive recovery can outlive the foreground turn. An agent
        # still needs its delegated assignment or a confirmed new launch.
        passive = state["phase"] not in ("running", "interrupting")
        return passive and (before["surface"] == "chat" or state["launching"]
                            or state["assignment"] == turn)
    if (state["turn"] != turn or not state["linked_task"] or
            evidence["thread"] != effect["thread"] or evidence["excluded"]):
        return False
    if state["assignment"] is not None:
        return not state["adopted"]
    # Restricted Chat recovery can retain the persisted link without
    # restoring interactive authority. Delegated work needs its assignment.
    return before["surface"] == "chat" and state["adopted"]


def checkpoint_intent(proof, surface, connection):
    """Derive a permitted write from task ownership and decision-time evidence.

    A completed foreground session can already have relinquished its live
    turn. A late Git refresh must instead match an existing stored entry.
    """
    if not _valid_checkpoint(proof) or proof["surface"] != surface:
        raise ValueError("Invalid checkpoint evidence")
    thread, turn, status = proof["thread"], proof["turn"], proof["outcome"]
    if proof["activity"] != [thread, turn]:
        return None
    if proof["mode"] == "create":
        state = proof["state"]
        if not state or not proof["evidence"] or not state["linked_task"]:
            return None
        authority = _authority(proof, connection)
        capture = authority.checkpoint(thread, {"id": turn, "status": status}, proof["task"],
                                       activity=proof["activity"], complete=state["activity_complete"])
        if capture is not Capture.SAVE:
            return None
    elif proof["state"] is not None or proof["evidence"] is not None:
        return None
    return dict(kind="checkpoint", mode=proof["mode"], task=proof["task"],
                thread=thread, turn=turn, outcome=status)


def decide(data):
    """Re-evaluate one projection, without importing any live adapter."""
    _check(data)
    c, w = data["controls"], data["workspace"]
    a = _authority(data, c["connection"])
    controls = Controls(authority=a, generation=c["connection"], connected=c["connected"],
                        sandbox=c["sandbox"], approval=c["approval"],
                        steering=c["steering"], blocked=c["blocked"])
    agent = data["surface"] == "agent"
    # Peers only consume slots or block launch. Keep their identifiers, paths
    # and unrelated jobs' private state entirely out of the recording.
    ws = Workspace(w["primary"] or (not agent and a.occupied), (a,) if agent else (),
                   w["managing"], w["finalizing"])
    launch = ws.allows_launch(connected=w["connected"] and not w["unavailable"],
                              capacity=w["capacity"] - w["occupied"], roster_limit=_ROSTER - w["peers"],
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
              "cancel": "can_decline", "answer": "can_answer", "skip": "can_answer"}
    if not _identifier(request) or type(action) is not str or action not in fields:
        raise ValueError("Invalid replay action")
    return any(r["request"] == request and r[fields[action]] for r in d["decisions"])
