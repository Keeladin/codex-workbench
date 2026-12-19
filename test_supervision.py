"""Contract tests for the shared, display-independent supervision boundary."""
from dataclasses import replace
from itertools import product
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import Mock

from execution_evidence import Admission, ExecutionEvidence, InterruptResult, RequestLedger
from supervision import Capture, Controls, ExecutionState, Workspace


def state(**fields):
    return replace(ExecutionState(
        thread="t", turn="a", phase="running", live=True, checking=False, launching=False,
        unresolved=False, policy_verified=True, activity_complete=True,
        assignment="a", linked_task=True), **fields)


def controls(authority, **fields):
    return replace(Controls(
        authority=authority, connected=True, generation=1, sandbox="read-only",
        approval="on-request", steering=False, blocked=False), **fields)


class SupervisionContract(unittest.TestCase):
    def test_the_core_has_no_display_transport_or_storage_dependency(self):
        code = """import sys
sys.path.insert(0,sys.argv[1])
import execution_flow, supervision, reconciliation, session_controller, execution_evidence
assert not {'gi','workbench','backend','agent_pool_ui','workflow_ui','private_state'} & sys.modules.keys()
"""
        subprocess.run([sys.executable, "-IB", "-c", code, str(Path(__file__).resolve().parent)],
                       check=True, timeout=10)

    def test_1024_active_combinations(self):
        for bits in product((False, True), repeat=10):
            live, checking, launch, unresolved, policy, complete, owns, disputed, newer, stop = bits
            evidence = ExecutionEvidence("t")
            if stop:
                evidence.begin_interrupt("a", 1)
            a = state(live=live, checking=checking, launching=launch, unresolved=unresolved,
                      policy_verified=policy, activity_complete=complete, disputed=disputed,
                      assignment="a" if owns else "b", superseded=newer).decide(evidence)
            c = controls(a)
            exact = live and not (checking or launch or unresolved or stop)
            interact = exact and owns and policy and complete and not (disputed or newer)
            self.assertTrue(a.occupied, bits)
            self.assertEqual(c.can_stop, exact, bits)
            self.assertEqual(c.can_steer, interact, bits)
            self.assertEqual(c.can_answer("t", "a"), interact, bits)
            self.assertFalse(c.can_answer("t", "b") or c.can_answer("u", "a"), bits)
            self.assertFalse(c.can_answer("t", "a", held=True), bits)
            self.assertFalse(a.execution.can_checkpoint or a.checkpoint_pending, bits)
            self.assertFalse(replace(c, blocked=True).can_steer)
            self.assertFalse(replace(c, connected=False).can_stop)
            self.assertFalse(replace(c, connected=False).interactive)

    def test_incomplete_activity_can_hold_a_request_without_granting_it(self):
        c = controls(state(activity_complete=False).decide(ExecutionEvidence("t")))
        self.assertTrue(c.can_stop and c.can_recheck())
        self.assertTrue(c.can_queue(dict(threadId="t", turnId="a")))
        self.assertFalse(c.can_queue(dict(threadId="t", turnId="b")))
        self.assertFalse(c.can_steer or c.can_answer("t", "a"))
        self.assertNotEqual(c.target, replace(c, generation=2).target)

    def test_foreground_adoption_does_not_create_a_delegation(self):
        e = ExecutionEvidence("t")
        unowned = state(assignment=None)
        self.assertFalse(controls(unowned.decide(e)).interactive)
        adopted = replace(unowned, adopted=True)
        self.assertTrue(controls(adopted.decide(e)).interactive)
        self.assertFalse(replace(adopted, phase="completed").decide(e).execution.can_checkpoint)
        e.remember("a", "failed")
        self.assertFalse(controls(adopted.decide(e)).can_stop)
        self.assertFalse(controls(adopted.decide(e)).interactive)

    def test_idle_is_separate_from_capture(self):
        e = ExecutionEvidence("t")
        e.remember("a", "interrupted")
        turn = dict(id="a", status="interrupted", threadId="t")
        saved = state(phase="interrupted", live=False)
        def plan(snapshot, scope=("t", "a"), row=turn, linked=True):
            a = snapshot.decide(e)
            return a.checkpoint("t", row, linked, activity=scope, complete=snapshot.activity_complete)
        self.assertEqual(plan(saved), Capture.SAVE)
        partial = replace(saved, activity_complete=False)
        self.assertFalse(partial.decide(e).occupied)
        self.assertTrue(controls(partial.decide(e)).can_recheck())
        self.assertEqual(plan(partial), Capture.PENDING)
        self.assertEqual(plan(saved, None), Capture.PENDING)
        self.assertEqual(plan(saved, linked=False), Capture.WITHHOLD)
        for invalid in (dict(assignment="other"), dict(superseded=True), dict(disputed=True),
                        dict(unresolved=True), dict(checking=True), dict(phase="running")):
            self.assertEqual(plan(replace(saved, **invalid)), Capture.WITHHOLD)
        for scope in (("t", "b"), ("s", "a")):
            self.assertEqual(plan(saved, scope), Capture.WITHHOLD)
            self.assertEqual(plan(partial, scope), Capture.WITHHOLD)
        for row in (dict(turn, id="b"), dict(turn, threadId="x"), dict(turn, status="completed")):
            self.assertEqual(plan(saved, row=row), Capture.WITHHOLD)
        e.remember("a", "completed")
        self.assertEqual(plan(saved), Capture.WITHHOLD)

    def test_configurable_capacity_preserves_roster_and_recovery_guards(self):
        from supervision import agent_limit, MAX_ROSTER
        def launch(limit, running, idle=0, uncertain=False):
            jobs = [state().decide(ExecutionEvidence("t"))] * running
            jobs += [state(phase="completed",live=False).decide(ExecutionEvidence("t"))] * idle
            if uncertain:
                jobs.append(state(phase="unverified").decide(ExecutionEvidence("t")))
            return Workspace(False, tuple(jobs), False, False).allows_launch(
                connected=True, capacity=agent_limit({"agent_limit": limit}),
                roster_limit=MAX_ROSTER, error=False)
        for limit in (1, 4, 5, 8, 100):
            self.assertTrue(launch(limit, limit-1))
            self.assertFalse(launch(limit, limit))
        self.assertFalse(launch(1, 5))
        self.assertFalse(launch(100, 4, 96))
        self.assertTrue(launch(100, 4, 95))
        self.assertFalse(launch(100, 4, uncertain=True))

    def test_parallel_worktree_capacity_and_lock_ownership(self):
        def pool(**changes):
            return Workspace(False, (state(**changes).decide(ExecutionEvidence("t")),), False, False)
        options = dict(connected=True, capacity=2, roster_limit=10, error=False)
        self.assertTrue(pool().busy)
        self.assertTrue(pool().allows_launch(**options))
        self.assertFalse(pool().allows_launch(**dict(options, capacity=1)))
        for key in ("managing", "finalizing", "primary"):
            self.assertFalse(replace(pool(), **{key: True}).allows_launch(**options))
        for change in (dict(unresolved=True), dict(checking=True), dict(phase="unverified")):
            self.assertFalse(pool(**change).allows_launch(**options))
        pending = pool(phase="completed", activity_complete=False)
        self.assertFalse(pending.busy)
        self.assertTrue(pending.allows_launch(**options))

    def test_interrupt_transitions_consume_only_the_matching_callback(self):
        for accept, done, conflict, changed, unresolved in product((False, True), repeat=5):
            e = ExecutionEvidence("t")
            ticket = e.begin_interrupt("a", 1)
            row = dict(id="a", status="interrupted")
            if done or conflict:
                e.defer_completion(row)
            if conflict:
                e.defer_completion(dict(row, status="failed"))
            def deliver(generation):
                return e.settle_interrupt(ticket, generation, accept, target="b" if changed else "a",
                                          unresolved=unresolved)
            self.assertEqual(deliver(2), InterruptResult.STALE)
            self.assertIs(e.interrupt, ticket)
            expected = InterruptResult.COMPLETE if done else InterruptResult.WAIT
            if not accept or conflict or changed or unresolved:
                expected = InterruptResult.RECHECK
            self.assertEqual(deliver(1), expected)
            newer = e.begin_interrupt("b", 1)
            self.assertEqual(deliver(1), InterruptResult.STALE)
            self.assertIs(e.interrupt, newer)

    def test_request_collision_is_irreversible_for_the_connection(self):
        request = dict(threadId="t", turnId="a", itemId="old", nested={"data": [1, "secret"]})
        for mutation in (dict(threadId="u"), dict(turnId="b"), dict(itemId="new"),
                         dict(nested={"data": [True, "secret"]}), dict(command="other")):
            ledger = RequestLedger()
            rpc = Mock()
            self.assertEqual(ledger.admit(0, "m", request), Admission.NEW)
            self.assertNotIn("secret", repr(vars(ledger)))
            reordered = dict(reversed(list(request.items())))
            self.assertEqual(ledger.admit(0, "m", reordered), Admission.REPEATED)
            self.assertEqual(ledger.admit(0, "m", dict(request, **mutation)), Admission.CONFLICT)
            self.assertEqual(ledger.admit(0, "m", request), Admission.RETIRED)
            self.assertFalse(ledger.reply_once(rpc, 0, request, {"decision": "accept"}))
            self.assertEqual(rpc.mock_calls, [])
            self.assertEqual(ledger.admit("0", "m", request), Admission.NEW)
            self.assertEqual(RequestLedger().admit(0, "m", request), Admission.NEW)


if __name__ == "__main__":
    unittest.main()
