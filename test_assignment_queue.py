"""Real worker, disposable Git worktrees and deterministic transport receipts."""
from dataclasses import replace
from pathlib import Path
import subprocess
import unittest

from assignment_queue import Assignment, QueueView
from cycle_policy import Assessment, Attempt
from execution_ledger import Action, Run, Conflict, Restricted
from worktree_model import validate_target
import test_orchestration_api as harness


class QueueTests(unittest.TestCase):
    def setUp(self):
        ui = self.ui = harness.OrchestrationTests()
        ui.setUp()
        self.addCleanup(ui.doCleanups)
        self.root = Path(ui.workspace)
        self.root.mkdir()
        self.git("init", "-q", "-b", "main")
        self.git("commit", "--allow-empty", "-qm", "fixture")
        self.trees = [validate_target(ui.workspace, ui.workspace)]
        self.limit = 4
        self.sent = []

    def git(self, *args, path=None):
        subprocess.run(["git", "-C", str(path or self.root), "-c", "user.name=Fixture",
                        "-c", "user.email=fixture@example.invalid", "-c", "core.hooksPath=/dev/null",
                        "-c", "commit.gpgSign=false", *args], check=True)

    def setup_plan(self, n=2, paths=1, dependencies=None, **kwargs):
        for i in range(1, paths):
            p = self.root.parent / f"tree{i}"
            self.git("worktree", "add", "-q", "-b", f"worker{i}", str(p))
            self.trees.append(validate_target(self.ui.workspace, str(p)))
        self.contract = c = replace(self.ui.contract, criteria=tuple(f"test{i}" for i in range(n)),
                                    max_assignments=n, max_agents=4, max_units=n,
                                    baseline=self.trees[0].head, **kwargs)
        self.assertEqual(self.ui.call("register_objective", c, caller=c.owner), c)
        deps = dependencies or ((),) * n
        self.assertEqual(self.ui.call("define_plan", "objective", 1, deps, caller=c.owner), deps)
        def job(i):
            tree = self.trees[i % paths]
            caller = "chat" if tree.main else "agents"
            run = Run(f"r{i}", "objective", 1, f"job{i}", caller, tree.path, task_id=f"task{i}")
            attempt = Attempt(i+1, "build", f"input{i}", "compile", "result")
            action = Action(f"a{i}", run.run_id, caller, "launch", attempt.revision, f"thread{i}", units=1)
            return Assignment(run, attempt, action, tree)
        self.jobs = tuple(job(i) for i in range(n))

    def save(self):
        self.key = self.ui.call("schedule", self.contract, self.jobs, caller=self.contract.owner)
        self.assertIsInstance(self.key, str, repr(self.key))

    def view(self):
        return self.ui.call("queue_view", self.contract, self.key, capacity=self.limit)

    def tick(self, **options):
        defaults = dict(capacity=self.limit, current_capacity=lambda: self.limit, current=lambda _: True,
                        authorise=lambda *_: True, send=lambda job: self.sent.append(job) or True)
        return self.ui.call("dispatch_next", self.contract, self.key, **(defaults | options))

    def complete(self, job, result="passed"):
        a = job.action
        target = dict(thread=a.thread, turn="turn-" + a.run_id)
        self.assertEqual(self.ui.call("receipt", a, **target).state, "confirmed")
        self.assertEqual(self.ui.call("finish", a.run_id, outcome="completed", **target).phase, "completed")
        report = Assessment(a.run_id, result, "proof-" + a.run_id, "test result",
                            failure="" if result == "passed" else "failed test")
        self.assertEqual(self.ui.call("assess", report, caller=self.contract.owner), report)

    def test_25_assignments_dynamic_capacity_and_restart(self):
        self.setup_plan(25, 4, sandbox="workspace-write")
        self.save()
        self.assertEqual(len(self.view().ready), 4)
        self.assertEqual(self.ui.call("usage", "objective")["assignments"], 0)
        results = self.ui.call("fill_slots", self.contract, self.key, capacity=self.limit,
                               current_capacity=lambda: self.limit, current=lambda _: True,
                               authorise=lambda *_: True, send=lambda job: self.sent.append(job) or True)
        self.assertEqual([r.last_event for r in results], ["dispatched"] * 4)
        self.ui.reopen()
        self.limit = 2
        self.assertFalse(self.tick().ready)
        for job in self.sent[:3]:
            self.complete(job)
        self.assertEqual(len(self.view().ready), 1)
        self.assertEqual(self.tick().last_event, "dispatched")
        self.assertFalse(self.tick().ready)
        self.limit = 4
        self.assertEqual(len(self.view().ready), 2)
        for job in self.sent[3:]:
            self.complete(job)
        while len(self.sent) < 25:
            self.assertEqual(self.tick().last_event, "dispatched")
            self.complete(self.sent[-1])
        self.ui.reopen()
        self.assertFalse(self.tick().ready)
        self.assertEqual(len(set(self.sent)), 25)
        usage = self.ui.call("usage", "objective")
        self.assertEqual((usage["assignments"], usage["units"]), (25, 25))

    def test_priority_fifo_and_blocked_dependency(self):
        self.setup_plan(4, 2, ((), (), (2,), ()))
        a,b,c,d = self.jobs
        self.jobs = (a, replace(b, priority=5), replace(c, priority=10), replace(d, priority=5))
        self.save()
        self.assertEqual(self.tick().action, b.action)
        self.complete(b, "failed")
        self.ui.reopen()
        self.assertEqual(self.tick().action, d.action)
        self.assertEqual(self.tick().action, a.action)
        self.assertEqual(dict(self.view().waiting)["r2"], "blocked")

    def test_owner_pause_and_revocation(self):
        self.setup_plan()
        self.save()
        for mode in ("paused", "revoked"):
            self.ui.call("set_mode", "objective", 1, mode, caller=self.contract.owner)
            self.assertFalse(self.tick().ready)
        self.assertFalse(self.sent)

    def test_changed_capacity_preflight_and_queued_recovery(self):
        self.setup_plan(1)
        self.save()
        self.assertIsInstance(self.tick(current_capacity=lambda: 0), Restricted)
        self.assertEqual(self.ui.call("usage", "objective")["units"], 0)
        self.ui.reopen()
        self.assertEqual(self.tick().action, self.jobs[0].action)
        self.assertEqual(self.sent, list(self.jobs))

    def test_lost_reply_never_replays(self):
        self.setup_plan()
        self.save()
        def lose(job):
            self.sent.append(job)
            raise TimeoutError()
        self.assertIsInstance(self.tick(send=lose), Exception)
        self.ui.reopen()
        self.assertEqual(dict(self.tick().waiting)["r0"], "reconcile")
        self.assertEqual(len(self.sent), 1)

    def test_mismatched_schedule_cannot_replace_saved_order(self):
        self.setup_plan()
        self.save()
        self.assertIsInstance(self.ui.call("schedule", self.contract, self.jobs[::-1],
                                          caller=self.contract.owner), Conflict)
        self.assertIsInstance(self.ui.call("schedule", self.contract, self.jobs, caller="peer"), Restricted)
        self.assertIsInstance(self.ui.call("queue_view", self.contract, "other", capacity=4), Conflict)
        path, = self.ui.directory.rglob("queue-*.json")
        path.write_text("{}")
        self.assertIsInstance(self.tick(), Conflict)
        self.assertFalse(self.sent)

    def test_changed_head_skips_only_affected_work(self):
        self.setup_plan(2, 2)
        self.save()
        self.git("commit", "--allow-empty", "-qm", "changed")
        self.assertEqual(self.tick().action, self.jobs[1].action)
        self.assertEqual(dict(self.tick().waiting)["r0"], "worktree")
        self.assertEqual(len(self.sent), 1)

    def test_concurrent_workers_one_slot_one_charge(self):
        self.setup_plan(2, 2)
        self.save()
        peer = self.ui.open()
        for api in (self.ui.api, peer):
            self.assertTrue(self.ui.enqueue(
                "dispatch_next", self.contract, self.key, api=api, capacity=1, current_capacity=lambda: 1,
                current=lambda _: True, authorise=lambda *_: True, send=lambda job: self.sent.append(job) or True))
        results = [self.ui.wait(), self.ui.wait()]
        self.assertTrue(all(not isinstance(r, Exception) for r in results), results)
        self.assertEqual(self.sent, [self.jobs[0]])
        self.assertEqual(self.ui.call("usage", "objective")["units"], 1)
        self.assertEqual(self.ui.call("usage", "objective")["assignments"], 1)

    def test_approval_required_to_unblock_dependent_work(self):
        self.setup_plan(2, 2, ((), (1,)))
        self.save()
        self.tick()
        a = self.jobs[0].action
        target = dict(thread=a.thread, turn="turn")
        self.ui.call("receipt", a, **target)
        self.ui.call("finish", a.run_id, outcome="completed", **target)
        self.ui.reopen()
        self.assertEqual(dict(self.tick().waiting)["r1"], "blocked")
        passed = Assessment("r0", "passed", "proof", "verified")
        self.assertEqual(self.ui.call("assess", passed, caller=self.contract.owner), passed)
        self.assertEqual(self.tick().action, self.jobs[1].action)

    def test_changed_head_after_reservation(self):
        self.setup_plan(1)
        self.save()
        calls = []
        def check(job):
            calls.append(job)
            if len(calls) == 2:
                self.git("commit", "--allow-empty", "-qm", "changed")
            return True
        self.assertIsInstance(self.tick(current=check), Restricted)
        self.assertEqual(len(calls), 2)
        self.assertEqual(self.sent, [])
        self.ui.reopen()
        self.assertEqual(dict(self.tick().waiting)["r0"], "rejected")

    def test_changed_contract_requires_new_schedule(self):
        self.setup_plan()
        self.save()
        changed = replace(self.contract, version=2)
        self.assertEqual(self.ui.call("amend_objective", changed, caller=changed.owner), changed)
        self.assertIsInstance(self.tick(), Restricted)
        self.assertFalse(self.sent)

    def test_distinct_worktrees_cannot_share_a_conversation(self):
        self.setup_plan(2, 2)
        a,b = self.jobs
        self.jobs = a, replace(b, action=replace(b.action, thread=a.action.thread))
        self.save()
        self.assertEqual(self.view().ready, (a,))
        self.tick()
        self.assertEqual(dict(self.tick().waiting)["r1"], "occupied")
        self.assertEqual(self.sent, [a])

    def test_reduced_capacity_before_final_send(self):
        self.setup_plan()
        self.save()
        limits = iter((4, 0))
        self.assertIsInstance(self.tick(current_capacity=lambda: next(limits)), Restricted)
        self.assertEqual(self.sent, [])
        self.assertEqual(self.ui.call("usage", "objective")["units"], 1)

    def test_deadline_after_last_live_check(self):
        from unittest.mock import patch
        self.setup_plan(1)
        self.save()
        start = self.ui.call("usage", "objective")["created"]
        deadline = start + self.contract.max_seconds * 10**9
        checks = []
        with patch("execution_ledger.time.time_ns", return_value=deadline - 1) as clock:
            def current(job):
                checks.append(job)
                if len(checks) == 2:
                    clock.return_value = deadline
                return True
            self.assertIsInstance(self.tick(current=current), Restricted)
        self.assertEqual(len(checks), 2)
        self.ui.reopen()
        self.assertEqual(self.ui.call("status", "a0").last_event, "rejected")
        self.assertEqual(self.ui.call("usage", "objective")["units"], 1)
        self.assertEqual(self.view().occupied, 0)
        self.assertFalse(self.sent)

    def test_expiry_in_monitor_after_refresh(self):
        from unittest.mock import patch
        from worktree_model import _TargetWatch
        self.git("branch", "-m", "team/selected")
        self.git("pack-refs", "--all", "--prune")
        self.trees[0] = validate_target(self.ui.workspace, self.ui.workspace)
        self.setup_plan(1)
        self.save()
        deadline = self.ui.call("usage", "objective")["created"] + self.contract.max_seconds * 10**9
        checks = []
        original = _TargetWatch.unchanged
        def current(job):
            checks.append(job)
            if len(checks) == 2:
                self.git("branch", "team/peer")
            return True
        with patch("execution_ledger.time.time_ns", return_value=deadline - 1) as clock:
            def monitor(watch):
                ok = original(watch)
                if len(checks) == 3 and ok:
                    clock.return_value = deadline
                return ok
            with patch.object(_TargetWatch, "unchanged", monitor):
                self.assertIsInstance(self.tick(current=current), Restricted)
        self.assertEqual(len(checks), 3)
        self.assertEqual(self.ui.call("status", "a0").last_event, "rejected")
        self.assertFalse(self.sent)

    def test_free_work_after_allowance_reduced_below_spending(self):
        self.setup_plan(3, 2)
        first, paid, free = self.jobs
        first = replace(first, action=replace(first.action, units=2))
        self.jobs = (first,)
        self.save()
        self.assertEqual(self.tick().action, first.action)
        self.complete(first)
        self.contract = replace(self.contract, version=2, max_units=1)
        self.assertEqual(self.ui.call("amend_objective", self.contract,
                                      caller=self.contract.owner), self.contract)
        self.jobs = (replace(paid, run=replace(paid.run, version=2), priority=100),
                     replace(free, run=replace(free.run, version=2), action=replace(free.action, units=0)))
        self.save()
        self.ui.reopen()
        self.assertEqual(dict(self.view().waiting)["r1"], "budget")
        self.assertEqual(self.tick().action, self.jobs[1].action)
        self.assertEqual(self.sent, [first, self.jobs[1]])
        self.assertEqual(self.ui.call("usage", "objective")["units"], 2)

    def test_duplicate_task_rejected_before_persistence(self):
        self.setup_plan(2, 2)
        a, b = self.jobs
        duplicate = replace(b, run=replace(b.run, task_id=a.run.task_id))
        self.assertIsInstance(self.ui.call("schedule", self.contract, (a, duplicate),
                                          caller=self.contract.owner), Conflict)
        self.assertFalse(list(self.ui.directory.rglob("queue-*.json")))
        self.assertEqual(self.ui.call("usage", "objective")["assignments"], 0)
        self.save()
        self.assertEqual(self.view().ready, self.jobs)
