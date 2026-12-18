"""D29/D30. An execution or decision can have more than one recorded intention."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock
from uuid import uuid4

from execution_ledger import Action, Conflict, ExecutionLedger, Restricted, Run
from objective_contract import ObjectiveContract


class ActionLifetimeTests(unittest.TestCase):
    def open(self):
        return ExecutionLedger(self.root, self.workspace)

    def start(self, caller):
        profile = tempfile.TemporaryDirectory()
        self.addCleanup(profile.cleanup)
        self.root = Path(profile.name).resolve()
        self.workspace = str(self.root / "project")
        self.contract = ObjectiveContract(
            objective_id="obj", workspace=self.workspace, objective="Check delivery",
            deliverables=("package",), criteria=("installs",), authority=("local",),
            max_assignments=2, max_seconds=600, max_retries=3)
        self.run = Run("work", "obj", 1, "job", caller, self.workspace,
                       task_id="task" if caller == "agents" else "")
        self.db = self.open()
        self.db.register(self.contract, caller=self.contract.owner)
        self.db.create_run(self.run)
        start = Action("start", "work", caller, "launch", "draft", "thread")
        self.db.queue(start)
        self.db.dispatch(start, authorise=lambda *_: True, send=lambda _: None)
        self.db.receipt(start, thread="thread", turn="turn")
        self.sent = []
        self.stop = Action("stop", "work", caller, "stop", "first", "thread", "turn")
        self.accept = Action("accept", "work", caller, "reply", "preview", "thread",
                             "turn", str(uuid4()), 12, "accept")

    def submit(self, db, action, *, authorise=lambda *_: True, send=None):
        db.queue(action)
        return db.dispatch(action, authorise=authorise, send=send or self.sent.append,
                           connection=action.connection)

    def race(self, left, right):
        # Independent ledger handles compete for the same effect. No assumed winner.
        ready = threading.Barrier(2, timeout=10)

        def claim(action):
            db = self.open()
            ready.wait()
            try:
                self.submit(db, action)
            except Conflict:
                pass

        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(claim, (left, right)))

    def test_rejected_stop_requires_fresh_authorisation_even_after_revoke(self):
        for caller in ("chat", "agents"):
            with self.subTest(caller=caller):
                self.start(caller)
                self.submit(self.db, self.stop)
                self.db.reject(self.stop)
                self.db.set_mode("obj", 1, "revoked", caller=self.contract.owner)
                retry = replace(self.stop, action_id="retry", input_ref="second")
                db = self.open()
                with self.assertRaises((Restricted, Conflict)):
                    self.submit(db, replace(retry, turn="other", action_id="wrong"))
                with self.assertRaises(Restricted):
                    self.submit(db, retry, authorise=lambda *_: False)
                self.assertEqual(self.sent, [self.stop])
                verified = Mock(return_value=True)
                self.submit(db, retry, authorise=verified)
                verified.assert_called_once_with(self.run, retry, self.contract)
                self.assertEqual(db.reject(self.stop).state, "rejected")
                with self.assertRaises(Conflict):
                    db.receipt(self.stop, thread="thread", turn="turn")
                self.assertEqual(self.submit(db, self.stop).state, "rejected")
                self.assertEqual(self.submit(db, retry).state, "uncertain")
                third = replace(retry, action_id="third", input_ref="third")
                with self.assertRaises(Conflict):
                    db.queue(third)
                db.receipt(retry, thread="thread", turn="turn")
                with self.assertRaises(Conflict):
                    self.open().queue(third)
                self.assertEqual(self.sent, [self.stop, retry])
                self.assertEqual(db.get_run("work").phase, "running")

    def test_repeat_rejections_cannot_recycle_an_earlier_attempt(self):
        self.start("agents")
        for attempt in ("a", "b", "c"):
            current = replace(self.stop, action_id=attempt, input_ref=attempt)
            self.submit(self.db, current)
            self.db.reject(current)
            self.db = self.open()
        with self.assertRaises(Conflict):
            self.db.queue(replace(self.stop, action_id="another", input_ref="a"))
        self.assertEqual([a.action_id for a in self.sent], ["a", "b", "c"])
        self.assertEqual(self.db.status("a").state, "rejected")

    def test_two_stop_retries_only_one_claim(self):
        for caller in ("chat", "agents"):
            with self.subTest(caller=caller):
                self.start(caller)
                self.submit(self.db, self.stop)
                self.db.reject(self.stop)
                a, b = (replace(self.stop, action_id=k, input_ref=k) for k in ("a", "b"))
                self.race(a, b)
                self.assertEqual(len(self.sent), 2)
                self.assertIn(self.sent[-1], (a, b))
                self.assertEqual(self.open().status(self.sent[-1].action_id).state, "uncertain")

    def test_vetoed_intent_can_be_superseded_without_restoring_its_callback(self):
        for caller in ("chat", "agents"):
            self.start(caller)
            for i, (old, new) in enumerate((("accept", "decline"), ("accept", "reject"),
                                            ("accept", "cancel"), ("answer", "skip"))):
                with self.subTest(caller=caller, decision=new):
                    stale = replace(self.accept, action_id=f"old{i}", request_id=i, decision=old)
                    fresh = replace(stale, action_id=f"new{i}", input_ref="updated", decision=new)
                    with self.assertRaises(Restricted):
                        self.submit(self.db, stale, authorise=lambda *_: False)
                    db = self.open()
                    with self.assertRaises(Conflict):
                        db.queue(replace(fresh, action_id=stale.action_id))
                    self.assertEqual(db.status(stale.action_id).state, "queued")
                    live = Mock(return_value=True)
                    self.submit(db, fresh, authorise=live)
                    live.assert_called_once_with(self.run, fresh, self.contract)
                    replay = self.open()
                    self.assertEqual(self.submit(replay, stale).state, "superseded")
                    self.assertEqual(self.submit(replay, fresh).state, "uncertain")
                    with self.assertRaises(Conflict):
                        replay.receipt(stale, thread="thread", turn="turn")
                    self.assertEqual(self.sent[-1], fresh)
                    self.assertEqual(len(self.sent), i + 1)

    def test_changed_scope_cannot_retire_an_unrelated_intent(self):
        for caller in ("chat", "agents"):
            with self.subTest(caller=caller):
                self.start(caller)
                self.db.queue(self.accept)
                refuse = replace(self.accept, action_id="refuse", input_ref="new", decision="decline")
                for change in ({"turn": "old"}, {"thread": "foreign"}, {"caller": "wrong"}):
                    with self.assertRaises((Restricted, Conflict)):
                        self.db.queue(replace(refuse, **change))
                self.submit(self.db, replace(refuse, action_id="text", request_id="12"))
                self.submit(self.db, replace(refuse, action_id="new-connection", connection=str(uuid4())))
                self.assertEqual(self.db.status("accept").state, "queued")
                self.submit(self.db, refuse)
                self.assertEqual([a.action_id for a in self.sent], ["text", "new-connection", "refuse"])

    def test_once_reserved_no_decline_can_take_over_even_after_rejection(self):
        for caller in ("chat", "agents"):
            self.start(caller)
            for i, outcome in enumerate(("timeout", "confirmed", "rejected")):
                with self.subTest(caller=caller, outcome=outcome):
                    old = replace(self.accept, action_id=f"original{i}", request_id=i)
                    new = replace(old, action_id=f"replacement{i}", input_ref="new", decision="decline")

                    def write(action):
                        self.sent.append(action)
                        with self.assertRaises(Conflict):
                            self.open().queue(new)
                        if outcome == "timeout":
                            raise TimeoutError

                    if outcome == "timeout":
                        with self.assertRaises(TimeoutError):
                            self.submit(self.db, old, send=write)
                    else:
                        self.submit(self.db, old, send=write)
                        with self.assertRaises(Conflict):
                            self.open().queue(new)
                        if outcome == "rejected":
                            self.db.reject(old)
                        else:
                            self.db.receipt(old, thread="thread", turn="turn")
                    with self.assertRaises(Conflict):
                        self.open().queue(new)
                    self.submit(self.open(), old)
                    self.assertEqual(len(self.sent), i + 1)

    def test_refusal_cannot_be_replaced_by_an_approval(self):
        self.start("chat")
        decline = replace(self.accept, action_id="decline", decision="decline")
        self.db.queue(decline)
        with self.assertRaises(Conflict):
            self.db.queue(self.accept)
        self.submit(self.db, decline)
        self.assertEqual(self.sent, [decline])

    def test_racing_approval_and_refusal_cannot_both_send(self):
        for caller in ("chat", "agents"):
            with self.subTest(caller=caller):
                self.start(caller)
                self.db.queue(self.accept)
                new = replace(self.accept, action_id="no", input_ref="new", decision="decline")
                self.race(self.accept, new)
                self.assertEqual(len(self.sent), 1)
                winner, = self.sent
                self.assertIn(winner, (self.accept, new))
                self.assertEqual(self.open().status(winner.action_id).state, "uncertain")
                self.assertEqual(self.db.status("accept").state,
                                 "superseded" if winner == new else "uncertain")


if __name__ == "__main__":
    unittest.main()
