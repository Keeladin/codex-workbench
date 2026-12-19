"""Compare explicit planned starts at both desktop adapters and the worker API."""
from dataclasses import replace
from pathlib import Path
from queue import Queue
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from agent_pool_model import AgentJob, new_agent
from cycle_policy import Assessment, Attempt
from desktop_orchestration import DesktopOrchestration, PlannedStart, rpc
from execution_ledger import Action, Run
from objective_contract import ObjectiveContract
from permission_policy import turn_permissions
from worktree_model import validate_target


class PlannedDesktopTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        project = root / "project"
        project.mkdir()
        self.workspace = str(project)
        self.profile = root / "profile"
        self.ui = Queue()
        self.sent = []
        self.owner = SimpleNamespace(
            project=project, transport_generation=1, preferences={"agent_limit": 2},
            agents=SimpleNamespace(jobs={}), thread_id="", active_approval_policy="on-request",
            session=SimpleNamespace(finished={}), active_sandbox_mode="read-only")
        self.reopen()
        self.addCleanup(self.close)

    def close(self):
        self.bridge.close()
        self.bridge.api.close(wait=True)

    def reopen(self):
        if hasattr(self, "bridge"):
            self.close()
        self.bridge = self.owner.orchestration = DesktopOrchestration(
            self.profile, self.ui.put, lambda _: None)

    def wait(self, results):
        while not results:
            self.ui.get(timeout=5)()
        return results.pop()

    def call(self, operation, *args, **options):
        results = []
        getattr(self.bridge.api, operation)(self.workspace, *args, done=results.append,
                                            failed=results.append, **options)
        value = self.wait(results)
        if isinstance(value, Exception):
            raise value
        return value

    def project(self, *, register=True, define=True):
        self.contract = ObjectiveContract(
            objective_id="goal", workspace=self.workspace, objective="Build a package",
            deliverables=("Package",), criteria=("Install",), authority=("Local builds",),
            approval="on-request", max_seconds=600, max_assignments=10, max_corrections=1)
        if register:
            self.call("register_objective", self.contract, caller="local-owner")
            if define:
                self.call("define_plan", "goal", 1, ((),), caller="local-owner")

    def worktree(self):
        def git(*args):
            subprocess.run(["git", "-C", self.workspace, "-c", "user.name=Test",
                            "-c", "user.email=test@example.invalid", "-c", "commit.gpgSign=false",
                            "-c", "core.hooksPath=/dev/null", *args], check=True)
        git("init", "-q", "-b", "main")
        git("commit", "-qm", "Fixture", "--allow-empty")
        path = str(self.profile.parent / "agent")
        git("worktree", "add", "-q", "-b", "review", path)
        self.tree = validate_target(self.workspace, path)

    def prepare(self, caller, name, remedy="A", previous=""):
        self.thread, self.turn = "thread-" + name, "turn-" + name
        self.job = None
        task = "task-" + name
        self.owner._launch_task = lambda: task
        path = self.workspace
        if caller == "agents":
            self.owner.thread_id = ""
            path = self.tree.path
            data = new_agent(name, "Tester", self.workspace, self.tree, "read-only",
                             "on-request", {"id": task, "title": task})
            data["id"] = name
            self.job = self.owner.agents.jobs[name] = AgentJob(data)
            self.job.launch_tree = self.tree
        else:
            self.owner.thread_id = self.thread
        run = Run(name, "goal", 1, "assignment-" + name, caller, path, task_id=task)
        attempt = Attempt(criterion=1, remedy=remedy, revision="input-" + name,
                          hypothesis="diagnose-" + name, expected="expected-" + name,
                          previous=previous, kind="correction" if previous else "initial")
        self.start = PlannedStart(self.contract, run, attempt)
        self.params = dict(cwd=path, clientUserMessageId=attempt.revision,
                           threadId=self.thread, input=[dict(type="text", text="private")],
                           approvalsReviewer="user", **turn_permissions("read-only", "on-request", path))

    def desktop(self, create=False, current=lambda: True, *, manual=False):
        run = self.start.run
        results = []

        def request(method, params, done, failed):
            self.sent.append((run.run_id, method, params.get("clientUserMessageId")))
            if method == "thread/start":
                done(dict(thread=dict(id=self.thread, cwd=run.worktree, status=dict(type="idle")),
                          sandbox=dict(type="readOnly", networkAccess=False),
                          approvalPolicy="on-request", approvalsReviewer="user"))
            else:
                done(dict(threadId=self.thread, turn=dict(id=self.turn, status="inProgress", items=[])))

        params = self.params
        if create:
            params = dict(cwd=run.worktree, sandbox="read-only", approvalPolicy="on-request",
                          approvalsReviewer="user")
        rpc(self.owner, self.job, "thread/start" if create else "turn/start", params,
            results.append, results.append, current=current, request=request,
            planned=None if manual else self.start,
            task=run.task_id, policy=("read-only", "on-request"))
        reply = self.wait(results)
        if create and isinstance(reply, dict):
            self.job.data.update(thread=self.thread, status="starting")
        return isinstance(reply, dict)

    def direct(self, create, *, veto=False):
        run = self.start.run
        kind = "create_session" if create else "launch"
        action = Action(kind + "-" + run.run_id, run.run_id, run.caller, kind,
                        "lease" if create else self.start.attempt.revision, "" if create else self.thread)

        def send(item):
            if veto:
                return False
            self.sent.append((item.run_id, "thread/start" if create else "turn/start",
                              None if create else item.input_ref))
            return True

        try:
            self.call("dispatch", action, run=run, attempt=self.start.attempt,
                      contract=self.contract, capacity=2, authorise=lambda *_: True, send=send)
        except ValueError:
            return False
        self.call("receipt", action, thread=self.thread, turn="" if create else self.turn)
        return True

    def sequence(self, dispatch, first, second):
        self.project()
        self.sent.clear()
        for caller, name, remedy, previous, allowed in (
                (first, "first", "A", "", True),
                (second, "renamed", "A", "first", False),
                (second, "replacement", "B", "first", True),
                (first, "exhausted", "C", "replacement", False)):
            self.prepare(caller, name, remedy, previous)
            before = len(self.sent)
            started = (not self.job or dispatch(True)) and dispatch(False)
            self.assertEqual(started, allowed, name)
            if not allowed:
                self.assertEqual(len(self.sent), before)
                continue
            self.assertEqual(self.call("get_run", name).phase, "running")
            self.call("finish", name, thread=self.thread, turn=self.turn, outcome="completed")
            report = Assessment(run_id=name, result="failed", evidence="report-" + name,
                                effect="observed-" + name, failure="install failed")
            self.call("assess", report, caller="local-owner")
            self.reopen()
        status = self.call("plan_status", "goal")
        self.assertEqual((status["corrections"], status["remaining_corrections"]), (1, 0))
        self.assertEqual(len(status["history"]), 2)
        self.assertEqual(len(self.sent), 3)
        return tuple(self.sent), self.call("list_runs"), status["history"]

    def parity(self, first, second):
        self.worktree()
        actual = self.sequence(self.desktop, first, second)
        self.profile = self.profile.parent / "direct"
        self.reopen()
        self.assertEqual(actual, self.sequence(self.direct, first, second))

    def test_chat_to_agent_replacement_and_exhaustion(self):
        self.parity("chat", "agents")

    def test_agent_to_chat_replacement_and_exhaustion(self):
        self.parity("agents", "chat")

    def test_no_missing_contract_plan_or_bridge_can_become_a_manual_launch(self):
        self.project(register=False)
        self.prepare("chat", "one")
        self.assertFalse(self.desktop())
        self.assertEqual(self.call("changes_since"), ())
        self.project(define=False)
        self.assertFalse(self.desktop())
        self.owner.orchestration = None
        self.assertFalse(self.desktop())
        self.assertEqual((self.sent, self.call("list_runs")), ([], ()))

    def test_wrong_session_assignment_or_privileges_do_not_spend_budget(self):
        self.project()
        self.prepare("chat", "one")
        for key, value in (("threadId", "foreign"), ("cwd", "/"), ("approvalPolicy", "never"),
                           ("clientUserMessageId", "other"), ("sandboxPolicy", {"type": "workspaceWrite"})):
            with self.subTest(key=key):
                self.prepare("chat", "one")
                self.params[key] = value
                self.assertFalse(self.desktop())
        self.prepare("chat", "one")
        self.start = replace(self.start, run=replace(self.start.run, caller="agents"))
        self.assertFalse(self.desktop())
        self.prepare("chat", "one")
        self.owner._launch_task = lambda: "other"
        self.assertFalse(self.desktop())
        self.assertEqual((self.sent, self.call("list_runs")), ([], ()))

    def test_agent_launch_requires_original_session_and_exact_attempt(self):
        self.worktree()
        self.project()
        self.prepare("agents", "one")
        self.assertTrue(self.desktop(True))
        original = self.start
        before = self.call("changes_since")
        self.owner.orchestration = None
        self.assertFalse(self.desktop(manual=True))
        self.reopen()
        self.job = self.owner.agents.jobs["one"] = AgentJob(dict(self.job.data))
        self.job.launch_tree = self.tree
        self.assertFalse(self.desktop(manual=True))
        self.assertEqual(self.call("changes_since"), before)
        self.start = replace(original, attempt=replace(original.attempt, remedy="other"))
        self.assertFalse(self.desktop())
        self.start = original
        self.assertTrue(self.desktop())
        self.assertEqual([m for _, m, _ in self.sent], ["thread/start", "turn/start"])
        self.assertEqual(self.call("usage", "goal")["assignments"], 1)

    def test_final_ui_veto_matches_a_direct_transport_refusal(self):
        self.worktree()
        for caller in ("chat", "agents"):
            observed = []
            for direct in (False, True):
                with self.subTest(caller=caller, direct=direct):
                    self.profile = self.profile.parent / (caller + str(direct))
                    self.reopen()
                    self.project()
                    self.sent.clear()
                    self.prepare(caller, "one")
                    if self.job:
                        self.assertTrue(self.direct(True) if direct else self.desktop(True))
                    prior = len(self.sent)
                    calls = []

                    def current():
                        calls.append(1)
                        if len(calls) == 3:  # capture, preflight, then the final UI hop
                            self.params["input"][0]["text"] = "changed"
                        return True

                    if direct:
                        self.assertFalse(self.direct(False, veto=True))
                    else:
                        self.assertFalse(self.desktop(current=current))
                        self.assertEqual(len(calls), 3)
                    self.assertEqual(len(self.sent), prior)
                    self.reopen()
                    self.assertEqual(self.call("get_run", "one").phase, "rejected")
                    observed.append((self.call("list_runs"), self.call("plan_status", "goal")["history"]))
            self.assertEqual(len(observed), 2)
            self.assertEqual(observed[0], observed[1])

    def test_prompt_cost_requires_explicit_metered_choice_on_both_callers(self):
        self.worktree()
        for caller in ("chat", "agents"):
            for cost in (None, 0, 1, 2):
                with self.subTest(caller=caller, cost=cost):
                    self.profile = self.profile.parent / (caller + str(cost))
                    self.reopen()
                    self.project(register=False)
                    self.contract = replace(self.contract, max_units=1)
                    self.call("register_objective", self.contract, caller="local-owner")
                    self.call("define_plan", "goal", 1, ((),), caller="local-owner")
                    self.prepare(caller, "one")
                    self.start = replace(self.start, prompt_units=cost)
                    self.sent.clear()
                    if self.job:
                        self.assertEqual(self.desktop(True), cost is not None)
                    self.assertEqual(self.desktop(), cost in (0, 1))
                    self.reopen()
                    self.assertEqual(self.call("usage", "goal")["units"], int(cost == 1))
                    self.assertEqual(sum(m == "turn/start" for _, m, _ in self.sent), int(cost in (0, 1)))

    def test_reconnect_replaces_only_never_reserved_session(self):
        self.worktree()
        self.project()
        self.prepare("agents", "one")
        checks = iter([True, False])
        self.assertFalse(self.desktop(True, current=lambda: next(checks)))
        old = self.call("status", "create_session-one")
        self.assertEqual(old.state, "queued")
        self.owner.transport_generation += 1
        self.assertTrue(self.desktop(True))
        self.reopen()
        self.assertEqual(self.call("status", old.action.action_id).state, "superseded")
        self.assertEqual(self.call("usage", "goal")["assignments"], 1)
        self.assertEqual(len(self.sent), 1)

    def test_chat_pin_and_desktop_identifier_boundary(self):
        self.worktree()
        self.project(register=False)
        self.contract = replace(self.contract, baseline=self.tree.head)
        self.call("register_objective", self.contract, caller="local-owner")
        self.call("define_plan", "goal", 1, ((),), caller="local-owner")
        self.prepare("chat", "one")
        run = self.start.run
        for length, allowed in ((506, False), (505, True)):
            self.start = replace(self.start, run=replace(run, run_id="r" * length))
            self.assertEqual(self.desktop(), allowed)
        self.assertEqual(len(self.sent), 1)

    def test_owner_change_after_reservation_before_ui(self):
        from execution_ledger import ExecutionLedger
        self.project()
        self.prepare("chat", "one")
        peer = ExecutionLedger(self.profile, self.workspace)
        original = self.wait
        def intercept(results):
            while not results:
                callback = self.ui.get(timeout=5)
                try:
                    status = peer.status("launch-one")
                except KeyError:
                    status = None
                if status and status.last_event == "reserved" and peer.usage("goal")["mode"] == "active":
                    peer.set_mode("goal", 1, "revoked", caller="local-owner")
                callback()
            return results.pop()
        self.wait = intercept
        self.assertFalse(self.desktop())
        self.wait = original
        self.assertEqual(peer.usage("goal")["mode"], "revoked")
        self.assertEqual(self.sent, [])

    def test_live_session_cannot_be_displaced_by_api(self):
        from execution_ledger import ExecutionLedger, Restricted
        self.worktree()
        self.project()
        self.prepare("agents", "one")
        checks = iter([True, False])
        self.assertFalse(self.desktop(True, current=lambda: next(checks)))
        db = ExecutionLedger(self.profile, self.workspace)
        peer = DesktopOrchestration(self.profile, Queue().put, lambda _: None)
        self.addCleanup(peer.api.close, wait=True)
        self.addCleanup(peer.close)
        peer.connection(1)
        peer._lease.hold()
        old = db.status("create_session-one")
        replacement = replace(old.action, action_id="peer", input_ref=peer._lease.key)
        before = db.changes_since()
        with self.assertRaises(Restricted):
            db.admit_action(self.start.run, self.start.attempt, replacement, old.action)
        self.assertEqual(db.changes_since(), before)
        self.assertTrue(self.desktop(True))
        self.assertEqual(db.status(old.action.action_id).state, "confirmed")
        self.assertEqual(len(self.sent), 1)

    def test_writable_chat_requires_unchanged_pinned_project(self):
        self.worktree()
        self.project(register=False)
        policy = ("workspace-write", "on-request")
        self.contract = replace(self.contract, baseline=self.tree.head, sandbox=policy[0])
        self.call("register_objective", self.contract, caller="local-owner")
        self.call("define_plan", "goal", 1, ((),), caller="local-owner")
        self.prepare("chat", "one")
        self.owner.active_sandbox_mode = policy[0]
        self.params.update(turn_permissions(*policy, self.workspace))
        results = []
        def request(method, params, done, failed):
            self.sent.append(method)
            done(dict(threadId=self.thread, turn=dict(id=self.turn, status="inProgress", items=[])))
        rpc(self.owner, None, "turn/start", self.params, results.append, results.append,
            request=request, current=lambda: True, planned=self.start,
            policy=policy, task=self.start.run.task_id)
        self.assertIsInstance(self.wait(results), dict)
        self.assertEqual(self.sent, ["turn/start"])

    def test_second_notification_batch_checks_all_names(self):
        import struct
        from unittest.mock import patch
        from worktree_model import _TargetWatch
        def event(name):
            return struct.pack("iIII16s", 1, 2, 0, 16, name)
        watch = _TargetWatch()
        self.addCleanup(watch.close)
        watch._entries[1] = {b"HEAD"}
        other = event(b"peer")
        target = event(b"HEAD")
        for rest, expected in (([other], True), ([other + target], False),
                               ([other * 128, target], False),
                               ([other * 128, other], True),
                               ([struct.pack("iIII", -1, 0x4000, 0, 0)], False)):
            with self.subTest(expected=expected), patch("os.read", side_effect=[other] + rest):
                self.assertEqual(watch.unchanged(), expected)
