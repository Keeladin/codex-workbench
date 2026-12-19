"""Release verified idle capacity and prove that only unsent replies can be withdrawn."""
from contextlib import closing
from dataclasses import replace
import multiprocessing
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock
from uuid import uuid4

from execution_ledger import WITHDRAW_REPLY, Action, Conflict, ExecutionLedger, Restricted, Run
from ledger_integrity import InconsistentLedger
from objective_contract import ObjectiveContract
from workflow_model import WorkflowStore


def _allow(*_):
    return True


def _reserve_and_exit(root, project, action):
    db = ExecutionLedger(root, project)
    db.dispatch(action, authorise=_allow, send=lambda _: os._exit(37))


class IdleRecoveryTests(unittest.TestCase):
    def setup_claim(self, caller):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.state = Path(temp.name).resolve() / "state"
        self.project = str(self.state.parent / "project")
        self.db = self.reopen()
        contract = ObjectiveContract(
            objective_id="goal", workspace=self.project, objective="Build",
            deliverables=("Package",), criteria=("Install",), authority=("Local",),
            max_assignments=2, max_agents=1, max_units=8, max_seconds=600)
        self.db.register(contract, caller=contract.owner)
        self.run = Run("run", "goal", 1, "assignment", caller, self.project, "task")
        self.db.create_run(self.run)
        self.db.create_run(replace(self.run, run_id="replacement", assignment_id="second"))
        self.create = Action("create", "run", caller, "create_session", "ref")
        self.launch = Action("launch", "run", caller, "launch", "ref", "thread", units=4)
        self.next = replace(self.launch, action_id="next", run_id="replacement")
        self.sent = []

    def reopen(self):
        return ExecutionLedger(self.state, self.project)

    def send(self, action, **kwargs):
        self.db.queue(action)
        return self.db.dispatch(action, authorise=_allow, send=self.sent.append, **kwargs)

    def idle(self, snapshot, verify=_allow):
        return self.db.observe_idle("run", thread="thread", expected=snapshot, verify_idle=verify)

    def abandon(self, snapshot, verify=_allow):
        return self.db.abandon_unbound_session("run", expected=snapshot, verify_abandoned=verify)

    def test_idle_preserves_attempt_and_allows_only_new_work(self):
        for caller in ("chat", "agents"):
            for phase in ("ready", "starting", "running"):
                with self.subTest(caller=caller, phase=phase):
                    self.setup_claim(caller)
                    original = self.create if phase == "ready" else self.launch
                    self.send(original)
                    if phase != "starting":
                        self.db.receipt(original, thread="thread", turn="turn" if phase == "running" else "")
                    before = self.db.status(original.action_id)
                    snapshot = self.reopen().expected_claim("run")
                    self.assertEqual(snapshot.phase, phase)
                    with self.assertRaises(Restricted):
                        self.send(self.next)
                    with self.assertRaises(Restricted):
                        self.idle(snapshot, lambda _: 1)
                    self.assertEqual(self.idle(snapshot), replace(snapshot, phase="idle-unattributed"))
                    self.db = self.reopen()
                    self.assertEqual(self.db.status(original.action_id), before)
                    self.assertEqual(self.send(original), before)
                    if phase == "starting":
                        with self.assertRaises(Conflict):
                            self.db.receipt(original, thread="thread", turn="late")
                    if phase == "running":
                        with self.assertRaises(Conflict):
                            self.db.finish("run", thread="thread", turn="turn", outcome="completed")
                        for kind in ("checkpoint", "steer", "stop"):
                            with self.assertRaises(Restricted):
                                self.send(Action(kind, "run", caller, kind, "in", "thread", "turn"))
                    self.send(self.next)
                    self.assertEqual(self.sent, [original, self.next])
                    self.assertEqual(self.db.usage("goal")["units"], original.units + self.next.units)
                    self.assertEqual(self.reopen().get_run("replacement").phase, "starting")

    def test_unbound_session_can_only_retire_with_fenced_callback(self):
        for caller in ("chat", "agents"):
            with self.subTest(caller=caller):
                self.setup_claim(caller)
                self.send(self.create)
                snapshot = self.reopen().expected_claim("run")
                with self.assertRaises(Restricted):
                    self.idle(snapshot)
                with self.assertRaises(Restricted):
                    self.abandon(snapshot, lambda _: False)
                with self.assertRaises(Restricted):
                    self.send(self.next)
                self.assertEqual(self.abandon(snapshot).phase, "abandoned-unbound")
                self.db = self.reopen()
                self.assertEqual(self.send(self.create).state, "uncertain")
                with self.assertRaises(Conflict):
                    self.db.receipt(self.create, thread="late", turn="")
                with self.assertRaises(Restricted):
                    self.send(self.launch)
                self.send(self.next)
                self.assertEqual(self.sent, [self.create, self.next])

    def test_stale_or_foreign_observation_cannot_release_a_live_claim(self):
        self.setup_claim("chat")
        self.send(self.launch)
        previous = self.db.expected_claim("run")
        other = self.db.get_run("replacement")
        self.db.receipt(self.launch, thread="thread", turn="turn")
        live = self.db.expected_claim("run")
        verify = Mock(return_value=True)
        for invalid in (previous, other, replace(live, thread="wrong"), replace(live, turn="wrong")):
            with self.assertRaises(Restricted):
                self.idle(invalid, verify)
        with self.assertRaises(Restricted):
            self.abandon(live, verify)
        with self.assertRaises(Restricted):
            self.db.observe_idle("run", thread="wrong", expected=live, verify_idle=verify)
        verify.assert_not_called()
        with self.assertRaises(Restricted):
            self.send(self.next)
        self.assertEqual(self.reopen().get_run("run"), live)

    def test_no_release_while_a_sender_may_still_dispatch(self):
        for unbound in (False, True):
            with self.subTest(unbound=unbound):
                self.setup_claim("agents")
                action = self.create if unbound else self.launch
                self.db.queue(action)
                def held(_):
                    observer = self.reopen()
                    with self.assertRaises(Restricted):
                        observer.expected_claim("run")
                    with self.assertRaises(Restricted):
                        (self.abandon if unbound else self.idle)(observer.get_run("run"))
                self.db.dispatch(action, authorise=_allow, send=held)
                self.assertEqual(self.reopen().expected_claim("run").phase, "starting")

    def test_process_death_releases_send_fence_but_never_retries(self):
        for unbound in (False, True):
            with self.subTest(unbound=unbound):
                self.setup_claim("chat")
                action = self.create if unbound else self.launch
                self.db.queue(action)
                child = multiprocessing.get_context("spawn").Process(
                    target=_reserve_and_exit, args=(self.state, self.project, action))
                child.start()
                child.join(10)
                if child.is_alive():
                    child.terminate()
                    child.join()
                self.assertEqual(child.exitcode, 37)
                self.db = self.reopen()
                snapshot = self.db.expected_claim("run")
                (self.abandon if unbound else self.idle)(snapshot)
                self.assertEqual(self.send(action).last_event, "reserved")
                self.assertEqual(self.sent, [])

    def test_historical_release_must_match_original_reservation_kind(self):
        for unbound in (False, True):
            with self.subTest(unbound=unbound):
                self.setup_claim("agents")
                self.send(self.create if unbound else self.launch)
                result = (self.abandon if unbound else self.idle)(self.db.expected_claim("run"))
                invalid = "idle-unattributed" if unbound else "abandoned-unbound"
                with closing(sqlite3.connect(self.db._store.path)) as db:
                    db.execute("UPDATE runs SET phase=? WHERE id='run'", (invalid,))
                    db.execute("UPDATE changes SET event=? WHERE event=?", (invalid, result.phase))
                    db.commit()
                with self.assertRaises(InconsistentLedger):
                    self.reopen()

    def _reply(self, caller):
        self.setup_claim(caller)
        self.send(self.launch)
        self.db.receipt(self.launch, thread="thread", turn="turn")
        self.sent.clear()
        return Action("old", "run", caller, "reply", "revision-a", "thread", "turn",
                      str(uuid4()), 0, "accept")

    def test_retired_reply_status_keeps_the_last_event_after_reopen(self):
        for caller in ("chat", "agents"):
            for event in ("withheld", "withdrawn", "superseded"):
                with self.subTest(caller=caller, event=event):
                    old = self._reply(caller)
                    self.db.queue(old)
                    if event == "withheld":
                        self.db.withhold_queued_reply(old, connection=old.connection)
                    elif event == "withdrawn":
                        self.db.dispatch(old, authorise=_allow, connection=old.connection,
                                         send=lambda _: WITHDRAW_REPLY)
                    # The replacement is now the newest event on this request.
                    new = replace(old, action_id="new", input_ref="revision-b", decision="decline")
                    self.send(new, connection=new.connection)
                    history = self.db.changes_since()
                    for db in (self.db, self.reopen()):
                        status = db.status(old.action_id)
                        self.assertEqual((status.state, status.last_event), ("superseded", event))
                        self.assertEqual(db.status(new.action_id).last_event, "dispatched")
                        self.assertEqual(db.changes_since(), history)
                    self.assertEqual(self.sent, [new])

    def test_preflight_withholding_requires_exact_queued_identity(self):
        for caller in ("chat", "agents"):
            with self.subTest(caller=caller):
                old = self._reply(caller)
                token = old.connection
                self.db.queue(old)
                before = self.db.changes_since()
                with self.assertRaises(Restricted):
                    self.db.withhold_queued_reply(self.launch, connection=token)
                with self.assertRaises(Restricted):
                    self.db.withhold_queued_reply(old, connection=str(uuid4()))
                for delta in (dict(input_ref="other"), dict(caller="wrong"), dict(turn="other"),
                              dict(request_id="0"), dict(thread="foreign"), dict(decision="cancel")):
                    with self.assertRaises(Conflict):
                        self.db.withhold_queued_reply(replace(old, **delta), connection=token)
                self.assertEqual(self.db.changes_since(), before)
                retired = self.reopen().withhold_queued_reply(old, connection=token)
                self.assertEqual(retired.state, "superseded")
                self.assertEqual(self.send(old, connection=token), retired)
                self.assertEqual(self.sent, [])
                fresh = replace(old, action_id="new", input_ref="new")
                self.db.queue(fresh)
                self.assertEqual(self.db.withhold_queued_reply(old, connection=token), retired)
                self.assertEqual(self.send(fresh, connection=token).state, "uncertain")
                self.assertEqual(self.reopen().withhold_queued_reply(fresh, connection=token).last_event,
                                 "dispatched")
                self.assertEqual(self.sent, [fresh])

    def test_withheld_reply_cannot_transfer_its_request_to_another_execution(self):
        old = self._reply("chat")
        self.db.queue(old)
        self.db.withhold_queued_reply(old, connection=old.connection)
        self.db.finish("run", thread="thread", turn="turn", outcome="completed")
        self.send(self.next)
        self.db.receipt(self.next, thread="thread", turn="newer")
        new = replace(old, action_id="replacement", run_id="replacement", turn="newer")
        with self.assertRaises(Conflict):
            self.reopen().queue(new)
        # A textual ID and the original integer ID remain independent.
        self.send(replace(new, request_id="0"), connection=old.connection)
        self.assertEqual(self.reopen().status("replacement").state, "uncertain")

    def test_replay_rejects_fabricated_preflight_release(self):
        for mutation in ("launch", "reserved", "dispatched"):
            with self.subTest(mutation=mutation):
                old = self._reply("chat")
                if mutation == "launch":
                    self.db.finish("run", thread="thread", turn="turn", outcome="completed")
                    self.db.queue(self.next)
                    action = self.next
                else:
                    self.send(old, connection=old.connection)
                    action = old
                with closing(sqlite3.connect(self.db._store.path)) as db:
                    db.execute("UPDATE actions SET state='superseded' WHERE id=?", (action.action_id,))
                    if mutation == "reserved":
                        db.execute("UPDATE changes SET event='withheld' WHERE action=? AND event='dispatched'",
                                   (action.action_id,))
                    else:
                        db.execute("""INSERT INTO changes(observed,objective,version,actor,event,run,action)
                                   SELECT observed,objective,version,actor,'withheld',run,action
                                   FROM changes WHERE action=? AND event='queued'""", (action.action_id,))
                    db.commit()
                with self.assertRaises(InconsistentLedger):
                    self.reopen()

    def test_only_the_original_sender_can_withdraw_and_re_evaluate(self):
        for caller in ("chat", "agents"):
            for decision in ("decline", "accept"):
                with self.subTest(caller=caller, decision=decision):
                    old = self._reply(caller)
                    self.db.queue(old)
                    outcome = self.db.dispatch(old, authorise=_allow, connection=old.connection,
                                               send=lambda _: WITHDRAW_REPLY)
                    self.assertEqual(outcome.state, "superseded")
                    self.db = self.reopen()
                    self.assertEqual(self.db.changes_since()[-1]["event"], "withdrawn")
                    self.assertEqual(self.send(old, connection=old.connection), outcome)
                    new = replace(old, action_id="new", input_ref="revision-b", decision=decision)
                    self.send(new, connection=new.connection)
                    with self.assertRaises(Conflict):
                        self.db.receipt(old, thread="thread", turn="turn")
                    self.assertEqual(self.reopen().status("new").state, "uncertain")
                    self.assertEqual(self.sent, [new])

    def test_no_withdrawal_after_an_attempt_or_on_duplicate_dispatch(self):
        for edge in ("dispatched", "uncertain", "confirmed", "rejected"):
            with self.subTest(edge=edge):
                old = self._reply("agents")
                self.db.queue(old)
                def attempted(action):
                    self.sent.append(action)
                    if edge == "uncertain":
                        raise TimeoutError
                    return False  # Ordinary transport returns carry no proof of non-delivery.
                try:
                    self.db.dispatch(old, authorise=_allow, connection=old.connection, send=attempted)
                except TimeoutError:
                    self.assertEqual(edge, "uncertain")
                if edge == "confirmed":
                    self.db.receipt(old, thread="thread", turn="turn")
                if edge == "rejected":
                    self.db.reject(old)
                callback = Mock(return_value=WITHDRAW_REPLY)
                self.reopen().dispatch(old, authorise=_allow, connection=old.connection, send=callback)
                callback.assert_not_called()
                with self.assertRaises(Conflict):
                    self.db.queue(replace(old, action_id="new", decision="decline"))
                self.assertEqual(self.db.status("old").last_event, edge)
                self.assertEqual(self.sent, [old])

    def test_late_withdrawal_cannot_override_a_receipt(self):
        old = self._reply("chat")
        self.db.queue(old)
        def send(action):
            self.reopen().receipt(action, thread="thread", turn="turn")
            return WITHDRAW_REPLY
        with self.assertRaises(Conflict):
            self.db.dispatch(old, authorise=_allow, connection=old.connection, send=send)
        self.assertEqual(self.reopen().status("old").state, "confirmed")
        with self.assertRaises(Conflict):
            self.db.queue(replace(old, action_id="late", decision="decline"))

    def test_withdrawal_never_frees_a_launch_or_a_sent_reply(self):
        for kind in ("launch", "reply"):
            with self.subTest(kind=kind):
                if kind == "launch":
                    self.setup_claim("chat")
                    action = self.launch
                    self.db.queue(action)
                    result = self.db.dispatch(action, authorise=_allow, send=lambda _: WITHDRAW_REPLY)
                    self.assertEqual(result.last_event, "dispatched")
                else:
                    action = self._reply("chat")
                    self.send(action, connection=action.connection)
                with closing(sqlite3.connect(self.db._store.path)) as db:
                    db.execute("UPDATE actions SET state='superseded' WHERE id=?", (action.action_id,))
                    if kind == "launch":
                        db.execute("UPDATE changes SET event='withdrawn' WHERE action=? AND event='dispatched'",
                                   (action.action_id,))
                    else:
                        db.execute("""INSERT INTO changes(observed,objective,version,actor,event,run,action)
                                   SELECT observed,objective,version,actor,'withdrawn',run,action
                                   FROM changes WHERE action=? AND event='dispatched'""", (action.action_id,))
                    db.commit()
                with self.assertRaises(InconsistentLedger):
                    self.reopen()

    def _workflow(self, caller="chat"):
        self.setup_claim(caller)
        original = self.launch
        if caller == "agents":
            delegated = replace(self.run, run_id="delegated", assignment_id="delegated",
                                worktree=self.project + "-tree")
            # The helper has already allocated both slots. Use a separate
            # project ledger to exercise a genuine non-origin worktree.
            self.state = self.state.parent / "delegated"
            contract = self.db.contract("goal")
            self.db = self.reopen()
            self.db.register(contract, caller=contract.owner)
            self.db.create_run(delegated)
            self.run = delegated
            original = replace(original, run_id=delegated.run_id)
        self.send(original)
        self.db.receipt(original, thread="thread", turn="turn")
        self.sent.clear()
        self.store = WorkflowStore(self.state.parent / "workflows", self.project)
        self.board = self.store.load()
        self.entry = dict(id="saved", created="", title="Report", text="Private result",
                          task="task", thread="thread", turn="turn")
        if caller == "agents":
            self.entry["workspace"] = self.run.worktree

    def save_entries(self, *entries):
        self.board["checkpoints"] = list(entries)
        self.store.save(self.board)

    def test_checkpoint_readback_has_no_synthetic_transport_or_store_writes(self):
        for caller in ("chat", "agents"):
            with self.subTest(caller=caller):
                self._workflow(caller)
                rid = self.run.run_id
                with self.assertRaises(Restricted):
                    self.db.observe_checkpoint(rid, self.store)
                self.db.finish(rid, thread="thread", turn="turn", outcome="completed")
                before = self.db.changes_since()
                self.assertIsNone(self.db.observe_checkpoint(rid, self.store))
                self.assertEqual(self.db.changes_since(), before)
                self.save_entries(self.entry)
                initial = self.store.read()
                status = self.db.observe_checkpoint(rid, self.store)
                self.assertEqual((status.state, status.last_event), ("confirmed", "observed"))
                self.assertEqual((status.action.action_id, status.action.input_ref),
                                 ("observed-" + rid, "saved"))
                self.db = self.reopen()
                self.assertEqual(self.db.observe_checkpoint(rid, self.store), status)
                self.assertEqual(self.db.status(status.action.action_id), status)
                self.assertEqual(self.send(status.action), status)
                with self.assertRaises(Conflict):
                    self.send(replace(status.action, action_id="second-attempt"))
                self.assertEqual(self.sent, [])
                self.assertEqual(self.store.read(), initial)
                self.assertEqual([row["event"] for row in self.db.changes_since(len(before))], ["observed"])
                self.assertNotIn("Private result", repr(self.db.changes_since()))
                self.save_entries()
                self.assertIsNone(self.db.observe_checkpoint(rid, self.store))
                self.assertEqual(self.db.status(status.action.action_id), status)
                self.save_entries(dict(self.entry, id="changed"))
                with self.assertRaises(Conflict):
                    self.db.observe_checkpoint(rid, self.store)

    def test_checkpoint_reuses_existing_action_and_never_duplicates_delivery(self):
        for state in ("queued", "uncertain", "confirmed", "rejected"):
            with self.subTest(state=state):
                self._workflow()
                self.db.finish("run", thread="thread", turn="turn", outcome="interrupted")
                action = Action("prior", "run", "chat", "checkpoint", "saved", "thread", "turn")
                self.db.queue(action)
                if state != "queued":
                    self.send(action)
                self.save_entries(self.entry)
                if state == "rejected":
                    self.db.reject(action)
                    with self.assertRaises(Conflict):
                        self.db.observe_checkpoint("run", self.store)
                    continue
                if state == "confirmed":
                    self.db.reconcile_checkpoint(action, self.store)
                status = self.db.observe_checkpoint("run", self.store)
                self.assertEqual(status.action, action)
                self.assertEqual(status.state, "confirmed")
                self.assertEqual(status.last_event, "observed" if state == "queued" else "confirmed")
                self.db = self.reopen()
                self.assertEqual(self.send(action), status)
                self.assertEqual(self.sent, [] if state == "queued" else [action])

    def test_checkpoint_rejects_malformed_or_foreign_evidence(self):
        self._workflow("agents")
        self.db.finish("delegated", thread="thread", turn="turn", outcome="failed")
        before = self.db.changes_since()
        wrong = WorkflowStore(self.store.directory, self.run.worktree)
        with self.assertRaises(Conflict):
            self.db.observe_checkpoint("delegated", wrong)
        for key in ("thread", "task", "turn"):
            self.save_entries(dict(self.entry, **{key: "other"}))
            self.assertIsNone(self.db.observe_checkpoint("delegated", self.store))
        self.save_entries(self.entry, dict(self.entry, id="duplicate"))
        with self.assertRaises(Conflict):
            self.db.observe_checkpoint("delegated", self.store)
        self.save_entries(dict(self.entry, workspace=self.project))
        with self.assertRaises(Conflict):
            self.db.observe_checkpoint("delegated", self.store)
        self.assertEqual(self.db.changes_since(), before)

    def test_observation_event_requires_a_terminal_execution(self):
        self._workflow()
        self.db.finish("run", thread="thread", turn="turn", outcome="completed")
        self.save_entries(self.entry)
        self.db.observe_checkpoint("run", self.store)
        with closing(sqlite3.connect(self.db._store.path)) as db:
            db.execute("DELETE FROM changes WHERE event='completed'")
            db.execute("UPDATE changes SET seq=seq-1 WHERE event='observed'")
            db.execute("UPDATE runs SET phase='running' WHERE id='run'")
            db.commit()
        with self.assertRaises(InconsistentLedger):
            self.reopen()

    def test_pending_checkpoints_exclude_open_unlinked_or_confirmed_runs(self):
        self._workflow()
        self.assertEqual(self.db.pending_checkpoints(), ())
        first = self.db.finish("run", thread="thread", turn="turn", outcome="failed")
        self.assertEqual(self.db.pending_checkpoints(), (first,))
        action = Action("prior", "run", "chat", "checkpoint", "saved", "thread", "turn")
        self.send(action)
        self.assertEqual(self.reopen().pending_checkpoints(), (first,))
        self.send(self.next)
        self.db.receipt(self.next, thread="thread", turn="second")
        second = self.db.finish("replacement", thread="thread", turn="second", outcome="completed")
        self.assertEqual(self.db.pending_checkpoints(), (first, second))
        other = replace(self.db.contract("goal"), objective_id="other")
        self.db.register(other, caller=other.owner)
        self.db.create_run(replace(self.run, run_id="legacy", objective_id="other",
                                   assignment_id="legacy", task_id=""))
        unlinked = replace(self.launch, run_id="legacy", action_id="legacy")
        self.send(unlinked)
        self.db.receipt(unlinked, thread="thread", turn="third")
        self.db.finish("legacy", thread="thread", turn="third", outcome="completed")
        self.save_entries(self.entry, dict(self.entry, id="saved-2", turn="second"))
        self.db.observe_checkpoint("run", self.store)
        self.assertEqual(self.reopen().pending_checkpoints(), (second,))
        self.db.observe_checkpoint("replacement", self.store)
        self.assertEqual(self.reopen().pending_checkpoints(), ())
