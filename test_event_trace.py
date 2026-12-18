"""Independent replay oracles over real Chat and Agents handlers and isolated RPCs."""
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

if __name__ == "__main__" and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import event_replay as offline
import event_trace as trace

ROOT = Path(__file__).resolve().parent
COMMAND = "item/commandExecution/requestApproval"


def expected(agent):
    """Hand-written policy and effects. No production decision helpers or recorded rows."""
    def controls(pending):
        return dict(busy=True, occupied=True, can_checkpoint=False, checkpoint_pending=False,
                    can_stop=True, stop_target=[3, 1, 2], can_recheck=False, can_steer=not pending,
                    can_launch=agent, can_interact=True, needs_recheck=False, hold_request=False,
                    decisions=[dict(kind="command", request=4, can_accept=True,
                                    can_decline=True, can_answer=False)] if pending else [])

    def step(seq, name, before, after, *effects):
        return dict(seq=seq, segment=1, event=name, surface="agent" if agent else "chat", replayed=False,
                    before=controls(before), after=controls(after), intents=list(effects))

    return [
        step(1, COMMAND, False, True, dict(kind="route", action="DELIVER", envelope="REQUEST",
                                          phase=None, agent=agent, valid=True, retired=False,
                                          thread=1, turn=2, identity=2, request=4)),
        step(2, "accept", True, False, dict(kind="response", request=4, action="accept")),
        step(3, "accept", False, False),
    ]


def exercise(root, agent=False):
    with patch.object(sys, "path", [str(ROOT / "packaging"), *sys.path]):
        import check_approvals as f
    win, job = f.setup(root, agent, True)
    win.preferences_store = SimpleNamespace(path=root / "prefs.json")
    t = trace.start(win)
    f.queue(win)
    can_accept, _, click = f.snapshot(win, job)
    if not can_accept:
        raise AssertionError("Missing current approval")
    click()
    click()
    trace.stop(win)
    if win.rpc.method_calls != f.ACCEPT:
        raise AssertionError("Expected a single simulated response")
    return win, t


