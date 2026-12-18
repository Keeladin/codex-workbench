"""Desktop adapters for the versioned internal orchestration API.

Capture only immutable identifiers and scope on GTK. A callback is still
responsible for the current supervision verdict on that same main loop.
The worker owns every ledger operation. No prompt, answer, patch or body
digest is used to reconstruct a send after restart.
"""
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass, replace
import fcntl
import os
import re
import stat
from pathlib import Path
from threading import Lock
from uuid import uuid4

from cycle_policy import Attempt
from execution_flow import validated_ack
from execution_ledger import Action, Run, Restricted
from ledger_admission import FINAL, STARTS
from objective_contract import ObjectiveContract
from orchestration_api import OrchestrationAPI, DeliveryUncertain, NotSent, RECHECK_SCOPE
from permission_policy import turn_permissions
from supervision import agent_limit
from workflow_model import WorkflowStore
import event_trace
import worktree_model

_METHOD = {"thread/start": "create_session", "turn/start": "launch",
           "turn/interrupt": "stop", "turn/steer": "steer"}
_OCCUPIED = ("ready", "running", "starting")


def _ignore(_):
    pass


@dataclass(frozen=True)
class _Scope:
    workspace: str
    worktree: str
    caller: str
    job_id: str
    generation: int

    @classmethod
    def capture(cls, owner, job):
        if job is None:
            return cls(str(owner.project), str(owner.project), "chat", "", owner.transport_generation)
        data = job.data
        return cls(data["origin"], data["cwd"], "agents", data["id"], owner.transport_generation)

    def matches(self, execution):
        run = execution.run
        return (run.caller == self.caller and run.worktree == self.worktree
                and (not self.job_id or run.run_id == self.job_id))


@dataclass(frozen=True, slots=True)
class PlannedStart:
    """Explicit local assignment. Never inferred from a prompt or a saved task."""
    contract: ObjectiveContract
    run: Run
    attempt: Attempt
    prompt_units: int | None = None

    def __post_init__(self):
        if self.prompt_units is not None and (
                type(self.prompt_units) is not int or not 0 <= self.prompt_units < 2**63):
            raise ValueError("Invalid planned prompt cost")
        if (type(self.contract) is not ObjectiveContract or type(self.run) is not Run
                or type(self.attempt) is not Attempt
                or (self.run.objective_id, self.run.version) !=
                   (self.contract.objective_id, self.contract.version)):
            raise ValueError("Expected an exact planned assignment")

    def matches(self, owner, job, scope, task, policy, tree, kind, params):
        """Match the actual desktop selection and protocol arguments on GTK."""
        if (self.contract.workspace != scope.workspace or str(owner.project) != scope.workspace
                or self.run.caller != scope.caller or self.run.worktree != scope.worktree
                or self.run.task_id != task or (self.contract.sandbox, self.contract.approval) != policy
                or _policy(job, owner) != policy or params.get("cwd") != scope.worktree
                or params.get("approvalsReviewer") != "user"
                or params.get("approvalPolicy") != self.contract.approval
                or self.contract.baseline is not None and self.contract.baseline != getattr(tree, "head", None)):
            return False
        if job is None:
            if kind != "launch" or task != owner._launch_task():
                return False
            thread = owner.thread_id
        else:
            if (scope.job_id != self.run.run_id or job.data["task"] != task or not tree
                    or tree != job.launch_tree or (tree.head, tree.branch) != (job.data["head"], job.data["branch"])):
                return False
            thread = job.data["thread"]
        common = {"cwd", "approvalsReviewer", "approvalPolicy", "model"}
        if kind == "create_session":
            return not thread and params.get("sandbox") == policy[0] and params.keys() <= common | {"sandbox"}
        return (kind == "launch" and bool(thread) and params.get("threadId") == thread
                and params.get("clientUserMessageId") == self.attempt.revision
                and type(params.get("input")) is list and bool(params["input"])
                and params.keys() <= common | {"input", "effort", "threadId", "clientUserMessageId", "sandboxPolicy"})

    def verify(self, db, kind, thread):
        if db.contract(self.run.objective_id) != self.contract:
            raise Restricted("Planned contract changed")
        db.plan_status(self.run.objective_id)
        if self.run.caller == "agents" and kind == "launch":
            saved = db.get_run(self.run.run_id)
            if saved.run != self.run or saved.phase != "ready" or saved.thread != thread:
                raise Restricted("Expected the original verified Agent session")


