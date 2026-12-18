"""Phase 4.1 private contract and execution records.

An internal boundary for trusted adapters. No imports from replay, GTK or CLI.
All inputs are scoped references. Prompts, answers and patch bodies stay with
the originating adapter. Only an exact receipt can resolve uncertain delivery.
"""
from dataclasses import asdict, dataclass
import json
from pathlib import Path
import time
import uuid

from ledger_integrity import can_supersede, verify_records
from ledger_storage import LedgerStore
from objective_contract import ObjectiveContract
from rpc_protocol import valid_id
from workflow_model import WorkflowStore


class Conflict(ValueError):
    """An identity is already bound to a different intent or observation."""


class Restricted(ValueError):
    """The current state does not authorise this operation."""


def _id(value):
    if (type(value) is not str or not 0 < len(value) <= 512 or not value.isprintable()
            or any(c.isspace() for c in value)):
        raise ValueError("Invalid execution identifier")
    return value


def _path(value):
    if (type(value) is not str or not value.startswith("/") or not value.isprintable()
            or len(value) > 4096 or str(Path(value).resolve()) != value):
        raise ValueError("Expected canonical absolute path")
    return value


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


@dataclass(frozen=True, slots=True)
class Run:
    run_id: str
    objective_id: str
    version: int
    assignment_id: str
    caller: str
    worktree: str
    task_id: str = ""
    parent: str | None = None

    def __post_init__(self):
        for key in (self.run_id, self.objective_id, self.assignment_id, self.caller):
            _id(key)
        if self.task_id != "":
            _id(self.task_id)
        if self.parent is not None:
            _id(self.parent)
        if type(self.version) is not int or not 1 <= self.version < 2**63:
            raise ValueError("Invalid objective version")


@dataclass(frozen=True, slots=True)
class Action:
    """The input reference identifies one immutable revision in the caller's store."""
    action_id: str
    run_id: str
    caller: str
    kind: str
    input_ref: str
    thread: str = ""
    turn: str = ""
    connection: str = ""
    request_id: str | int | None = None
    decision: str = ""
    units: int = 0

    def __post_init__(self):
        for key in (self.action_id, self.run_id, self.caller, self.input_ref):
            _id(key)
        if (type(self.units) is not int or not 0 <= self.units < 2**63
                or self.units and self.kind not in ("launch", "steer")):
            raise ValueError("Invalid usage reservation")
        if self.kind not in ("create_session", "launch", "stop", "steer", "reply", "checkpoint"):
            raise ValueError("Unsupported action")
        for identity, required in ((self.thread, self.kind != "create_session"),
                                   (self.turn, self.kind not in ("create_session", "launch"))):
            if required:
                _id(identity)
            elif identity != "":
                raise ValueError("Unexpected action target")
        if self.kind == "reply":
            # The adapter mints a new UUID per connection, including after restart.
            if (type(self.connection) is not str or uuid.UUID(self.connection).version != 4
                    or str(uuid.UUID(self.connection)) != self.connection
                    or not valid_id(self.request_id)
                    or self.decision not in ("accept", "decline", "answer", "skip", "cancel", "reject", "deny")):
                raise ValueError("Invalid decision identity")
        elif self.connection != "" or self.request_id is not None or self.decision != "":
            raise ValueError("Unexpected decision fields")

    def effect_key(self, run):
        # A fresh action ID cannot make a second reply or launch safe.
        if self.kind == "reply":
            return _json([self.kind, self.connection, self.request_id])
        if self.kind == "checkpoint":
            return _json([self.kind, run.task_id, self.thread, self.turn])
        if self.kind == "steer":
            return _json([self.kind, self.run_id, self.input_ref])
        return _json([self.kind, self.run_id])


@dataclass(frozen=True, slots=True)
class Execution:
    run: Run
    phase: str
    thread: str
    turn: str


@dataclass(frozen=True, slots=True)
class Status:
    action: Action
    state: str
    last_event: str
    thread: str
    turn: str
    capacity: int | None


def _require(db, sql, *keys):
    row = db.execute(sql, keys).fetchone()
    if row is None:
        raise KeyError("Unknown ledger identity")
    return row


def _run(db, run_id):
    row = _require(db, "SELECT * FROM runs WHERE id=?", _id(run_id))
    run = Run(row["id"], row["objective"], row["version"], row["assignment"],
              row["caller"], row["worktree"], row["task"], row["parent"])
    return Execution(run, row["phase"], row["thread"], row["turn"])


