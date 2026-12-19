"""Phase 4 private contract and execution records.

An internal boundary for trusted adapters. No imports from replay, GTK or CLI.
All inputs are scoped references. Prompts, answers and patch bodies stay with
the originating adapter. Only an exact receipt can resolve uncertain delivery.
"""
from contextlib import contextmanager, nullcontext
from dataclasses import asdict, dataclass
import fcntl
import hashlib
import json
import os
import stat
import re
from pathlib import Path
import time
import uuid

import cycle_records
from cycle_policy import Assessment, Attempt, Plan
from ledger_admission import Conflict, FINAL, Restricted, STARTS, identifier as _id, require_target
from ledger_integrity import can_supersede, permits_release, verify_records
from ledger_storage import LedgerStore, enable_cycles
from objective_contract import ObjectiveContract
from rpc_protocol import valid_id
from workflow_model import WorkflowStore


# The original send adapter alone can prove it never attempted this reply.
# A timeout, an exception or a normal transport return is not such a proof.
WITHDRAW_REPLY = object()
_ADMITTED = object()


def session_lease_live(root, key):
    """Check the kernel lock for an immutable, single-use desktop lease."""
    if not re.fullmatch(r"desktop-[0-9a-f]{32}", key):
        raise Restricted("Unknown session lease")
    path = root / key
    try:
        fd = os.open(path, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return False
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_nlink != 1 or info.st_size or info.st_mode & 0o077):
            raise Restricted("Unsafe session lease")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        return False
    finally:
        os.close(fd)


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
    return _execution(row)


def _execution(row):
    run = Run(row["id"], row["objective"], row["version"], row["assignment"],
              row["caller"], row["worktree"], row["task"], row["parent"])
    return Execution(run, row["phase"], row["thread"], row["turn"])


def _status(db, row, expected=None):
    action = Action(**json.loads(row["intent"]))
    if action.action_id != row["id"] or action.run_id != row["run"]:
        raise Conflict("Invalid action identity")
    if expected is not None and action != expected:
        raise Conflict("Action identity already bound to a different intent")
    # Neither a durable reservation nor a local write proves delivery.
    last = row["state"]
    state = "uncertain" if last in ("reserved", "dispatched") else last
    # These states collapse several events. Keep the exact reason for this
    # action even after a replacement has claimed the same request.
    if state == "superseded" or (action.kind == "checkpoint" and state == "confirmed"):
        last = _require(db, "SELECT event FROM changes WHERE action=? ORDER BY seq DESC LIMIT 1",
                        action.action_id)["event"]
    return Status(action, state, last, row["thread"], row["turn"], row["capacity"])


def _action(db, action):
    if type(action) is not Action:
        raise ValueError("Expected an action")
    return _status(db, _require(db, "SELECT * FROM actions WHERE id=?", action.action_id), action)


def _contract(db, oid, version):
    row = _require(db, """SELECT c.spec,o.owner,s.workspace FROM contracts c
                   JOIN objectives o ON c.objective=o.id CROSS JOIN scope s
                   WHERE c.objective=? AND c.version=?""", oid, version)
    contract = ObjectiveContract.from_json(row["spec"])
    if ((contract.objective_id, contract.version) != (oid, version)
            or contract.owner != row["owner"] or contract.workspace != row["workspace"]):
        raise Conflict("Inconsistent contract")
    return contract


def _log(db, objective, version, actor, event, run=None, action=None, *, observed=None):
    if observed is None:
        observed = time.time_ns()
    return db.execute("""INSERT INTO changes(observed,objective,version,actor,event,run,action)
                  VALUES(?,?,?,?,?,?,?)""",
               (observed, objective, version, actor, event, run, action)).lastrowid


def _record(db, run, event, action=None, *, observed=None):
    return _log(db, run.objective_id, run.version, run.caller, event, run.run_id, action, observed=observed)


def _units(db, oid):
    return db.execute("""SELECT COALESCE(sum(a.units),0) FROM actions a
                         JOIN runs r ON r.id=a.run WHERE r.objective=?""", (oid,)).fetchone()[0]