def _manual(scope, rid, task, policy, baseline):
    """One explicit manual submission, with no autonomous delegation rights."""
    contract = ObjectiveContract(
        objective_id=rid, workspace=scope.workspace,
        objective="Execute the selected local Workbench operation once",
        criteria=("Correlate the reply with the original operation and execution",),
        deliverables=("Verified execution result",), authority=("Manual desktop supervision",),
        max_assignments=1, max_agents=100, max_seconds=2**63 - 1,
        baseline=baseline, sandbox=policy[0], approval=policy[1])
    run = Run(rid, rid, 1, rid, scope.caller, scope.worktree, task_id=task)
    return contract, run


def _execution(db, scope, thread, turn):
    return next((x for x in db.list_runs() if x.thread == thread and x.turn == turn
                 and scope.matches(x)), None)


class _CreationLease:
    """A process-held lock identifies a callback that can still start a prompt.

    The file contains no data. A crash releases the kernel lock. The next
    client may then retire a lost session creation, never a submitted turn.
    """
    def __init__(self, directory):
        self.root = Path(directory) / "executions"
        self.key = "desktop-" + uuid4().hex
        self.handle = None
        self.closed = False
        self.lock = Lock()

    def hold(self):
        with self.lock:
            if self.closed:
                raise NotSent("Client has closed")
            if self.handle is not None:
                return
            path = self.root / self.key
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_RDWR | os.O_NOFOLLOW, 0o600)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BaseException:
                os.close(fd)
                raise
            self.handle = fd

    def close(self):
        with self.lock:
            self.closed = True
            if self.handle is not None:
                os.close(self.handle)
                self.handle = None
                try:
                    (self.root / self.key).unlink()
                except OSError:
                    pass

    def fenced(self, key):
        if not re.fullmatch(r"desktop-[0-9a-f]{32}", key) or key == self.key:
            return False
        path = self.root / key
        try:
            fd = os.open(path, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError:
            return True
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                    or info.st_nlink != 1 or info.st_size or info.st_mode & 0o077):
                return False
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            path.unlink(missing_ok=True)
            return True
        except BlockingIOError:
            return False
        finally:
            os.close(fd)


def _lost_creations(db, lease):
    for e in db.list_runs():
        if e.phase != "starting" or e.thread:
            continue
        rid = e.run.run_id
        status = db.session_intent(rid)
        if status is None:
            continue  # A different client owns this execution protocol.
        a = status.action
        if (a.kind != "create_session" or a.run_id != rid or a.caller != e.run.caller
                or status.state != "uncertain"):
            continue
        if lease.fenced(a.input_ref):
            db.abandon_unbound_session(rid, expected=db.expected_claim(rid),
                                       verify_abandoned=lambda target: target == e)


def recover_registry(owner, job, restore):
    """Restore an idle session ID lost between receipt and registry save.

    A matching record enables Recheck only. The prompt is never recovered.
    """
    bridge = getattr(owner, "orchestration", None)
    if bridge is None:
        return
    scope = _Scope.capture(owner, job)
    policy, task = _policy(job, owner), job.data["task"]

    def inspect(db):
        try:
            e = db.get_run(scope.job_id)
        except KeyError:
            return None
        if (scope.matches(e) and e.run.task_id == task and e.phase == "ready"
                and e.thread and not e.turn):
            contract = db.contract(e.run.objective_id, e.run.version)
            if (contract.sandbox, contract.approval) == policy:
                return e.thread

    def ready(thread):
        if thread and not bridge.closed:
            restore(thread)
    bridge.api.submit(scope.workspace, inspect, done=ready, failed=bridge.warning)


