from dataclasses import replace
from pathlib import Path
import unittest

import test_assignment_queue as harness
from verified_workflow import Step, Proof, Progress, Restricted, define, advance
from worktree_model import validate_target


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        t = self.t = harness.QueueTests()
        t.setUp()
        self.addCleanup(t.doCleanups)
        t.setup_plan(3, 3, ((2, 3), (), ()), sandbox="workspace-write")
        self.ui, self.c = t.ui, t.contract
        self.steps = (Step(t.jobs[0], ("check",)), Step(t.jobs[1], ("build",), ("a",)),
                      Step(t.jobs[2], ("build",), ("b",)))
        self.sent, self.proofs = [], {}

    def start(self):
        self.key = self.ui.call("submit", lambda db: define(db, self.c, self.steps, caller=self.c.owner))
        self.assertIsInstance(self.key, str, repr(self.key))
        self.assertIsInstance(self.tick(), Progress)
        self.assertEqual(len(self.sent), 2)

    def tick(self, terminal=None, **opts):
        defaults = dict(collect=lambda d, e: self.proofs.get(e.run.run_id),
                        verify=lambda *args: True, current_capacity=lambda: 3,
                        current=lambda j: True, authorise=lambda *a: True,
                        send=lambda d: self.sent.append(d) or True)
        self.assertTrue(advance(self.ui.api, self.c, self.key, self.steps, terminal=terminal,
                                done=self.ui.results.append, failed=self.ui.results.append,
                                **(defaults | opts)))
        return self.ui.wait()

    def proof(self, i, path=None):
        d = self.sent[i]
        s = d.step
        a = s.job.action
        turn = "turn-" + a.run_id
        self.assertEqual(self.ui.call("receipt", a, thread=a.thread, turn=turn).state, "confirmed")
        commit = ""
        if s.outputs:
            root = Path(s.job.tree.path)
            name = path or s.outputs[0]
            (root / name).write_text(name.upper())
            self.t.git("add", name, path=root)
            self.t.git("commit", "-qm", "implementation", path=root)
            commit = validate_target(self.ui.workspace, str(root)).head
        self.proofs[a.run_id] = Proof(a.run_id, a.thread, turn, d.snapshot.revision, commit,
                                      ((s.commands[0], 0),), ("log-" + turn,))
        return a.run_id, a.thread, turn, "completed"

    def test_restart_fan_in_and_completion(self):
        self.start()
        self.assertEqual(len(self.tick(self.proof(0)).verified), 1)
        rid, thread, turn, outcome = self.proof(1)
        self.ui.call("finish", rid, thread=thread, turn=turn, outcome=outcome)
        self.ui.reopen()
        del self.proofs["r1"]
        self.assertEqual(len(self.tick().verified), 2)
        d = self.sent[2]
        self.assertEqual([h.changed for h in d.parents], [("a",), ("b",)])
        self.assertEqual(d.snapshot.read("a") + d.snapshot.read("b"), b"AB")
        self.assertTrue(self.tick(self.proof(2)).complete)
        self.ui.reopen()
        self.proofs.clear()
        self.assertTrue(self.tick().complete)
        self.assertEqual(len(self.sent), 3)
        self.assertEqual(self.ui.call("usage", "objective")["units"], 3)

    def test_chat_implementation_agent_testing(self):
        t = harness.QueueTests()
        t.setUp()
        self.addCleanup(t.doCleanups)
        t.setup_plan(2, 2, ((), (1,)), sandbox="workspace-write")
        self.t, self.ui, self.c = t, t.ui, t.contract
        self.steps = (Step(t.jobs[0], ("build",), ("a",)), Step(t.jobs[1], ("test",)))
        self.key = self.ui.call("submit", lambda db: define(db, self.c, self.steps, caller=self.c.owner))
        self.assertIsInstance(self.tick(), Progress)
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(len(self.tick(self.proof(0)).verified), 1)
        self.assertEqual(self.sent[1].snapshot.read("a"), b"A")
        self.assertTrue(self.tick(self.proof(1)).complete)

    def amend_case(self, producer, mode):
        t = harness.QueueTests()
        t.setUp()
        self.addCleanup(t.doCleanups)
        deps = ((), (1,)) if producer == 0 else ((2,), ())
        t.setup_plan(2, 2, deps, sandbox="workspace-write")
        self.t, self.ui, self.c = t, t.ui, t.contract
        self.sent, self.proofs = [], {}
        tester = 1 - producer
        jobs = list(t.jobs)
        cost = 2 if mode == "increase" else 1
        jobs[producer] = replace(jobs[producer], action=replace(jobs[producer].action, units=cost))
        if mode == "lower":
            jobs[tester] = replace(jobs[tester], action=replace(jobs[tester].action, units=0))
        self.steps = tuple(Step(j, ("build",), ("a",)) if i == producer else Step(j, ("check",))
                           for i, j in enumerate(jobs))

        def save(steps):
            return self.ui.call("submit", lambda db: define(db, self.c, steps, caller=self.c.owner))

        self.key = save(self.steps)
        self.assertEqual(len(self.tick().dispatched), 1)
        result = self.tick(self.proof(0), current_capacity=lambda: 0 if mode != "increase" else 2)
        parent, = result.verified
        self.assertEqual(len(self.sent), 1)
        changes = dict(increase=dict(max_units=3), lower=dict(max_units=1),
                       deadline=dict(max_seconds=500), scope=dict(exclusions=("changed",)))
        new = replace(self.c, version=2, **changes[mode])
        self.assertEqual(self.ui.call("amend_objective", new, caller=new.owner), new)
        self.ui.reopen()
        self.assertIsInstance(self.tick(), Restricted)
        self.c = new
        pending = jobs[tester]
        run = replace(pending.run, version=2, run_id="new", assignment_id="next", task_id="test")
        job = replace(pending, run=run, action=replace(pending.action, run_id="new", action_id="test"))
        self.steps = tuple(s if i == producer else replace(s, job=job) for i, s in enumerate(self.steps))
        self.assertIsInstance(save(tuple(replace(s, commands=("changed",)) for s in self.steps)), Restricted)
        self.key = save(self.steps)
        if mode == "scope":
            self.assertIsInstance(self.key, Restricted)
            return
        self.assertIsInstance(self.key, str, repr(self.key))
        self.ui.reopen()
        self.proofs.clear()
        self.assertEqual(self.tick().verified, (parent,))
        self.assertEqual(self.sent[-1].parents, (parent,))
        self.assertEqual(self.sent[-1].snapshot.read("a"), b"A")
        self.assertTrue(self.tick(self.proof(1)).complete)
        self.ui.reopen()
        self.assertTrue(self.tick().complete)
        self.assertEqual(len(self.sent), 2)
        usage = self.ui.call("usage", "objective")
        self.assertEqual((usage["assignments"], usage["units"]), (2, cost + job.action.units))

    def test_limit_amendments_retain_verified_producer(self):
        for i in (0, 1):
            for mode in ("increase", "lower", "deadline", "scope"):
                with self.subTest(producer=i, mode=mode):
                    self.amend_case(i, mode)

    def test_missing_blob_recover_without_tester_charge(self):
        from verified_workflow import manifest
        self.start()
        self.tick(self.proof(0))
        terminal = self.proof(1)
        self.tick(terminal, current_capacity=lambda: 0)
        oid = manifest(self.ui.workspace, self.proofs["r1"].commit)["a"][1]
        obj = self.t.root / ".git" / "objects" / oid[:2] / oid[2:]
        held = obj.rename(obj.with_suffix(".held"))
        self.assertIsInstance(self.tick(), RuntimeError)
        self.assertEqual(len(self.sent), 2)
        usage = self.ui.call("usage", "objective")
        self.assertEqual((usage["assignments"], usage["units"]), (2, 2))
        held.rename(obj)
        self.ui.reopen()
        self.assertEqual(len(self.tick().dispatched), 1)
        self.assertTrue(self.tick(self.proof(2)).complete)

    def test_outside_scope(self):
        self.start()
        self.assertIsInstance(self.tick(self.proof(0, "wrong")), Restricted)

    def test_evidence_controls(self):
        self.start()
        terminal = self.proof(0)
        original = self.proofs.pop("r1")
        self.assertFalse(self.tick(terminal).verified)
        for change in (dict(turn="wrong"), dict(revision="wrong"), dict(thread="wrong"),
                       dict(commands=()), dict(commands=(("build", 1),)),
                       dict(unresolved=("missing",)), dict(evidence=())):
            self.proofs["r1"] = replace(original, **change)
            self.assertIsInstance(self.tick(), Restricted)
        self.proofs["r1"] = original
        self.assertIsInstance(self.tick(verify=lambda *a: False), Restricted)
        self.assertEqual(len(self.sent), 2)

    def test_overlap(self):
        steps = self.steps[:2] + (replace(self.steps[2], outputs=("a/sub",)),)
        self.assertIsInstance(self.ui.call("submit", lambda db: define(db, self.c, steps,
                              caller=self.c.owner)), Restricted)

    def test_plain_queue_and_changed_definition(self):
        self.start()
        self.t.key = self.key
        self.assertIsInstance(self.t.tick(), harness.Conflict)
        self.steps = (replace(self.steps[0], commands=("other",)),) + self.steps[1:]
        self.assertIsInstance(self.tick(), harness.Conflict)

    def test_process_exit_after_durable_write(self):
        from multiprocessing import get_context
        self.start()
        rid, thread, turn, outcome = self.proof(0)
        self.ui.call("finish", rid, thread=thread, turn=turn, outcome=outcome)
        self.ui.api.close(wait=True)
        worker = get_context("spawn").Process(target=crash_before_assessment,
                    args=(self.ui.directory, self.c, self.key, self.steps, self.proofs))
        worker.start()
        worker.join(12)
        if worker.is_alive():
            worker.kill()
            worker.join()
        self.assertEqual(worker.exitcode, 37)
        self.ui.reopen()
        self.proofs.clear()
        self.assertIsInstance(self.tick(verify=lambda *a: False), Restricted)
        self.assertEqual(len(self.tick().verified), 1)
        self.assertEqual(len(self.tick(self.proof(1)).verified), 2)
        self.assertTrue(self.tick(self.proof(2)).complete)
        self.assertEqual(len(self.sent), 3)

    def test_corrupt_receipt(self):
        self.start()
        self.assertEqual(len(self.tick(self.proof(0)).verified), 1)
        receipt, = self.ui.directory.rglob("proof-*.json")
        receipt.write_text(receipt.read_text().replace("log-turn", "fake-turn"))
        self.ui.reopen()
        self.assertIsInstance(self.tick(self.proof(1)), Restricted)
        self.assertEqual(len(self.sent), 2)

    def test_wrong_test_snapshot(self):
        self.start()
        self.tick(self.proof(0))
        self.tick(self.proof(1))
        terminal = self.proof(2)
        self.proofs["r0"] = replace(self.proofs["r0"], revision=self.c.baseline)
        self.assertIsInstance(self.tick(terminal), Restricted)

    def test_independent_pass_cannot_substitute_for_proof(self):
        self.start()
        rid, thread, turn, outcome = self.proof(0)
        self.ui.call("finish", rid, thread=thread, turn=turn, outcome=outcome)
        self.ui.call("assess", harness.Assessment(rid, "passed", "other", "external"),
                     caller=self.c.owner)
        self.assertIsInstance(self.tick(self.proof(1)), Restricted)
        self.assertEqual(len(self.sent), 2)


def crash_before_assessment(directory, contract, key, steps, proofs):
    import os
    from execution_ledger import ExecutionLedger
    from verified_workflow import prepare

    class Interrupted(ExecutionLedger):
        def assess(self, *args, **kwargs):
            os._exit(37)

    prepare(Interrupted(directory, contract.workspace), contract, key, steps,
            lambda d, e: proofs[e.run.run_id], lambda *a: True)
