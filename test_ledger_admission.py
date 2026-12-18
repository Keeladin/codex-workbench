"""D31. Admission checks must hold when each event happened, including after release."""
from contextlib import closing
from dataclasses import replace
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock, patch

from execution_ledger import Action, ExecutionLedger, Restricted, Run
from ledger_integrity import InconsistentLedger
from objective_contract import ObjectiveContract


class HistoricalAdmissionTests(unittest.TestCase):
    def reopen(self):
        return ExecutionLedger(self.root, self.project)

    def start(self, caller):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.project = str(self.root / "project")
        self.caller = caller
        self.sent = []
        self.db = self.reopen()
        self.spec = ObjectiveContract(
            objective_id="build", workspace=self.project, objective="Build tool",
            deliverables=("binary",), criteria=("installs",), authority=("local",),
            max_agents=3, max_depth=1, max_assignments=5, max_seconds=600)
        self.db.register(self.spec, caller=self.spec.owner)

    def queue(self, label, *, tree=None, thread=None, parent=None, version=1):
        self.db.create_run(Run(label, "build", version, "job-" + label, self.caller,
                               str(self.root / (tree or label)), parent=parent))
        launch = Action("start-" + label, label, self.caller, "launch", "input-" + label,
                        thread or "thread-" + label)
        self.db.queue(launch)
        return launch

    def send(self, action, capacity=None):
        self.db.dispatch(action, authorise=lambda *_: True, send=self.sent.append,
                         capacity=capacity)

    def launch(self, action, capacity):
        self.send(action, capacity)
        self.db.receipt(action, thread=action.thread, turn="turn-" + action.run_id)

    def complete(self, action):
        self.db.finish(action.run_id, thread=action.thread, turn="turn-" + action.run_id,
                       outcome="completed")

    def assert_damaged(self, pending, sql, args=()):
        path = self.db._store.path
        with closing(sqlite3.connect(path)) as db:
            if args:
                self.assertEqual(db.execute(sql, args).rowcount, 1)
            else:
                db.executescript(sql)
            db.commit()
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone(), ("ok",))
        damaged = path.read_bytes()
        for reopen in (False, True):
            # A failing baseline may already have sent and committed in the first case.
            if reopen and path.read_bytes() != damaged:
                path.write_bytes(damaged)
            with self.subTest(reopen=reopen):
                approve = Mock(return_value=True)
                transport = Mock()
                with self.assertRaises(InconsistentLedger):
                    ledger = self.reopen() if reopen else self.db
                    ledger.dispatch(pending, authorise=approve, send=transport)
                approve.assert_not_called()
                transport.assert_not_called()
                self.assertEqual(path.read_bytes(), damaged)

    def test_overlapping_claims_still_detected_after_first_holder_finishes(self):
        faults = {
            "worktree": "UPDATE runs SET worktree=(SELECT worktree FROM runs WHERE id='a') WHERE id='b'",
            # Keep the action, its receipt and the execution individually consistent.
            "thread": """UPDATE actions SET thread='thread-a',
                         intent=replace(intent,'thread-b','thread-a') WHERE id='start-b';
                         UPDATE runs SET thread='thread-a' WHERE id='b'""",
            "turn": """UPDATE actions SET turn='invalid target' WHERE id='start-b';
                       UPDATE runs SET turn='invalid target' WHERE id='b'""",
            "capacity": "UPDATE actions SET capacity=1 WHERE id='start-b'",
            "start": """UPDATE objectives SET created=(SELECT observed+1 FROM changes
                        WHERE event='registered')""",
        }
        for caller in ("chat", "agents"):
            for name, statement in faults.items():
                with self.subTest(caller=caller, fault=name):
                    self.start(caller)
                    first = self.queue("a")
                    self.launch(first, 1)
                    self.launch(self.queue("b", parent="a"), 2)
                    self.complete(first)
                    self.assert_damaged(self.queue("c"), statement)

    def test_original_delegation_and_cumulative_assignment_limits_survive_amendment(self):
        for caller in ("chat", "agents"):
            for version in (1, 2):
                with self.subTest(caller=caller, invalid_version=version):
                    self.start(caller)
                    self.launch(self.queue("a"), 1)
                    self.launch(self.queue("b", parent="a"), 2)
                    revised = replace(self.spec, version=2, max_assignments=3)
                    self.db.amend(revised, caller=revised.owner)
                    pending = self.queue("c", version=2)
                    changed = (replace(self.spec, max_depth=0) if version == 1
                               else replace(revised, max_assignments=2))
                    self.assert_damaged(pending, "UPDATE contracts SET spec=? WHERE version=?",
                                        (changed.to_json(), version))

    def test_stricter_limits_are_prospective_and_expiry_keeps_stop(self):
        for caller in ("chat", "agents"):
            with self.subTest(caller=caller):
                self.start(caller)
                first, second = self.queue("a"), self.queue("b", parent="a")
                self.launch(first, 1)
                self.launch(second, 2)
                revised = replace(self.spec, version=2, max_agents=1, max_depth=0, max_assignments=3)
                self.db.amend(revised, caller=revised.owner)
                self.complete(first)
                self.db = self.reopen()
                new = self.queue("c", tree="a", thread=first.thread, version=2)
                with self.assertRaises(Restricted):
                    self.send(new)
                self.complete(second)
                self.launch(new, 1)
                expiry = self.db.usage("build")["created"] + revised.max_seconds * 10**9
                stop = Action("stop", "c", caller, "stop", "attempt", first.thread, "turn-c")
                with patch("execution_ledger.time.time_ns", return_value=expiry):
                    with self.assertRaises(Restricted):
                        self.db.queue(replace(stop, action_id="steer", kind="steer"))
                    self.db.queue(stop)
                    self.send(stop)
                    self.complete(new)
                    self.db.receipt(stop, thread=new.thread, turn="turn-c")
                self.assertEqual(self.reopen().get_run("c").phase, "completed")
                self.assertEqual(self.sent, [first, second, new, stop])

    def test_session_and_launch_share_one_slot_until_verified_release(self):
        for caller in ("chat", "agents"):
            with self.subTest(caller=caller):
                self.start(caller)
                first, waiting = self.queue("a"), self.queue("b")
                session = Action("session", "a", caller, "create_session", "session-input")
                self.db.queue(session)
                self.send(session, 1)
                with self.assertRaises(Restricted):
                    self.send(waiting, 1)
                self.db.receipt(session, thread=first.thread, turn="")
                with self.assertRaises(Restricted):
                    self.send(waiting, 1)
                self.launch(first, 1)
                self.db = self.reopen()
                with self.assertRaises(Restricted):
                    self.send(waiting, 1)
                self.complete(first)
                self.launch(waiting, 1)
                self.assertEqual(self.reopen().get_run("b").phase, "running")
                self.assertEqual(self.sent, [session, first, waiting])

    def test_expiry_during_supervision_does_not_reserve_or_send(self):
        self.start("chat")
        pending = self.queue("a")
        expiry = self.db.usage("build")["created"] + self.spec.max_seconds * 10**9
        with patch("execution_ledger.time.time_ns", return_value=expiry - 1) as now:
            def late(*args):
                now.return_value = expiry
                return True

            with self.assertRaises(Restricted):
                self.db.dispatch(pending, authorise=late, send=self.sent.append)
            self.assertEqual(now.return_value, expiry)
        self.assertEqual(self.sent, [])
        self.assertEqual(self.reopen().status(pending.action_id).state, "queued")
        self.assertEqual(self.db.usage("build")["units"], 0)

    def test_historical_reservation_at_expiry_is_invalid(self):
        self.start("agents")
        self.launch(self.queue("a"), 2)
        expiry = self.db.usage("build")["created"] + self.spec.max_seconds * 10**9
        self.assert_damaged(self.queue("b"), """UPDATE changes SET observed=?
                            WHERE action='start-a' AND event='reserved'""", (expiry,))

    def test_project_limit_and_objective_limit_have_distinct_scopes(self):
        self.start("chat")
        other = replace(self.spec, objective_id="check", max_agents=1)
        self.db.register(other, caller=other.owner)
        self.launch(self.queue("a"), 1)
        self.db.create_run(Run("b", "check", 1, "job-b", "agents", str(self.root / "b")))
        second = Action("start-b", "b", "agents", "launch", "input-b", "thread-b")
        self.db.queue(second)
        with self.assertRaises(Restricted):
            self.send(second, 1)
        self.launch(second, 2)
        self.db = self.reopen()
        self.assertEqual(self.db.status("start-b").capacity, 1)
        third = self.queue("c")
        with self.assertRaises(Restricted):
            self.send(third, 2)
        self.launch(third, 3)
        self.assert_damaged(self.queue("d"), "UPDATE actions SET capacity=2 WHERE id='start-c'")

    def test_unchanged_read_shortcut_is_never_used_for_dispatch(self):
        self.start("agents")
        pending = self.queue("a")
        store = self.db._store
        with patch.object(store, "_verify", wraps=store._verify) as verify:
            self.db.status("start-a")
            self.db.get_run("a")
            if hasattr(sqlite3.Connection, "serialize"):
                self.assertEqual(verify.call_count, 1)
            with patch("ledger_storage._snapshot_digest", return_value=None):
                verify.reset_mock()
                self.db.get_run("a")
                self.db.status("start-a")
                self.assertEqual(verify.call_count, 2)
            self.db.get_run("a")
            verify.reset_mock()
            self.send(pending)
            self.assertGreaterEqual(verify.call_count, 2)
        self.assertEqual(self.sent, [pending])