class DesktopOrchestration:
    def __init__(self, directory, post, notify):
        self.api = OrchestrationAPI(directory, post)
        self.notify = notify
        self.closed = False
        self._connection = None
        self._claims = {}
        self._decisions = {}
        self._lease = _CreationLease(directory)

    def close(self):
        self.closed = True
        self._claims.clear()
        self._decisions.clear()
        self._lease.close()
        self.api.close()

    def connection(self, generation):
        if not self._connection or self._connection[0] != generation:
            if self._connection:
                self._lease.close()
                self._lease = _CreationLease(self._lease.root.parent)
            self._connection = generation, str(uuid4())
            self._decisions.clear()
            self._claims.clear()
        return self._connection[1]

    def warning(self, _):
        if not self.closed:
            self.notify("Execution record unverified · Recheck before repeating any action")

    def record(self, scope, operation):
        self.api.submit(scope.workspace, operation, done=_ignore, failed=self.warning)

    def exact(self, scope, thread, turn, ready, failed):
        self.api.submit(scope.workspace, lambda db: _execution(db, scope, thread, turn),
                        done=ready, failed=failed)


def _guard(bridge, owner, job, scope):
    return (not bridge.closed and getattr(owner, "orchestration", None) is bridge
            and scope == _Scope.capture(owner, job)
            and (job is None or owner.agents.jobs.get(scope.job_id) is job))


def _policy(job, owner):
    if job is None:
        return owner.active_sandbox_mode, owner.active_approval_policy
    return job.data["sandbox"], job.data["approval"]


def _authorizer(scope, policy, expected):
    def allow(run, action, contract):
        return (run == expected and run.caller == scope.caller and run.worktree == scope.worktree
                and contract.workspace == scope.workspace and
                (action.kind == "stop" or policy == (contract.sandbox, contract.approval)))
    return allow


def _transport(request, method, params, done, failed, issued):
    token = request(method, params, done, failed)
    if issued is not None:
        issued(token)
    return token