def _status(row, expected=None):
    action = Action(**json.loads(row["intent"]))
    if action.action_id != row["id"] or action.run_id != row["run"]:
        raise Conflict("Invalid action identity")
    if expected is not None and action != expected:
        raise Conflict("Action identity already bound to a different intent")
    # Neither a durable reservation nor a local write proves delivery.
    last = row["state"]
    state = "uncertain" if last in ("reserved", "dispatched") else last
    return Status(action, state, last, row["thread"], row["turn"], row["capacity"])


def _action(db, action):
    if type(action) is not Action:
        raise ValueError("Expected an action")
    return _status(_require(db, "SELECT * FROM actions WHERE id=?", action.action_id), action)


def _contract(db, oid, version):
    row = _require(db, """SELECT c.spec,o.owner,s.workspace FROM contracts c
                   JOIN objectives o ON c.objective=o.id CROSS JOIN scope s
                   WHERE c.objective=? AND c.version=?""", oid, version)
    contract = ObjectiveContract.from_json(row["spec"])
    if ((contract.objective_id, contract.version) != (oid, version)
            or contract.owner != row["owner"] or contract.workspace != row["workspace"]):
        raise Conflict("Inconsistent contract")
    return contract


def _log(db, objective, version, actor, event, run=None, action=None):
    db.execute("""INSERT INTO changes(observed,objective,version,actor,event,run,action)
                  VALUES(?,?,?,?,?,?,?)""",
               (time.time_ns(), objective, version, actor, event, run, action))


def _record(db, run, event, action=None):
    _log(db, run.objective_id, run.version, run.caller, event, run.run_id, action)


def _policy(db, run, *, protective=False):
    owner = _require(db, "SELECT * FROM objectives WHERE id=?", run.objective_id)
    policy = _contract(db, run.objective_id, run.version)
    if not protective:
        age = time.time_ns() - owner["created"]
        if (owner["mode"] != "active" or owner["version"] != run.version
                or not 0 <= age < policy.max_seconds * 1_000_000_000):
            raise Restricted("Objective inactive, expired or amended")
    return policy


def _units(db, oid):
    return db.execute("""SELECT COALESCE(sum(a.units),0) FROM actions a
                         JOIN runs r ON r.id=a.run WHERE r.objective=?""", (oid,)).fetchone()[0]


