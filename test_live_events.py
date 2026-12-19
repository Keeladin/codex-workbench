"""Pure delivery plans and adapter boundaries. No GTK surface or server needed."""
from contextlib import contextmanager, nullcontext
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

from execution_evidence import RequestLedger
from execution_flow import Phase
from live_events import Action, Kind, dispatch, normalize, plan, replay_decision


def notice(method, **params):
    return dict(method=method, params=dict(threadId="thread", **params))


class LiveInputs(unittest.TestCase):
    def test_identity_is_distinct_from_telemetry_and_activity(self):
        for msg, turn, execution, completion, active in (
            (notice("turn/started", turn={"id": "a"}), "a", "a", None, False),
            (notice("turn/completed", turn={"id": "a"}), "a", None, "a", False),
            (notice("thread/tokenUsage/updated", turnId="b"), "b", None, None, False),
            (notice("thread/status/changed", status={"type": "active"}), None, None, None, True),
            (notice("mcpServer/startupStatus/updated", status="ready"), None, None, None, False),
            (dict(notice("item/tool/requestUserInput", turnId="c"), id=0), "c", "c", None, False),
        ):
            with self.subTest(method=msg["method"]):
                event = normalize(msg)
                self.assertEqual((event.turn, event.identity, event.completed, event.active_notice),
                                 (turn, execution, completion, active))
        reply = normalize(dict(id=3, result=dict(turn=dict(id="untrusted"))))
        self.assertIs(reply.kind, Kind.REPLY)
        self.assertIsNone(reply.turn)
        self.assertIs(plan(reply), Action.REPLY)

    def test_invalid_items_and_resolutions_precede_window_collection(self):
        item = dict(id="i", type="agentMessage", turnId="other", text="private")
        bad = normalize(notice("item/completed", turnId="a", item=item))
        resolved = normalize(notice("serverRequest/resolved", requestId="r"))
        self.assertNotIn("private", repr(bad))
        self.assertFalse(bad.valid)
        for agent in (False, True):
            for phase in (None, Phase.LAUNCH, Phase.RESUME):
                self.assertIs(plan(bad, phase=phase, delegated=agent), Action.INVALIDATE)
                self.assertIs(plan(resolved, phase=phase, delegated=agent), Action.RESOLVE)

    def test_launch_keeps_initial_runtime_and_separates_retired_turns(self):
        runtime = normalize(notice("thread/status/changed", status={"type": "idle"}))
        req = normalize(dict(notice("item/tool/requestUserInput", turnId="a"), id=0))
        for agent in (False, True):
            self.assertIs(plan(runtime, phase=Phase.LAUNCH, delegated=agent), Action.LAUNCH)
            self.assertIs(plan(req, phase=Phase.LAUNCH, delegated=agent), Action.LAUNCH)
            self.assertIs(plan(req, phase=Phase.RESUME, delegated=agent), Action.RESUME)
        self.assertIs(plan(req, phase=Phase.LAUNCH, retired=True), Action.DELIVER)
        self.assertIs(plan(req, phase=Phase.LAUNCH, retired=True, delegated=True), Action.RETIRED)