def rpc(owner, job, method, params, done, failed, *, request, current, policy, task="", issued=None,
        planned=None):
    """Capture the chosen action, never the text as a durable reference."""
    bridge = getattr(owner, "orchestration", None)
    if (planned is None and _METHOD.get(method) in STARTS
            and getattr(job, "_planned_start", False) is True):
        failed("rpc")
        return
    if planned is not None and (type(planned) is not PlannedStart or bridge is None
                                or _METHOD.get(method) not in STARTS):
        failed("rpc")
        return
    if bridge is None:  # synchronous controller fixtures
        return _transport(request, method, params, done, failed, issued)

    scope = _Scope.capture(owner, job)
    bridge.connection(scope.generation)
    kind = _METHOD[method]
    policy = tuple(policy)
    thread = params.get("threadId", "")
    turn = params.get("turnId", params.get("expectedTurnId", ""))
    limit = agent_limit(getattr(owner, "preferences", {})) if kind in STARTS else None
    tree = getattr(job, "launch_tree", None) if kind in STARTS else None
    pinned_chat = job is None and planned is not None and planned.contract.baseline is not None
    replaced_session = None
    original = deepcopy(params) if planned is not None else None
    submitted = False
    settled = False

    def attached():
        return _guard(bridge, owner, job, scope)

    def matches_plan():
        return planned is None or (
            params == original and planned.matches(owner, job, scope, task, policy, tree, kind, params))

    def eligible(_):
        return bool(attached() and current() and matches_plan() and
                    (limit is None or limit == agent_limit(getattr(owner, "preferences", {}))))

    def validate(_=None):
        if planned is not None and kind == "launch":
            expected = turn_permissions(*policy, scope.worktree)
            if original.get("sandboxPolicy") != expected["sandboxPolicy"]:
                return False
        if job is not None and kind in STARTS and policy[0] == "workspace-write" and tree is None:
            return False
        if tree is not None:
            worktree_model.validate_target(scope.workspace, scope.worktree, tree, policy[0] == "workspace-write")
        return Path(scope.worktree).is_dir() if kind in STARTS else True

    def unavailable(error):
        if not attached() or settled:
            return
        uncertain = submitted or isinstance(error, DeliveryUncertain)
        failed("transport" if uncertain else "rpc")
        if uncertain:
            bridge.warning(error)
        elif isinstance(error, NotSent):
            bridge.notify("Action withheld · recheck worktree, permissions, execution and capacity")
        elif isinstance(error, Restricted):
            bridge.notify("Action withheld · check active runs, limits and execution identity")
        else:
            bridge.notify("Action withheld · check the worktree and private execution records")

    def issue(action, assignment, contract=None):
        def success(result):
            nonlocal settled
            if settled or not attached():
                return
            settled = True
            try:
                if kind == "create_session":
                    data = result["thread"]
                    target = data["id"]
                    if (not isinstance(target, str) or not target or data.get("turns")
                            or (data.get("status") or {}).get("type") != "idle"
                            or str(Path(data.get("cwd") or "").resolve()) != scope.worktree):
                        raise ValueError("Unverified session receipt")
                    if job is not None:
                        from agent_pool_model import verify_thread
                        verify_thread(result, job.data, [owner.thread_id] + [
                            j.data["thread"] for j in owner.agents.jobs.values() if j is not job])
                    target_turn = ""
                elif kind == "launch":
                    retired = owner.session.finished if job is None else job.evidence.outcomes
                    target = thread
                    target_turn = validated_ack(result, thread, retired)["id"]
                else:
                    if (not isinstance(result, dict) or result.get("threadId", thread) != thread
                            or result.get("turnId", None if kind == "steer" else turn) != turn):
                        raise ValueError("Unverified control receipt")
                    target, target_turn = thread, turn
            except (KeyError, TypeError, ValueError, AttributeError):
                if kind == "create_session":
                    abandon()
                failed("response")
                bridge.warning(None)
                return

            def save(db):
                db.receipt(action, thread=target, turn=target_turn)
                if kind == "create_session" and job is None:
                    # A fresh idle chat can be left empty or used for a later,
                    # separately authorised submission with another task.
                    db.retire_unlaunched(action.run_id, thread=target, verify_idle=lambda *_: True)
            if kind not in STARTS:
                bridge.record(scope, save)
                done(result)
                return

            # An ostensibly valid ACK can reuse a turn absent from the UI's
            # retired history. Do not clear the draft, assign work or expose
            # any buffered decision until the durable receipt also agrees.
            def verified(_):
                if not attached():
                    return
                with event_trace.track_action(owner, job, "reply"):
                    try:
                        done(result)
                    except Exception:
                        failed("response")
                        bridge.warning(None)

            def conflict(error):
                if attached():
                    failed("response")
                    bridge.warning(error)
            bridge.api.submit(scope.workspace, save, done=verified, failed=conflict)

        def abandon():
            def release(db):
                expected = db.expected_claim(action.run_id)
                if expected.phase == "starting" and not expected.thread:
                    db.abandon_unbound_session(action.run_id, expected=expected,
                                               verify_abandoned=lambda e: e == expected)
            bridge.record(scope, release)

        def failure(reason):
            nonlocal settled
            if settled or not attached():
                return
            settled = True
            if reason == "rpc":
                bridge.record(scope, lambda db: db.reject(action))
            elif kind == "create_session":
                abandon()  # No callback can use a late session to submit a prompt.
            failed(reason)

        watch = None

        @contextmanager
        def guard():
            nonlocal watch
            with worktree_model.watch_target(scope.workspace, tree) as watch:
                yield lambda: watch.recheck(validate)

        def send(a):
            nonlocal submitted
            if not eligible(a):
                return False
            if tree is not None:
                if watch is None:
                    return False
                if not watch.unchanged():
                    return RECHECK_SCOPE if watch.needs_refresh else False
            submitted = True
            _transport(request, method, params, success, failure, issued)
            return True

        def recorded(status):
            if not submitted and attached():
                unavailable(DeliveryUncertain("Existing dispatch claim"))

        options = {"attempt": planned.attempt} if planned is not None else {}
        if replaced_session is not None:
            options["replaced_session"] = replaced_session
        bridge.api.dispatch(scope.workspace, action, run=assignment, contract=contract, **options,
                            authorise=_authorizer(scope, policy, assignment),
                            validate=validate, preflight=eligible, capacity=limit,
                            dispatch_guard=guard if tree is not None else None,
                            send=send, done=recorded, failed=unavailable)

    if kind in STARTS:
        if planned is None:
            rid = scope.job_id or uuid4().hex
            contract, run = _manual(scope, rid, task or "", policy, getattr(tree, "head", None))
        else:
            if planned.contract.max_units and planned.prompt_units is None:
                unavailable(NotSent("Specify a trusted planned prompt charge, including explicit zero"))
                return
            if not pinned_chat and not eligible(None):
                unavailable(NotSent("Planned launch no longer matches the desktop"))
                return
            contract, run = planned.contract, planned.run
            rid = run.run_id
            if job is not None:
                job._planned_start = True  # UI fence only. The worker checks the durable binding.
        lease = bridge._lease
        revision = lease.key if kind == "create_session" else params.get("clientUserMessageId") or uuid4().hex
        if len(kind) + 1 + len(rid) > 512:
            unavailable(NotSent("Run identifier too long for desktop action"))
            return
        units = (planned.prompt_units or 0) if planned and kind == "launch" else 0
        action = Action(kind + "-" + rid, rid, scope.caller, kind, revision, thread, units=units)

        def prepare(db):
            nonlocal tree, action, replaced_session
            if pinned_chat:
                tree = worktree_model.validate_target(scope.workspace, scope.worktree)
                if tree.head != planned.contract.baseline:
                    raise Restricted("Chat baseline changed")
            if planned is not None:
                planned.verify(db, kind, thread)
            elif scope.job_id:
                # A previously planned Agent session cannot be downgraded to a
                # manual objective by omitting the prompt's attempt metadata.
                try:
                    bound = db.expected_attempt(rid)
                except KeyError:
                    bound = None
                if bound is not None:
                    raise Restricted("Expected the original planned assignment")
            if kind == "create_session":
                lease.hold()
                prior = db.session_intent(rid)
                if prior is not None:
                    if prior.action.input_ref == lease.key:
                        action = replace(action, action_id=prior.action.action_id)
                    elif prior.state == "queued" and lease.fenced(prior.action.input_ref):
                        replaced_session = prior.action
                        action = replace(action, action_id="session-" + uuid4().hex)
                    else:
                        raise Restricted("Session belongs to another client")
            _lost_creations(db, lease)

        def prepared(_):
            if pinned_chat and not eligible(None):
                unavailable(NotSent("Planned Chat selection changed"))
                return
            if attached():
                issue(action, run, contract)
        bridge.api.submit(scope.workspace, prepare, done=prepared, failed=unavailable)
    else:
        def inspect(db):
            execution = _execution(db, scope, thread, turn)
            pending = db.queued_stop(execution) if execution and kind == "stop" else None
            return execution, pending

        def control(result):
            execution, pending = result
            if not attached():
                return
            if execution is None:
                # A verified pre-ledger or replacement execution has no launch
                # receipt. Do not invent an assignment for it.
                if eligible(None):
                    _transport(request, method, params, done, failed, issued)
                else:
                    unavailable(NotSent("Execution changed"))
                return
            run = execution.run
            action = pending or Action(uuid4().hex, run.run_id, scope.caller, kind,
                                       params.get("clientUserMessageId") or uuid4().hex, thread, turn)
            issue(action, run)
        bridge.api.submit(scope.workspace, inspect, done=control, failed=unavailable)

