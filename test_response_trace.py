"""D22. Compare the unchanged D14 live fixtures with recorded transport attempts."""
from collections import Counter
from itertools import product
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

import event_trace
from event_replay import Divergence, replay
from permission_policy import COMMAND_APPROVAL

with patch.object(sys, "path", [str(Path(__file__).resolve().parent / "packaging"), *sys.path]):
    import check_approvals
    import check_recovery
    import check_request_replay as matrix


class ResponseTrace(unittest.TestCase):
    def setUp(self):
        profile = tempfile.TemporaryDirectory()
        self.addCleanup(profile.cleanup)
        self.root = Path(profile.name)
        environment = patch.dict(os.environ, HOME=profile.name, CODEX_HOME=str(self.root / "codex"),
                                 GSETTINGS_BACKEND="memory", GTK_A11Y="none")
        environment.start()
        self.addCleanup(environment.stop)

    def verify(self, win, delegated, action):
        event_trace.stop(win)
        trace = event_trace.current(win)
        self.assertEqual(trace.dropped, 0)
        ident = check_approvals.REQUEST_ID
        # First check the transport itself. A vacuous match with no attempts is a failure.
        attempt = call.reject(ident) if action == "reject" else call.respond(ident, {"decision": action})
        self.assertEqual(win.rpc.method_calls, [attempt])
        replies = [(step["surface"], effect) for step in replay(trace.snapshot())
                   for effect in step["intents"] if effect["kind"] == "response"]
        self.assertEqual(replies, [("agent" if delegated else "chat",
                                    dict(kind="response", request=trace.alias("request", ident), action=action))])

    def test_all_request_timings_and_conflicts_match_the_transport(self):
        cases = set()
        counts = Counter()

        def setup(*args):
            nonlocal win
            win, job = check_recovery.setup(*args)
            event_trace.start(win)
            return win, job

        fixture = SimpleNamespace(setup=setup, deliver=check_recovery.deliver,
                                  THREAD=check_recovery.THREAD, TURN=check_recovery.TURN)
        for name in sorted(matrix.REQUIRED):
            surface, link, order, timing, change = name.split(" / ")
            delegated = surface == "Agents"
            win = None
            action = "accept" if change == "identical" else "reject"
            cases.add(name)
            counts[surface, action] += 1
            with self.subTest(case=name), tempfile.TemporaryDirectory(dir=self.root) as directory:
                result = matrix.exercise(fixture, Path(directory), delegated, link == "linked",
                                         order == "item first", timing, change)
                self.assertTrue(result["passed"])
                self.assertEqual(result["retired_callback_replies"], 0)
                self.verify(win, delegated, action)
        self.assertEqual(cases, matrix.REQUIRED)
        for surface in ("chat", "Agents"):
            self.assertEqual(counts[surface, "accept"], 12)
            self.assertEqual(counts[surface, "reject"], 48)

    def test_failed_delivery_reserves_one_rejection_before_transport(self):
        for delegated, recording in product((False, True), ("on", "off", "unavailable")):
            with self.subTest(agent=delegated, recording=recording), tempfile.TemporaryDirectory(dir=self.root) as profile:
                win, job = check_approvals.setup(Path(profile), delegated)
                if recording != "off":
                    trace = event_trace.start(win)
                check_approvals.queue(win)
                enabled, _, old_click = check_approvals.snapshot(win, job)
                self.assertTrue(enabled)
                bad = dict(id=check_approvals.REQUEST_ID, method=COMMAND_APPROVAL,
                           params=dict(check_approvals.SCOPE, command="changed", cwd=profile,
                                       itemId=check_approvals.ITEM_ID))
                if recording == "unavailable":
                    # A failed diagnostic must never suppress the live rejection.
                    trace.alias = Mock(side_effect=ValueError("No aliases available"))
                observations = []
                with patch.object(event_trace, "response", wraps=event_trace.response) as recorded:
                    def fail(ident):
                        observations.append(recorded.call_count)
                        raise OSError("Delivery uncertain")

                    win.rpc.reject.side_effect = fail
                    check_approvals.deliver(win, bad)
                    check_approvals.deliver(win, bad)
                    old_click()
                self.assertEqual(win.rpc.method_calls, [call.reject(bad["id"])])
                if recording == "on":
                    self.assertEqual(observations, [1])
                    self.verify(win, delegated, "reject")
                    altered = trace.snapshot()
                    frame, = [r for r in altered["frames"] if r["conflict"] is not None]
                    frame["intents"] = [i for i in frame["intents"] if i["kind"] != "response"]
                    with self.assertRaisesRegex(Divergence, "missing conflict rejection"):
                        replay(altered)
                elif recording == "unavailable":
                    self.assertGreater(trace.dropped, 0)
                    with self.assertRaises(ValueError):
                        replay(trace.snapshot())
                else:
                    self.assertIsNone(event_trace.current(win))


if __name__ == "__main__":
    unittest.main()
