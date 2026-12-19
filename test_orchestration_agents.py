"""Phase 4.2 controller races. Gate the final hop without running a live model."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, call, patch

import event_replay
import event_trace
from worktree_model import Worktree


class AgentDispatchTests(unittest.TestCase):

    def setUp(self):
        with patch.object(sys, "path", [str(Path(__file__).parent / "packaging"), *sys.path]):
            import check_recovery
            import check_approvals
        self.fixture, self.approvals = check_recovery, check_approvals
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.owner, self.job = check_recovery.setup(self.root, True, False)
        import agent_pool_ui
        self.api = agent_pool_ui.orchestration
        self.owner.preferences = dict(agent_limit=2)
        self.pool = self.owner.agents
        self.pool.confirm = lambda title, body, apply, *args, **kwargs: apply()
        self.pool.final_snapshot = lambda job, turn: self.pool.finalizing.discard(job.data["id"])
        self.trace = event_trace.start(self.owner)

    def test_capacity_rechecked_for_provisional_agent(self):
        tree = Worktree(str(self.root / "second"), "1" * 40, "second")
        with patch.object(self.api, "rpc") as rpc:
            self.pool.launch(str(self.root), tree, "Separate", "Reviewer", "read-only",
                             "never", None, "Test", {})
        (_, job, method, _, _, failed), options = rpc.call_args
        self.assertEqual(method, "thread/start")
        self.assertTrue(options["current"]())
        self.owner.preferences["agent_limit"] = 1
        self.assertFalse(options["current"]())
        failed("rpc")
        self.owner.rpc.request.assert_not_called()
        self.assertEqual(job.data["status"], "not-started")
        self.assertTrue(self.pool.controls(self.job).can_stop)

    def test_pending_stop_keeps_ticket_free_until_transport(self):
        with patch.object(self.api, "rpc") as rpc:
            self.pool.stop_dialog()
            self.pool.stop_dialog()
        self.assertEqual(rpc.call_count, 1)
        (_, job, method, params, done, failed), options = rpc.call_args
        self.assertIsNone(job.evidence.interrupt)
        self.assertTrue(options["current"]())
        self.owner.rpc.request.return_value = 530
        options["request"](method, params, done, failed)
        self.owner.rpc.request.assert_called_once_with("turn/interrupt", {
            "threadId": self.fixture.THREAD, "turnId": self.fixture.TURN})
        self.assertIsNotNone(job.evidence.interrupt)
        self.fixture.deliver(self.owner, dict(id=530, error={"message": "rejected"}))
        self.assertIsNone(job.evidence.interrupt)
        self.assertTrue(self.pool.can_recheck(job))
        event_replay.replay(self.trace.snapshot())

    def test_completion_before_stop_send_is_final(self):
        with patch.object(self.api, "rpc") as rpc:
            self.pool.stop_dialog()
        self.fixture.deliver(self.owner, dict(method="turn/completed", params=dict(
            threadId=self.fixture.THREAD, turn=dict(id=self.fixture.TURN, status="completed", items=[]))))
        self.assertFalse(rpc.call_args.kwargs["current"]())
        rpc.call_args.args[-1]("rpc")
        self.assertEqual(self.job.data["status"], "completed")
        self.assertIsNone(self.job.evidence.interrupt)
        self.owner.rpc.request.assert_not_called()
        event_replay.replay(self.trace.snapshot())

    def test_pending_steer_cannot_cross_a_new_request(self):
        with patch.object(self.api, "rpc") as rpc, patch("agent_pool_ui.Gtk.Entry") as entry:
            entry.return_value.get_text.return_value = "Guidance"
            self.pool.steer_dialog()
        self.assertTrue(rpc.call_args.kwargs["current"]())
        self.approvals.queue(self.owner)
        self.assertFalse(rpc.call_args.kwargs["current"]())
        rpc.call_args.args[-1]("rpc")
        self.assertEqual(self.job.steer_draft, "Guidance")
        self.owner.rpc.request.assert_not_called()

    def test_revision_change_blocks_pending_accept_but_allows_new_decline(self):
        self.approvals.started(self.owner, "exact")
        self.approvals.queue(self.owner)
        enabled, _, click = self.approvals.snapshot(self.owner, self.job)
        self.assertTrue(enabled)
        with patch.object(self.api, "decision") as submit:
            click()
            current, apply = submit.call_args.args[-2:]
            self.assertTrue(current())
            self.approvals.started(self.owner, "command")
            self.assertFalse(current())
            self.assertFalse(apply())
            self.owner.rpc.respond.assert_not_called()
            self.pool.decide(self.job, 77, "decline")
            current, apply = submit.call_args.args[-2:]
            self.assertTrue(current())
            self.assertTrue(apply())
            self.assertFalse(current())
        self.assertEqual(self.owner.rpc.method_calls, [call.respond(77, {"decision": "decline"})])
        event_replay.replay(self.trace.snapshot())

    def test_disconnect_while_loading_run_ids_never_starts_resume(self):
        self.pool.disconnected()
        with patch.object(self.api, "lookup_pending") as lookup:
            self.pool.recheck()
        pending = lookup.call_args.args[2]
        self.pool.disconnected()
        self.owner.transport_generation += 1
        pending((self.fixture.TURN,))
        self.owner.rpc.request.assert_not_called()
        self.assertFalse(self.job.assignment_verified)

    def test_recovery_uses_older_owned_turn_and_withholds_replacement_authority(self):
        self.pool.disconnected()
        rows = [dict(id="new", status="inProgress", items=[])]+[
            dict(id="other"+str(i), status="completed", items=[]) for i in range(12)
        ]+[dict(id=self.fixture.TURN, status="interrupted", items=[])]
        def lookup(owner, thread, callback, *, job):
            callback((self.fixture.TURN,))
        with patch.object(self.api, "lookup_pending", lookup), patch.object(self.api, "observe_turn") as observed:
            self.fixture.lookup(self.owner, rows, True, job=self.job)
        self.assertEqual(observed.call_args_list, [
            call(self.owner, self.job, self.fixture.THREAD, self.fixture.TURN, "interrupted"),
            call(self.owner, self.job, self.fixture.THREAD, "new", "running")])
        self.assertTrue(self.job.execution.can_stop)
        self.assertFalse(self.job.assignment_verified)

    def test_limit_reduced_after_session_creation_retires_the_unsent_assignment(self):
        from workflow_model import record
        task = record(title="Task", notes="", thread="", status="To do")
        self.owner.workflow.mutate(lambda board: board["tasks"].append(task))
        tree = Worktree(str(self.root / "worker"), "1" * 40, "worker")
        with (patch.object(self.api, "rpc") as rpc,
              patch.object(self.api, "retire_session") as retired,
              patch("agent_pool_ui.worktrees.validate_target"),
              patch("agent_pool_ui.snapshot_workspace", return_value=None),
              patch("agent_pool_ui.threading.Thread") as worker,
              patch("agent_pool_ui.GLib.idle_add", side_effect=lambda fn: fn())):
            self.pool.launch(str(self.root), tree, "Separate", "Reviewer", "read-only",
                             "never", task, "Test", {})
            ready = rpc.call_args.args[4]
            ready(dict(thread=dict(id="second", cwd=tree.path, status=dict(type="idle")),
                       sandbox=dict(type="readOnly", networkAccess=False),
                       approvalPolicy="never", approvalsReviewer="user"))
            worker.call_args.kwargs["target"]()
            (_, job, method, _, _, failed), options = rpc.call_args
            self.assertEqual(method, "turn/start")
            self.assertTrue(options["current"]())
            self.assertEqual(self.owner.workflow.board["tasks"][0]["agent"], job.data["id"])
            self.owner.preferences["agent_limit"] = 1
            self.assertFalse(options["current"]())
            failed("rpc")
            self.assertEqual(self.owner.workflow.board["tasks"], [task])
            self.assertFalse(job.active)
            retired.assert_called_once_with(self.owner, job, "second")
        self.owner.rpc.request.assert_not_called()

    def test_recovery_of_empty_unconfirmed_launch_requires_fresh_idle_evidence(self):
        row = self.job.data
        row.update(turn="", assignment_turn="", status="unverified", submission="attempted")
        self.job.live = self.job.policy_verified = False
        def lookup(owner, thread, callback, *, job):
            callback(("",))
        with patch.object(self.api, "lookup_pending", lookup), patch.object(self.api, "observe_idle") as idle:
            self.fixture.lookup(self.owner, [], False, job=self.job)
            idle.assert_called_once_with(self.owner, self.job, self.fixture.THREAD)
        self.assertFalse(self.job.active)
        self.assertFalse(self.job.assignment_verified)
        self.owner.rpc.request.assert_not_called()

    def test_recover_session_created_before_registry_save_without_resubmission(self):
        row = self.job.data
        row.update(thread="", turn="", assignment_turn="", status="not-started",
                   runtime_status="unknown", submission="not-sent")
        self.job.live = self.job.policy_verified = False
        from agent_pool_model import AgentJob
        self.pool.jobs[row["id"]] = self.job = AgentJob(row)
        with patch.object(self.api, "recover_registry") as recover:
            self.pool._recover_registry(self.job)
        recover.call_args.args[-1](self.fixture.THREAD)
        self.assertEqual(row["thread"], self.fixture.THREAD)
        self.assertTrue(self.pool.can_recheck(self.job))
        self.pool.disconnected()
        self.assertTrue(self.pool.can_recheck(self.job))
        def lookup(owner, thread, callback, *, job):
            callback(("",))
        with patch.object(self.api, "lookup_pending", lookup), patch.object(self.api, "observe_idle") as idle:
            self.fixture.lookup(self.owner, [], False, job=self.job)
            idle.assert_called_once_with(self.owner, self.job, self.fixture.THREAD)
        self.assertFalse(self.job.active)
        self.assertEqual(row["status"], "not-started")
        self.owner.rpc.request.assert_not_called()

    def test_registry_recovery_does_not_adopt_changed_record(self):
        row = self.job.data
        row.update(thread="", turn="", assignment_turn="", status="not-started", submission="not-sent")
        self.job.live = self.job.policy_verified = False
        from agent_pool_model import AgentJob
        self.pool.jobs[row["id"]] = self.job = AgentJob(row)
        with patch.object(self.api, "recover_registry") as recover:
            self.pool._recover_registry(self.job)
        row.update(thread="newer")
        recover.call_args.args[-1](self.fixture.THREAD)
        self.assertEqual(row["thread"], "newer")
        self.assertEqual(row["status"], "not-started")
        self.assertFalse(self.job.assignment_verified)
        self.owner.rpc.request.assert_not_called()

    def test_disconnect_before_launch_retires_only_known_idle_session(self):
        self.job.data.update(turn="", assignment_turn="", status="starting",
                             runtime_status="idle", submission="not-sent")
        self.job.live = self.job.policy_verified = False
        with patch.object(self.api, "retire_session") as retired:
            self.pool.disconnected()
            retired.assert_called_once_with(self.owner, self.job, self.fixture.THREAD)
        self.assertEqual(self.job.data["status"], "not-started")
        self.owner.rpc.request.assert_not_called()

    def test_unacknowledged_launch_needs_idle_after_unattributed_live_completion(self):
        row = self.job.data
        row.update(turn="", assignment_turn="", status="unverified", submission="attempted")
        self.job.live = self.job.policy_verified = False
        def lookup(owner, thread, callback, *, job):
            callback(("",))
        turn = dict(id=self.fixture.TURN, status="inProgress", items=[])
        with patch.object(self.api, "lookup_pending", lookup), patch.object(self.api, "observe_idle") as idle:
            self.fixture.lookup(self.owner, [turn], True, job=self.job)
            self.assertTrue(self.job.execution.can_stop)
            self.assertFalse(self.job.assignment_verified)
            ended = dict(turn, status="interrupted")
            self.fixture.deliver(self.owner, dict(method="turn/completed", params=dict(
                threadId=self.fixture.THREAD, turn=ended)))
            self.assertTrue(self.pool.can_recheck(self.job))
            idle.assert_not_called()
            self.fixture.lookup(self.owner, [ended], False, job=self.job)
            idle.assert_called_once_with(self.owner, self.job, self.fixture.THREAD)
        self.assertFalse(self.job.active)
        self.assertFalse(self.job.assignment_verified)
        self.owner.rpc.request.assert_not_called()

    def test_queued_stop_blocks_new_and_already_queued_decisions(self):
        self.approvals.started(self.owner, "exact")
        self.approvals.queue(self.owner)
        enabled, _, click = self.approvals.snapshot(self.owner, self.job)
        self.assertTrue(enabled)
        with patch.object(self.api, "decision") as submit, patch.object(self.api, "rpc") as rpc:
            click()
            current, apply = submit.call_args.args[-2:]
            self.assertTrue(current())
            self.pool.stop_dialog()
            self.assertFalse(current())
            self.assertFalse(apply())
            self.assertFalse(self.pool.can_answer_questions(77))
            self.pool.decide(self.job, 77, "decline")
            submit.assert_called_once()
            rpc.call_args.args[-1]("rpc")
            self.assertTrue(self.pool.can_answer_questions(77))
        self.owner.rpc.respond.assert_not_called()

    def test_edited_answer_cannot_send_the_queued_value(self):
        from interaction import QUESTION_METHOD
        params = dict(self.approvals.SCOPE, itemId="item", questions=[dict(id="field", question="Value?")])
        self.fixture.deliver(self.owner, dict(method=QUESTION_METHOD, id=77, params=params))
        card = Mock(job_id=self.job.data["id"])
        self.pool.request_widgets[77] = card
        card.values.return_value = {"field": "first"}
        self.owner.orchestration = object()
        with patch.object(self.api, "decision") as submit:
            self.pool.answer_questions(77, card.values(), card=card)
            current, apply = submit.call_args.args[-2:]
            self.assertTrue(current())
            card.values.return_value["field"] = "second"
            self.assertFalse(current())
            self.assertFalse(apply())
            self.owner.rpc.respond.assert_not_called()
            self.pool.answer_questions(77, card.values(), card=card)
            self.assertTrue(submit.call_args.args[-1]())
        self.owner.rpc.respond.assert_called_once_with(77, {"answers": {"field": {"answers": ["second"]}}})


class WorktreeDispatchTests(unittest.TestCase):
    """D34 and D35. Hold a UI callback while Git changes a target or peer."""

    def exercise(self, method, hop, change, *, prefix=""):
        from queue import Queue
        import subprocess
        from threading import get_ident
        import desktop_orchestration
        import worktree_model
        from workflow_model import record
        with patch.object(sys, "path", [str(Path(__file__).parent / "packaging"), *sys.path]):
            import check_recovery

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            project, path = root / "project", root / "checkouts" / "worktree"
            path.parent.mkdir()
            project.mkdir()

            def git(cwd, *args):
                subprocess.run(["git", "-C", str(cwd), "-c", "user.name=Test",
                                "-c", "user.email=test@example.invalid", "-c", "commit.gpgSign=false",
                                "-c", "core.hooksPath=/dev/null", *args], check=True)

            git(project, "init", "-q", "-b", "main")
            git(project, "commit", "-qm", "Fixture", "--allow-empty")
            branch = f"{prefix}/review" if prefix else "review"
            git(project, "worktree", "add", "-q", "-b", branch, str(path))
            if prefix:
                peer = root / "peer"
                git(project, "worktree", "add", "-q", "-b", f"{prefix}/peer", str(peer))
                git(project, "pack-refs", "--all", "--prune")
                refs = project / ".git" / "refs" / "heads" / prefix
                self.assertFalse(refs.exists())
            elif hop == 2 and change == "commit":
                git(project, "pack-refs", "--all")
            tree = worktree_model.validate_target(project, str(path), writable=True)
            owner, _ = check_recovery.setup(project, True, False)
            owner.preferences = {"agent_limit": 2}
            owner.rpc.request.side_effect = [41, 42]
            task = record(title="Review", notes="", thread="", status="To do")
            self.assertTrue(owner.workflow.mutate(lambda b: b["tasks"].append(task)))
            pool = owner.agents
            ui, worker_ids = Queue(), set()
            bridge = owner.orchestration = desktop_orchestration.DesktopOrchestration(
                root / "state", ui.put, owner.set_status)
            validate = worktree_model.validate_target
            veto = change not in ("", "unrelated", "peer")

            def validate_off_ui(*args, **kwargs):
                worker_ids.add(get_ident())
                return validate(*args, **kwargs)

            def change_target(change):
                if change in ("lock", "lock-unlock"):
                    git(project, "worktree", "lock", str(path))
                    if change == "lock-unlock":
                        git(project, "worktree", "unlock", str(path))
                elif change == "unrelated":
                    git(project, "branch", "other")
                elif change == "move-parent":
                    # The approved directory's own inode stays in place under
                    # its original parent, but its absolute path is now wrong.
                    path.parent.rename(root / "moved")
                    path.mkdir(parents=True)
                elif change == "detach":
                    git(path, "switch", "-q", "--detach")
                elif prefix:
                    # A peer commit recreates a shared directory, but leaves
                    # the reviewed branch packed. The branch itself can still
                    # change in the same interval before the next UI check.
                    if change in ("peer", "peer-then-target"):
                        git(peer, "commit", "-qm", "Peer", "--allow-empty")
                        self.assertTrue((refs / "peer").is_file())
                        self.assertFalse((refs / "review").exists())
                    if change in ("target", "peer-then-target"):
                        git(path, "commit", "-qm", "Target", "--allow-empty")
                        self.assertTrue((refs / "review").is_file())
                elif change == "commit":
                    git(path, "commit", "-qm", "Moved", "--allow-empty")
                if change not in ("", "unrelated", "peer", "lock-unlock"):
                    with self.assertRaises(ValueError):
                        validate(project, str(path), tree, writable=True)
                else:
                    self.assertEqual(validate(project, str(path), tree, writable=True), tree)

            def drain(until, pause=False):
                # Preflight and transport are separate UI waits. Recreating
                # a shared prefix at transport needs a fresh check before send.
                seen = 0
                while not until():
                    callback = ui.get(timeout=5)
                    if pause and callback.__name__ == "invoke":
                        seen += 1
                        if seen == hop:
                            change_target("peer" if change == "late-target" else change)
                        elif seen == 3 and change == "late-target":
                            change_target("target")
                    callback()
                if pause:
                    recheck = hop == 2 and change in ("peer", "late-target")
                    self.assertGreaterEqual(seen, 3 if recheck else hop)

            try:
                with (patch("agent_pool_ui.GLib.idle_add", new=ui.put),
                      patch.object(worktree_model, "validate_target", new=validate_off_ui)):
                    pool.launch(str(project), tree, "Review", "Reviewer", "workspace-write",
                                "on-request", task, "Synthetic", {})
                    job = pool.selected()
                    request = owner.rpc.request
                    drain(lambda: request.called or not job.active, method == "thread/start")
                    if request.called:
                        check_recovery.deliver(owner, dict(id=41, result=dict(
                            thread=dict(id="second", cwd=tree.path, status=dict(type="idle")),
                            sandbox=dict(type="workspaceWrite", networkAccess=False, writableRoots=[tree.path]),
                            approvalPolicy="on-request", approvalsReviewer="user")))
                        drain(lambda: request.call_count > 1 or not job.active, method == "turn/start")
                    if request.call_count > 1:
                        check_recovery.deliver(owner, dict(id=42, result=dict(threadId="second",
                            turn=dict(id="u", status="inProgress", items=[]))))
                        drain(lambda: job.assignment_verified or not job.active)
                    saved = []
                    bridge.api.list_runs(str(project), done=saved.append, failed=saved.append)
                    drain(lambda: saved)
                methods = [args.args[0] for args in request.call_args_list]
                self.assertTrue(worker_ids)
                self.assertNotIn(get_ident(), worker_ids)
                execution, = saved[0]
                if veto:
                    self.assertEqual(methods, [] if method == "thread/start" else ["thread/start"])
                    self.assertIn(execution.phase, ("created", "retired", "rejected"))
                    self.assertFalse(job.active)
                    self.assertEqual(owner.workflow.store.load()["tasks"], [task])
                else:
                    self.assertEqual(methods, ["thread/start", "turn/start"])
                    self.assertEqual(request.call_args.args[1]["sandboxPolicy"]["type"], "workspaceWrite")
                    self.assertEqual((execution.phase, execution.thread, execution.turn), ("running", "second", "u"))
            finally:
                bridge.close()
                bridge.api.close(wait=True)

    def test_worktree_changes_during_writable_launch(self):
        for method in ("thread/start", "turn/start"):
            for hop in (1, 2):
                extra = ("unrelated", "move-parent") if hop == 2 else ()
                for change in ("", "lock", "lock-unlock", "detach", "commit", *extra):
                    with self.subTest(method=method, hop=hop, change=change):
                        self.exercise(method, hop, change)

    def test_packed_branch_ownership_during_writable_launch(self):
        for method in ("thread/start", "turn/start"):
            for hop in (1, 2):
                for prefix in ("codex", "codex/team"):
                    extra = ("late-target",) if hop == 2 else ()
                    for change in ("peer", "target", "peer-then-target", *extra):
                        with self.subTest(method=method, hop=hop, prefix=prefix, change=change):
                            self.exercise(method, hop, change, prefix=prefix)
