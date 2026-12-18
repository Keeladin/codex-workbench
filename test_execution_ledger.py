"""Trusted adapter contract for Phase 4.1. Synthetic identities, no runtime calls."""
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from execution_ledger import Action, Conflict, ExecutionLedger, Restricted, Run
from objective_contract import ObjectiveContract
from workflow_model import WorkflowStore, record


def allowed(run, action, policy):
    return True


class LedgerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.workspace = str(self.root / "repo")
        self.db = self.reopen()
        self.contract = ObjectiveContract(
            objective_id="objective", owner="owner", workspace=self.workspace,
            objective="Produce installation package", deliverables=("binary",), criteria=("Installs",),
            authority=("Build locally",), max_assignments=3, max_seconds=3600, max_units=15,
            max_depth=1, max_agents=2)
        self.db.register(self.contract, caller="owner")
        self.run = Run("first", "objective", 1, "build", "chat", self.workspace, "task1")
        self.other = Run("second", "objective", 1, "test", "agents", self.workspace + "-tests", "task2")
        self.db.create_run(self.run)
        self.launch = Action("start", "first", "chat", "launch", "ref-1", "thread", units=10)
        self.second = Action("other", "second", "agents", "launch", "ref-2", "other-thread", units=5)
        self.sent = []

    def reopen(self):
        return ExecutionLedger(self.root / "state", self.workspace)

    def send(self, action, **options):
        self.db.queue(action)
        return self.db.dispatch(action, authorise=allowed, send=self.sent.append, **options)

    def start(self):
        self.send(self.launch)
        self.db.receipt(self.launch, thread="thread", turn="turn")

    def finish(self):
        self.db.finish("first", thread="thread", turn="turn", outcome="completed")

    def test_replayed_identical_registration_is_read_only_and_amendment_is_explicit(self):
        self.db.register(self.contract, caller="owner")
        self.db.create_run(self.run)
        self.assertEqual(len(self.db.changes_since()), 2)
        revised = replace(self.contract, version=2, criteria=("Install and start",))
        for actor in ("chat", "agents"):
            with self.assertRaises(Restricted):
                self.db.amend(revised, caller=actor)
            with self.assertRaises(Restricted):
                self.db.set_mode("objective", 1, "paused", caller=actor)
        self.db.queue(self.launch)
        self.db.amend(revised, caller="owner")
        self.db = self.reopen()
        self.assertEqual(self.db.contract("objective"), revised)
        self.assertEqual(self.db.contract("objective", 1), self.contract)
        with self.assertRaises(Conflict):
            self.db.amend(replace(revised, max_agents=3), caller="owner")
        with self.assertRaises(Restricted):
            self.send(self.launch)
        self.assertFalse(self.sent)

    def test_assignment_version_depth_lifetime_and_elapsed_time(self):
        child = replace(self.other, parent="first")
        self.db.create_run(child)
        with self.assertRaises(Restricted):
            self.db.create_run(replace(child, run_id="third", parent="second", assignment_id="package"))
        with self.assertRaises(Conflict):
            self.db.create_run(replace(child, run_id="renamed"))
        with self.assertRaises(Conflict):
            self.db.create_run(replace(self.run, task_id="changed"))
        before = self.db.usage("objective")
        self.db.amend(replace(self.contract, version=2, max_assignments=2), caller="owner")
        self.db = self.reopen()
        self.assertEqual(before["created"], self.db.usage("objective")["created"])
        with self.assertRaises(Restricted):
            self.db.create_run(replace(child, run_id="third", parent=None,
                                       assignment_id="package", version=2))
        self.db.amend(replace(self.contract, version=3), caller="owner")
        with patch("execution_ledger.time.time_ns", return_value=before["created"] + 3600 * 10**9):
            with self.assertRaises(Restricted):
                self.db.create_run(replace(child, run_id="third", parent=None,
                                           assignment_id="package", version=3))
        self.assertEqual(self.db.usage("objective")["assignments"], 2)

    def test_approval_and_effect_identity_are_immutable(self):
        self.db.queue(self.launch)
        for changes in (dict(thread="different"), dict(input_ref="new"), dict(caller="agents"),
                        dict(units=11), dict(action_id="different"), dict(run_id="different")):
            with self.subTest(**changes), self.assertRaises(Conflict):
                self.db.queue(replace(self.launch, **changes))
        with self.assertRaises(Conflict):
            self.db.dispatch(replace(self.launch, input_ref="new"), authorise=allowed, send=self.sent.append)
        with self.assertRaises(Conflict):
            self.db.receipt(self.launch, thread="thread", turn="turn")
        self.assertFalse(self.sent)

    def test_no_supervisor_no_dispatch_and_no_reservation(self):
        self.db.queue(self.launch)
        for result in (False, None, 1):
            with self.assertRaises(Restricted):
                self.db.dispatch(self.launch, authorise=lambda *a: result, send=self.sent.append)
        self.assertEqual(self.db.status("start").state, "queued")
        self.assertEqual(self.db.usage("objective")["units"], 0)
        self.assertFalse(self.sent)
        self.db.set_mode("objective", 1, "paused", caller="owner")
        with self.assertRaises(Restricted):
            self.send(self.launch)
        self.db.set_mode("objective", 1, "active", caller="owner")
        self.start()
        self.assertEqual(self.sent, [self.launch])

    def test_uncertainty_holds_slot_and_usage_without_blocking_independent_work(self):
        self.db.create_run(self.other)
        self.assertEqual(self.send(self.launch).last_event, "dispatched")
        self.db = self.reopen()
        self.assertEqual(self.send(self.launch).state, "uncertain")
        self.assertEqual(self.db.usage("objective")["units"], 10)
        self.assertEqual(self.db.get_run("first").phase, "starting")
        self.send(self.second)
        self.db.receipt(self.second, thread="other-thread", turn="test-turn")
        self.db.finish("second", thread="other-thread", turn="test-turn", outcome="completed")
        self.assertEqual(self.db.usage("objective")["units"], 15)
        self.assertEqual([(e.phase, e.run.task_id) for e in self.reopen().list_runs()],
                         [("starting", "task1"), ("completed", "task2")])
        self.assertEqual(self.sent, [self.launch, self.second])
        with self.assertRaises(Conflict):
            self.db.receipt(self.launch, thread="other-thread", turn="test-turn")
        self.assertEqual(self.db.status("start").state, "uncertain")
        self.db.receipt(self.launch, thread="thread", turn="turn")
        self.assertEqual(self.db.get_run("first").phase, "running")

    def test_usage_exhaustion_is_atomic_across_rejected_actions_and_new_versions(self):
        self.send(self.launch)
        self.db.reject(self.launch)
        self.assertEqual(self.reopen().reject(self.launch).state, "rejected")
        with self.assertRaises(Conflict):
            self.db.receipt(self.launch, thread="thread", turn="other")
        self.db.amend(replace(self.contract, version=2), caller="owner")
        self.db.create_run(replace(self.other, version=2))
        with self.assertRaises(Restricted):
            self.send(replace(self.second, units=6))
        self.assertEqual(self.db.get_run("second").phase, "created")
        self.assertEqual(self.db.usage("objective")["units"], 10)
        self.assertEqual(self.db.status("other").state, "queued")
        self.assertEqual(self.sent, [self.launch])

    def test_session_creation_is_separate_from_turn_and_has_no_implicit_retry(self):
        session = Action("session", "first", "chat", "create_session", "intent")
        self.send(session)
        with self.assertRaises(Restricted):
            self.send(self.launch)
        self.db.receipt(session, thread="thread", turn="")
        with self.assertRaises(Restricted):
            self.send(replace(self.launch, thread="other"))
        self.start()
        self.assertEqual(self.sent, [session, self.launch])
        self.assertEqual(self.db.get_run("first").turn, "turn")
        with self.assertRaises(Conflict):
            self.db.receipt(self.launch, thread="thread", turn="newer")

    def test_retire_idle_session_but_never_uncertain_launch(self):
        session = Action("session", "first", "chat", "create_session", "intent")
        self.send(session)
        self.db.receipt(session, thread="thread", turn="")
        self.db.queue(self.launch)
        self.db.set_mode("objective", 1, "paused", caller="owner")
        with self.assertRaises(Restricted):
            self.db.retire_unlaunched("first", thread="thread", verify_idle=lambda *a: False)
        self.db.retire_unlaunched("first", thread="thread", verify_idle=lambda *a: True)
        self.db.set_mode("objective", 1, "active", caller="owner")
        with self.assertRaises(Restricted):
            self.send(self.launch)
        self.db.create_run(replace(self.other, worktree=self.workspace))
        self.send(self.second)
        with self.assertRaises(Restricted):
            self.db.retire_unlaunched("second", thread="other-thread", verify_idle=lambda *a: True)

    def test_worktree_conflict_and_external_limit_across_objectives(self):
        self.send(self.launch)
        self.db.register(replace(self.contract, objective_id="different"), caller="owner")
        self.db.create_run(replace(self.other, objective_id="different"))
        with self.assertRaises(Restricted):
            self.send(self.second, capacity=1)
        self.db.create_run(replace(self.run, assignment_id="third", run_id="third"))
        with self.assertRaises(Restricted):
            self.send(replace(self.launch, action_id="third", run_id="third", thread="t3"))
        self.assertEqual(self.send(self.second, capacity=3).capacity, 2)
        self.assertEqual(self.sent, [self.launch, self.second])

    def test_stop_acknowledgement_does_not_release_slot_and_cannot_retarget(self):
        self.start()
        self.db.set_mode("objective", 1, "revoked", caller="owner")
        stop = Action("stop", "first", "chat", "stop", "op", "thread", "turn")
        with self.assertRaises(Restricted):
            self.send(replace(stop, turn="wrong"))
        self.send(stop)
        self.db.receipt(stop, thread="thread", turn="turn")
        self.assertEqual(self.db.get_run("first").phase, "running")
        with self.assertRaises(Restricted):
            self.send(replace(stop, action_id="steer", kind="steer"))
        with self.assertRaises(Restricted):
            self.db.set_mode("objective", 1, "active", caller="owner")
        self.finish()
        with self.assertRaises(Conflict):
            self.db.finish("first", thread="thread", turn="turn", outcome="failed")
        self.assertEqual(self.db.get_run("first").phase, "completed")

    def test_reply_is_one_shot_even_with_another_action_id(self):
        self.start()
        connection = str(uuid4())
        reply = Action("reply", "first", "chat", "reply", "op-1", "thread", "turn",
                       connection, 5, "decline")
        self.db.queue(reply)
        with self.assertRaises(Restricted):
            self.send(reply, connection=str(uuid4()))
        self.send(reply, connection=connection)
        self.db = self.reopen()
        self.send(reply, connection=connection)
        for change in (dict(action_id="duplicate"), dict(decision="accept"),
                       dict(action_id="accept", decision="accept")):
            with self.assertRaises(Conflict):
                self.send(replace(reply, **change), connection=connection)
        text = replace(reply, action_id="text", request_id="5")
        other = replace(reply, action_id="other", connection=str(uuid4()))
        self.send(text, connection=connection)
        self.send(other, connection=other.connection)
        self.assertEqual(self.sent[1:], [reply, text, other])

    def test_reply_kinds_match_phase_three(self):
        self.start()
        for index, decision in enumerate(("accept", "decline", "cancel", "answer", "skip", "reject", "deny")):
            reply = Action("a" + str(index), "first", "chat", "reply", "op", "thread", "turn",
                           str(uuid4()), index, decision)
            self.send(reply, connection=reply.connection)
            self.assertEqual(self.db.status(reply.action_id).action.decision, decision)
        for bad in (dict(request_id=True), dict(connection="1"), dict(decision="private text"),
                    dict(connection=""), dict(request_id=None), dict(turn=""), dict(units=True)):
            with self.assertRaises(ValueError):
                replace(reply, **bad)

    def test_confirmed_sync_reply_cannot_be_downgraded_by_late_transport_error(self):
        self.db.queue(self.launch)

        def callback(action):
            self.reopen().receipt(action, thread="thread", turn="turn")
            raise TimeoutError("Synthetic private diagnostic")

        with self.assertRaises(TimeoutError):
            self.db.dispatch(self.launch, authorise=allowed, send=callback)
        self.assertEqual(self.send(self.launch).state, "confirmed")
        self.assertFalse(self.sent)
        self.assertNotIn("Synthetic private diagnostic", repr(self.db.changes_since()))

    def test_late_and_stale_observations_never_transfer_ownership(self):
        self.start()
        self.finish()
        self.db.create_run(self.other)
        launch = replace(self.second, thread="thread")
        self.send(launch)
        with self.assertRaises(Conflict):
            self.db.receipt(launch, thread="thread", turn="turn")
        self.db.receipt(launch, thread="thread", turn="new")
        self.finish()
        self.assertEqual(self.db.get_run("second").phase, "running")
        with self.assertRaises(Conflict):
            self.db.finish("second", thread="thread", turn="turn", outcome="failed")

    def test_checkpoint_needs_link_terminal_and_exact_worktree_store_evidence(self):
        self.db.create_run(self.other)
        self.send(self.second)
        self.db.receipt(self.second, thread="other-thread", turn="t")
        save = Action("save", "second", "agents", "checkpoint", "entry", "other-thread", "t")
        with self.assertRaises(Restricted):
            self.send(save)
        self.db.finish("second", thread="other-thread", turn="t", outcome="failed")
        self.send(save)
        with self.assertRaises(Restricted):
            self.db.receipt(save, thread="other-thread", turn="t")
        store = WorkflowStore(self.root / "workflow", self.workspace)
        self.assertEqual(self.db.reconcile_checkpoint(save, store).state, "uncertain")
        entry = record(title="Result", task="task2", thread="other-thread", turn="t",
                       workspace=self.other.worktree, text="Private handover")
        entry["id"] = "entry"
        for change in (dict(workspace=self.workspace), dict(thread="newer"), dict(task="task1"),
                       dict(turn="different"), dict(id="other"), dict(workspace=None)):
            board = store.load()
            altered = dict(entry, **change)
            if altered["workspace"] is None:
                del altered["workspace"]
            board["checkpoints"] = [altered]
            store.save(board)
            with self.assertRaises(Conflict):
                self.db.reconcile_checkpoint(save, store)
        board["checkpoints"] = [entry]
        store.save(board)
        self.assertEqual(self.db.reconcile_checkpoint(save, store).state, "confirmed")
        with self.assertRaises(Conflict):
            self.send(replace(save, action_id="retry", input_ref="other"))
        self.assertNotIn("Private handover", repr(self.db.changes_since()))

    def test_unlinked_run_has_no_checkpoint_and_late_steer_is_withheld(self):
        self.db.create_run(replace(self.other, task_id=""))
        self.send(self.second)
        self.db.receipt(self.second, thread="other-thread", turn="t")
        steer = Action("steer", "second", "agents", "steer", "ref", "other-thread", "t")
        self.db.queue(steer)
        self.db.finish("second", thread="other-thread", turn="t", outcome="failed")
        with self.assertRaises(Restricted):
            self.send(steer)
        with self.assertRaises(Restricted):
            self.send(replace(steer, kind="checkpoint", action_id="save"))
        self.assertEqual(self.sent, [self.second])

    def test_ordered_observation_is_paged_and_read_only(self):
        self.start()
        self.finish()
        db = self.reopen()
        first = db.changes_since(limit=3)
        rest = db.changes_since(first[-1]["seq"])
        self.assertEqual(first + rest, db.changes_since())
        self.assertEqual([r["event"] for r in first + rest],
                         ["registered", "assigned", "queued", "reserved", "dispatched",
                          "confirmed", "completed"])
        self.assertEqual(self.sent, [self.launch])
        for cursor in (-1, True, 2**63, "cursor"):
            with self.assertRaises(ValueError):
                db.changes_since(cursor)


if __name__ == "__main__":
    unittest.main()
