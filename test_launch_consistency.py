"""D15 and D16. Drive real launch callbacks with temporary stores and mock RPCs."""
from itertools import product
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, call


TRACES = {
    "request first": ("request", "idle", "active"),
    "resolved first": ("request", "resolve", "idle", "active"),
    "start first": ("start", "request", "idle", "active"),
    "initial idle": ("idle", "active", "request"),
    "no status change": ("request",),
}
MODES = (False, True)


def intercept(win):
    calls = []
    win.request = lambda *args: calls.append(args)
    win.agents.rpc_request = lambda _, *args: calls.append(args)
    return calls


def stop(win, job):
    if job:
        win.agents.confirm = lambda title, body, accept, *args, **kw: accept()
        win.agents.stop_dialog()
    else:
        win.stop_turn()


def interrupts(calls):
    return [(p["threadId"], p["turnId"]) for m, p, *_ in calls if m == "turn/interrupt"]


class LaunchConsistency(unittest.TestCase):
    def launch(self, f, root, background, linked):
        from test_transition_replay import TransitionReplay
        win, _ = f.setup(root, background, False)
        self.assertIsInstance(win.rpc, Mock)
        win.pending = {}
        win.refresh_git = win.refresh_sessions = win.final_activity_snapshot = Mock()
        win.file_explorer = Mock()
        win.agents.final_snapshot = lambda job, _: win.agents.finalizing.discard(job.data["id"])
        calls = intercept(win)
        thread = dict(thread=dict(id=f.THREAD, cwd=str(root), status=dict(type="idle")),
                      sandbox=dict(type="readOnly", networkAccess=False),
                      approvalPolicy="on-request", approvalsReviewer="user")
        job = TransitionReplay().launch(f, win, background, linked, calls, thread)
        method, params, acknowledge, _ = calls.pop()
        self.assertEqual((method, params["threadId"], calls), ("turn/start", f.THREAD, []))
        return win, job, calls, acknowledge

    def activity(self, f, root, background, linked, trace, status):
        win, job, calls, acknowledge = self.launch(f, root, background, linked)
        turn = dict(id=f.TURN, status="inProgress", itemsView="full", items=[])
        for event in TRACES[trace]:
            if event == "request":
                f.queue(win)
            elif event == "resolve":
                f.deliver(win, dict(method="serverRequest/resolved", params=dict(f.SCOPE, requestId=f.REQUEST_ID)))
            elif event == "start":
                f.deliver(win, dict(method="turn/started", params=dict(threadId=f.THREAD, turn=turn)))
            else:
                f.deliver(win, dict(method="thread/status/changed",
                                    params=dict(threadId=f.THREAD, status=dict(type=event))))
            self.assertTrue(win.busy)
            self.assertFalse(win.workflow.store.load()["checkpoints"])
        acknowledge(dict(turn=dict(turn, status=status)))
        normal = trace in ("initial idle", "no status change")
        finished = normal and status == "completed"
        live = normal and not finished
        execution = job.execution if job else win.session.execution
        observed = dict(occupied=bool(win.busy), stop=execution.can_stop, interact=execution.can_interact,
                        checkpoints=len(win.workflow.store.load()["checkpoints"]))
        if f.REQUEST_ID in (job.requests if job else win.approvals):
            _, _, click = f.snapshot(win, job)
            click()
            click()
        observed["accepted"] = win.rpc.method_calls.count(call.respond(f.REQUEST_ID, {"decision": "accept"}))
        stop(win, job)
        observed["interrupts"] = interrupts(calls)
        self.assertEqual(observed, dict(occupied=not finished, stop=live, interact=live,
                                        checkpoints=int(finished and linked), accepted=int(live),
                                        interrupts=[(f.THREAD, f.TURN)] if live else []))

        if not normal:
            controls = win.agents.controls(job) if job else win.controls()
            self.assertTrue(controls.can_recheck())
            self.assertFalse(controls.can_steer)

        if trace == "resolved first":
            # Resolution closes the request but does not erase evidence of A.
            # Only a fresh check can establish B as the new Stop target.
            self.assertFalse(win.rpc.method_calls)
            replacement = dict(turn, id="B")
            old = dict(turn, status="completed" if status == "completed" else "interrupted")
            f.lookup(win, [replacement, old], True, job=job)
            self.assertTrue(win.busy)
            self.assertFalse(win.workflow.store.load()["checkpoints"])
            calls = intercept(win)
            stop(win, job)
            self.assertEqual(interrupts(calls), [(f.THREAD, "B")])

    def items(self, f, root, background, linked, first, source, variant):
        win, job, _, acknowledge = self.launch(f, root, background, linked)
        if variant == "file":
            item = dict(f.SCOPE, id=f.ITEM_ID, type="fileChange", status="inProgress",
                        changes=[dict(path="example.txt", diff="+fixture", kind=dict(type="update"))])
        else:
            item = f.command(win, variant)
        if first:
            f.queue(win)
        if source == "notification":
            f.deliver(win, dict(method="item/started", params=dict(f.SCOPE, item=item)))
        self.assertFalse(job.requests if job else win.approvals)
        self.assertFalse(win.rpc.method_calls)
        turn = dict(id=f.TURN, status="inProgress", itemsView="full",
                    items=[item] if source == "reply" else [])
        acknowledge(dict(turn=turn))
        if not first:
            f.queue(win)

        activity = job.activity if job else win.agent_activity
        entry = activity.operations[f.ITEM_ID]
        if variant == "command":
            self.assertEqual(entry.command, item["command"])
        if variant == "directory":
            self.assertEqual(entry.cwd, item["cwd"])
        enabled, _, click = f.snapshot(win, job)
        click()
        click()
        exact = variant == "exact"
        self.assertEqual((enabled, win.rpc.method_calls), (exact, f.ACCEPT if exact else []))

        if source == "reply" and not exact:
            # Check the UI's Recheck gate before driving its callback directly.
            if job:
                self.assertTrue(win.agents.can_recheck(job))
            else:
                from supervision import missing_review
                missing = missing_review(win.file_previews, win.approvals.values())
                self.assertTrue(win.controls().can_recheck(missing=missing))
            # A subsequent matching start alone cannot settle the dispute.
            f.started(win, "exact")
            self.assertFalse(f.snapshot(win, job)[0])
            click()
            self.assertFalse(win.rpc.method_calls)
            f.lookup(win, [dict(turn, items=[f.command(win, "exact")])], True, job=job)
            click()
            self.assertFalse(win.rpc.method_calls)
            restored, _, current = f.snapshot(win, job)
            self.assertTrue(restored)
            current()
            current()
            self.assertEqual(win.rpc.method_calls, f.ACCEPT)

    def exercise(self, group):
        root = Path(__file__).resolve().parent
        sys.path[:0] = [str(root / "packaging"), str(root)]
        import check_approvals as fixture
        if group == "D15":
            scenario = self.activity
            cases = product(MODES, MODES, TRACES, ("inProgress", "completed"))
        else:
            scenario = self.items
            cases = product(MODES, MODES, MODES, ("reply", "notification"),
                            ("exact", "command", "directory", "file", "completed"))
        passed = 0
        for case in cases:
            with tempfile.TemporaryDirectory() as directory:
                try:
                    scenario(fixture, Path(directory), *case)
                except Exception as exc:
                    raise AssertionError(f"{group} {case}: {exc}") from exc
                passed += 1
        print(f"{group} {passed} passed")

    def isolated(self, group, count):
        with tempfile.TemporaryDirectory(prefix="launch-") as profile:
            env = dict(HOME=profile, TMPDIR=profile, CODEX_HOME=str(Path(profile) / "codex"),
                       PATH=os.defpath, GTK_A11Y="none", GSETTINGS_BACKEND="memory")
            result = subprocess.run([sys.executable, "-IB", str(Path(__file__).resolve()), group],
                                    cwd=profile, env=env, capture_output=True, text=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(f"{group} {count} passed", result.stdout)

    def test_d15_launch_activity(self):
        self.isolated("D15", 40)

    def test_d16_launch_items(self):
        self.isolated("D16", 80)


if __name__ == "__main__":
    if sys.argv[1:] in (["D15"], ["D16"]):
        LaunchConsistency().exercise(sys.argv[1])
    else:
        unittest.main()
