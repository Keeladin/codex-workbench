"""Version 1, trusted in-process execution interface.

Construct on the UI thread. post(thunk) must schedule thunk() there. Only
preflight, send, done and failed run on that thread. Other callables must be
safe on the worker. Never submit prompts or credentials as ledger references.
This module has no GTK, transport or trace reader dependencies.
"""
from contextlib import contextmanager, nullcontext
import assignment_queue
import worktree_model
from dataclasses import dataclass
import logging
from pathlib import Path
from queue import SimpleQueue
from threading import Event, Lock, Thread, current_thread

from cycle_policy import Attempt
from execution_ledger import Action, Conflict, Execution, ExecutionLedger, Restricted, Run, WITHDRAW_REPLY
from ledger_admission import STARTS
from objective_contract import ObjectiveContract


API_VERSION = 1
_UI_TIMEOUT = 30.0
# The trusted adapter can request fresh evidence only before touching transport.
RECHECK_SCOPE = object()


class Unavailable(RuntimeError):
    """The service is closed or the bounded queue cannot accept more work."""


class NotSent(Restricted):
    """The local adapter conclusively withheld dispatch."""


class DeliveryUncertain(RuntimeError):
    """An adapter may have attempted delivery. Reconcile without replay."""


@dataclass(frozen=True, slots=True)
class Observation:
    """An authoritative response correlated to the submitted Action."""

    result: str
    thread: str = ""
    turn: str = ""


def _notify(callback, value):
    try:
        callback(value)
    except Exception:
        # UI callback exceptions can contain private input or transport data.
        logging.getLogger(__name__).error("Orchestration result callback failed")


