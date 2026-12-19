"""Direct tests of the in-process API using a deterministic UI event queue."""
from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path
from queue import Queue
from tempfile import TemporaryDirectory
from threading import Event, current_thread
import unittest
from unittest.mock import patch
from uuid import uuid4

from execution_ledger import Action, Conflict, ExecutionLedger, Restricted, Run
from ledger_integrity import InconsistentLedger
from objective_contract import ObjectiveContract
from orchestration_api import (
    DeliveryUncertain, NotSent, Observation, OrchestrationAPI, RECHECK_SCOPE, Unavailable,
)


class OrchestrationTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.directory = root / "state"
        self.workspace = str(root / "repo")
        self.contract = ObjectiveContract(
            objective_id="objective", workspace=self.workspace,
            objective="Build a test utility", deliverables=("utility",),
            criteria=("installs",), authority=("workspace",),
            max_assignments=3, max_seconds=300, max_agents=2, max_units=9)
        self.assignment = Run("r", "objective", 1, "job", "chat", self.workspace)
        self.launch = Action("start", "r", "chat", "launch", "input", "thread", units=3)
        self.sent = []
        self.ui = Queue()
        self.results = []
        self.api = self.open()

    def open(self, **options):
        api = OrchestrationAPI(self.directory, self.ui.put, **options)
        self.addCleanup(api.close, wait=True)
        return api

    def reopen(self):
        self.api.close(wait=True)
        self.api = self.open()

    def send(self, action):
        self.sent.append(action)
        return True

    def enqueue(self, method, *args, api=None, **kwargs):
        return getattr(api or self.api, method)(
            self.workspace, *args, done=self.results.append,
            failed=self.results.append, **kwargs)

    def wait(self):
        while not self.results:
            thunk = self.ui.get(timeout=5)
            self.assertIs(thunk(), False)
        return self.results.pop(0)

    def call(self, method, *args, **kwargs):
        self.assertTrue(self.enqueue(method, *args, **kwargs))
        return self.wait()

    def start(self, **options):
        options.setdefault("send", self.send)
        options.setdefault("authorise", lambda *args: True)
        return self.call("dispatch", self.launch, contract=self.contract,
                         run=self.assignment, **options)

    def running(self):
        self.assertEqual(self.start().last_event, "dispatched")
        result = self.call("receipt", self.launch, thread="thread", turn="turn")
        self.assertEqual(result.state, "confirmed")

    def test_contract_commands_scope_amendment_and_read_only_feed(self):
        self.assertEqual(self.api.version, 1)
        self.assertFalse(self.directory.exists())
        self.assertIsInstance(self.call("register_objective", self.contract, caller="chat"), Restricted)
        self.assertEqual(self.call("register_objective", self.contract, caller="local-owner"), self.contract)
        self.assertEqual(self.call("assign", self.assignment).run, self.assignment)
        self.assertEqual(self.call("get_run", "r").phase, "created")
        updated = replace(self.contract, version=2, max_agents=1)
        self.assertEqual(self.call("amend_objective", updated, caller="local-owner"), updated)
        self.assertEqual(self.call("inspect_objective", "objective"), updated)
        self.assertEqual(self.call("inspect_objective", "objective", 1), self.contract)
        self.assertEqual(self.call("usage", "objective")["assignments"], 1)
        self.assertIsNone(self.call("set_mode", "objective", 2, "paused", caller="local-owner"))
        self.assertIsInstance(self.start(), Restricted)
        self.assertEqual(len(self.call("list_runs")), 1)
        events = self.call("changes_since", 1, limit=2)
        self.assertEqual([e["event"] for e in events], ["assigned", "amended"])
        self.assertFalse(self.sent)

    def test_ui_hops_run_outside_writer_and_callbacks_are_one_shot(self):
        seen = []
        ui = current_thread()

        def observe(name):
            def check(*args):
                seen.append((name, current_thread()))
                if name in ("preflight", "send"):
                    # An independent writer can acquire the lock at both handoffs.
                    other = ExecutionLedger(self.directory, self.workspace)
                    with other._store.transaction() as db:
                        row = db.execute("SELECT state FROM actions WHERE id='start'").fetchone()
                        seen.append((row[0], current_thread()))
                return True
            return check

        self.assertTrue(self.enqueue("dispatch", self.launch, run=self.assignment, contract=self.contract,
                                     validate=observe("validate"), preflight=observe("preflight"),
                                     authorise=observe("authorise"), send=observe("send")))
        for _ in range(3):  # preflight, send and completion
            thunk = self.ui.get(timeout=5)
            self.assertFalse(thunk())
            self.assertFalse(thunk())
        self.assertEqual(len(self.results), 1)
        self.assertEqual(self.wait().last_event, "dispatched")
        self.assertEqual([k for k, _ in seen],
                         ["validate", "preflight", "queued", "authorise", "send", "reserved"])
        self.assertIsNot(seen[0][1], ui)
        self.assertIs(seen[3][1], seen[0][1])
        for index in (1, 2, 4, 5):
            self.assertIs(seen[index][1], ui)

    def test_scope_refresh_has_one_reservation_and_one_attempt(self):
        checks, hops = [], []
        ui = current_thread()

        def check():
            checks.append(current_thread())
            return True

        def send(action):
            hops.append(current_thread())
            if len(hops) == 1:
                return RECHECK_SCOPE
            self.sent.append(action)
            raise TimeoutError  # Ambiguous delivery can never request another hop.

        result = self.start(dispatch_guard=lambda: nullcontext(check), send=send)
        self.assertIsInstance(result, DeliveryUncertain)
        self.assertEqual(self.start().state, "uncertain")
        self.assertEqual(self.sent, [self.launch])
        self.assertEqual(hops, [ui, ui])
        self.assertEqual(len(checks), 2)
        self.assertNotIn(ui, checks)
        events = [e["event"] for e in self.call("changes_since") if e["action"] == "start"]
        self.assertEqual(events, ["queued", "reserved", "uncertain"])

    def test_repeated_scope_refresh_is_a_proven_non_send(self):
        hops = []
        def send(action):
            hops.append(action)
            return RECHECK_SCOPE
        result = self.start(dispatch_guard=lambda: nullcontext(lambda: True), send=send)
        self.assertIsInstance(result, NotSent)
        self.assertEqual(hops, [self.launch, self.launch])
        self.assertEqual(self.call("status", "start").state, "rejected")

    def test_worker_losing_monitor_during_refresh_cannot_send(self):
        checks = []
        def check():
            checks.append(True)
            if len(checks) == 2:
                raise OSError("Watch unavailable")
            return True
        def send(action):
            if len(checks) == 1:
                return RECHECK_SCOPE
            return self.send(action)
        result = self.start(dispatch_guard=lambda: nullcontext(check), send=send)
        self.assertIsInstance(result, NotSent)
        self.assertEqual(len(checks), 2)
        self.assertFalse(self.sent)
        self.assertEqual(self.call("status", "start").state, "rejected")

    def test_slow_work_is_async_fifo_and_queue_has_backpressure(self):
        gate = Event()
        started = Event()
        api = self.open(max_pending=2)
        self.addCleanup(gate.set)

        def slow(db):
            started.set()
            return "first" if gate.wait(5) else "timeout"

        self.assertTrue(self.enqueue("submit", slow, api=api))
        self.assertTrue(started.wait(3))
        self.assertTrue(self.enqueue("submit", lambda db: "second", api=api))
        self.assertFalse(self.enqueue("submit", lambda db: "third", api=api))
        self.assertIsInstance(self.wait(), Unavailable)
        gate.set()
        self.assertEqual(self.wait(), "first")
        self.assertEqual(self.wait(), "second")
        self.assertEqual(self.call("list_runs", api=api), ())

    def test_final_slot_competition_is_atomic_across_independent_workers(self):
        other = self.open()
        second = Run("s", "objective", 1, "other", "agents", self.workspace + "-worker")
        launch2 = Action("start2", "s", "agents", "launch", "rev", "thread2", units=2)
        for api, action, run in ((self.api, self.launch, self.assignment), (other, launch2, second)):
            self.assertTrue(self.enqueue("dispatch", action, api=api, run=run,
                                         contract=self.contract, capacity=1,
                                         authorise=lambda *args: True, send=self.send))
        results = [self.wait(), self.wait()]
        self.assertEqual(sum(isinstance(r, Restricted) for r in results), 1)
        self.assertEqual(len(self.sent), 1)
        self.reopen()
        self.assertEqual(self.call("usage", "objective")["units"], self.sent[0].units)
        self.assertEqual(self.call("status", self.sent[0].action_id).capacity, 1)
        self.assertEqual(sorted(r.phase for r in self.call("list_runs")), ["created", "starting"])

    def test_inflight_launch_is_recoverable_but_never_implicitly_resent(self):
        self.assertEqual(self.start().state, "uncertain")
        self.reopen()
        self.assertEqual(self.call("reconcile", self.launch).state, "uncertain")
        self.assertEqual(self.start(validate=lambda _: False).state, "uncertain")
        invalid = replace(self.launch, input_ref="other")
        self.assertIsInstance(self.call("reconcile", invalid), Conflict)
        self.assertIsInstance(self.call("reconcile", self.launch, Observation(
            "confirmed", "foreign", "turn")), Conflict)
        self.assertEqual(self.start().state, "uncertain")
        self.assertEqual(self.call("reconcile", self.launch, Observation(
            "confirmed", "thread", "turn")).state, "confirmed")
        self.assertEqual(self.start().turn, "turn")
        self.assertEqual(self.sent, [self.launch])
        self.assertEqual(self.call("usage", "objective")["units"], 3)

    def test_guard_denial_and_queued_supersession(self):
        self.assertIsInstance(self.start(validate=lambda _: False), NotSent)
        self.assertEqual(self.call("list_runs"), ())
        self.assertIsInstance(self.start(preflight=lambda _: False), NotSent)
        self.assertEqual(self.call("status", "start").state, "queued")
        self.assertIsInstance(self.start(authorise=lambda *args: False), Restricted)
        self.assertEqual(self.call("usage", "objective")["units"], 0)
        self.running()
        connection = str(uuid4())
        answer = Action("yes", "r", "chat", "reply", "preview", "thread", "turn",
                        connection, 0, "accept")
        refusal = replace(answer, action_id="no", decision="decline")
        options = dict(authorise=lambda *args: True, connection=connection, send=self.send)
        self.assertIsInstance(self.call("dispatch", answer, preflight=lambda _: False,
                                        **options), NotSent)
        self.assertEqual(self.call("dispatch", refusal, **options).state, "uncertain")
        self.assertEqual(self.call("dispatch", answer, **options).state, "superseded")
        self.assertEqual(self.sent, [self.launch, refusal])

    def test_preflight_veto_requires_fresh_selection_and_allows_same_choice(self):
        self.running()
        expected = [self.launch]
        for ident, choice in enumerate(("answer", "decline", "cancel", "accept", "skip", "deny")):
            with self.subTest(choice=choice):
                token = str(uuid4())
                old = Action(f"old-{ident}", "r", "chat", "reply", "old",
                             "thread", "turn", token, ident, choice)
                fresh = replace(old, action_id=f"new-{ident}", input_ref="current")
                options = dict(authorise=lambda *_: True, connection=token, send=self.send)
                self.assertIsInstance(self.call("dispatch", old, preflight=lambda _: False,
                                                **options), NotSent)
                self.reopen()
                self.assertEqual(self.call("reconcile", old).state, "superseded")
                self.assertEqual(self.call("dispatch", old, **options).state, "superseded")
                self.assertEqual([r["event"] for r in self.call("changes_since")
                                  if r["action"] == old.action_id], ["queued", "withheld"])
                self.assertEqual(self.sent, expected)
                self.assertEqual(self.call("dispatch", fresh, preflight=lambda _: True,
                                           **options).state, "uncertain")
                self.assertEqual(self.call("dispatch", fresh, **options).state, "uncertain")
                expected.append(fresh)
                self.assertEqual(self.sent, expected)

    def test_worker_policy_veto_retires_only_the_unreserved_reply(self):
        self.running()
        token = str(uuid4())
        old = Action("cancel", "r", "chat", "reply", "old", "thread", "turn", token, 1, "cancel")
        fresh = replace(old, action_id="fresh", input_ref="current")
        visited = []
        def check(_):
            visited.append("preflight")
            return True
        def deny(*_):
            visited.append("authorise")
            return False
        opts = dict(preflight=check, send=self.send, connection=token)
        self.assertIsInstance(self.call("dispatch", old, authorise=deny, **opts), Restricted)
        self.assertEqual(visited, ["preflight", "authorise"])
        self.assertEqual(self.sent, [self.launch])
        self.reopen()
        self.assertEqual(self.call("reconcile", old).state, "superseded")
        self.assertEqual(self.call("dispatch", fresh, authorise=lambda *_: True,
                                   **opts).last_event, "dispatched")
        self.assertEqual(self.call("dispatch", fresh, authorise=deny,
                                   **opts).last_event, "dispatched")
        self.assertEqual(visited, ["preflight", "authorise", "preflight"])
        self.assertEqual(self.sent, [self.launch, fresh])

    def test_preflight_timeout_and_exception_release_only_the_queued_reply(self):
        self.running()
        token = str(uuid4())
        old = Action("answer", "r", "chat", "reply", "old", "thread", "turn", token, 1, "answer")
        options = dict(authorise=lambda *_: True, connection=token, send=self.send)
        with patch("orchestration_api._UI_TIMEOUT", 0.05):
            self.assertTrue(self.enqueue("dispatch", old, preflight=lambda _: True, **options))
            late = self.ui.get(timeout=5)
            self.assertIsInstance(self.wait(), NotSent)
        def invalid(_):
            raise ValueError("The question card was destroyed")
        retry = replace(old, action_id="retry", input_ref="other")
        self.assertIsInstance(self.call("dispatch", retry, preflight=invalid, **options), NotSent)
        self.assertEqual(self.sent, [self.launch])
        fresh = replace(old, action_id="fresh", input_ref="current")
        self.assertEqual(self.call("dispatch", fresh, **options).state, "uncertain")
        self.assertFalse(late())
        self.assertEqual(self.sent, [self.launch, fresh])

    def test_competing_reservation_wins_before_the_preflight_veto(self):
        self.running()
        other = self.open()
        connection = str(uuid4())
        action = Action("decline", "r", "chat", "reply", "old", "thread", "turn",
                        connection, 1, "decline")
        options = dict(authorise=lambda *_: True, connection=connection, send=self.send)
        self.assertTrue(self.enqueue("dispatch", action, preflight=lambda _: False, **options))
        veto = self.ui.get(timeout=5)
        self.assertTrue(self.enqueue("dispatch", action, api=other, **options))
        attempt = self.ui.get(timeout=5)  # The other worker has committed its reservation.
        self.assertFalse(veto())
        self.assertEqual(self.wait().last_event, "reserved")
        self.assertEqual(self.sent, [self.launch])
        self.assertFalse(attempt())
        self.assertEqual(self.wait().last_event, "dispatched")
        self.reopen()
        self.assertIsInstance(self.call("dispatch", replace(action, action_id="late"),
                                        **options), Conflict)
        self.assertEqual(self.sent, [self.launch, action])

    def test_unsent_reply_after_reservation_can_yield_to_refusal(self):
        self.running()
        connection = str(uuid4())
        accept = Action("yes", "r", "chat", "reply", "preview", "thread", "turn",
                        connection, 0, "accept")
        reject = replace(accept, action_id="no", decision="decline")
        options = dict(authorise=lambda *args: True, connection=connection)
        self.assertIsInstance(self.call("dispatch", accept, send=lambda _: False,
                                       **options), NotSent)
        self.reopen()
        self.assertEqual(self.call("status", "yes").state, "superseded")
        self.assertEqual(self.call("dispatch", reject, send=self.send, **options).state, "uncertain")
        self.assertEqual(self.call("dispatch", accept, send=self.send, **options).state, "superseded")
        self.assertEqual(self.sent, [self.launch, reject])

    def test_ambiguous_reply_cannot_be_withdrawn(self):
        self.running()
        connection = str(uuid4())
        accept = Action("yes", "r", "chat", "reply", "preview", "thread", "turn",
                        connection, 0, "accept")
        reject = replace(accept, action_id="no", decision="decline")
        options = dict(authorise=lambda *args: True, connection=connection)
        self.assertIsInstance(self.call("dispatch", accept, send=self.sent.append,
                                       **options), DeliveryUncertain)
        self.reopen()
        self.assertIsInstance(self.call("dispatch", reject, send=self.send, **options), Conflict)
        self.assertEqual(self.sent, [self.launch, accept])

    def test_definitive_dispatch_veto_preserves_stop_recovery(self):
        self.running()
        stop = Action("stop", "r", "chat", "stop", "first", "thread", "turn")
        later = replace(stop, action_id="stop2", input_ref="second")
        self.assertIsInstance(self.call("dispatch", stop, authorise=lambda *args: True,
                                        send=lambda _: False), NotSent)
        self.assertEqual(self.call("status", "stop").state, "rejected")
        self.reopen()
        self.assertEqual(self.call("dispatch", later, authorise=lambda *args: True,
                                   send=self.send).state, "uncertain")
        self.assertEqual(self.call("receipt", later, thread="thread", turn="turn").state, "confirmed")
        self.assertEqual(self.call("get_run", "r").phase, "running")
        self.assertEqual(self.call("finish", "r", thread="thread", turn="turn",
                                   outcome="interrupted").phase, "interrupted")
        self.assertEqual(self.sent, [self.launch, later])

    def test_transport_exception_never_becomes_definitive_refusal(self):
        def ambiguous(action):
            self.sent.append(action)
            raise NotSent("adapter exception even after a write")

        self.assertIsInstance(self.start(send=ambiguous), DeliveryUncertain)
        self.reopen()
        self.assertEqual(self.start().last_event, "uncertain")
        self.assertEqual(self.sent, [self.launch])

    def test_missing_transport_result_is_uncertain(self):
        self.assertIsInstance(self.start(send=self.sent.append), DeliveryUncertain)
        self.assertEqual(self.start().state, "uncertain")
        self.assertEqual(self.sent, [self.launch])

    def test_posted_transport_is_inert_after_close(self):
        self.assertTrue(self.enqueue("dispatch", self.launch, run=self.assignment, contract=self.contract,
                                     authorise=lambda *args: True, send=self.send))
        stale = self.ui.get(timeout=5)
        self.api.close(wait=True)
        self.assertFalse(stale())
        self.assertFalse(self.enqueue("list_runs"))
        self.assertIsInstance(self.wait(), Unavailable)
        self.reopen()
        self.assertEqual(self.call("status", "start").state, "rejected")
        self.assertEqual(self.call("get_run", "r").phase, "rejected")
        self.assertFalse(self.sent)

    def test_ui_timeout_cannot_dispatch_on_a_late_callback(self):
        with patch("orchestration_api._UI_TIMEOUT", 0.05):
            self.assertTrue(self.enqueue("dispatch", self.launch, run=self.assignment,
                                         contract=self.contract, authorise=lambda *args: True,
                                         send=self.send))
            delayed = self.ui.get(timeout=5)
            self.assertIsInstance(self.wait(), NotSent)
            self.assertFalse(delayed())
        self.assertEqual(self.call("status", "start").state, "rejected")
        self.assertFalse(self.sent)

    def test_corrupt_ledger_blocks_ui_preflight_and_transport(self):
        self.running()
        import sqlite3
        from contextlib import closing
        path = ExecutionLedger(self.directory, self.workspace)._store.path
        with closing(sqlite3.connect(path)) as db:
            db.execute("UPDATE actions SET units=2 WHERE id='start'")
            db.commit()
        touched = []
        self.assertIsInstance(self.start(preflight=touched.append), InconsistentLedger)
        self.assertFalse(touched)
        self.assertEqual(self.sent, [self.launch])
        self.assertIsInstance(self.call("list_runs"), InconsistentLedger)
