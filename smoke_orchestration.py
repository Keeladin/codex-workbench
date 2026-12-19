"""Native GTK orchestration smoke. Use a disposable profile and local RPC double."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
from unittest.mock import patch


class Transport:
    """Collect real adapter writes, with no process, provider or network."""

    def __init__(self):
        self.calls = []
        self.replies = []

    def request(self, method, params):
        assert threading.current_thread() is threading.main_thread()
        ident = len(self.calls) + 1
        self.calls.append((ident, method, params))
        return ident

    def respond(self, ident, result):
        assert threading.current_thread() is threading.main_thread()
        self.replies.append((ident, result))

    def reject(self, ident):
        self.replies.append((ident, "rejected"))

    def close(self):
        pass


def exercise(win, root, GLib):
    from execution_ledger import ExecutionLedger
    from ledger_storage import LedgerStore
    from workflow_model import WorkflowStore, record
    import worktree_model as wt

    project = root / "project"
    project.mkdir()
    for args in (["init", "-q"], ["commit", "--allow-empty", "-qm", "Fixture"]):
        subprocess.run(["git", "-C", str(project), "-c", "user.name=Test",
                        "-c", "user.email=test@example.invalid", *args], check=True)
    tree = wt.create(project, wt.create_plan(project, root / "review", "smoke-review"))
    workspace = str(project)
    api = win.orchestration.api
    rpc = Transport()
    pool = win.agents

    def wait(label, check):
        deadline = time.monotonic() + 10
        context = GLib.MainContext.default()
        while time.monotonic() < deadline:
            if check():
                return
            if not context.iteration(False):
                time.sleep(0.001)
        methods = [m for _, m, _ in rpc.calls]
        raise AssertionError((label, methods, win.session.phase, pool.status.get_text()))

    def result(method, reply, pending):
        def matches():
            return [(i, p) for i, m, p in rpc.calls if m == method and i in pending]
        wait(method, matches)
        (ident, params), = matches()
        win.handle_message({"id": ident, "result": reply})
        return params

    def start(thread, turn, pending):
        params = result("turn/start", {"turn": {"id": turn, "status": "inProgress"}}, pending)
        assert params["threadId"] == thread and params["clientUserMessageId"]

    def steer(thread, turn, pending):
        params = result("turn/steer", {"turnId": turn}, pending)
        assert (params["threadId"], params["expectedTurnId"]) == (thread, turn)

    def decline(ident, thread, turn, cwd, requests, decide):
        before = len(rpc.replies)
        win.handle_message({"id": ident, "method": "item/commandExecution/requestApproval",
                            "params": {"threadId": thread, "turnId": turn, "itemId": "sample",
                                       "command": "echo fixture", "cwd": cwd}})
        assert ident in requests and len(rpc.replies) == before
        decide(ident, "decline")
        wait("Decline", lambda: len(rpc.replies) > before)
        assert rpc.replies[before:] == [(ident, {"decision": "decline"})]
        assert ident not in requests

    def finish(thread, turn, pending):
        target = result("turn/interrupt", {}, pending)
        assert target == {"threadId": thread, "turnId": turn}
        win.handle_message({"method": "turn/completed", "params": {
            "threadId": thread, "turn": {"id": turn, "status": "interrupted", "items": []}}})

    # Delay genuine ledger dispatch for each UI launch. Timer progress during
    # the pause proves the main context remains available, even on slow CI.
    intervals, ticks, db_threads = {}, [], set()
    dispatch = ExecutionLedger.dispatch
    transaction = LedgerStore.transaction

    def slow_dispatch(ledger, action, **kwargs):
        if action.kind == "launch":
            begin = time.monotonic()
            time.sleep(0.16)
            intervals[action.caller] = (begin, time.monotonic())
        return dispatch(ledger, action, **kwargs)

    def capture_thread(store, *args, **kwargs):
        db_threads.add(threading.get_ident())
        return transaction(store, *args, **kwargs)

    def heartbeat():
        ticks.append(time.monotonic())
        return True

    win.native_notify = win.clear_notice = lambda *_: None
    timer = GLib.timeout_add(10, heartbeat)
    try:
        with patch.object(ExecutionLedger, "dispatch", slow_dispatch), \
                patch.object(LedgerStore, "transaction", capture_thread):
            win.open_workspace_path(project)
            assert win.workspace_selected and win.project == project
            win.rpc = rpc
            win.ready = True
            win.switch_thread("chat-thread", permissions=("read-only", "on-request"))
            import event_trace
            import event_replay
            trace = event_trace.start(win)
            win.prompt.get_buffer().set_text("Synthetic chat fixture")
            win.send_prompt()
            start("chat-thread", "chat-turn", win.pending)
            wait("Chat Stop", win.stop_btn.get_sensitive)
            assert win.busy and not win.prompt_text()
            win.prompt.get_buffer().set_text("Synthetic chat steering")
            win.send_prompt()
            steer("chat-thread", "chat-turn", win.pending)
            wait("Chat steering accepted", lambda: win.pending_steer is None and not win.prompt_text())
            decline(901, "chat-thread", "chat-turn", workspace, win.approvals, win.decide_approval)
            win.stop_turn()
            win.stop_turn()  # A second click while dispatch is queued is inert.
            finish("chat-thread", "chat-turn", win.pending)
            wait("Chat release", lambda: not win.busy and pool.can_launch())
            assert win.turn_id is None
            print("PASS Chat launch, steer, decline and exact Stop through the desktop API", flush=True)

            task = record(title="Review fixture", notes="", status="To do", thread="")
            assert win.workflow.mutate(lambda board: board["tasks"].insert(0, task))
            pool.launch(workspace, tree, "Reviewer", "Reviewer", "read-only", "on-request",
                        task, "Synthetic agent fixture", {})
            params = result("thread/start", {
                "thread": {"id": "agent-thread", "cwd": tree.path, "status": {"type": "idle"}},
                "sandbox": {"type": "readOnly", "networkAccess": False},
                "approvalPolicy": "on-request", "approvalsReviewer": "user"}, pool.pending)
            assert params["cwd"] == tree.path
            start("agent-thread", "agent-turn", pool.pending)
            wait("Agent Stop", pool.buttons["stop"].get_sensitive)
            job = pool.selected()
            assert job.assignment_verified and job.data["turn"] == "agent-turn"
            pool.steer_dialog()
            pool.dialog.get_extra_child().set_text("Synthetic agent steering")
            pool.dialog.response("apply")
            steer("agent-thread", "agent-turn", pool.pending)
            wait("Agent steering accepted", lambda: not job.steering and not job.steer_draft)
            decline(902, "agent-thread", "agent-turn", tree.path, job.requests,
                    lambda *args: pool.decide(job, *args))
            pool.stop_dialog()
            pool.dialog.response("apply")
            finish("agent-thread", "agent-turn", pool.pending)
            wait("Agent release", lambda: not pool.blocking and not win.busy)
            store = WorkflowStore(win.workflow.directory, workspace)
            wait("Saved checkpoint", lambda: store.load()["checkpoints"])
            entry, = store.load()["checkpoints"]
            assert (entry["task"], entry["workspace"], entry["thread"], entry["turn"]) == (
                task["id"], tree.path, "agent-thread", "agent-turn")
            print("PASS Agents launch, steer, decline, exact Stop and saved task checkpoint", flush=True)

            def evidence(ledger):
                claims = [ledger.status(change["action"]) for change in ledger.changes_since()
                          if change["event"] in ("reserved", "observed")]
                return ledger.list_runs(), claims

            saved, errors = [], []
            api.submit(workspace, evidence, done=saved.append, failed=errors.append)
            wait("Ledger readback", lambda: saved or errors)
            assert not errors, errors
            runs, claims = saved[0]
            assert sorted((r.run.caller, r.phase, r.thread, r.turn) for r in runs) == [
                ("agents", "interrupted", "agent-thread", "agent-turn"),
                ("chat", "interrupted", "chat-thread", "chat-turn")]
            effects = [(c.action.caller, c.action.kind, c.state) for c in claims]
            for caller in ("chat", "agents"):
                for kind in ("launch", "steer", "stop"):
                    assert effects.count((caller, kind, "confirmed")) == 1, effects
            assert effects.count(("agents", "create_session", "confirmed")) == 1, effects
            handover, = [c for c in claims if c.action.kind == "checkpoint"]
            assert (handover.last_event, handover.state, handover.action.run_id,
                    handover.action.input_ref, handover.thread, handover.turn) == (
                "observed", "confirmed", job.data["id"], entry["id"], "agent-thread", "agent-turn")
            assert next(r.run.task_id for r in runs if r.run.caller == "agents") == task["id"]
            controls = ["turn/start", "turn/steer", "turn/interrupt"]
            assert [m for _, m, _ in rpc.calls if m in controls + ["thread/start"]] == (
                controls + ["thread/start"] + controls)
            # The RPC double has no remote confirmation for a local decline.
            replies = [(c.action.caller, c.action.request_id, c.action.decision, c.last_event)
                       for c in claims if c.action.kind == "reply"]
            assert replies == [("chat", 901, "decline", "dispatched"),
                               ("agents", 902, "decline", "dispatched")], replies
            assert len(rpc.replies) == 2
            print("PASS Ledger identities, dispatches and checkpoint match RPC targets and task store", flush=True)

            event_trace.stop(win)
            frames = event_replay.replay(trace.snapshot())
            assert len(frames) == trace.count and trace.count > 0 and not trace.dropped
            print(f"PASS Replay of {trace.count} native asynchronous frames", flush=True)

            # Hold each worker immediately after preflight so a GTK policy
            # change is guaranteed to precede the actual transport callback.
            def veto(begin, change):
                waiting, resume = threading.Event(), threading.Event()

                def barrier(ledger, action, **kwargs):
                    waiting.set()
                    if not resume.wait(5):
                        raise TimeoutError("Preflight never resumed")
                    return dispatch(ledger, action, **kwargs)

                before = len(rpc.calls)
                with patch.object(ExecutionLedger, "dispatch", barrier):
                    try:
                        begin()
                        wait("Preflight", waiting.is_set)
                        change()
                    finally:
                        resume.set()
                    wait("Withheld dispatch", lambda: not win.busy)
                assert not any(m in controls + ["thread/start"] for _, m, _ in rpc.calls[before:])

            win.switch_thread("draft-thread", permissions=("read-only", "on-request"))
            win.prompt.get_buffer().set_text("Preserve this synthetic draft")
            veto(win.send_prompt, lambda: win.approval_dropdown.set_selected(0))
            assert win.session.phase == "failed" and win.prompt_text() == "Preserve this synthetic draft"

            def launch_agent():
                pool.launch(workspace, tree, "Withheld", "Reviewer", "read-only", "never",
                            None, "Never submit", {})

            assert pool.capacity == 4 and pool.can_launch()
            veto(launch_agent, lambda: win.change_preferences({"agent_limit": 1}))
            assert pool.capacity == 1 and pool.selected().data["status"] == "not-started"
            print("PASS Chat permission and Agents capacity changes after preflight prevent dispatch", flush=True)
    finally:
        GLib.source_remove(timer)
    assert db_threads and threading.get_ident() not in db_threads
    assert set(intervals) == {"chat", "agents"}
    for caller, (begin, end) in intervals.items():
        count = sum(begin <= t <= end for t in ticks)
        assert count >= 4, (caller, count)
        points = [begin, *(t for t in ticks if begin <= t <= end), end]
        gap = max(b-a for a, b in zip(points, points[1:]))*1000
        print(f"PASS {caller} GTK heartbeat continued during 160 ms ledger delay "
              f"({count} ticks, longest gap {gap:.2f} ms)", flush=True)


def main():
    if not __debug__:
        raise SystemExit("Run with assertions enabled")
    with tempfile.TemporaryDirectory(prefix="workbench-api-smoke-") as directory:
        root = Path(directory).resolve()
        for key in tuple(os.environ):
            if key.startswith("GIT_"):
                os.environ.pop(key)
        os.environ.update(HOME=directory, XDG_CONFIG_HOME=str(root / "config"),
                          XDG_DATA_HOME=str(root / "data"), XDG_STATE_HOME=str(root / "state"),
                          XDG_CACHE_HOME=str(root / "cache"), CODEX_HOME=str(root / "codex"),
                          GH_CONFIG_DIR=str(root / "gh"), GSETTINGS_BACKEND="memory",
                          GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0")
        import workbench as w
        from gi.repository import Adw, Gio, GLib
        assert w.STATE.is_relative_to(root)
        app = Adw.Application(application_id="local.codex.OrchestrationSmoke",
                              flags=Gio.ApplicationFlags.NON_UNIQUE)
        assert app.register(None)
        errors = []
        with patch.object(sys, "excepthook", lambda cls, error, tb: errors.append(error)), \
                patch.object(w.Workbench, "check_cli", lambda *a, **kw: None), \
                patch.object(w, "locate_codex", return_value=None), \
                patch("git_repository.github_auth_status", return_value=("signed_out", None)), \
                patch.object(Adw.MessageDialog, "present", lambda *_: None):
            win = w.Workbench(app)
            try:
                exercise(win, root, GLib)
            finally:
                api = win.orchestration.api
                win.quit_client()
                api.close(wait=True)
                win.destroy()
        assert not errors, errors


if __name__ == "__main__":
    main()
