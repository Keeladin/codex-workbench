"""Replay real foreground and Agent callbacks against one observable contract."""
from dataclasses import dataclass
from itertools import permutations, product
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

RPC = {"ack": "turn/start", "resume": "thread/resume", "history": "thread/turns/list",
       "items": "thread/items/list", "verify": "thread/turns/list"}


def traces():
    # A launch notification may precede or follow its acknowledgement.
    # Reconnect RPCs are serial. Deliver the request and optional resolution
    # in every position, including resolution before a delayed request.
    for base, resolved in product((("ack", "started"), ("resume", "history"),
                                   ("resume", "history", "items", "verify")), (False, True)):
        launch = "ack" in base
        for events in permutations(base + ("request",) + (("resolved",) if resolved else ())):
            if not launch and tuple(e for e in events if e in base) != base:
                continue
            yield (("launch" if launch else "recheck"), *events, "click", "replay", "old_click")


@dataclass(frozen=True)
class Effects:
    occupied: bool
    target: tuple | None
    steering: bool
    interactive: bool
    decision: bool
    linked: bool
    waiting: tuple
    replies: tuple


def expected_effects(f, trace, index, linked):
    """Independent oracle based only on inputs and unanswered simulated RPCs."""
    seen = trace[:index + 1]
    launch = trace[0] == "launch"
    waiting = tuple(RPC[e] for e in trace[index + 1:] if e in RPC)[:1]
    verified = not waiting
    pending = "request" in seen and "resolved" not in seen and "click" not in seen
    answered = "resolved" not in trace and "click" in seen
    return Effects(occupied=True, target=(1 if launch else 2, f.THREAD, f.TURN) if verified else None,
                   steering=verified and not pending, interactive=verified, decision=verified and pending,
                   linked=linked and (not launch or verified), waiting=waiting,
                   replies=tuple(f.ACCEPT) if answered else ())