def decision(owner, job, ident, kind, current, apply):
    """Keep UI selection revocable until the final exact transport check."""
    bridge = getattr(owner, "orchestration", None)
    if bridge is None:
        return apply() if current() else False
    scope = _Scope.capture(owner, job)
    policy = _policy(job, owner)
    connection = bridge.connection(scope.generation)
    if job is None:
        thread, turn = owner.thread_id, owner.turn_id
    else:
        thread, turn = job.data["thread"], job.data["turn"]
    if not thread or not turn or not current():
        return False
    key = (connection, ident)
    previous = bridge._decisions.get(key)
    if previous is not None:
        if previous[0] not in ("accept", "answer") or kind not in ("decline", "cancel", "skip", "deny", "reject"):
            return False
    ticket = (kind, uuid4().hex)
    bridge._decisions[key] = ticket

    def valid(_):
        return bool(_guard(bridge, owner, job, scope) and bridge._decisions.get(key) is ticket
                    and policy == _policy(job, owner) and current())

    def retire(_):
        if bridge._decisions.get(key) is ticket:
            del bridge._decisions[key]

    def unavailable(error):
        if bridge._decisions.get(key) is ticket:
            retire(None)
            if _guard(bridge, owner, job, scope):
                bridge.warning(error)

    def send(action):
        if not valid(action):
            return False
        return apply()

    def ready(execution):
        if not valid(None):
            retire(None)
            return
        if execution is None:  # An interactive session from before the ledger.
            try:
                apply()
            finally:
                retire(None)
            return
        run = execution.run
        action = Action(uuid4().hex, run.run_id, scope.caller, "reply", ticket[1],
                        thread, turn, connection, ident, kind)
        bridge.api.dispatch(scope.workspace, action, connection=connection,
                            authorise=_authorizer(scope, policy, run), preflight=valid,
                            send=send, done=retire, failed=unavailable)
    bridge.exact(scope, thread, turn, ready, unavailable)
    return True