class ExecutionLedger:
    """Per-project ledger. Opening or reading one can never dispatch an action."""

    def __init__(self, directory, workspace):
        self.workspace = _path(workspace)
        self._store = LedgerStore(directory, self.workspace, lambda db: verify_records(db, Action))

    @contextmanager
    def _authority(self, oid, *, change=False):
        """Serialize owner changes with actual writes, never with the UI queue.

        Each objective has a private generation. Rotate before the owner
        transaction commits. A rollback can conservatively veto a pending
        write but cannot restore a stale generation. Never wait on GTK.
        """
        name = hashlib.sha256(_id(oid).encode()).hexdigest()
        path = self._store.path.parent / ("authority-" + name)
        fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid()
                    or info.st_mode & 0o077 or info.st_size not in (0, 16)):
                raise Restricted("Unsafe authority record")
            try:
                mode = fcntl.LOCK_EX if change else fcntl.LOCK_SH
                fcntl.flock(fd, mode | fcntl.LOCK_NB)
            except BlockingIOError:
                raise Restricted("Authority transition in progress. Recheck before retrying.") from None
            yield fd
        finally:
            os.close(fd)

    @staticmethod
    def _invalidate(fd):
        if os.pwrite(fd, uuid.uuid4().bytes, 0) != 16:
            raise Restricted("Incomplete authority change")

    def _send_gate(self, policy, action, epoch, deadline):
        def guarded(callback, reserved, *, before_send=None):
            if action.kind in ("stop", "checkpoint"):
                return callback(reserved)
            with self._authority(policy.objective_id) as fd:
                if os.pread(fd, 16, 0) != epoch:
                    raise Restricted("Owner authority changed before transport")
                if before_send is not None:
                    if time.time_ns() >= deadline:
                        return False
                    verdict = before_send(reserved)
                    if verdict is not True:
                        return verdict
                    # The UI checks and Git monitor can outlast the original
                    # reservation. False here proves transport was never called.
                    if time.time_ns() >= deadline:
                        return False
                elif time.time_ns() >= deadline:
                    raise Restricted("Objective expired before transport")
                return callback(reserved)
        return guarded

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
        with (nullcontext() if initial else self._authority(oid, change=True)) as fd, self._store.transaction() as db:
            row = db.execute("SELECT * FROM objectives WHERE id=?", (oid,)).fetchone()
            if row is not None and row["owner"] != caller:
                raise Restricted("Owner authority required")
            if row is not None and version <= row["version"]:
                if _contract(db, oid, version) != contract:
                    raise Conflict("Contract versions are immutable")
                return contract
            observed = time.time_ns()
            if initial:
                db.admission.register(oid, observed, observed)
                db.execute("INSERT INTO objectives VALUES(?,?,?,?, 'active')",
                           (oid, caller, version, observed))
            else:
                if row is None or row["mode"] == "revoked":
                    raise Restricted("Unknown or revoked objective")
                _contract(db, oid, row["version"]).validate_successor(contract)
                self._invalidate(fd)
                db.execute("UPDATE objectives SET version=? WHERE id=?", (version, oid))
            db.execute("INSERT INTO contracts VALUES(?,?,?)", (oid, version, contract.to_json()))
            seq = _log(db, oid, version, caller, "registered" if initial else "amended", observed=observed)
            if oid in db.admission.plans:
                db.admission.plans[oid].check_contract(contract)
                cycle_records.save(db, seq, {})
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
        with self._authority(objective_id, change=True) as fd, self._store.transaction() as db:
            row = _require(db, "SELECT * FROM objectives WHERE id=?", _id(objective_id))
            if (_id(caller) != row["owner"] or version != row["version"]
                    or row["mode"] == "revoked" and mode != "revoked"):
                raise Restricted("Owner, current version and live delegation required")
            if row["mode"] != mode:
                self._invalidate(fd)
                db.execute("UPDATE objectives SET mode=? WHERE id=?", (mode, objective_id))
                _log(db, objective_id, version, caller, mode)

    def define_plan(self, objective_id, version, dependencies, *, caller):
        """Opt in before the first assignment. A plan follows the owner across amendments."""
        oid = _id(objective_id)
        if type(version) is not int or not 1 <= version < 2**63:
            raise ValueError("Invalid version")
        with self._store.transaction() as db:
            contract = _contract(db, oid, version)
            if _id(caller) != contract.owner:
                raise Restricted("Only the owner may define dependencies")
            observed = time.time_ns()
            db.admission.require_current(contract, observed)
            plan = Plan(contract, dependencies)
            existing = db.admission.plans.get(oid)
            if existing is not None and existing.dependencies == plan.dependencies:
                return dependencies
            if existing is not None or db.admission.assignments[oid]:
                raise Conflict("Define one immutable plan before assigning work")
            enable_cycles(db)
            seq = _log(db, oid, version, caller, "planned", observed=observed)
            cycle_records.save(db, seq, dependencies)
            return dependencies

    def assess(self, report, *, caller):
        """Record an independent, trusted observation. This never dispatches work."""
        if type(report) is not Assessment:
            raise ValueError("Expected an assessment")
        with self._store.transaction() as db:
            execution = _run(db, report.run_id)
            run = execution.run
            contract = _contract(db, run.objective_id, run.version)
            plan = db.admission.plans.get(run.objective_id)
            if _id(caller) != contract.owner or plan is None:
                raise Restricted("Only the plan owner can attest a result")
            if plan.assess(report, execution.phase):
                seq = _log(db, run.objective_id, run.version, caller, "assessed", run=run.run_id)
                cycle_records.save(db, seq, report)
            return report

    def expected_attempt(self, run_id):
        """Read immutable admission context for a previously assigned run."""
        with self._store.transaction(write=False) as db:
            run = _run(db, run_id).run
            if db.execute("PRAGMA user_version").fetchone()[0] != 3:
                return None
            row = db.execute("""SELECT e.payload FROM changes c JOIN cycle_events e ON e.seq=c.seq
                              WHERE c.run=? AND c.event='planned-assignment'""", (run.run_id,)).fetchone()
            return Attempt(**json.loads(row[0])) if row else None

    def plan_status(self, objective_id):
        """Return detached observations and next-step constraints, never execution authority."""
        oid = _id(objective_id)
        with self._store.transaction(write=False, reconstruct=True) as db:
            policy = _contract(db, oid, db.admission.versions[oid])
            rows = db.execute("""SELECT id AS run_id,assignment AS assignment_id,caller,version,
                                 task AS task_id,parent,phase,worktree FROM runs WHERE objective=?""", (oid,))
            runs = {row["run_id"]: dict(row) for row in rows}
            return db.admission.plans[oid].summary(policy, db.admission, time.time_ns(), runs)

    def create_run(self, run, *, attempt=None):
        """Reserve one assignment for the entire objective lifetime, including amendments."""
        if type(run) is not Run:
            raise ValueError("Expected a run")
        with self._store.transaction() as db:
            return self._create_run(db, run, attempt)

    def _create_run(self, db, run, attempt):
        plan = db.admission.plans.get(run.objective_id)
        if attempt is not None and (type(attempt) is not Attempt or plan is None):
            raise Restricted("Register an owner plan before attempting work")
        if db.execute("SELECT 1 FROM runs WHERE id=?", (run.run_id,)).fetchone():
            old = _run(db, run.run_id)
            if old.run != run or attempt is not None and plan.attempts[run.run_id] != attempt:
                raise Conflict("Run identity already assigned")
            return old
        _path(run.worktree)
        policy = _contract(db, run.objective_id, run.version)
        if db.execute("SELECT 1 FROM runs WHERE assignment=?", (run.assignment_id,)).fetchone():
            raise Conflict("Assignment already has a run")
        observed = time.time_ns()
        depth = db.admission.assign(policy, run.run_id, run.parent, run.worktree, observed)
        if plan is not None:
            plan.assign(policy, run.run_id, run.parent, attempt)
        db.execute("""INSERT INTO runs(id,objective,version,assignment,caller,worktree,task,parent,depth,phase)
                      VALUES(?,?,?,?,?,?,?,?,?,'created')""",
                   (run.run_id, run.objective_id, run.version, run.assignment_id, run.caller,
                    run.worktree, run.task_id, run.parent, depth))
        if plan is None:
            _record(db, run, "assigned", observed=observed)
        else:
            seq = _record(db, run, "planned-assignment", observed=observed)
            cycle_records.save(db, seq, attempt)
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

    def queued_stop(self, execution):
        """Return only a never-reserved interrupt for this exact running turn.

        Stop carries no user payload. An explicit new click may reuse this
        intent after fresh verification. Admission still arbitrates races.
        """
        with self._store.transaction(write=False) as db:
            rid = execution.run.run_id
            if _run(db, rid) != execution or execution.phase != "running":
                raise Restricted("Stop target changed")
            row = db.execute("SELECT * FROM actions WHERE effect=? AND state='queued'",
                             (_json(["stop", rid]),)).fetchone()
            if row is None:
                return None
            pending = _status(db, row).action
            if (pending.kind, pending.run_id, pending.caller, pending.thread, pending.turn) != (
                    "stop", rid, execution.run.caller, execution.thread, execution.turn):
                raise Conflict("Wrong queued interrupt")
            return pending

    def status(self, action_id):
        with self._store.transaction(write=False) as db:
            return _status(db, _require(db, "SELECT * FROM actions WHERE id=?", _id(action_id)))

    @staticmethod
    def _eligible(db, execution, action, observed):
        run = execution.run
        if action.caller != run.caller:
            raise Restricted("Wrong assignment caller")
        policy = _contract(db, run.objective_id, run.version)
        db.admission.check_action(policy, action, observed)
        require_target(action, execution.phase, execution.thread, execution.turn, run.task_id)
        return policy

    def admit_action(self, run, attempt, action, replaced_session=None):
        """Bind both identities or roll back the assignment and its debit."""
        if type(run) is not Run or type(action) is not Action or action.run_id != run.run_id:
            raise Conflict("Assignment does not match action")
        with self._store.transaction() as db:
            row = db.execute("SELECT * FROM actions WHERE id=?", (action.action_id,)).fetchone()
            if row is not None:
                _status(db, row, action)
            self._create_run(db, run, attempt)
            return self._queue(db, action, attempt, replaced_session)

    def session_intent(self, rid):
        with self._store.transaction(write=False) as db:
            row = db.execute("SELECT * FROM actions WHERE run=? AND effect=? AND state!='superseded'",
                             (rid, _json(["create_session", rid]))).fetchone()
            return _status(db, row) if row else None

    def queue(self, action, *, expected_attempt=_ADMITTED):
        """Record an immutable intent. This does not reserve a send or grant authority."""
        if type(action) is not Action:
            raise ValueError("Expected an action")
        with self._store.transaction() as db:
            return self._queue(db, action, expected_attempt)

    def _queue(self, db, action, expected_attempt, replaced_session=None):
        # An existing ID is bound to the original intent even when a
        # conflicting caller supplies a run that has never existed.
        existing = db.execute("SELECT * FROM actions WHERE id=?", (action.action_id,)).fetchone()
        prior_status = _status(db, existing, action) if existing is not None else None
        execution = _run(db, action.run_id)
        if action.kind in STARTS and expected_attempt is not _ADMITTED:
            plan = db.admission.plans.get(execution.run.objective_id)
            admitted = plan.attempts[action.run_id] if plan else None
            if admitted != expected_attempt:
                raise Conflict("Expected the admitted attempt on a planned start")
        if prior_status is not None:
            return prior_status
        key = action.effect_key(execution.run)
        # Retiring a pending answer releases its slot for a new selection
        # on this same run. It cannot transfer the request to another run.
        if action.kind == "reply" and db.execute(
                "SELECT 1 FROM actions WHERE effect=? AND run!=? LIMIT 1",
                (key, action.run_id)).fetchone():
            raise Conflict("Decision belongs to a different execution")
        # A claimant cannot displace another caller or execution. Validate
        # replacements in the same writer transaction as the original slot.
        prior = db.execute("SELECT * FROM actions WHERE effect=? AND state!='superseded'",
                           (key,)).fetchall()
        for row in prior:
            previous = _status(db, row)
            if (action.kind == "stop" and previous.state == "rejected"
                    and previous.action.input_ref != action.input_ref):
                continue
            if action.kind == "create_session":
                if previous.action != replaced_session or previous.state != "queued":
                    raise Conflict("Session lease changed")
                root = self._store.path.parent.parent
                if (session_lease_live(root, previous.action.input_ref)
                        or not session_lease_live(root, action.input_ref)):
                    raise Restricted("Expected a retired client and a live successor")
            if previous.state != "queued" or not can_supersede(previous.action, action):
                raise Conflict("Effect already bound to another action")
            db.execute("UPDATE actions SET state='superseded' WHERE id=?", (row["id"],))
            _record(db, execution.run, "superseded", row["id"])
        observed = time.time_ns()
        self._eligible(db, execution, action, observed)
        db.execute("INSERT INTO actions(id,run,intent,effect,state) VALUES(?,?,?,?,'queued')",
                   (action.action_id, action.run_id, _json(asdict(action)), key))
        _record(db, execution.run, "queued", action.action_id, observed=observed)
        return _action(db, action)

    def withhold_queued_reply(self, action, *, connection):
        """Retire only this connection's exact, never-reserved reply.

        Check and release under the same writer lock used for dispatch. If
        reservation or a safer replacement won, return its original evidence
        without changing the claim. A new selection needs a new action ID.
        """
        if type(action) is not Action or action.kind != "reply" or action.connection != connection:
            raise Restricted("Original reply and connection required")
        with self._store.transaction() as db:
            current = _action(db, action)
            if current.state != "queued":
                return current
            db.execute("UPDATE actions SET state='superseded' WHERE id=?", (action.action_id,))
            _record(db, _run(db, action.run_id).run, "withheld", action.action_id)
            return _action(db, action)

    def dispatch(self, action, *, authorise, send, capacity=None, connection=None, _ui_transport=None):
        """Claim once under the writer lock. Call external code only after commit.

        authorise must be a synchronous, side-effect-free policy check. The adapter
        supplies its current external ceiling and resolves only the pinned input.
        A successful send alone never constitutes a receipt. If an outstanding
        decision failed its final check before transport, its trusted adapter
        may explicitly return WITHDRAW_REPLY to release the unsent claim.
        """
        if type(action) is Action and action.kind in STARTS:
            with self._launch_guard():
                return self._dispatch(action, authorise, send, capacity, connection, _ui_transport)
        return self._dispatch(action, authorise, send, capacity, connection, _ui_transport)

    def _dispatch(self, action, authorise, send, capacity, connection, _ui_transport):
        if not callable(send) or not callable(authorise):
            raise ValueError("A supervisor and an adapter are required")
        with self._store.transaction() as db:
            previous = _action(db, action)
            if previous.state != "queued":
                return previous
            execution = _run(db, action.run_id)
            policy = self._eligible(db, execution, action, time.time_ns())
            if action.kind == "reply" and action.connection != connection:
                raise Restricted("The original connection is required")
            if authorise(execution.run, action, policy) is not True:
                raise Restricted("Current supervisor declined dispatch")
            if action.kind in STARTS:
                _path(execution.run.worktree)
            # Supervision can straddle the deadline. Bind the admission and its
            # historical evidence to exactly the same post-check instant.
            observed = time.time_ns()
            epoch = None
            deadline = db.admission.starts[policy.objective_id][0] + policy.max_seconds * 10**9
            if action.kind not in ("stop", "checkpoint"):
                with self._authority(policy.objective_id) as fd:
                    epoch = os.pread(fd, 16, 0)
            effective = db.admission.reserve(policy, action, execution.run.worktree, observed,
                                             project_limit=capacity)
            if action.kind in STARTS:
                db.execute("UPDATE runs SET phase='starting',thread=? WHERE id=?", (action.thread, action.run_id))
            db.execute("UPDATE actions SET state='reserved',capacity=?,units=? WHERE id=?",
                       (effective, action.units, action.action_id))
            _record(db, execution.run, "reserved", action.action_id, observed=observed)
        try:
            gate = self._send_gate(policy, action, epoch, deadline)
            result = gate(send, action) if _ui_transport is None else _ui_transport(action, gate)
        except Exception:
            self._written(action, "uncertain")
            raise
        if action.kind == "reply" and result is WITHDRAW_REPLY:
            return self._written(action, "withdrawn")
        return self._written(action, "dispatched")

    def _written(self, action, event):
        with self._store.transaction() as db:
            # A synchronous receipt or another observer may already have settled it.
            status = _action(db, action)
            if event == "withdrawn" and (action.kind != "reply" or status.last_event != "reserved"):
                raise Conflict("Cannot withdraw a settled or attempted reply")
            if status.last_event == "reserved":
                # Only the original sender can withdraw after reservation.
                state = "superseded" if event == "withdrawn" else event
                db.execute("UPDATE actions SET state=? WHERE id=?", (state, action.action_id))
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
            if action.kind in STARTS:
                if execution.phase != "starting":
                    raise Conflict("Execution no longer pending")
                if result == "rejected":
                    db.admission.release(action.run_id)
                    phase = "rejected"
                else:
                    phase = "ready" if action.kind == "create_session" else "running"
                    db.admission.confirm(action.run_id, thread, turn)
                db.execute("UPDATE runs SET phase=?,thread=?,turn=? WHERE id=?",
                           (phase, thread, turn, action.run_id))
            db.execute("UPDATE actions SET state=?,thread=?,turn=? WHERE id=?",
                       (result, thread, turn, action.action_id))
            _record(db, execution.run, result, action.action_id)
            return _action(db, action)

    @contextmanager
    def _launch_guard(self, *, probe=False):
        """Fence the gap between a committed reservation and the local write.

        Launchers share a lock on this project's private directory. An exclusive
        probe never waits for the transport, and process death drops the lock.
        """
        fd = os.open(self._store.path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            try:
                fcntl.flock(fd, (fcntl.LOCK_EX | fcntl.LOCK_NB) if probe else fcntl.LOCK_SH)
            except BlockingIOError:
                raise Restricted("Dispatch still in progress. Recheck after it settles.") from None
            yield
        finally:
            os.close(fd)

    def _claim(self, db, run_id):
        execution = _run(db, run_id)
        if execution.phase == "starting" and db.execute(
                "SELECT 1 FROM actions WHERE run=? AND state='reserved'", (run_id,)).fetchone():
            # This snapshot already contains a reservation. Only the original
            # claimant can send. Ensure that claimant cannot still do so.
            with self._launch_guard(probe=True):
                pass
        return execution

    def expected_claim(self, run_id):
        """Capture the exact run before requesting fresh lifecycle evidence."""
        with self._store.transaction(write=False) as db:
            return self._claim(db, run_id)

    def observe_idle(self, run_id, *, thread, expected, verify_idle):
        """Release a verified idle conversation with no attributed outcome.

        Pass a snapshot from expected_claim taken before the authoritative
        idle check. The verifier checks its freshness synchronously. Never
        infer delivery, a completed turn or checkpoint authority from idle.
        """
        return self._release_observed(run_id, expected, _id(thread), "idle-unattributed", verify_idle)

    def abandon_unbound_session(self, run_id, *, expected, verify_abandoned):
        """Release only a session creation whose callback is permanently fenced.

        The adapter must prove its old transport cannot use any eventual
        session ID to launch work. Preserve the uncertain creation attempt.
        """
        return self._release_observed(run_id, expected, "", "abandoned-unbound", verify_abandoned)

    def _release_observed(self, run_id, expected, thread, event, verify):
        with self._store.transaction() as db:
            execution = self._claim(db, run_id)
            if (type(expected) is not Execution or expected != execution or execution.thread != thread
                    or not permits_release(execution.phase, thread, event)):
                raise Restricted("Observation outside the expected execution")
            if verify(execution) is not True:
                raise Restricted("Fresh, scoped reconciliation evidence required")
            db.admission.release(run_id)
            db.execute("UPDATE runs SET phase=? WHERE id=?", (event, run_id))
            _record(db, execution.run, event)
            return _run(db, run_id)

    def retire_unlaunched(self, run_id, *, thread, verify_idle):
        """Release a created session after confirming it is idle and launch never began."""
        with self._store.transaction() as db:
            execution = _run(db, run_id)
            if execution.thread != _id(thread) or execution.phase not in ("ready", "retired"):
                raise Restricted("Session is not safely retireable")
            if execution.phase == "ready":
                if verify_idle(execution.run, thread) is not True:
                    raise Restricted("Fresh idle evidence required")
                db.admission.release(run_id)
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
                db.admission.release(run_id)
                db.execute("UPDATE runs SET phase=? WHERE id=?", (outcome, run_id))
                _record(db, execution.run, outcome)
            return _run(db, run_id)

    def _saved_checkpoint(self, execution, store, entry_id=None):
        """Read the authoritative workflow without changing its UI revision."""
        if type(store) is not WorkflowStore or store.workspace != self.workspace:
            raise Conflict("Wrong checkpoint target")
        saved = WorkflowStore(store.directory, self.workspace).load()
        key = execution.run.task_id, execution.thread, execution.turn
        matches = [row for row in saved["checkpoints"]
                   if (row["task"], row["thread"], row["turn"]) == key or row["id"] == entry_id]
        if not matches:
            return None
        entry = matches[0]
        if (len(matches) != 1 or (entry_id is not None and entry["id"] != entry_id)
                or (entry["task"], entry["thread"], entry["turn"]) != key
                or entry.get("workspace", self.workspace) != execution.run.worktree):
            raise Conflict("Checkpoint does not match the original assignment")
        return _id(entry["id"])

    def pending_checkpoints(self):
        """Find linked terminal executions without a confirmed handover.

        Use one verified snapshot, including across many earlier turns. Only
        inspect workflow evidence for these candidates. Never infer a missing
        checkpoint should be created or replayed.
        """
        with self._store.transaction(write=False) as db:
            rows = db.execute("""SELECT r.* FROM runs r
                WHERE r.task!='' AND r.phase IN (?,?,?) AND NOT EXISTS (
                    SELECT 1 FROM actions a WHERE a.run=r.id AND a.state='confirmed'
                    AND json_extract(a.intent,'$.kind')='checkpoint')
                ORDER BY r.rowid""", FINAL)
            return tuple(_execution(row) for row in rows)

    def observe_checkpoint(self, run_id, store):
        """Record a saved desktop result without inventing an outbound attempt.

        The ledger only attests to an exact entry read from the workflow. A
        missing entry never causes a write to that store or a second dispatch.
        """
        execution = self.get_run(run_id)
        run = execution.run
        if not run.task_id or execution.phase not in FINAL:
            raise Restricted("A linked terminal execution is required")
        entry = self._saved_checkpoint(execution, store)
        if entry is None:
            return None
        thread, turn = execution.thread, execution.turn
        with self._store.transaction() as db:
            if _run(db, run_id) != execution:
                raise Conflict("Checkpoint target changed")
            effect = _json(["checkpoint", run.task_id, thread, turn])
            rows = db.execute("SELECT * FROM actions WHERE effect=?", (effect,)).fetchall()
            event = "observed"
            if rows:
                status = _status(db, rows[0])
                action = status.action
                if (len(rows) != 1 or action.run_id != run_id or action.input_ref != entry
                        or status.state == "rejected"):
                    raise Conflict("Conflicting checkpoint observation")
                if status.state == "confirmed":
                    return status
                if status.state == "uncertain":
                    event = "confirmed"
                db.execute("UPDATE actions SET state='confirmed',thread=?,turn=? WHERE id=?",
                           (thread, turn, action.action_id))
            else:
                action = Action("observed-" + run_id, run_id, run.caller, "checkpoint", entry, thread, turn)
                if db.execute("SELECT 1 FROM actions WHERE id=?", (action.action_id,)).fetchone():
                    raise Conflict("Observation identity already occupied")
                db.execute("""INSERT INTO actions(id,run,intent,effect,state,thread,turn)
                              VALUES(?,?,?,?,'confirmed',?,?)""",
                           (action.action_id, run_id, _json(asdict(action)), effect, thread, turn))
            _record(db, run, event, action.action_id)
            return _action(db, action)

    def reconcile_checkpoint(self, action, store):
        """Observe the authoritative saved entry, without sharing a UI revision or writing."""
        if (action.kind != "checkpoint" or type(store) is not WorkflowStore
                or store.workspace != self.workspace):
            raise Conflict("Wrong checkpoint target")
        with self._store.transaction(write=False) as db:
            status = _action(db, action)
            execution = _run(db, action.run_id)
        if status.state != "uncertain" or self._saved_checkpoint(execution, store, action.input_ref) is None:
            return status
        return self._resolve(action, "confirmed", action.thread, action.turn)