class ExecutionLedger:
    """Per-project ledger. Opening or reading one can never dispatch an action."""

    def __init__(self, directory, workspace):
        self.workspace = _path(workspace)
        self._store = LedgerStore(directory, self.workspace, lambda db: verify_records(db, Action))

    def register(self, contract, *, caller):
        return self._save_contract(contract, caller, initial=True)

    def amend(self, contract, *, caller):
        return self._save_contract(contract, caller, initial=False)

    def _save_contract(self, contract, caller, initial):
        if type(contract) is not ObjectiveContract or contract.workspace != self.workspace:
            raise Conflict("Wrong contract scope")
        if _id(caller) != contract.owner:
            raise Restricted("Owner authority required")
        oid, version = contract.objective_id, contract.version
        if initial != (version == 1):
            raise Conflict("Invalid initial version or amendment")
        with self._store.transaction() as db:
            row = db.execute("SELECT * FROM objectives WHERE id=?", (oid,)).fetchone()
            if row is not None and row["owner"] != caller:
                raise Restricted("Owner authority required")
            if row is not None and version <= row["version"]:
                if _contract(db, oid, version) != contract:
                    raise Conflict("Contract versions are immutable")
                return contract
            if initial:
                db.execute("INSERT INTO objectives VALUES(?,?,?,?, 'active')",
                           (oid, caller, version, time.time_ns()))
            else:
                if row is None or row["mode"] == "revoked":
                    raise Restricted("Unknown or revoked objective")
                _contract(db, oid, row["version"]).validate_successor(contract)
                db.execute("UPDATE objectives SET version=? WHERE id=?", (version, oid))
            db.execute("INSERT INTO contracts VALUES(?,?,?)", (oid, version, contract.to_json()))
            _log(db, oid, version, caller, "registered" if initial else "amended")
            return contract

    def contract(self, objective_id, version=None):
        with self._store.transaction(write=False) as db:
            if version is None:
                version = _require(db, "SELECT version FROM objectives WHERE id=?", _id(objective_id))[0]
            if type(version) is not int or not 1 <= version < 2**63:
                raise ValueError("Invalid version")
            return _contract(db, _id(objective_id), version)

    def set_mode(self, objective_id, version, mode, *, caller):
        if mode not in ("active", "paused", "revoked") or type(version) is not int:
            raise ValueError("Invalid mode or version")
        with self._store.transaction() as db:
            row = _require(db, "SELECT * FROM objectives WHERE id=?", _id(objective_id))
            if (_id(caller) != row["owner"] or version != row["version"]
                    or row["mode"] == "revoked" and mode != "revoked"):
                raise Restricted("Owner, current version and live delegation required")
            if row["mode"] != mode:
                db.execute("UPDATE objectives SET mode=? WHERE id=?", (mode, objective_id))
                _log(db, objective_id, version, caller, mode)

    def create_run(self, run):
        """Reserve one assignment for the entire objective lifetime, including amendments."""
        if type(run) is not Run:
            raise ValueError("Expected a run")
        with self._store.transaction() as db:
            if db.execute("SELECT 1 FROM runs WHERE id=?", (run.run_id,)).fetchone():
                old = _run(db, run.run_id)
                if old.run != run:
                    raise Conflict("Run identity already assigned")
                return old
            _path(run.worktree)
            policy = _policy(db, run)
            if db.execute("SELECT 1 FROM runs WHERE assignment=?", (run.assignment_id,)).fetchone():
                raise Conflict("Assignment already has a run")
            depth = 0
            if run.parent:
                parent = _require(db, "SELECT * FROM runs WHERE id=?", run.parent)
                if (parent["objective"], parent["version"]) != (run.objective_id, run.version):
                    raise Conflict("Parent outside contract")
                depth = parent["depth"] + 1
            used = db.execute("SELECT count(*) FROM runs WHERE objective=?", (run.objective_id,)).fetchone()[0]
            if depth > policy.max_depth or used >= policy.max_assignments:
                raise Restricted("Assignment or delegation limit reached")
            db.execute("""INSERT INTO runs(id,objective,version,assignment,caller,worktree,task,parent,depth,phase)
                          VALUES(?,?,?,?,?,?,?,?,?,'created')""",
                       (run.run_id, run.objective_id, run.version, run.assignment_id, run.caller,
                        run.worktree, run.task_id, run.parent, depth))
            _record(db, run, "assigned")
            return _run(db, run.run_id)

    def get_run(self, run_id):
        with self._store.transaction(write=False) as db:
            return _run(db, run_id)

    def list_runs(self):
        with self._store.transaction(write=False) as db:
            return tuple(_run(db, row[0]) for row in db.execute("SELECT id FROM runs ORDER BY rowid"))

    def usage(self, objective_id):
        """Cumulative reservations. Rejection or an amendment does not refund units."""
        with self._store.transaction(write=False) as db:
            owner = _require(db, "SELECT * FROM objectives WHERE id=?", _id(objective_id))
            count = db.execute("SELECT count(*) FROM runs WHERE objective=?", (objective_id,)).fetchone()[0]
            return dict(assignments=count, units=_units(db, objective_id), mode=owner["mode"],
                        created=owner["created"], version=owner["version"])

    def changes_since(self, cursor=0, *, limit=256):
        if type(cursor) is not int or not 0 <= cursor < 2**63 or type(limit) is not int or not 1 <= limit <= 1000:
            raise ValueError("Invalid ledger cursor or page size")
        with self._store.transaction(write=False) as db:
            return tuple(dict(row) for row in db.execute(
                "SELECT * FROM changes WHERE seq>? ORDER BY seq LIMIT ?", (cursor, limit)))

    def status(self, action_id):
        with self._store.transaction(write=False) as db:
            return _status(_require(db, "SELECT * FROM actions WHERE id=?", _id(action_id)))

    @staticmethod
    def _eligible(db, execution, action):
        run, phase = execution.run, execution.phase
        if action.caller != run.caller:
            raise Restricted("Wrong assignment caller")
        policy = _policy(db, run, protective=action.kind in ("stop", "checkpoint"))
        if action.kind == "create_session":
            valid = phase == "created"
        elif action.kind == "launch":
            valid = phase == "created" or phase == "ready" and execution.thread == action.thread
        else:
            valid = (action.thread, action.turn) == (execution.thread, execution.turn)
            if action.kind == "checkpoint":
                valid = valid and bool(run.task_id) and phase in ("completed", "failed", "interrupted")
            else:
                valid = valid and phase == "running"
        if not valid:
            raise Restricted("Action outside current execution")
        return policy

    def queue(self, action):
        """Record an immutable intent. This does not reserve a send or grant authority."""
        if type(action) is not Action:
            raise ValueError("Expected an action")
        with self._store.transaction() as db:
            existing = db.execute("SELECT * FROM actions WHERE id=?", (action.action_id,)).fetchone()
            if existing is not None:
                return _status(existing, action)
            execution = _run(db, action.run_id)
            key = action.effect_key(execution.run)
            # A claimant cannot displace another caller or execution. Validate
            # replacements in the same writer transaction as the original slot.
            prior = db.execute("SELECT * FROM actions WHERE effect=? AND state!='superseded'",
                               (key,)).fetchall()
            for row in prior:
                previous = _status(row)
                if (action.kind == "stop" and previous.state == "rejected"
                        and previous.action.input_ref != action.input_ref):
                    continue
                if previous.state != "queued" or not can_supersede(previous.action, action):
                    raise Conflict("Effect already bound to another action")
                db.execute("UPDATE actions SET state='superseded' WHERE id=?", (row["id"],))
                _record(db, execution.run, "superseded", row["id"])
            self._eligible(db, execution, action)
            db.execute("INSERT INTO actions(id,run,intent,effect,state) VALUES(?,?,?,?,'queued')",
                       (action.action_id, action.run_id, _json(asdict(action)), key))
            _record(db, execution.run, "queued", action.action_id)
            return _action(db, action)

    @staticmethod
    def _admit(db, execution, action, capacity, external_limit):
        run = execution.run
        _path(run.worktree)
        active = db.execute("""SELECT id,objective,worktree,thread FROM runs
                               WHERE phase IN ('starting','ready','running') AND id!=?""",
                            (run.run_id,)).fetchall()
        if any(r["worktree"] == run.worktree or action.thread and r["thread"] == action.thread
               for r in active):
            raise Restricted("Worktree or conversation already occupied")
        if external_limit is not None and len(active) >= external_limit:
            raise Restricted("Project concurrency limit reached")
        if sum(r["objective"] == run.objective_id for r in active) >= capacity:
            raise Restricted("Objective concurrency limit reached")
        db.execute("UPDATE runs SET phase='starting',thread=? WHERE id=?", (action.thread, run.run_id))

    def dispatch(self, action, *, authorise, send, capacity=None, connection=None):
        """Claim once under the writer lock. Call external code only after commit.

        authorise must be a synchronous, side-effect-free policy check. The adapter
        supplies its current external ceiling and resolves only the pinned input.
        A successful send alone never constitutes a receipt.
        """
        if not callable(send) or not callable(authorise):
            raise ValueError("A supervisor and an adapter are required")
        with self._store.transaction() as db:
            previous = _action(db, action)
            if previous.state != "queued":
                return previous
            execution = _run(db, action.run_id)
            policy = self._eligible(db, execution, action)
            if action.kind == "reply" and action.connection != connection:
                raise Restricted("The original connection is required")
            if authorise(execution.run, action, policy) is not True:
                raise Restricted("Current supervisor declined dispatch")
            effective = None
            if action.kind in ("create_session", "launch"):
                if capacity is not None and (type(capacity) is not int or not 0 <= capacity <= 100):
                    raise ValueError("Invalid available capacity")
                effective = policy.max_agents if capacity is None else min(capacity, policy.max_agents)
                self._admit(db, execution, action, effective, capacity)
            if action.units and _units(db, execution.run.objective_id) + action.units > policy.max_units:
                raise Restricted("Insufficient objective usage budget")
            db.execute("UPDATE actions SET state='reserved',capacity=?,units=? WHERE id=?",
                       (effective, action.units, action.action_id))
            _record(db, execution.run, "reserved", action.action_id)
        try:
            send(action)
        except Exception:
            self._written(action, "uncertain")
            raise
        return self._written(action, "dispatched")

    def _written(self, action, event):
        with self._store.transaction() as db:
            # A synchronous receipt or another observer may already have settled it.
            status = _action(db, action)
            if status.last_event == "reserved":
                db.execute("UPDATE actions SET state=? WHERE id=?", (event, action.action_id))
                _record(db, _run(db, action.run_id).run, event, action.action_id)
            return _action(db, action)

    def receipt(self, action, *, thread, turn):
        """Record a trusted acknowledgement correlated to this exact pending action.

        Observing an arbitrary running turn via a history read is insufficient.
        Checkpoints have a separate read-back path.
        """
        if action.kind == "checkpoint":
            raise Restricted("Requires saved task evidence")
        _id(thread)
        if action.kind == "create_session":
            if turn != "":
                raise Conflict("Unexpected turn on session creation")
        elif thread != action.thread or action.kind != "launch" and turn != action.turn:
            raise Conflict("Mismatched receipt target")
        else:
            _id(turn)
        return self._resolve(action, "confirmed", thread, turn)

    def reject(self, action):
        """A correlated, definitive refusal only. Never call for lost responses."""
        return self._resolve(action, "rejected", action.thread, action.turn)

    def _resolve(self, action, result, thread, turn):
        with self._store.transaction() as db:
            status = _action(db, action)
            if status.state != "uncertain":
                if (status.state, status.thread, status.turn) == (result, thread, turn):
                    return status
                raise Conflict("Missing reservation or conflicting receipt")
            execution = _run(db, action.run_id)
            if action.kind in ("create_session", "launch"):
                if execution.phase != "starting":
                    raise Conflict("Execution no longer pending")
                if result == "rejected":
                    phase = "rejected"
                else:
                    phase = "ready" if action.kind == "create_session" else "running"
                    if db.execute("""SELECT 1 FROM runs WHERE id!=? AND thread=? AND
                                     (phase IN ('starting','ready','running') OR (turn=? AND turn!=''))""",
                                  (action.run_id, thread, turn)).fetchone():
                        raise Conflict("Execution already claimed")
                db.execute("UPDATE runs SET phase=?,thread=?,turn=? WHERE id=?",
                           (phase, thread, turn, action.run_id))
            db.execute("UPDATE actions SET state=?,thread=?,turn=? WHERE id=?",
                       (result, thread, turn, action.action_id))
            _record(db, execution.run, result, action.action_id)
            return _action(db, action)

    def retire_unlaunched(self, run_id, *, thread, verify_idle):
        """Release a created session after confirming it is idle and launch never began."""
        with self._store.transaction() as db:
            execution = _run(db, run_id)
            if execution.thread != _id(thread) or execution.phase not in ("ready", "retired"):
                raise Restricted("Session is not safely retireable")
            if execution.phase == "ready":
                if verify_idle(execution.run, thread) is not True:
                    raise Restricted("Fresh idle evidence required")
                db.execute("UPDATE runs SET phase='retired' WHERE id=?", (run_id,))
                _record(db, execution.run, "retired")
            return _run(db, run_id)

    def finish(self, run_id, *, thread, turn, outcome):
        """Only a verified terminal lifecycle observation closes the exact run."""
        if outcome not in ("completed", "interrupted", "failed"):
            raise ValueError("Invalid terminal outcome")
        with self._store.transaction() as db:
            execution = _run(db, run_id)
            if (_id(thread), _id(turn)) != (execution.thread, execution.turn):
                raise Conflict("Wrong terminal execution")
            if execution.phase != outcome:
                if execution.phase != "running":
                    raise Conflict("Missing execution or conflicting terminal outcome")
                db.execute("UPDATE runs SET phase=? WHERE id=?", (outcome, run_id))
                _record(db, execution.run, outcome)
            return _run(db, run_id)

    def reconcile_checkpoint(self, action, store):
        """Observe the authoritative saved entry, without sharing a UI revision or writing."""
        if (action.kind != "checkpoint" or type(store) is not WorkflowStore
                or store.workspace != self.workspace):
            raise Conflict("Wrong checkpoint target")
        with self._store.transaction(write=False) as db:
            status = _action(db, action)
            execution = _run(db, action.run_id)
        if status.state != "uncertain":
            return status
        saved = WorkflowStore(store.directory, self.workspace).load()
        key = (execution.run.task_id, action.thread, action.turn)
        matches = [row for row in saved["checkpoints"]
                   if (row["task"], row["thread"], row["turn"]) == key or row["id"] == action.input_ref]
        if not matches:
            return status
        entry = matches[0]
        if (len(matches) != 1 or entry["id"] != action.input_ref
                or (entry["task"], entry["thread"], entry["turn"]) != key
                or entry.get("workspace", self.workspace) != execution.run.worktree):
            raise Conflict("Checkpoint does not match the original assignment")
        return self._resolve(action, "confirmed", action.thread, action.turn)
