"""D27. A live refusal and a stale callback have different transport obligations."""
from itertools import product
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import call, patch

import event_trace
from event_replay import Divergence, replay
from permission_policy import COMMAND_APPROVAL, PERMISSION_APPROVAL
from replay_policy import request_allowed

with patch.object(sys, "path", [str(Path(__file__).resolve().parent / "packaging"), *sys.path]):
    import check_approvals as fixture


ACTIONS = ("accept", "decline", "cancel")


class DecisionTrace(unittest.TestCase):
    def start(self, agent):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        win, job = fixture.setup(Path(home.name), agent)
        return win, job, event_trace.start(win)

    def button(self, win, job, ident, action):
        record = (job.requests if job else win.approvals)[ident]
        token, preview = record["token"], record["preview"]
        if job:
            return lambda: win.agents.decide(job, ident, action, preview, token)
        return lambda: win.decide_approval(ident, action, token)

    def assert_invalid(self, data):
        # No external oracle. The action must be consistent with the recorded decision.
        with self.assertRaises((Divergence, ValueError)):
            replay(data)

    def test_explicit_click_binds_one_action_to_one_of_two_eligible_requests(self):
        for agent, action in product((False, True), ACTIONS):
            with self.subTest(agent=agent, action=action):
                win, job, trace = self.start(agent)
                fixture.queue(win)
                target = fixture.REQUEST_ID + 1
                params = dict(fixture.SCOPE, itemId="second", command="pwd", cwd=str(win.project))
                fixture.deliver(win, dict(id=target, method=COMMAND_APPROVAL, params=params))
                click = self.button(win, job, target, action)
                click()
                self.assertEqual(win.rpc.method_calls, [call.respond(target, {"decision": action})])
                first, second = (trace.alias("request", key) for key in (fixture.REQUEST_ID, target))
                step = replay(trace.snapshot())[-1]
                self.assertEqual(step["event"], action)
                self.assertEqual(step["intents"], [dict(kind="response", request=second, action=action)])
                self.assertTrue(request_allowed(step["before"], first, action))
                self.assertTrue(request_allowed(step["before"], second, action))
                self.assertTrue(request_allowed(step["after"], first, action))
                self.assertFalse(request_allowed(step["after"], second, action))
                changes = [dict(request=first), dict(request=65535)]
                changes.extend(dict(action=value) for value in ACTIONS if value != action)
                for change in changes:
                    with self.subTest(change=change):
                        data = trace.snapshot()
                        data["frames"][-1]["intents"][0].update(change)
                        self.assert_invalid(data)
                for flag in ("held", "retired"):
                    with self.subTest(flag=flag):
                        data = trace.snapshot()
                        reviews = data["frames"][-1]["before"]["requests"]
                        next(row for row in reviews if row["request"] == second)[flag] = True
                        self.assert_invalid(data)
                for count in (0, 2):
                    with self.subTest(attempts=count):
                        data = trace.snapshot()
                        data["frames"][-1]["intents"] *= count
                        self.assert_invalid(data)

    def test_selection_reservation_and_rpc_are_independent(self):
        for agent in (False, True):
            with self.subTest(agent=agent):
                win, job, trace = self.start(agent)
                fixture.queue(win)
                self.button(win, job, fixture.REQUEST_ID, "decline")()
                replay(trace.snapshot())
                for change in ("remove both", "replace both", "boolean", "selection", "policy"):
                    with self.subTest(change=change):
                        doc = trace.snapshot()
                        frame = doc["frames"][-1]
                        reservation, = frame["reservations"]
                        if change == "remove both":
                            frame["intents"].clear()
                            frame["reservations"].clear()
                        elif change == "replace both":
                            reservation["action"] = frame["intents"][0]["action"] = "accept"
                        elif change == "boolean":
                            reservation["user"] = 1
                        elif change == "policy":
                            reservation["user"] = False
                        else:
                            frame["selection"] = 1111
                        self.assert_invalid(doc)

    def test_resolved_callback_permits_no_response(self):
        for agent, action in product((False, True), ACTIONS):
            with self.subTest(agent=agent, action=action):
                win, job, trace = self.start(agent)
                fixture.queue(win)
                key = fixture.REQUEST_ID
                callback = self.button(win, job, key, action)
                fixture.deliver(win, dict(method="serverRequest/resolved",
                                          params=dict(threadId=fixture.THREAD, requestId=key)))
                callback()
                self.assertEqual(win.rpc.method_calls, [])
                step = replay(trace.snapshot())[-1]
                self.assertEqual((step["event"], step["intents"]), (action, []))
                data = trace.snapshot()
                data["frames"][-1]["intents"].append(dict(
                    kind="response", request=trace.alias("request", key), action=action))
                self.assert_invalid(data)

    def test_replaced_button_cannot_reply_even_when_decline_is_still_allowed(self):
        for agent in (False, True):
            with self.subTest(agent=agent):
                win, job, trace = self.start(agent)
                key = fixture.REQUEST_ID
                fixture.queue(win)
                old_click = self.button(win, job, key, "decline")
                fixture.started(win, "command")  # Changed details replace this card's review token.
                old_click()
                self.assertEqual(win.rpc.method_calls, [])
                step = replay(trace.snapshot())[-1]
                alias = trace.alias("request", key)
                self.assertTrue(request_allowed(step["before"], alias, "decline"))
                self.assertEqual(step["intents"], [])
                altered = trace.snapshot()
                response = dict(kind="response", request=alias, action="decline")
                altered["frames"][-1]["intents"].append(response)
                win.rpc.respond.side_effect = OSError("Delivery uncertain")
                current_click = self.button(win, job, key, "decline")
                current_click()
                current_click()
                self.assertEqual(win.rpc.method_calls, [call.respond(key, {"decision": "decline"})])
                attempted, duplicate = replay(trace.snapshot())[-2:]
                self.assertEqual((attempted["intents"], duplicate["intents"]), ([response], []))
                self.assert_invalid(altered)

    def test_automatic_refusals_are_attempted_once_even_on_transport_failure(self):
        for agent, method, failed in product((False, True), (COMMAND_APPROVAL, PERMISSION_APPROVAL), (False, True)):
            with self.subTest(agent=agent, method=method, failed=failed):
                win, job, trace = self.start(agent)
                if failed:
                    win.rpc.respond.side_effect = OSError("Delivery uncertain")
                key = fixture.REQUEST_ID
                if method == COMMAND_APPROVAL:
                    if job:
                        job.data["approval"] = "never"
                    else:
                        win.active_approval_policy = "never"
                    action, payload = "decline", {"decision": "decline"}
                    fixture.queue(win)
                    fixture.queue(win)
                else:
                    action, payload = "deny", {"permissions": {}, "scope": "turn"}
                    request = dict(id=key, method=method, params=dict(fixture.SCOPE, itemId="permission"))
                    fixture.deliver(win, request)
                    fixture.deliver(win, request)
                self.assertEqual(win.rpc.method_calls, [call.respond(key, payload)])
                responses = [(row["event"], effect) for row in replay(trace.snapshot())
                             for effect in row["intents"] if effect["kind"] == "response"]
                self.assertEqual(responses, [(method, dict(
                    kind="response", request=trace.alias("request", key), action=action))])


if __name__ == "__main__":
    unittest.main()
