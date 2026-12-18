"""Phase 4.3 admission exercises against a real, private SQLite ledger."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from cycle_policy import Assessment, Attempt
from execution_ledger import Action, ExecutionLedger, Run
from objective_contract import ObjectiveContract


class CyclePolicyTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.state = root / "state"
        self.spec = ObjectiveContract(
            objective_id="goal", workspace=str(root), objective="Deliver the tested package",
            criteria=("Build", "Install", "Verify"), deliverables=("Package",),
            authority=("Local builds",), max_assignments=10, max_seconds=600,
            max_depth=3, max_corrections=2, max_retries=1)
        self.reopen()
        self.db.register(self.spec, caller=self.spec.owner)
        self.sent = []

    def reopen(self):
        self.db = ExecutionLedger(self.state, self.spec.workspace)

    def plan(self, dependencies=((), (), ())):
        self.db.define_plan("goal", self.spec.version, dependencies, caller=self.spec.owner)

    def assign(self, name, criterion=1, remedy="A", *, previous="", kind="initial",
               revision="v1", progress="", parent=None, caller="chat"):
        run = Run(name, "goal", self.spec.version, "work-" + name, caller,
                  self.spec.workspace, task_id="task-" + name, parent=parent)
        attempt = Attempt(criterion=criterion, remedy=remedy, revision=revision, previous=previous,
                          kind=kind, progress=progress, hypothesis="diagnose-" + name,
                          expected="check-" + name)
        self.db.create_run(run, attempt=attempt)
        return Action("launch-" + name, name, caller, "launch", revision, "thread-" + name)

    def launch(self, action):
        self.db.queue(action)
        self.db.dispatch(action, authorise=lambda *_: True, send=self.sent.append)

    def finish(self, action, outcome="completed"):
        self.launch(action)
        turn = "turn-" + action.run_id
        self.db.receipt(action, thread=action.thread, turn=turn)
        self.db.finish(action.run_id, thread=action.thread, turn=turn, outcome=outcome)

    def assess(self, name, result="failed", *, progress="", caller="local-owner"):
        report = Assessment(run_id=name, result=result, evidence="report-" + name,
                            failure="" if result == "passed" else "build-failure",
                            effect="effect-" + name, progress=progress)
        self.db.assess(report, caller=caller)

    def blocked(self, *args, **kwargs):
        before = self.db.changes_since()
        with self.assertRaises(ValueError):
            self.assign(*args, **kwargs)
        self.assertEqual(self.db.changes_since(), before)

    def test_dependency_graph_rejects_direct_and_transitive_cycles_atomically(self):
        original = self.db.changes_since()
        for graph in (((1,), (), ()), ((2,), (3,), (1,)), ((), (3,), (2,)),
                      ((), (4,), ()), ((), (True,), ()), ((), (1, 1), ()), ((), ())):
            with self.subTest(graph=graph):
                with self.assertRaises(ValueError):
                    self.plan(graph)
                self.assertEqual(self.db.changes_since(), original)
        self.plan(((3,), (3,), ()))
        self.blocked("wait", 1)
        self.finish(self.assign("prerequisite", 3))
        self.assess("prerequisite", "passed")
        self.reopen()
        self.assign("ready", 1)
        self.assign("other", 2)

    def test_only_owner_defines_graph_before_work_and_order_is_immutable(self):
        with self.assertRaises(ValueError):
            self.db.define_plan("goal", 1, ((), (), ()), caller="agents")
        self.plan()
        before = self.db.changes_since()
        self.plan()
        with self.assertRaises(ValueError):
            self.plan(((), (1,), ()))
        changed = replace(self.spec, version=2, criteria=tuple(reversed(self.spec.criteria)))
        with self.assertRaises(ValueError):
            self.db.amend(changed, caller=self.spec.owner)
        self.assertEqual(self.db.changes_since(), before)

    def test_no_plan_bypass_or_substitution_of_launch_revision(self):
        self.plan()
        with self.assertRaises(ValueError):
            self.db.create_run(Run("plain", "goal", 1, "alias", "agents", self.spec.workspace))
        action = self.assign("bound")
        with self.assertRaises(ValueError):
            self.launch(replace(action, input_ref="other"))
        self.assertEqual(self.sent, [])
        self.finish(action)
        self.assertEqual(self.sent, [action])

    def test_unresolved_ancestor_and_renamed_start_cannot_reclaim_criterion(self):
        self.plan()
        self.assign("root", 1)
        self.assign("child", 2, parent="root", caller="agents")
        self.reopen()
        self.blocked("loop", 1, parent="child", caller="agents")
        self.blocked("alias", 1)
        self.assign("sibling", 3, parent="root")
        self.assertEqual(self.db.usage("goal")["assignments"], 3)

    def test_missing_or_disputed_assessment_preserves_independent_work(self):
        self.plan(((), (1,), ()))
        self.finish(self.assign("first"))
        self.blocked("dependent", 2)
        self.blocked("guess", remedy="B", previous="first", kind="correction")
        self.assess("first", "disputed")
        self.reopen()
        self.blocked("dependent", 2)
        self.blocked("guess", remedy="B", previous="first", kind="correction")
        self.finish(self.assign("independent", 3))

    def test_dispute_resolution_requires_fresh_evidence_and_keeps_both_receipts(self):
        self.plan(((), (1,), ()))
        self.finish(self.assign("attempt"))
        report = Assessment("attempt", "disputed", "report", "Review failed",
                            failure="  Missing   SIGNATURE ", artifacts=("package",))
        self.db.assess(report, caller=self.spec.owner)
        self.reopen()
        resolved = replace(report, result="passed", failure="", effect="Signature confirmed")
        with self.assertRaises(ValueError):
            self.db.assess(resolved, caller=self.spec.owner)
        self.blocked("dependent", 2)
        self.db.assess(replace(resolved, evidence="fresh"), caller=self.spec.owner)
        self.reopen()
        reports = self.db.plan_status("goal")["history"][0]["reports"]
        self.assertEqual([r["result"] for r in reports], ["disputed", "passed"])
        self.assertEqual(reports[0]["normalised_failure"], "missing signature")
        self.assertEqual(reports[0]["artifacts"], ("package",))
        self.assign("dependent", 2)

    def test_only_trusted_evaluation_can_release_completed_work(self):
        self.plan(((), (1,), (1, 2)))
        action = self.assign("first")
        with self.assertRaises(ValueError):
            self.assess("first", "passed")
        self.finish(action)
        for caller in ("chat", "agents"):
            with self.assertRaises(ValueError):
                self.assess("first", "passed", caller=caller)
        self.blocked("dependent", 2)
        self.assess("first", "passed")
        before = self.db.changes_since()
        self.reopen()
        self.assess("first", "passed")
        with self.assertRaises(ValueError):
            self.assess("first", "failed")
        self.assertEqual(self.db.changes_since(), before)
        self.blocked("duplicate")
        self.finish(self.assign("second", 2))
        self.blocked("third", 3)
        self.assess("second", "passed")
        self.assign("third", 3)

    def test_failed_execution_cannot_pass_a_criterion(self):
        self.plan(((), (1,), ()))
        self.finish(self.assign("first"), outcome="failed")
        with self.assertRaises(ValueError):
            self.assess("first", "passed")
        self.blocked("dependent", 2)
        self.assess("first")
        self.assign("fix", remedy="B", kind="correction", previous="first")

    def test_idle_without_outcome_cannot_justify_a_retry(self):
        self.plan()
        action = self.assign("lost")
        self.launch(action)
        self.reopen()
        self.blocked("premature", previous="lost", kind="retry")
        self.db.observe_idle("lost", thread=action.thread, expected=self.db.expected_claim("lost"),
                             verify_idle=lambda _: True)
        self.reopen()
        with self.assertRaises(ValueError):
            self.assess("lost", "transient")
        self.blocked("retry", previous="lost", kind="retry")
        self.blocked("correction", previous="lost", remedy="B", kind="correction")
        self.assertEqual(self.sent, [action])

    def test_alternating_remedies_survive_replacement_and_restart(self):
        self.plan()
        first = self.assign("first", remedy="Update cache")
        self.finish(first)
        self.assess("first")
        self.reopen()
        self.blocked("rename", remedy="Update cache", caller="agents")
        self.blocked("again", remedy="  UPDATE   Cache ", revision="rev2",
                     caller="agents", kind="correction", previous="first")
        self.blocked("retry", remedy="Update cache", previous="first", kind="retry")
        second = self.assign("replace", remedy="Rebuild", caller="agents",
                             previous="first", kind="correction")
        self.finish(second)
        self.assess("replace")
        self.reopen()
        self.blocked("ancestor", remedy="C", previous="replace", kind="correction", parent="first")
        self.blocked("loop", remedy="update cache", previous="replace", kind="correction")
        self.blocked("stale", remedy="C", previous="first", kind="correction")
        self.blocked("invented", remedy="Update cache", previous="replace",
                     kind="correction", progress="unverified")
        self.assertEqual(self.sent, [first, second])
        self.assertEqual(self.db.plan_status("goal")["remaining_corrections"], 1)

    def test_material_progress_is_bound_to_prior_result_and_never_adds_budget(self):
        self.plan()
        self.finish(self.assign("a"))
        self.assess("a", progress="new-observation")
        self.blocked("false", previous="a", kind="correction", progress="wrong-ref")
        self.finish(self.assign("b", previous="a", kind="correction", progress="new-observation"))
        with self.assertRaises(ValueError):
            self.assess("b", progress="new-observation")
        self.assess("b")
        self.reopen()
        self.blocked("stale", previous="b", kind="correction", progress="new-observation")
        self.finish(self.assign("c", remedy="B", previous="b", kind="correction"))
        self.assess("c", progress="second-observation")
        self.reopen()
        self.blocked("more", remedy="B", previous="c", kind="correction",
                     progress="second-observation", caller="agents")
        self.blocked("fresh", remedy="C", previous="c", kind="correction")
        status = self.db.plan_status("goal")
        self.assertEqual((status["corrections"], status["remaining_corrections"]), (2, 0))
        self.assertEqual(len(status["history"]), 3)
        self.assertEqual(status["criteria"][0]["state"], "exhausted")
        self.assertIn("correction", status["criteria"][0]["decision"].lower())
        self.assertEqual(status["criteria"][1]["state"], "initial")
        self.assertEqual(self.db.usage("goal")["assignments"], 3)

    def test_retry_is_a_distinct_shared_budget_for_exact_transient_failures(self):
        self.plan()
        self.finish(self.assign("first"))
        self.assess("first", "transient")
        self.blocked("reroute", previous="first", remedy="B", kind="correction")
        self.blocked("wrong-revision", previous="first", kind="retry", revision="v2")
        self.blocked("wrong-remedy", previous="first", kind="retry", remedy="other")
        self.reopen()
        self.finish(self.assign("again", previous="first", kind="retry", caller="agents"))
        self.assess("again", "transient")
        self.finish(self.assign("other", 2))
        self.assess("other", "transient")
        self.reopen()
        self.blocked("replace", previous="again", kind="retry")
        self.blocked("across", 2, previous="other", kind="retry")
        status = self.db.plan_status("goal")
        self.assertEqual((status["retries"], status["remaining_retries"]), (1, 0))
        self.assertEqual(status["remaining_corrections"], 2)

    def test_assignment_budget_caps_new_and_corrective_attempts_after_restart(self):
        self.plan()
        self.spec = replace(self.spec, version=2, max_assignments=1)
        self.db.amend(self.spec, caller=self.spec.owner)
        self.finish(self.assign("first"))
        self.assess("first", progress="diagnosis")
        self.reopen()
        self.blocked("fix", previous="first", kind="correction", progress="diagnosis")
        self.blocked("other", 2)
        status = self.db.plan_status("goal")
        self.assertEqual((status["remaining_assignments"], status["remaining_corrections"]), (0, 2))
        self.assertTrue(all(c["state"] == "exhausted" for c in status["criteria"]))

    def test_amendment_retains_spend_across_delegation_and_other_criteria(self):
        self.plan()
        self.finish(self.assign("first"))
        self.assess("first")
        self.finish(self.assign("fix", remedy="B", previous="first", kind="correction"))
        self.assess("fix")
        self.spec = replace(self.spec, version=2, max_corrections=1)
        self.db.amend(self.spec, caller=self.spec.owner)
        self.reopen()
        self.assertEqual(self.db.plan_status("goal")["remaining_corrections"], 0)
        self.blocked("retry", previous="fix", kind="correction", remedy="C")
        self.finish(self.assign("other", 2))
        self.assess("other")
        self.blocked("delegate", 2, previous="other", kind="correction", remedy="C",
                     parent="other", caller="agents")
        self.blocked("rename", 2, previous="other", kind="correction", remedy="D")
        self.assertEqual(self.db.usage("goal")["assignments"], 3)

    def test_amendment_retires_queued_correction_without_refund(self):
        self.plan()
        self.finish(self.assign("first"))
        self.assess("first")
        old = self.assign("old", remedy="B", kind="correction", previous="first")
        self.db.queue(old)
        self.spec = replace(self.spec, version=2)
        self.db.amend(self.spec, caller=self.spec.owner)
        self.reopen()
        with self.assertRaises(ValueError):
            self.launch(old)
        self.assertTrue(self.db.plan_status("goal")["history"][-1]["obsolete_unsent"])
        self.launch(self.assign("new", remedy="B", kind="correction", previous="first"))
        self.assertEqual(self.db.plan_status("goal")["remaining_corrections"], 0)
        self.assertEqual([a.run_id for a in self.sent], ["first", "new"])

    def test_conflicting_action_rolls_back_correction(self):
        self.plan()
        first = self.assign("first")
        self.finish(first)
        self.assess("first")
        run = replace(self.db.get_run("first").run, run_id="next", assignment_id="new")
        attempt = Attempt(1, "B", "v2", "cause", "effect", previous="first", kind="correction")
        with self.assertRaises(ValueError):
            self.db.admit_action(run, attempt, replace(first, run_id="next", input_ref="v2"))
        self.reopen()
        self.assertEqual(self.db.plan_status("goal")["corrections"], 0)
        self.assertEqual(len(self.db.list_runs()), 1)