class Routing(unittest.TestCase):
    def setUp(self):
        self.job = NS(data=dict(thread="thread"), active=True)
        self.pool = NS(jobs={"j": self.job}, pending={7: (self.job,)},
                       apply_agent_reply=Mock(), server_request=Mock())
        self.owner = NS(thread_id="thread", agents=self.pool, pending={9: object()},
                        apply_chat_reply=Mock(), resolved_requests=RequestLedger())

    def test_replies_follow_the_ticket_once_and_ignore_unmatched_ids(self):
        with patch("event_trace.track_event", return_value=nullcontext()) as trace:
            self.assertFalse(dispatch(self.owner, dict(id=8, result={})))
            trace.assert_not_called()
            for ident, agent in ((7, True), (9, False)):
                reply = dict(id=ident, result={})
                self.assertEqual(dispatch(self.owner, reply), agent)
                trace.assert_called_with(self.owner, self.job if agent else None, reply, replayed=False)
            self.assertEqual(trace.call_count, 2)
        self.pool.apply_agent_reply.assert_called_once_with(dict(id=7, result={}))
        self.owner.apply_chat_reply.assert_called_once_with(dict(id=9, result={}))

    def test_replayed_decision_uses_original_job_and_skips_admission(self):
        msg = dict(notice("item/tool/requestUserInput", turnId="a"), id=7)
        self.job.active = False
        self.assertFalse(dispatch(self.owner, msg, pool=self.pool, agents_only=True))
        with patch.object(self.owner.resolved_requests, "admit") as admit:
            with patch("event_trace.track_event", return_value=nullcontext()) as trace:
                replay_decision(self.owner, msg, pool=self.pool, job=self.job)
                trace.assert_called_once_with(self.owner, self.job, msg, replayed=True)
            admit.assert_not_called()
        self.pool.server_request.assert_called_once_with(self.job, msg)

    def test_recorder_failures_cannot_swallow_or_repeat_dispatch(self):
        caught = []

        @contextmanager
        def broken(*args, **kwargs):
            try:
                yield
            except LookupError as exc:
                caught.append(str(exc))
            finally:
                raise RuntimeError("recording failed")

        msg = dict(id=9, result={})
        with patch("event_trace.track_event", broken), patch("event_trace.route", side_effect=ValueError):
            dispatch(self.owner, msg)
            self.owner.apply_chat_reply.assert_called_once_with(msg)
            self.owner.apply_chat_reply.side_effect = LookupError("real failure")
            with self.assertRaisesRegex(LookupError, "real failure"):
                dispatch(self.owner, msg)
            self.assertEqual(self.owner.apply_chat_reply.call_count, 2)
            self.assertEqual(caught, ["real failure"])


class NestedDelivery(unittest.TestCase):
    """A launch reply drains each buffered delivery inside its own trace frame."""

    def test_chat_and_agent_launch_callbacks(self):
        from test_launch_consistency import LaunchConsistency
        from session_controller import PendingRequest
        import event_replay
        import event_trace
        with patch.object(sys, "path", [str(Path(__file__).resolve().parent / "packaging"), *sys.path]):
            import check_approvals as f

        for agent in (False, True):
            with self.subTest(agent=agent), TemporaryDirectory() as tmp:
                win, job, calls, ack = LaunchConsistency().launch(f, Path(tmp), agent, True)
                trace = event_trace.start(win)
                f.queue(win)
                f.deliver(win, dict(method="item/started", params=dict(f.SCOPE, item=f.command(win, "exact"))))
                result = dict(turn=dict(id=f.TURN, status="inProgress", itemsView="full", items=[]))
                if agent:
                    failed, stale = Mock(), Mock()
                    generation = win.transport_generation
                    win.agents.pending[12] = (job, stale, failed, 8, generation - 1, "turn/start")
                    win.agents.pending[13] = (job, ack, failed, 9, generation, "turn/start")
                    with patch("agent_pool_ui.GLib.source_remove"):
                        f.deliver(win, dict(id=12, result=result))
                        stale.assert_not_called()
                        self.assertFalse(job.requests)
                        f.deliver(win, dict(id=13, result=result))
                    failed.assert_not_called()
                else:
                    win.pending[13] = PendingRequest("turn/start", ack)
                    f.deliver(win, dict(id=13, result=result))

                enabled, _, click = f.snapshot(win, job)
                self.assertTrue(enabled)
                click()
                click()
                self.assertEqual(win.rpc.method_calls, f.ACCEPT)
                self.assertEqual(calls, [])
                self.assertEqual(trace.dropped, 0)
                rows = event_replay.replay(trace.snapshot())
                self.assertEqual({r["surface"] for r in rows}, {"agent" if agent else "chat"})
                command = "item/commandExecution/requestApproval"
                # Arrival order includes the optional ignored, old-generation reply.
                expected = [(command, False, ["LAUNCH"], False, False),
                            ("item/started", False, ["LAUNCH"], False, False)]
                if agent:
                    expected.append(("reply", False, ["REPLY"], False, False))
                expected.extend([("reply", False, ["REPLY"], True, False),
                                 (command, True, ["DELIVER"], True, False),
                                 ("item/started", True, ["DELIVER"], True, False),
                                 ("accept", False, ["accept"], True, True),
                                 ("accept", False, [], True, True)])
                self.assertEqual([(r["event"], r["replayed"], [i["action"] for i in r["intents"]],
                                   r["after"]["can_stop"], r["after"]["can_steer"]) for r in rows], expected)
                self.assertTrue(all(r["after"]["occupied"] and not r["after"]["can_checkpoint"]
                                    for r in rows))