class RecordedPolicy(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_legacy_recordings_and_incomplete_decision_bindings_are_not_verifiable(self):
        _, t = exercise(self.root)
        for version in ("workbench-events-v1", "workbench-events-v2"):
            with self.assertRaises(ValueError):
                offline.replay(dict(t.snapshot(), format=version))
        for key in ("assignments", "reservations", "selection", "launch"):
            with self.subTest(key=key):
                doc = t.snapshot()
                del doc["frames"][1][key]
                with self.assertRaises(ValueError):
                    offline.replay(doc)

    def test_v3_uses_four_slots_and_never_mutates_input(self):
        for agent in (True, False):
            win, t = exercise(self.root / str(agent), agent)
            win.preferences = {"agent_limit": 12}
            doc = dict(t.snapshot(), format="workbench-events-v3")
            for frame in doc["frames"]:
                for side in ("before", "after"):
                    self.assertEqual(frame[side]["workspace"].pop("capacity"), 4)
            oracle = expected(agent)
            self.assertEqual(offline.replay(doc, oracle), oracle)
            if agent:
                for frame, row in zip(doc["frames"], oracle):
                    for side in ("before", "after"):
                        frame[side]["workspace"].update(peers=3, occupied=3)
                        row[side]["can_launch"] = False
                    frame["decision"]["can_launch"] = False
                self.assertEqual(offline.replay(doc, oracle), oracle)
            original = deepcopy(doc)
            offline.replay(doc)
            self.assertEqual(doc, original)
            for side in ("before", "after"):
                mixed = deepcopy(doc)
                mixed["frames"][1][side]["workspace"]["capacity"] = 4
                with self.assertRaises(ValueError):
                    offline.replay(mixed)

    def test_v4_rejects_missing_invalid_or_inconsistent_capacity(self):
        _, t = exercise(self.root, True)
        for side in ("before", "after"):
            for value in (None, 0, 101, -1, True, 4.0, "5", [], {}):
                doc = t.snapshot()
                doc["frames"][1][side]["workspace"]["capacity"] = value
                with self.assertRaises(ValueError):
                    offline.replay(doc)
            doc = t.snapshot()
            del doc["frames"][1][side]["workspace"]["capacity"]
            with self.assertRaises(ValueError):
                offline.replay(doc)
        doc = t.snapshot()
        doc["frames"][1]["after"]["workspace"]["capacity"] = 1
        with self.assertRaisesRegex(offline.Divergence, "Step 2"):
            offline.replay(doc)

    def test_independent_contract_on_both_supervisors(self):
        for agent in (True, False):
            with self.subTest(agent=agent):
                win, t = exercise(self.root / str(agent), agent)
                data = t.snapshot()
                self.assertEqual((t.count, t.dropped), (3, 0))
                win.rpc.reset_mock()
                trace.clear(win)
                oracle = expected(agent)
                self.assertEqual(offline.replay(data, oracle), oracle)
                self.assertEqual(win.rpc.mock_calls, [])
                self.assertEqual(t.count, 0)
                self.assertIsNone(trace.current(win))
                # A matched final state cannot hide a bad intermediate action.
                oracle[0]["after"]["can_steer"] = True
                with self.assertRaisesRegex(offline.Divergence, "Step 1"):
                    offline.replay(data, oracle)

    def test_divergence_and_incomplete_inputs(self):
        _, t = exercise(self.root)
        saved = t.snapshot()
        for case in ("route", "decision", "duplicate", "authority"):
            with self.subTest(case=case):
                first, second, third = (data := deepcopy(saved))["frames"]
                if case == "route":
                    first["intents"][0]["action"] = "INVALIDATE"
                elif case == "decision":
                    first["decision"]["can_steer"] = True
                elif case == "duplicate":
                    third["intents"] = second["intents"]
                else:
                    second["before"]["requests"][0]["held"] = True
                with self.assertRaises(offline.Divergence):
                    offline.replay(data)
        for update in ({"seq": True}, {"seq": 2}, {"event": "/unsafe/path"}, {"command": "private"},
                       {"intents": [{"kind": "run"}]}, {"replayed": None}, {"after": {}}):
            data = deepcopy(saved)
            data["frames"][0].update(update)
            with self.assertRaises(ValueError):
                offline.replay(data)
        self.assertEqual(t.snapshot(), saved)

    def test_private_export_and_independent_cli(self):
        win, t = exercise(self.root)
        target = trace.export(win)
        self.assertEqual(target.stat().st_mode & 0o777, 0o600)
        self.assertEqual(target.parent.stat().st_mode & 0o777, 0o700)
        self.assertNotEqual(trace.export(win), target)
        self.assertEqual(offline.load(target), t.snapshot())
        raw = target.read_text()
        for secret in ("pwd", "cwd", str(self.root), "Fixture", '"review"'):
            self.assertNotIn(secret, raw)
        reference = self.root / "expected.json"
        oracle = expected(False)
        reference.write_bytes(trace.encode(oracle))
        def cli(code, *args):
            result = subprocess.run([sys.executable, "-B", str(ROOT / "event_replay.py"),
                                     str(target), *args], cwd=self.root, timeout=10,
                                    capture_output=True, text=True, env={"HOME":str(self.root)})
            self.assertEqual(result.returncode, code, result.stderr)
            self.assertNotIn(str(self.root), result.stdout + result.stderr)
            return result.stdout
        self.assertEqual(json.loads(cli(0, "--json")), oracle)
        self.assertIn("Independent", cli(0, "--expect", str(reference)))
        oracle[1]["intents"] = []
        reference.write_bytes(trace.encode(oracle))
        cli(1, "--expect", str(reference))
        target.write_text('{"private": "do not print"}')
        cli(2)

    def test_offline_core_does_not_import_application_or_transport(self):
        code = """import sys
sys.path.insert(0, sys.argv[1])
import event_replay
assert not set(sys.modules).intersection(('gi','backend','private_state','workflow_model',
                                         'workbench','agent_pool_ui','agent_pool_model','preferences_model'))
"""
        subprocess.run([sys.executable, "-IB", "-c", code, str(ROOT)], timeout=10, check=True)

    def test_explicit_expectations_are_never_treated_as_absent(self):
        for agent in (False, True):
            win, t = exercise(self.root / str(agent), agent)
            target = trace.export(win)
            reference = self.root / "oracle.json"
            valid = expected(agent)
            wrong = deepcopy(valid)
            wrong[0]["after"]["can_steer"] = True
            with self.assertRaises(ValueError):
                offline.replay(t.snapshot(), None)
            for value, code in ((None, 2), ([], 2), ({}, 2), (False, 2), (wrong, 1), (valid, 0)):
                reference.write_bytes(trace.encode(value))
                for flag in ([], ["--json"]):
                    with self.subTest(agent=agent, expected=type(value).__name__, code=code, flag=flag):
                        result = subprocess.run([sys.executable, "-B", str(ROOT/"event_replay.py"),
                                                 str(target), "--expect", str(reference), *flag],
                                                cwd=self.root, capture_output=True, text=True,
                                                env={"HOME":str(self.root)}, timeout=10)
                        self.assertEqual(result.returncode, code, result.stderr)
                        if code:
                            self.assertEqual(result.stdout, "")
            with self.assertRaises(ValueError):
                offline.replay(dict(t.snapshot(), format="workbench-events-v1"))

    def test_reject_ambiguous_oversized_and_non_regular_inputs(self):
        target = self.root / "input"
        for raw in (b'{"a":1,"a":2}', b'NaN', b'0.6', b' ' * (trace.MAX_BYTES+1)):
            target.write_bytes(raw)
            with self.assertRaises(ValueError):
                offline.load(target)
        target.write_text('{"valid":true}')
        link = self.root / "link"
        link.symlink_to(target)
        with self.assertRaises(OSError):
            offline.load(link)
        pipe = self.root / "fifo"
        os.mkfifo(pipe)
        with self.assertRaises(ValueError):
            offline.load(pipe)

    def test_bounded_capture_and_errors_do_not_change_live_outcome(self):
        win, t = exercise(self.root)
        trace.start(win)
        with patch.object(trace, "MAX_FRAMES", 3):
            with trace.track_event(win, None, dict(method="private")):
                pass
        self.assertEqual((t.count, t.dropped), (3, 1))
        with self.assertRaises(ValueError):
            offline.replay(t.snapshot())
        with patch("replay_policy.facts", side_effect=RuntimeError("private")):
            with trace.track_event(win, None, dict(method="private")):
                win.rpc.test()
        win.rpc.test.assert_called_once()
        with self.assertRaisesRegex(RuntimeError, "adapter"):
            with trace.track_event(win, None, dict(method="unknown")):
                raise RuntimeError("adapter")
        self.assertEqual((t.count,t.dropped), (3,3))
        self.assertNotIn("private", json.dumps(t.snapshot()))

    def test_nested_scopes_and_export_privacy(self):
        win, _ = exercise(self.root)
        trace.clear(win)
        t = trace.start(win)
        secret = "SECRET-markdown-and-token"
        with trace.track_event(win, None, dict(method=secret, id=secret)):
            trace.outgoing(win, None, "thread/resume", dict(threadId=secret, input=secret))
            with trace.track_event(win, None, dict(method=secret), replayed=True):
                # Simulate a scoped late refresh in a nested delivery. Unbound
                # checkpoints are invalid even inside a well-formed frame.
                saved = dict(task=secret, thread=secret, turn=secret)
                trace.checkpoint(win, None, dict(saved), task=secret, outcome="completed",
                                 activity=(secret, secret), original=saved)
            # Exercise a real, automatic ledger refusal in the outer frame.
            win.resolved_requests.reply_once(win.rpc, secret, {}, {"decision": "decline", "text":secret})
        data = t.snapshot()
        self.assertNotIn(secret, json.dumps(data))
        rows = offline.replay(data)
        self.assertEqual([step["seq"] for step in rows], [1, 2])
        self.assertEqual([i["kind"] for i in rows[0]["intents"]], ["rpc", "response"])
        self.assertEqual([i["kind"] for i in rows[1]["intents"]], ["checkpoint"])
        self.assertTrue(rows[1]["replayed"])

    def test_targeted_stop_checks_before_authority_and_outgoing_identity(self):
        with patch.object(sys, "path", [str(ROOT / "packaging"), *sys.path]):
            import check_approvals as f
        for agent in (False, True):
            with self.subTest(agent=agent), patch("gi.repository.GLib.timeout_add_seconds", return_value=10):
                win, job = f.setup(self.root / str(agent), agent, True)
                win.pending = {}
                win.rpc.request.return_value = 7
                t = trace.start(win)
                if agent:
                    win.agents.confirm = lambda title, msg, cb, label: cb()
                    win.agents.stop_dialog()
                else:
                    win.stop_turn()
                win.rpc.request.assert_called_once_with("turn/interrupt", f.SCOPE)
                doc = t.snapshot()
                row, = offline.replay(doc)
                self.assertEqual(row["event"], "stop")
                self.assertEqual(row["before"]["stop_target"], [3, 1, 2])
                self.assertFalse(row["after"]["can_stop"])
                self.assertEqual(row["intents"], [dict(kind="rpc", action="turn/interrupt", thread=1, turn=2)])
                doc["frames"][0]["intents"][0]["turn"] = 10
                with self.assertRaisesRegex(offline.Divergence, "execution target"):
                    offline.replay(doc)

    def test_distinct_windows_and_pause_boundaries(self):
        a, ta = exercise(self.root / "a")
        b, tb = exercise(self.root / "b")
        trace.start(a)
        trace.start(b)
        with trace.track_event(a, None, dict(method="unknown")):
            trace.outgoing(b, None, "thread/resume", {})
            trace.stop(b)
            with trace.track_event(b, None, dict(method="unknown")):
                trace.response(12, None)
        left, right = (offline.replay(t.snapshot()) for t in (ta, tb))
        self.assertEqual([s["segment"] for s in left], [1, 1, 1, 2])
        self.assertEqual(left[-1]["intents"], [])
        self.assertEqual(right[-1]["intents"], [dict(kind="rpc", action="thread/resume", thread=None, turn=None)])

    def test_recording_preserves_the_fixed_benchmark(self):
        with tempfile.TemporaryDirectory() as profile:
            result = subprocess.run([sys.executable, "-IB", str(ROOT / "test_event_trace.py"),
                                     "--record-benchmark"], cwd=profile, capture_output=True,
                                    timeout=180, text=True)
            self.assertEqual(result.returncode, 0, result.stderr[-1200:])
            self.assertIn("544 complete traces", result.stdout)


def record_benchmark():
    """Use the original, unchanged case generator and assertions in an isolated process."""
    import test_launch_boundaries as benchmark
    run = benchmark.Trial.__init__
    traces = []

    def traced(trial, *args):
        run(trial, *args)
        traces.append(trace.start(trial.win))

    with patch.object(benchmark.Trial, "__init__", traced):
        report = benchmark.run(str(ROOT), None)
    assert report["passed"] == benchmark.EXPECTED
    assert len(traces) == sum(benchmark.EXPECTED.values())
    for t in traces:
        assert t.count and t.dropped == 0
        assert len(offline.replay(t.snapshot())) == t.count
    print(len(traces), "complete traces,", sum(t.count for t in traces), "frames")


if __name__ == "__main__":
    if sys.argv[1:] == ["--record-benchmark"]:
        record_benchmark()
    else:
        unittest.main()