class TransitionReplay(unittest.TestCase):
    def launch(self, f, win, background, linked, calls, thread):
        from workflow_model import record
        task = None
        if linked:
            task = record(title="Fixture", notes="", thread="" if background else f.THREAD,
                          status="In progress")
            win.workflow.board["tasks"].append(task)
            win.workflow.store.save(win.workflow.board)
        if background:
            pool = win.agents
            pool.jobs.clear()
            path = str(win.project)
            tree = SimpleNamespace(path=path, branch="fixture", head="abc")
            pool.launch(path, tree, "Fixture", "Reviewer", "read-only", "on-request", task, "test", {})
            name, params, done, _ = calls.pop(0)
            self.assertEqual((name, params["cwd"]), ("thread/start", path))
            # Synchronously complete the worktree check. No Git, worker or main loop.
            with (patch("agent_pool_ui.worktrees.validate_target"),
                  patch("agent_pool_ui.snapshot_workspace", return_value=None),
                  patch("agent_pool_ui.threading.Thread") as worker,
                  patch("agent_pool_ui.GLib.idle_add", side_effect=lambda fn: fn())):
                done(thread)
                worker.call_args.kwargs["target"]()
            return pool.selected()

        win.session.select(f.THREAD)
        win.agent_activity = None
        win.prompt_text = lambda: "test"
        win.catalog = {}
        win.attachments = win.selected_skills = ()
        win.integrations.validated_skills.return_value = ()
        win.local_user_messages = {}
        win.selection_options = dict
        win.permission_selection = lambda: ("read-only", "on-request")
        win.clear_sent_draft = Mock()
        win.clear_notice = Mock()
        win.prepare_agent_submission = lambda display, raw, submit: submit()
        win.send_prompt()
        return None

    def walk(self, f, root, background, linked, trace):
        launching = trace[0] == "launch"
        win, job = f.setup(root, background, linked and not launching)
        self.assertIsInstance(win.rpc, Mock)
        calls = []
        win.request = lambda *args: calls.append(args)
        win.agents.rpc_request = lambda _, *args: calls.append(args)
        thread = dict(thread=dict(id=f.THREAD, cwd=str(root), status=dict(type="idle" if launching else "active")),
                      sandbox=dict(type="readOnly", networkAccess=False),
                      approvalPolicy="on-request", approvalsReviewer="user")
        turn = dict(id=f.TURN, status="inProgress", itemsView="full", items=[])
        clicks = []
        observations = []
        for index, event in enumerate(trace):
            if event == "launch":
                job = self.launch(f, win, background, linked, calls, thread)
            elif event == "recheck":
                # An old callback must be inert even when the new connection
                # reuses the same request ID and presents the same preview.
                f.queue(win)
                eligible, _, old_click = f.snapshot(win, job)
                self.assertTrue(eligible)
                old_transport = win.rpc
                old_transport.failure_reason = old_transport.health = None
                win.history = Mock()
                win.cancel_pending = Mock()
                win.disconnected()
                win.rpc = Mock()
                win.ready = True
                if job:
                    win.agents.recheck()
                else:
                    win.recover_clicked()
            elif event in ("ack", "resume", "history", "items", "verify"):
                method, params, done, _ = calls.pop(0)
                self.assertEqual((method, params["threadId"]), (RPC[event], f.THREAD))
                if event == "ack":
                    done(dict(turn=turn))
                elif event == "resume":
                    done(thread)
                elif event == "items":
                    self.assertEqual(params["turnId"], f.TURN)
                    done(dict(data=[dict(f.SCOPE, item=f.command(win, "exact"))]))
                elif "items" in trace:
                    done(dict(data=[dict(turn, itemsView="notLoaded")]))
                else:
                    done(dict(data=[dict(turn, items=[f.command(win, "exact")])]))
            elif event == "started":
                f.deliver(win, dict(method="turn/started", params=dict(threadId=f.THREAD, turn=turn)))
            elif event in ("request", "replay"):
                f.queue(win)
            elif event == "resolved":
                f.deliver(win, dict(method="serverRequest/resolved", params=dict(f.SCOPE, requestId=f.REQUEST_ID)))
            elif event == "click":
                if "resolved" not in trace:
                    self.assertTrue(clicks, msg=f"{background=} {linked=} {trace=}")
                    clicks[-1]()
            elif event == "old_click":
                for click in clicks:
                    click()
            if not launching:
                old_click()
                self.assertEqual(old_transport.method_calls, [], msg=f"{background=} {trace=} {event=}")
            controls = win.agents.controls(job) if job else win.controls()
            records = job.requests if job else win.approvals
            eligible = False
            if f.REQUEST_ID in records:
                eligible, _, click = f.snapshot(win, job)
                clicks.append(click)
            task = ((job.data["task"] and job.data["assignment_turn"] == f.TURN) if job
                    else win.workflow.pending_task(f.TURN))
            effect = Effects(controls.authority.occupied, controls.target if controls.can_stop else None,
                             controls.can_steer, controls.interactive, eligible, bool(task),
                             tuple(method for method, *_ in calls), tuple(win.rpc.method_calls))
            observations.append(effect)
            expected = expected_effects(f, trace, index, linked)
            self.assertEqual(effect, expected, msg=f"{effect=} {expected=} {background=} {linked=} {trace=} {event=}")
        return observations

    def adversarial_launch(self, f, root, background, linked, scenario):
        win, _ = f.setup(root, background, False)
        calls = []
        win.request = lambda *args: calls.append(args)
        win.agents.rpc_request = lambda _, *args: calls.append(args)
        win.agents.final_snapshot = Mock()
        win.final_activity_snapshot = Mock()
        thread = dict(thread=dict(id=f.THREAD, cwd=str(root), status=dict(type="idle")),
                      sandbox=dict(type="readOnly", networkAccess=False),
                      approvalPolicy="on-request", approvalsReviewer="user")
        job = self.launch(f, win, background, linked, calls, thread)
        name, _, done, failed = calls.pop()
        self.assertEqual(name, "turn/start")
        active = dict(id=f.TURN, status="inProgress", items=[])
        ended = dict(active, status="completed")
        item = f.command(win, "exact")
        reply = dict(turn=active)

        def deliver(method, **params):
            f.deliver(win, dict(method=method, params=dict(threadId=f.THREAD, **params)))

        if scenario == "outer":
            reply["threadId"] = "other"
        elif scenario == "inner":
            reply["turn"] = dict(active, threadId="other")
        elif scenario == "item":
            reply["turn"] = dict(active, items=[dict(item, turnId="other")])
        elif scenario == "duplicate":
            reply["turn"] = dict(active, items=[item, item])
        elif scenario == "lost":
            deliver("turn/completed", turn=ended)
        elif scenario in ("edge", "terminal-edge", "normal"):
            if scenario != "normal":
                deliver("turn/started", turn=active)
                deliver("turn/completed", turn=ended)
            deliver("thread/status/changed", status=dict(type="idle"))
            deliver("thread/status/changed", status=dict(type="active"))
            if scenario == "terminal-edge":
                reply["turn"] = ended
            if scenario == "normal":
                deliver("turn/started", turn=active)
        else:
            raise AssertionError(scenario)
        if scenario == "lost":
            failed("rpc")
        else:
            try:
                done(reply)
            except ValueError:
                # Match the RPC adapter's response-validation failure path.
                failed("response")
        controls = win.agents.controls(job) if job else win.controls()
        self.assertTrue(controls.authority.occupied)
        self.assertEqual(controls.can_stop, scenario == "normal")
        self.assertEqual(controls.interactive, scenario == "normal")
        self.assertEqual(calls, [])
        self.assertFalse(win.workflow.board["checkpoints"])
        if scenario != "normal":
            self.assertTrue(controls.can_recheck())
            if not background:
                win.clear_sent_draft.assert_not_called()
                self.assertIsNone(win.workflow.pending_task(f.TURN))
            elif scenario not in ("edge", "terminal-edge"):
                self.assertFalse(job.data["assignment_turn"])

    def stale_recovery(self, f, root, background, linked):
        win, job = f.setup(root, background, linked)
        calls = []
        win.request = lambda *args: calls.append(args)
        win.agents.rpc_request = lambda _, *args: calls.append(args)
        thread = dict(thread=dict(id=f.THREAD, cwd=str(root), status=dict(type="active")),
                      sandbox=dict(type="readOnly", networkAccess=False),
                      approvalPolicy="on-request", approvalsReviewer="user")
        turn = dict(id=f.TURN, status="inProgress", itemsView="full", items=[])

        def start():
            if job:
                win.agents.check_job(job)
            else:
                win.open_thread(f.THREAD, recover=True)
            name, _, resume, _ = calls.pop()
            self.assertEqual(name, "thread/resume")
            resume(thread)
            name, _, read, error = calls.pop()
            self.assertEqual(name, "thread/turns/list")
            return read, error

        old_read, old_error = start()
        old_error("timeout")
        read, _ = start()
        old_read(dict(data=[turn]))
        old_error("rpc")
        controls = win.agents.controls(job) if job else win.controls()
        self.assertFalse(controls.can_stop or controls.can_steer)
        self.assertTrue(controls.authority.occupied)
        read(dict(data=[turn]))
        controls = win.agents.controls(job) if job else win.controls()
        self.assertTrue(controls.can_stop and controls.can_steer)
        self.assertEqual(calls, [])

    def boundaries(self, fixture):
        cases = ("outer", "inner", "item", "duplicate", "lost", "edge", "terminal-edge", "normal", "stale")
        for background, linked, case in product((False, True), (False, True), cases):
            with tempfile.TemporaryDirectory() as directory:
                try:
                    if case == "stale":
                        self.stale_recovery(fixture, Path(directory), background, linked)
                    else:
                        self.adversarial_launch(fixture, Path(directory), background, linked, case)
                except Exception as exc:
                    raise AssertionError(f"{background=} {linked=} {case=}: {exc}") from exc

    def replay(self):
        root = Path(__file__).resolve().parent
        sys.path[:0] = [str(root / "packaging"), str(root)]
        import check_approvals as fixture
        self.boundaries(fixture)
        print("36 boundary runs passed")
        cases = tuple(traces())
        self.assertEqual(len(set(cases)), 80)
        self.assertEqual(sum(map(len, cases)), 696)
        runs = 0
        for linked, trace in product((False, True), cases):
            observations = []
            for background in (False, True):
                with tempfile.TemporaryDirectory() as directory:
                    observations.append(self.walk(fixture, Path(directory), background, linked, trace))
                    runs += 1
            self.assertEqual(*observations, msg=f"Adapter disagreement, linked={linked}, trace={trace}")
        return runs

    def test_adapter_transitions(self):
        with tempfile.TemporaryDirectory(prefix="transitions-") as profile:
            env = dict(HOME=profile, TMPDIR=profile, CODEX_HOME=str(Path(profile) / "codex"),
                       PATH=os.defpath, GTK_A11Y="none", GSETTINGS_BACKEND="memory")
            result = subprocess.run([sys.executable, "-IB", str(Path(__file__).resolve()), "--replay"],
                                    cwd=profile, env=env, capture_output=True, text=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("320 controller runs passed", result.stdout)
            self.assertIn("36 boundary runs passed", result.stdout)


if __name__ == "__main__":
    if sys.argv[1:] == ["--replay"]:
        print(f"{TransitionReplay().replay()} controller runs passed")
    else:
        unittest.main()
