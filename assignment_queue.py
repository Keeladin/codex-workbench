"""Phase 5.1. Immutable scheduled launches, derived from verified ledger state."""
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import time

from cycle_policy import Attempt
from execution_ledger import Action, Run, _execution, _status
from worktree_model import Worktree, validate_target
from ledger_admission import Conflict, Restricted, affordable
from objective_contract import ObjectiveContract
from private_state import read_json, write_json


@dataclass(frozen=True, slots=True)
class Assignment:
    run: Run
    attempt: Attempt
    action: Action
    tree: Worktree
    priority: int = 0

    def __post_init__(self):
        r, a = self.run, self.action
        if (type(r) is not Run or type(a) is not Action or type(self.attempt) is not Attempt
                or type(self.priority) is not int or not 0 <= self.priority <= 100
                or r.caller not in ("chat", "agents") or not r.task_id or r.parent is not None
                or (r.run_id, r.caller) != (a.run_id, a.caller)
                or a.kind != "launch" or a.input_ref != self.attempt.revision
                or self.attempt.kind != "initial"):
            raise ValueError("Expected a scoped initial launch on a known thread")
        if type(self.tree) is not Worktree or self.tree.path != r.worktree:
            raise ValueError("Expected pinned Git identity")
        if (type(r.worktree) is not str or len(r.worktree) > 4096 or not r.worktree.isprintable()
                or not Path(r.worktree).is_absolute()
                or str(Path(r.worktree)) != r.worktree or ".." in Path(r.worktree).parts):
            raise ValueError("Expected an absolute worktree")


@dataclass(frozen=True, slots=True)
class QueueView:
    ready: tuple[Assignment, ...]
    waiting: tuple[tuple[str, str], ...]
    occupied: int
    available: int


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                             allow_nan=False).encode()).hexdigest()


def decode_assignment(j):
    return Assignment(Run(**j["run"]), Attempt(**j["attempt"]), Action(**j["action"]),
                      Worktree(**j["tree"]), j["priority"])


def _document(contract, plan, jobs, workflow=None):
    if (type(jobs) is not tuple or not 0 < len(jobs) <= len(contract.criteria)
            or any(type(j) is not Assignment for j in jobs)):
        raise ValueError("Expected a bounded assignment tuple")
    for keys in ([j.run.run_id for j in jobs], [j.run.assignment_id for j in jobs],
                 [j.run.task_id for j in jobs], [j.action.action_id for j in jobs], [j.attempt.criterion for j in jobs]):
        if len(set(keys)) != len(keys):
            raise Conflict("Duplicate scheduled identity or criterion")
    for j in jobs:
        r = j.run
        if ((r.objective_id, r.version) != (contract.objective_id, contract.version)
                or (contract.baseline is not None and j.tree.head != contract.baseline)
                or j.attempt.criterion > len(contract.criteria)
                or (r.caller == "chat" and r.worktree != contract.workspace)
                or (r.caller == "agents" and r.worktree == contract.workspace)):
            raise Restricted("Wrong queue scope")
    body = dict(schema=1, contract=digest(contract.to_json()), dependencies=digest(plan.dependencies),
                assignments=[asdict(j) for j in jobs])
    if workflow is not None:
        body["workflow"] = workflow
    return body


def _file(ledger, contract):
    key = digest([contract.objective_id, contract.version])
    return ledger._store.path.parent / ("queue-" + key + ".json")


def validate(contract, job):
    validate_target(contract.workspace, job.run.worktree, job.tree,
                    job.run.caller == "agents" and contract.sandbox == "workspace-write")
    return True


