"""Chat callbacks, real private ledger and worker. All transport is simulated."""
from pathlib import Path
import queue
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch


class ChatOrchestration(unittest.TestCase):
    def setUp(self):
        import event_trace
        from desktop_orchestration import DesktopOrchestration
        with patch.object(sys, "path", [str(Path(__file__).resolve().parent / "packaging"), *sys.path]):
            import check_approvals as fixture
        self.f = fixture
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        project = root / "project"
        project.mkdir()
        self.win = w = fixture.setup(project, False, False)[0]
        w.workflow.directory = project / "workflow"
        w.session.select(fixture.THREAD)
        w.agent_activity = None
        w.pending = {}
        w.prompt_text = Mock(return_value="private prompt")
        w.catalog = {}
        w.attachments = w.selected_skills = ()
        w.integrations.validated_skills.return_value = ()
        w.local_user_messages = {}
        w.selection_options = dict
        w.permission_selection = Mock(return_value=("read-only", "on-request"))
        w.prepare_agent_submission = lambda display, raw, submit: submit()
        for attr in ("refresh_git", "refresh_sessions", "final_activity_snapshot", "file_explorer",
                     "clear_sent_draft", "clear_notice"):
            setattr(w, attr, Mock())
        self.calls = []
        def send(method, params):
            self.calls.append((method, params))
            return len(self.calls)
        w.rpc.request.side_effect = send
        self.ui = queue.Queue()
        self.private = root / "private"
        w.orchestration = DesktopOrchestration(self.private, self.ui.put, w.set_status)
        self.addCleanup(w.cancel_pending)
        self.addCleanup(self.close, w.orchestration)
        self.trace = event_trace.start(w)

    def close(self, bridge):
        bridge.close()
        bridge.api.close(wait=True)

    def until(self, ready):
        for _ in range(64):
            if ready():
                return
            try:
                callback = self.ui.get(timeout=3)
            except queue.Empty:
                break
            callback()
        self.fail((self.calls, self.win.set_status.call_args_list))

    def runs(self):
        got = []
        self.win.orchestration.api.list_runs(str(self.win.project), done=got.append, failed=self.fail)
        self.until(lambda: got)
        return got[0]

    def launch(self):
        w = self.win
        w.send_prompt()
        self.assertFalse(self.calls)
        self.until(lambda: self.calls)
        self.assertEqual(self.calls[-1][0], "turn/start")
        turn = dict(id=self.f.TURN, status="inProgress", itemsView="full", items=[])
        self.f.deliver(w, dict(id=1, result=dict(turn=turn)))
        self.assertEqual(self.runs()[0].phase, "running")
        self.assertEqual(w.turn_id, self.f.TURN)
        return w

    def verify(self):
        from event_replay import replay
        replay(self.trace.snapshot())

    def test_draft_change_before_dispatch_preserves_prompt(self):
        w = self.win
        w.send_prompt()
        w.prompt_text.return_value = "edited prompt"
        self.until(lambda: w.pending_submission is None)
        self.assertFalse(self.calls)
        w.clear_sent_draft.assert_not_called()

    def test_permission_change_at_dispatch_blocks_launch(self):
        w = self.win
        w.send_prompt()
        self.ui.get(timeout=3)()  # preflight
        w.permission_selection.return_value = ("workspace-write", "on-request")
        self.until(lambda: w.pending_submission is None)
        self.assertFalse(self.calls)
        w.clear_sent_draft.assert_not_called()

    def test_commit_steer_and_exact_stop(self):
        w = self.launch()
        w.steer_prompt()
        w.steer_prompt()
        self.until(lambda: len(self.calls) > 1)
        self.assertEqual(self.calls[-1][0], "turn/steer")
        self.f.deliver(w, dict(id=2, result=dict(turnId=self.f.TURN)))
        w.stop_turn()
        w.stop_turn()
        self.until(lambda: len(self.calls) > 2)
        self.assertEqual(self.calls[-1], ("turn/interrupt", self.f.SCOPE))
        turn = dict(id=self.f.TURN, status="interrupted", itemsView="full", items=[])
        self.f.deliver(w, dict(method="turn/completed", params=dict(threadId=self.f.THREAD, turn=turn)))
        self.assertEqual(self.runs()[0].phase, "running")
        self.f.deliver(w, dict(id=3, result={}))
        self.assertEqual(self.runs()[0].phase, "interrupted")
        self.assertEqual(len(self.calls), 3)
        self.verify()

    def test_revision_change_retracts_queued_approval(self):
        w = self.launch()
        self.f.queue(w)
        ident = self.f.REQUEST_ID
        w.decide_approval(ident, "accept", w.approvals[ident]["token"])
        self.f.started(w, "command")
        self.runs()
        w.rpc.respond.assert_not_called()
        w.decide_approval(ident, "decline", w.approvals[ident]["token"])
        self.until(lambda: w.rpc.respond.called)
        w.rpc.respond.assert_called_once_with(ident, {"decision": "decline"})
        self.verify()

    def test_edited_answer_requires_confirmation(self):
        from interaction import QUESTION_METHOD
        w = self.launch()
        w.question_rows = w.open_requests = w.refresh_request_controls = Mock()
        params = dict(self.f.SCOPE, itemId="item", questions=[dict(id="field", question="Value?")])
        card = Mock()
        card.values.return_value = {"field": "one"}
        with patch("workbench.QuestionCard", return_value=card):
            self.f.deliver(w, dict(method=QUESTION_METHOD, id=77, params=params))
        w.answer_questions(77, card.values(), card=card)
        card.values.return_value = {"field": "two"}
        self.runs()
        w.rpc.respond.assert_not_called()
        w.answer_questions(77, card.values(), card=card)
        self.until(lambda: w.rpc.respond.called)
        w.rpc.respond.assert_called_once_with(77, {"answers": {"field": {"answers": ["two"]}}})
        self.verify()

    def restart(self):
        from desktop_orchestration import DesktopOrchestration
        w = self.launch()
        self.close(w.orchestration)
        w.orchestration = DesktopOrchestration(self.private, self.ui.put, w.set_status)
        self.addCleanup(self.close, w.orchestration)
        w.transport_generation += 1
        w.session.select(self.f.THREAD)
        w.recover_clicked()
        self.until(lambda: len(self.calls) > 1)
        self.assertEqual(self.calls[-1][0], "thread/resume")
        thread = dict(id=self.f.THREAD, cwd=str(w.project), status=dict(type="idle"))
        self.f.deliver(w, dict(id=2, result=dict(thread=thread,
            sandbox=dict(type="readOnly", networkAccess=False),
            approvalPolicy="on-request", approvalsReviewer="user")))
        self.assertEqual(self.calls[-1][0], "thread/turns/list")
        return w

    def test_restart_verified_idle_missing_exact_turn_cannot_invent_outcome(self):
        w = self.restart()
        self.f.deliver(w, dict(id=3, result=dict(data=[])))
        self.assertEqual(self.runs()[0].phase, "idle-unattributed")
        self.assertFalse(w.busy)
        self.assertEqual(len(self.calls), 3)
        self.verify()

    def test_restart_verified_terminal_retires_exact_claim(self):
        w = self.restart()
        row = dict(id=self.f.TURN, status="interrupted", itemsView="full", items=[])
        self.f.deliver(w, dict(id=3, result=dict(data=[row])))
        self.assertEqual(self.runs()[0].phase, "interrupted")
        self.assertFalse(w.busy)
        self.assertEqual(len(self.calls), 3)
        self.verify()

    def test_restart_wrong_conversation_leaves_claim_occupied(self):
        w = self.restart()
        row = dict(id=self.f.TURN, status="interrupted", itemsView="full", items=[])
        self.f.deliver(w, dict(id=3, result=dict(threadId="wrong", data=[row])))
        self.assertEqual(self.runs()[0].phase, "running")
        self.verify()

    def test_stop_preempts_an_unsent_approval(self):
        w = self.launch()
        self.f.queue(w)
        ident = self.f.REQUEST_ID
        token = w.approvals[ident]["token"]
        w.decide_approval(ident, "accept", token)
        w.stop_turn()
        w.decide_approval(ident, "accept", token)
        self.until(lambda: len(self.calls) > 1)
        self.assertEqual(self.calls[-1], ("turn/interrupt", self.f.SCOPE))
        w.rpc.respond.assert_not_called()
        self.verify()

    def test_completion_before_stop_transport_is_not_interrupted(self):
        w = self.launch()
        w.stop_turn()
        turn = dict(id=self.f.TURN, status="completed", itemsView="full", items=[])
        self.f.deliver(w, dict(method="turn/completed", params=dict(threadId=self.f.THREAD, turn=turn)))
        self.until(lambda: w._queued_stop is None)
        self.assertEqual(self.runs()[0].phase, "completed")
        self.assertEqual(len(self.calls), 1)
        self.verify()

    def test_first_chat_creates_session_before_claiming_user_submission(self):
        w = self.win
        w.session.select(None)
        w.model_choice = lambda: (None, None)
        w.attachment_drafts = {}
        w.skill_drafts = {}
        w.apply_model = Mock()
        w.switch_thread.side_effect = lambda ident, **kw: w.session.select(ident)
        w.send_prompt()
        self.until(lambda: self.calls)
        self.assertEqual(self.calls[-1][0], "thread/start")
        thread = dict(id=self.f.THREAD, cwd=str(w.project), status=dict(type="idle"))
        self.f.deliver(w, dict(id=1, result=dict(thread=thread)))
        self.until(lambda: len(self.calls) > 1)
        self.assertEqual(self.calls[-1][0], "turn/start")
        self.assertEqual(self.calls[-1][1]["threadId"], self.f.THREAD)
        w.clear_sent_draft.assert_not_called()
        turn = dict(id=self.f.TURN, status="inProgress", itemsView="full", items=[])
        self.f.deliver(w, dict(id=2, result=dict(turn=turn)))
        self.assertCountEqual([r.phase for r in self.runs()], ["retired", "running"])
        w.clear_sent_draft.assert_called_once()
        self.verify()

    def test_rejected_stop_requires_fresh_verification_and_can_be_retried(self):
        w = self.launch()
        w.stop_turn()
        self.until(lambda: len(self.calls) == 2)
        self.f.deliver(w, dict(id=2, error=dict(code=-32600, message="Turn changed")))
        self.assertFalse(w.controls().can_stop)
        self.assertFalse(w.can_steer())
        w.recover_clicked()
        self.until(lambda: len(self.calls) > 2)
        self.assertEqual(self.calls[-1][0], "thread/resume")
        thread = dict(id=self.f.THREAD, cwd=str(w.project), status=dict(type="active"))
        self.f.deliver(w, dict(id=3, result=dict(thread=thread,
            sandbox=dict(type="readOnly", networkAccess=False),
            approvalPolicy="on-request", approvalsReviewer="user")))
        self.assertEqual(self.calls[-1][0], "thread/turns/list")
        self.assertFalse(w.controls().can_stop)
        row = dict(id=self.f.TURN, status="inProgress", itemsView="full", items=[])
        self.f.deliver(w, dict(id=4, result=dict(data=[row])))
        self.assertTrue(w.controls().can_stop)
        w.stop_turn()
        self.until(lambda: len(self.calls) > 4)
        self.assertEqual(self.calls[-1], ("turn/interrupt", self.f.SCOPE))
        self.verify()

    def test_assignment_changed_before_dispatch_withholds_submission(self):
        from workflow_model import record
        w = self.win
        w.send_prompt()
        w.workflow.board["tasks"].append(record(title="Changed", notes="",
            thread=self.f.THREAD, status="In progress"))
        self.until(lambda: w.pending_submission is None)
        self.assertFalse(self.calls)
        w.clear_sent_draft.assert_not_called()