def _checkpoint(db, execution, directory):
    if execution.run.task_id and execution.phase in FINAL:
        store = WorkflowStore(directory, db.workspace)
        db.observe_checkpoint(execution.run.run_id, store)


def observe_turn(owner, job, thread, turn, outcome):
    """History may close an exact run. A running observation never claims one."""
    bridge = getattr(owner, "orchestration", None)
    if bridge is None or not thread or not turn or outcome not in FINAL:
        return
    scope = _Scope.capture(owner, job)
    directory = owner.workflow.directory

    def finish(db):
        execution = _execution(db, scope, thread, turn)
        if execution is not None and execution.phase in ("running", *FINAL):
            end = db.finish(execution.run.run_id, thread=thread, turn=turn, outcome=outcome)
            _checkpoint(db, end, directory)
    bridge.record(scope, finish)


def observe_checkpoint(owner, job, thread, turn, task_id):
    """Verify the saved stable entry through the authoritative private store."""
    bridge = getattr(owner, "orchestration", None)
    if bridge is None or not task_id:
        return
    scope = _Scope.capture(owner, job)
    directory = owner.workflow.directory

    def verify(db):
        execution = _execution(db, scope, thread, turn)
        if execution is not None and execution.run.task_id == task_id:
            _checkpoint(db, execution, directory)
    bridge.record(scope, verify)


def lookup_pending(owner, thread, callback, *, job=None):
    """Read claims *before* requesting fresh history, with no authority transfer."""
    bridge = getattr(owner, "orchestration", None)
    if bridge is None:
        callback(())
        return
    scope = _Scope.capture(owner, job)
    directory = owner.workflow.directory
    bridge.connection(scope.generation)
    key = scope, thread
    bridge._claims.pop(key, None)

    def inspect(db):
        active = []
        for execution in db.list_runs():
            if not scope.matches(execution) or execution.thread != thread:
                continue
            if execution.phase in _OCCUPIED:
                active.append(db.expected_claim(execution.run.run_id))
        pending = [e for e in db.pending_checkpoints() if scope.matches(e) and e.thread == thread]
        if pending:
            store = WorkflowStore(directory, db.workspace)
            saved = {(x["task"], x["thread"], x["turn"]) for x in store.load()["checkpoints"]}
            for execution in pending:
                if (execution.run.task_id, thread, execution.turn) in saved:
                    db.observe_checkpoint(execution.run.run_id, store)
        return tuple(active)

    def found(active):
        if _guard(bridge, owner, job, scope):
            if active:
                bridge._claims[key] = active
            callback(tuple(e.turn for e in active))

    def failed(exc):
        if _guard(bridge, owner, job, scope):
            bridge.warning(exc)
            callback(None)
    bridge.api.submit(scope.workspace, inspect, done=found, failed=failed)


def observe_idle(owner, job, thread):
    """A fresh scoped idle result can release a claim without inventing an outcome."""
    bridge = getattr(owner, "orchestration", None)
    if bridge is None:
        return
    scope = _Scope.capture(owner, job)
    claims = bridge._claims.pop((scope, thread), ())

    def release(db):
        for snapshot in claims:
            rid = snapshot.run.run_id
            if db.get_run(rid) == snapshot:
                db.observe_idle(rid, thread=thread, expected=snapshot, verify_idle=lambda e: e == snapshot)
    if claims:
        bridge.record(scope, release)


def retire_session(owner, job, thread):
    """A verified fresh session failed preflight before any prompt could start."""
    bridge = getattr(owner, "orchestration", None)
    if bridge is None:
        return
    scope = _Scope.capture(owner, job)

    def release(db):
        execution = db.get_run(scope.job_id)
        if scope.matches(execution) and execution.phase == "ready" and execution.thread == thread:
            db.retire_unlaunched(scope.job_id, thread=thread, verify_idle=lambda *_: True)
    bridge.record(scope, release)
