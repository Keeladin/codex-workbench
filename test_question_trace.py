"""Question response evidence on both supervisors, using disposable mock transports."""
from itertools import product
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch, call

import event_replay
import event_trace
from execution_evidence import RequestLedger
from interaction import QUESTION_METHOD


class QuestionTrace(unittest.TestCase):
    def setUp(self):
        with patch.object(sys, "path", [str(Path(__file__).parent / "packaging"), *sys.path]):
            import check_recovery
        self.f = check_recovery
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)

    def setup_chat(self, agent, name):
        win, job = self.f.setup(self.root / name, agent, False)
        win.question_rows = win.open_requests = win.refresh_request_controls = Mock()
        return win, job, event_trace.start(win)

    def question(self, win, job):
        params = dict(threadId=job.data["thread"] if job else win.thread_id,
                      turnId=job.data["turn"] if job else win.turn_id,
                      itemId="private-item", questions=[dict(id="field", question="private-prompt")])
        card = Mock(job_id=job.data["id"] if job else None)
        with patch("workbench.QuestionCard", return_value=card):
            self.f.deliver(win, dict(method=QUESTION_METHOD, id=77, params=params))
        if job:
            win.agents.request_widgets[77] = card
        self.assertTrue((win.agents if job else win).can_answer_questions(77))
        return card

    def test_distinct_answers_and_skips_survive_late_callbacks(self):
        for agent, action in product((False, True), ("answer", "skip", "resolved")):
            with self.subTest(agent=agent, action=action):
                win, job, trace = self.setup_chat(agent, f"{agent}-{action}")
                panel = win.agents if agent else win
                card = self.question(win, job)
                if action == "resolved":
                    self.f.deliver(win, dict(method="serverRequest/resolved",
                                              params=dict(threadId=self.f.THREAD, requestId=77)))
                    expected = []
                else:
                    skip = action == "skip"
                    panel.answer_questions(77, {"field": "private-answer"}, skip=skip, card=card)
                    answers = {} if skip else {"field": {"answers": ["private-answer"]}}
                    expected = [call.respond(77, {"answers": answers})]
                panel.answer_questions(77, {}, skip=True, card=card)
                self.assertEqual(win.rpc.method_calls, expected)
                data = trace.snapshot()
                self.assertNotIn("private-", json.dumps(data))
                request, applied, late = event_replay.replay(data)
                self.assertTrue(request["after"]["decisions"][0]["can_answer"])
                if action != "resolved":
                    self.assertEqual(applied["event"], action)
                    self.assertEqual(applied["intents"], [dict(
                        kind="response", action=action, request=request["after"]["decisions"][0]["request"])])
                    changed = trace.snapshot()
                    changed["frames"][1]["intents"][0]["action"] = "skip" if action == "answer" else "answer"
                    with self.assertRaises(event_replay.Divergence):
                        event_replay.replay(changed)
                self.assertEqual(late["event"], "skip")
                self.assertEqual(late["intents"], [])
                self.assertEqual(late["surface"], "agent" if agent else "chat")

    def test_detached_card_cannot_answer_a_reused_rpc_id(self):
        for agent, replace_job in ((False, False), (True, False), (True, True)):
            with self.subTest(agent=agent, replace_job=replace_job):
                win, job, trace = self.setup_chat(agent, f"{agent}-{replace_job}")
                panel = win.agents if agent else win
                old = self.question(win, job)
                self.f.deliver(win, dict(method="serverRequest/resolved",
                                          params=dict(threadId=self.f.THREAD, requestId=77)))
                win.transport_generation += 1
                win.resolved_requests = RequestLedger()
                if replace_job:
                    with patch.object(self.f, "THREAD", "01910000-0000-7000-8000-000000000099"):
                        _, job = self.f.setup(self.root / "other", True, False)
                    panel.jobs[job.data["id"]] = job
                current = self.question(win, job)
                panel.answer_questions(77, {}, skip=True, card=old)
                panel.answer_questions(77, {"field": "private-answer"}, card=old)
                self.assertFalse(win.rpc.method_calls)
                self.assertTrue(panel.can_answer_questions(77))
                panel.answer_questions(77, {}, skip=True, card=current)
                self.assertEqual(win.rpc.method_calls, [call.respond(77, {"answers": {}})])
                data = trace.snapshot()
                steps = event_replay.replay(data)
                self.assertEqual(len(steps), 6)
                before = [frame["before"]["state"]["thread"] for frame in data["frames"]]
                for i in (3, 4):
                    self.assertEqual(steps[i]["intents"], [])
                    self.assertEqual(before[i], before[0])
                    self.assertEqual(before[i] != before[5], replace_job)
                self.assertEqual(steps[5]["intents"][0]["action"], "skip")


if __name__ == "__main__":
    unittest.main()