def schedule(ledger, contract, jobs, caller, *, workflow=None):
    if (type(contract) is not ObjectiveContract or type(caller) is not str
            or caller != contract.owner or ledger.contract(contract.objective_id) != contract):
        raise Restricted("Only the current owner can schedule work")
    if type(jobs) is not tuple or not 0 < len(jobs) <= len(contract.criteria):
        raise ValueError("Expected a bounded assignment tuple")
    seen = set()
    for job in jobs:
        if type(job) is not Assignment:
            raise ValueError("Expected an assignment")
        if ((job.run.objective_id, job.run.version) != (contract.objective_id, contract.version)
                or (job.run.caller == "chat") != (job.run.worktree == contract.workspace)):
            raise Restricted("Wrong queue scope")
        if job.tree not in seen:
            validate(contract, job)
            seen.add(job.tree)
    path = _file(ledger, contract)
    # The ledger writer serialises competing creators. This file contains no
    # mutable execution state. A crash before returning the key is retryable.
    with ledger._store.transaction() as db:
        db.admission.require_current(contract, time.time_ns())
        plan = db.admission.plans[contract.objective_id]
        body = _document(contract, plan, jobs, workflow)
        key = digest(body)
        old = read_json(path, None)
        if old is not None:
            if digest(old) != key:
                raise Conflict("Schedule already defined for this contract version")
            return key
        for job in jobs:
            if (db.execute("SELECT 1 FROM runs WHERE id=? OR assignment=?",
                           (job.run.run_id, job.run.assignment_id)).fetchone()
                    or db.execute("SELECT 1 FROM actions WHERE id=?", (job.action.action_id,)).fetchone()
                    or job.attempt.criterion in plan.latest):
                raise Conflict("Scheduled identity already used")
        write_json(path, body)
        fd = os.open(path.parent, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        return key


def view(ledger, contract, key, capacity, unavailable=(), *, workflow=None):
    if type(contract) is not ObjectiveContract:
        raise ValueError("Expected objective contract")
    if type(capacity) is not int or not 0 <= capacity <= 100:
        raise ValueError("Invalid project capacity")
    oid = contract.objective_id
    if ledger.contract(oid) != contract:
        raise Restricted("Schedule requires current contract")
    with ledger._store.transaction(write=False, reconstruct=True) as db:
        admission = db.admission
        if admission.versions[oid] != contract.version:
            raise Restricted("Contract amended")
        plan = admission.plans[oid]
        body = read_json(_file(ledger, contract), None)
        if not body or type(key) is not str or digest(body) != key:
            raise Conflict("Missing or changed schedule")
        jobs = tuple(decode_assignment(j) for j in body["assignments"])
        if digest(_document(contract, plan, jobs, workflow)) != key:
            raise Conflict("Schedule context mismatch")
        active = tuple(admission.active.values())
        slots = max(0, min(capacity - len(active),
                           contract.max_agents - sum(o == oid for o, _, _ in active)))
        trees = {tree for _, tree, _ in active}
        threads = {thread for _, _, thread in active}
        remaining = contract.max_assignments - admission.assignments[oid]
        projected_spending = admission.spent[oid]
        ready, waiting = [], []
        try:
            admission.require_current(contract, time.time_ns())
            current = True
        except Restricted:
            current = False
        for job in sorted(jobs, key=lambda j: -j.priority):
            r, a = job.run, job.action
            row = db.execute("SELECT * FROM runs WHERE id=?", (r.run_id,)).fetchone()
            intent = db.execute("SELECT * FROM actions WHERE id=?", (a.action_id,)).fetchone()
            queued = (row is not None and row["phase"] == "created" and _execution(row).run == r
                      and plan.attempts.get(r.run_id) == job.attempt and intent is not None
                      and _status(db, intent).action == a and intent["state"] == "queued")
            stage, _ = plan.next_step(contract, job.attempt.criterion)
            if row and (_execution(row).run != r or plan.attempts.get(r.run_id) != job.attempt):
                reason = "conflict"
            elif row and not queued:
                reason = "reconcile" if row["phase"] == "starting" else row["phase"]
            elif not queued and (intent or db.execute("SELECT 1 FROM runs WHERE assignment=?",
                                                      (r.assignment_id,)).fetchone()):
                reason = "conflict"
            elif r.run_id in unavailable:
                reason = "worktree"
            elif not queued and stage != "initial":
                reason = stage
            elif not current:
                reason = "inactive"
            elif (not queued and remaining <= 0) or not affordable(
                    contract.max_units, projected_spending, a.units):
                reason = "budget"
            elif len(ready) >= slots:
                reason = "capacity"
            elif r.worktree in trees or a.thread in threads:
                reason = "occupied"
            else:
                ready.append(job)
                trees.add(r.worktree)
                threads.add(a.thread)
                remaining -= int(not queued)
                projected_spending += a.units
                continue
            waiting.append((r.run_id, reason))
        return QueueView(tuple(ready), tuple(waiting), len(active), slots)