class OrchestrationAPI:
    """One FIFO worker per application. No SQLite connection crosses threads.

    Commands take a canonical workspace and two completion callbacks. Submission
    returns True if accepted. Busy and closed submissions fail synchronously.
    The limit includes posted results the UI has yet to consume. Never block
    the UI waiting for a result. close() cancels any pending transport hop and
    lets already submitted bookkeeping run without publishing more UI results.
    """

    version = API_VERSION

    def __init__(self, directory, post, *, max_pending=256):
        if not callable(post) or type(max_pending) is not int or max_pending < 1:
            raise ValueError("Expected an event dispatcher and a positive queue bound")
        self._directory = Path(directory).absolute()
        self._post = post
        self._ui = current_thread()
        self._lock = Lock()
        self._jobs = SimpleQueue()
        self._limit = max_pending
        self._pending = 0
        self._closed = False
        self._inside_ui_call = False
        self._waiting = None
        self._worker = Thread(target=self._serve, name="Workbench ledger", daemon=True)
        self._worker.start()

    def close(self, wait=False):
        """Use wait=True only outside event handling, for orderly teardown."""
        with self._lock:
            if not self._closed:
                self._closed = True
                if self._waiting is not None:
                    self._waiting.set()
                    self._waiting = None
                self._jobs.put(None)
        if wait and current_thread() is not self._worker and not (
                current_thread() is self._ui and self._inside_ui_call):
            self._worker.join()

    def submit(self, workspace, operation, *, done, failed):
        """Trusted adapter hook for ledger bookkeeping. No UI or transport I/O."""
        if not all(callable(f) for f in (operation, done, failed)):
            raise TypeError("Expected operation, done and failed callbacks")
        with self._lock:
            if not self._closed and self._pending < self._limit:
                self._pending += 1
                self._jobs.put((workspace, operation, done, failed))
                return True
            message = "Orchestration closed" if self._closed else "Orchestration queue full"
        _notify(failed, Unavailable(message))
        return False

    def _serve(self):
        ledger = None
        while (job := self._jobs.get()) is not None:
            workspace, operation, done, failed = job
            try:
                # Keep the last project's validated-read cache on this worker.
                if ledger is None or ledger.workspace != workspace:
                    ledger = ExecutionLedger(self._directory, workspace)
                result = operation(ledger)
            except Exception as error:
                self._publish(failed, error.with_traceback(None))
            else:
                self._publish(done, result)
                del result
            finally:
                # Idle workers must not retain the last submission's input.
                del job, workspace, operation, done, failed

    def _publish(self, callback, result):
        pending = True

        def deliver():
            nonlocal pending
            with self._lock:
                if not pending:
                    return False
                pending = False
                self._pending -= 1
                if self._closed or current_thread() is not self._ui:
                    return False
            _notify(callback, result)
            return False  # one-shot GLib source

        try:
            self._post(deliver)
        except Exception:
            # Retire the pending count without executing callbacks on the worker.
            deliver()

    def _on_ui(self, callback, action):
        """Rendezvous outside a transaction. A timed-out pending hop is inert."""
        finished = Event()
        outcome = []
        started = False

        def invoke():
            nonlocal started
            with self._lock:
                if self._waiting is not finished:
                    return False
                self._waiting = None
                if current_thread() is not self._ui:
                    finished.set()
                    return False
                self._inside_ui_call = True
                started = True
            try:
                outcome.append(callback(action))
            except Exception:
                # A callback can raise *after* writing. Never infer non-delivery.
                pass
            finally:
                self._inside_ui_call = False
                finished.set()
            return False

        with self._lock:
            if self._closed:
                raise NotSent("Orchestration closed before dispatch")
            self._waiting = finished
        try:
            self._post(invoke)
            finished.wait(_UI_TIMEOUT)
        except Exception:
            pass
        with self._lock:
            if self._waiting is finished:
                self._waiting = None
            if not started:
                raise NotSent("UI did not start dispatch")
        if not outcome:
            raise DeliveryUncertain("UI dispatch failed or timed out after starting")
        return outcome[0]

    def dispatch(self, workspace, action, *, authorise, send, done, failed,
                 capacity=None, connection=None, contract=None, run=None,
                 preflight=None, validate=None, dispatch_guard=None, attempt=None, replaced_session=None):
        """Queue immutable intent, recheck current evidence, reserve once and send.

        validate(action) may perform worker-side filesystem checks. The optional
        UI preflight(action) runs after queueing and before taking the writer lock.
        An optional dispatch_guard() context covers both UI hops and the
        reservation. It yields a worker check to run after UI preflight,
        outside SQLite transactions.
        authorise(run, action, contract) is a pure worker-safe policy check under
        the lock. All three require explicit True. After commit, the UI adapter
        must recheck live authority at send(action) and return True for an attempt
        or False for proven non-delivery. Before any attempt a guarded launch
        can request one worker recheck with RECHECK_SCOPE. The fresh UI check
        uses the same reservation. A local attempt is never a receipt.
        """
        operation = self._dispatch_operation(
            workspace, action, authorise=authorise, send=send, capacity=capacity, connection=connection,
            contract=contract, run=run, preflight=preflight, validate=validate,
            dispatch_guard=dispatch_guard, attempt=attempt, replaced_session=replaced_session)
        return self.submit(workspace, operation, done=done, failed=failed)

    def _dispatch_operation(self, workspace, action, *, authorise, send, capacity, contract, run,
                            preflight, validate, dispatch_guard, attempt, connection=None,
                            replaced_session=None, before_send=None):
        def execute(ledger):
            if type(action) is not Action or not callable(send) or not callable(authorise):
                raise ValueError("Expected an immutable action, supervisor and adapter")
            if action.kind == "reply" and action.connection != connection:
                raise Restricted("The original connection is required")
            if run is not None and (type(run) is not Run or
                                    (run.run_id, run.caller) != (action.run_id, action.caller)):
                raise Conflict("Assignment does not match action")
            if attempt is not None and (type(attempt) is not Attempt or run is None or action.kind not in STARTS
                                        or action.kind == "launch" and action.input_ref != attempt.revision):
                raise Conflict("Attempt does not match execution or input")
            if contract is not None and (
                    type(contract) is not ObjectiveContract or run is None
                    or (contract.workspace, contract.objective_id, contract.version)
                    != (workspace, run.objective_id, run.version)):
                raise Conflict("Contract does not match assignment")
            with self._lock:
                if self._closed:
                    raise NotSent("Orchestration closed")

            def veto(error):
                if action.kind == "reply":
                    status = ledger.withhold_queued_reply(action, connection=connection)
                    if status.state != "superseded":
                        return status  # Another worker already reserved this reply.
                raise error

            # A repeated call asks about the earlier attempt. Today's missing
            # worktree cannot turn yesterday's uncertain send into a refusal.
            if validate is not None:
                try:
                    saved = ledger.status(action.action_id)
                except KeyError:
                    saved = None
                if saved is not None:
                    if (saved.action != action
                            or run is not None and ledger.get_run(run.run_id).run != run
                            or contract is not None and ledger.contract(
                                contract.objective_id, contract.version) != contract):
                        raise Conflict("Conflicting dispatch identity")
                    if action.kind in STARTS and ledger.expected_attempt(action.run_id) != attempt:
                        raise Conflict("Conflicting planned start")
                    if saved.state != "queued":
                        return saved
                if validate(action) is not True:
                    if saved is not None:
                        return veto(NotSent("Execution scope changed"))
                    raise NotSent("Execution scope changed")
            if contract is not None:
                if contract.version == 1 and attempt is None:
                    ledger.register(contract, caller="local-owner")
                elif ledger.contract(contract.objective_id, contract.version) != contract:
                    raise Conflict("Unregistered contract revision")
            if run is not None:
                previous = ledger.admit_action(run, attempt, action, replaced_session)
            else:
                previous = ledger.queue(action, expected_attempt=attempt)
            if previous.state != "queued":
                return previous
            withdrawn = False

            def transport(reserved, gate):
                def guarded(item):
                    return gate(send, item, before_send=before_send)

                nonlocal withdrawn
                try:
                    attempted = self._on_ui(guarded, reserved)
                    if attempted is RECHECK_SCOPE:
                        # No transport call yet. Renew evidence on the worker
                        # outside the SQLite transaction, never enqueue again.
                        try:
                            current = (reserved.kind in STARTS and recheck is not None
                                       and recheck() is True)
                        except Exception:
                            current = False
                        attempted = self._on_ui(guarded, reserved) if current else False
                        if attempted is RECHECK_SCOPE:
                            attempted = False
                except NotSent:
                    attempted = False
                if attempted is False:
                    if reserved.kind == "reply":
                        withdrawn = True
                        return WITHDRAW_REPLY
                    ledger.reject(reserved)
                    raise NotSent("Transport declined the reserved action")
                if attempted is not True:
                    raise DeliveryUncertain("Adapter did not confirm an attempt")

            try:
                guard = dispatch_guard() if dispatch_guard is not None else nullcontext()
                with guard as recheck:
                    if preflight is not None:
                        try:
                            allowed = self._on_ui(preflight, action)
                        except (NotSent, DeliveryUncertain):
                            # This hop only inspects the UI. It never calls transport.
                            allowed = False
                        if allowed is not True:
                            raise NotSent("Current supervision withheld dispatch")
                    if recheck is not None and recheck() is not True:
                        raise NotSent("Execution scope changed during preflight")
                    result = ledger.dispatch(action, authorise=authorise, send=send, _ui_transport=transport,
                                             capacity=capacity, connection=connection)
            except Restricted as denied:
                # A worker-side policy veto rolls back reservation. The queued
                # reply may still lose to another claimant before we retire it.
                return veto(denied)
            if withdrawn:
                raise NotSent("The UI withdrew the reply before transport")
            return result

        return execute

    def schedule(self, workspace, contract, jobs, *, caller, done, failed):
        return self.submit(workspace, lambda db: assignment_queue.schedule(db, contract, jobs, caller),
                           done=done, failed=failed)

    def queue_view(self, workspace, contract, key, *, capacity, done, failed):
        return self.submit(workspace, lambda db: assignment_queue.view(db, contract, key, capacity),
                           done=done, failed=failed)

    def fill_slots(self, workspace, contract, key, *, capacity, current_capacity, current,
                   authorise, send, done, failed, _workflow=None, _check_input=None):
        """Run a bounded series of one-shot ticks. Never loop on a blocked queue."""
        if not callable(done) or not callable(failed):
            raise TypeError("Expected completion callbacks")
        results = []

        def advance(result):
            if isinstance(result, assignment_queue.QueueView):
                done(tuple(results))
                return
            results.append(result)
            if result.last_event != "dispatched" or len(results) >= capacity:
                done(tuple(results))
                return
            submit_next()

        def submit_next():
            return self.dispatch_next(workspace, contract, key, capacity=capacity,
                                      current_capacity=current_capacity, current=current,
                                      authorise=authorise, send=send, done=advance, failed=failed, _workflow=_workflow,
                                      _check_input=_check_input)

        return submit_next()

    def dispatch_next(self, workspace, contract, key, *, capacity, current_capacity, current,
                      authorise, send, done, failed, _workflow=None, _check_input=None):
        """One explicit scheduling tick. Return a QueueView if nothing can start."""
        def execute(ledger):
            if not all(callable(f) for f in (current_capacity, current, authorise, send)):
                raise ValueError("Live adapter required")
            unavailable = set()
            while True:
                snapshot = assignment_queue.view(ledger, contract, key, capacity, unavailable, workflow=_workflow)
                if not snapshot.ready:
                    return snapshot
                job = snapshot.ready[0]
                try:
                    assignment_queue.validate(contract, job)
                    break
                except (ValueError, OSError, RuntimeError):
                    unavailable.add(job.run.run_id)

            if _check_input is not None:
                _check_input(job)

            def validate(_=None):
                return assignment_queue.validate(contract, job)

            def live(_):
                limit = current_capacity()
                return type(limit) is int and limit == capacity and current(job) is True

            @contextmanager
            def guard():
                nonlocal watch
                with worktree_model.watch_target(workspace, job.tree) as watch:
                    yield lambda: watch.recheck(validate)

            def before_send(action):
                if not live(action):
                    return False
                if not watch.unchanged():
                    return RECHECK_SCOPE if watch.needs_refresh else False
                return True

            watch = None
            operation = self._dispatch_operation(
                workspace, job.action, authorise=authorise, send=lambda _: send(job),
                before_send=before_send, capacity=capacity,
                contract=contract, run=job.run, preflight=live, validate=validate,
                dispatch_guard=guard, attempt=job.attempt)
            return operation(ledger)

        return self.submit(workspace, execute, done=done, failed=failed)

    def reconcile(self, workspace, action, observation=None, *, done, failed):
        """No observation means lookup only. Never send from this path."""
        def resolve(ledger):
            if type(action) is not Action:
                raise ValueError("Expected exact action")
            status = ledger.status(action.action_id)
            if status.action != action:
                raise Conflict("Mismatched recovery input")
            if observation is None:
                return status
            if type(observation) is not Observation:
                raise ValueError("Expected an exact observation")
            if observation.result == "confirmed":
                return ledger.receipt(action, thread=observation.thread, turn=observation.turn)
            if observation == Observation("rejected"):
                return ledger.reject(action)
            raise ValueError("Unsupported observation")

        return self.submit(workspace, resolve, done=done, failed=failed)

    def register_objective(self, workspace, contract, *, caller, done, failed):
        return self.submit(workspace, lambda db: db.register(contract, caller=caller),
                           done=done, failed=failed)

    def amend_objective(self, workspace, contract, *, caller, done, failed):
        return self.submit(workspace, lambda db: db.amend(contract, caller=caller),
                           done=done, failed=failed)

    def inspect_objective(self, workspace, objective_id, version=None, *, done, failed):
        return self.submit(workspace, lambda db: db.contract(objective_id, version),
                           done=done, failed=failed)

    def usage(self, workspace, objective_id, *, done, failed):
        return self.submit(workspace, lambda db: db.usage(objective_id), done=done, failed=failed)

    def set_mode(self, workspace, objective_id, version, mode, *, caller, done, failed):
        return self.submit(workspace, lambda db: db.set_mode(objective_id, version, mode, caller=caller),
                           done=done, failed=failed)

    def define_plan(self, workspace, objective_id, version, dependencies, *, caller, done, failed):
        return self.submit(workspace, lambda db: db.define_plan(objective_id, version, dependencies,
                                                               caller=caller), done=done, failed=failed)

    def assess(self, workspace, assessment, *, caller, done, failed):
        return self.submit(workspace, lambda db: db.assess(assessment, caller=caller),
                           done=done, failed=failed)

    def plan_status(self, workspace, objective_id, *, done, failed):
        return self.submit(workspace, lambda db: db.plan_status(objective_id), done=done, failed=failed)

    def assign(self, workspace, run, *, attempt=None, done, failed):
        return self.submit(workspace, lambda db: db.create_run(run, attempt=attempt), done=done, failed=failed)

    def get_run(self, workspace, run_id, *, done, failed):
        return self.submit(workspace, lambda db: db.get_run(run_id), done=done, failed=failed)

    def list_runs(self, workspace, *, done, failed):
        return self.submit(workspace, lambda db: db.list_runs(), done=done, failed=failed)

    def changes_since(self, workspace, cursor=0, *, limit=256, done, failed):
        return self.submit(workspace, lambda db: db.changes_since(cursor, limit=limit),
                           done=done, failed=failed)

    def status(self, workspace, action_id, *, done, failed):
        return self.submit(workspace, lambda db: db.status(action_id), done=done, failed=failed)

    def receipt(self, workspace, action, *, thread, turn, done, failed):
        return self.reconcile(workspace, action, Observation("confirmed", thread, turn),
                              done=done, failed=failed)

    def reject(self, workspace, action, *, done, failed):
        return self.reconcile(workspace, action, Observation("rejected"), done=done, failed=failed)

    def finish(self, workspace, run_id, *, thread, turn, outcome, done, failed):
        return self.submit(workspace, lambda db: db.finish(
            run_id, thread=thread, turn=turn, outcome=outcome), done=done, failed=failed)

    def reconcile_checkpoint(self, workspace, action, store, *, done, failed):
        return self.submit(workspace, lambda db: db.reconcile_checkpoint(action, store),
                           done=done, failed=failed)

    def register_artifact(self, workspace, execution, artifact_id, relative_path, *,
                          caller, done, failed, expected_sha256=None):
        def register(ledger):
            from orchestration_artifacts import register_artifact
            if type(execution) is not Execution or caller != execution.run.caller:
                raise Restricted("Artifact requires its producing caller")
            return register_artifact(ledger, execution, artifact_id, relative_path,
                                     expected_sha256=expected_sha256)

        return self.submit(workspace, register, done=done, failed=failed)

    def inspect_artifact(self, workspace, execution, artifact_id, *, caller, done, failed):
        def inspect(ledger):
            from orchestration_artifacts import inspect_artifact
            if type(execution) is not Execution or caller != execution.run.caller:
                raise Restricted("Artifact requires its producing caller")
            return inspect_artifact(ledger, execution, artifact_id)

        return self.submit(workspace, inspect, done=done, failed=failed)
