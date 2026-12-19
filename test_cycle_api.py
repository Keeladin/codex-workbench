"""Cycle admission through the real orchestration worker and simulated UI."""
from dataclasses import replace
import unittest

from cycle_policy import Assessment, Attempt
from execution_ledger import Action, Run
from orchestration_api import DeliveryUncertain
import test_orchestration_api as harness


class CycleWorkerTests(unittest.TestCase):
    def project(self, dependencies=((), ())):
        ui = harness.OrchestrationTests()
        self.addCleanup(ui.doCleanups)
        ui.setUp()
        ui.contract = replace(ui.contract, criteria=("build", "test"), max_units=30,
                              max_assignments=10, max_corrections=1, max_retries=1)
        self.assertEqual(ui.call("register_objective", ui.contract, caller="local-owner"), ui.contract)
        self.assertNotIsInstance(ui.call("define_plan", "objective", 1, dependencies,
                                         caller="local-owner"), Exception)
        return ui

    def job(self, ui, name, caller, criterion=1, *, kind="initial", previous="",
            remedy="A", revision="v1"):
        run = Run(name, "objective", 1, "job-" + name, caller, ui.workspace + "-" + name)
        attempt = Attempt(criterion=criterion, remedy=remedy, revision=revision, kind=kind,
                          previous=previous, hypothesis="cause-" + remedy, expected="effect-" + remedy)
        launch = Action("start-" + name, name, caller, "launch", revision, "thread-" + name, units=2)
        return run, attempt, launch

    def dispatch(self, ui, job, **options):
        run, attempt, launch = job
        options.setdefault("send", ui.send)
        options.setdefault("authorise", lambda *_: True)
        return ui.call("dispatch", launch, run=run, attempt=attempt, **options)

    def running(self, ui, job):
        self.assertEqual(self.dispatch(ui, job).last_event, "dispatched")
        launch = job[2]
        self.assertEqual(ui.call("receipt", launch, thread=launch.thread, turn="turn").state, "confirmed")

    def complete(self, ui, job, result):
        self.running(ui, job)
        run, _, launch = job
        self.assertEqual(ui.call("finish", run.run_id, thread=launch.thread, turn="turn",
                                 outcome="completed").phase, "completed")
        report = Assessment(run_id=run.run_id, result=result, evidence="test-" + run.run_id,
                            effect="observed-" + run.run_id, failure="" if result == "passed" else "build")
        self.assertNotIsInstance(ui.call("assess", report, caller="local-owner"), Exception)

    def test_only_planned_revision_reaches_policy_and_transport(self):
        for caller in ("chat", "agents"):
            with self.subTest(caller=caller):
                ui = self.project()
                run, attempt, launch = self.job(ui, "first", caller)
                authorised = []

                def policy(_, action, contract):
                    authorised.append(action)
                    return True

                self.assertIsInstance(ui.call("assign", run), ValueError)
                self.assertIsInstance(ui.call("dispatch", launch, run=run, authorise=policy,
                                              send=ui.send), ValueError)
                self.assertEqual(ui.call("list_runs"), ())
                self.assertEqual(ui.call("assign", run, attempt=attempt).run, run)
                ui.reopen()
                stale = replace(launch, input_ref="other")
                self.assertIsInstance(self.dispatch(ui, (run, attempt, stale), authorise=policy), ValueError)
                self.assertEqual((authorised, ui.sent), ([], []))
                self.running(ui, (run, attempt, launch))
                self.assertEqual(ui.sent, [launch])
                self.assertEqual(ui.call("usage", "objective")["assignments"], 1)

    def test_only_owner_assessment_unlocks_dependent_handoff(self):
        for first, second in (("chat", "agents"), ("agents", "chat")):
            with self.subTest(first=first):
                ui = self.project(((), (1,)))
                build = self.job(ui, "build", first)
                test = self.job(ui, "check", second, 2)
                self.running(ui, build)
                self.assertEqual(ui.call("finish", "build", thread=build[2].thread, turn="turn",
                                         outcome="completed").phase, "completed")
                report = Assessment(run_id="build", result="passed", evidence="check-build",
                                    effect="compiled", failure="")
                for caller in (first, second):
                    self.assertIsInstance(ui.call("assess", report, caller=caller), ValueError)
                ui.reopen()
                self.assertIsInstance(self.dispatch(ui, test), ValueError)
                self.assertEqual(ui.sent, [build[2]])
                self.assertNotIsInstance(ui.call("assess", report, caller="local-owner"), Exception)
                ui.reopen()
                self.running(ui, test)
                self.assertEqual(ui.sent, [build[2], test[2]])
                self.assertEqual(len(ui.call("plan_status", "objective")["history"]), 2)

    def test_replacement_cannot_repeat_an_uncertain_correction_after_restart(self):
        for first, second in (("chat", "agents"), ("agents", "chat")):
            with self.subTest(first=first):
                ui = self.project()
                initial = self.job(ui, "initial", first)
                self.complete(ui, initial, "failed")
                correction = self.job(ui, "fix", second, previous="initial", kind="correction",
                                      remedy="B", revision="v2")

                def lost_reply(action):
                    ui.sent.append(action)
                    raise TimeoutError

                self.assertIsInstance(self.dispatch(ui, correction, send=lost_reply), DeliveryUncertain)
                ui.reopen()
                self.assertEqual(ui.call("reconcile", correction[2]).state, "uncertain")
                self.assertEqual(self.dispatch(ui, correction).state, "uncertain")
                for options in ({}, {"validate": lambda _: True}):
                    self.assertIsInstance(ui.call("dispatch", correction[2], send=ui.send,
                                                  authorise=lambda *_: True, **options), ValueError)
                stale = replace(correction[1], remedy="substitute")
                self.assertIsInstance(self.dispatch(ui, (correction[0], stale, correction[2]),
                                                     validate=lambda _: True), ValueError)
                alias = self.job(ui, "alias", first, previous="initial", kind="correction",
                                 remedy="C", revision="v3")
                self.assertIsInstance(self.dispatch(ui, alias), ValueError)
                self.assertEqual(ui.sent, [initial[2], correction[2]])
                status = ui.call("plan_status", "objective")
                self.assertEqual((status["corrections"], status["remaining_corrections"]), (1, 0))
                self.assertEqual(ui.call("usage", "objective")["units"], 4)

    def test_restart_cannot_replenish_transient_retry_budget(self):
        for first, second in (("chat", "agents"), ("agents", "chat")):
            with self.subTest(first=first):
                ui = self.project()
                original = self.job(ui, "build", first)
                self.complete(ui, original, "transient")
                ui.reopen()
                retry = self.job(ui, "again", second, previous="build", kind="retry")
                self.complete(ui, retry, "transient")
                ui.reopen()
                extra = self.job(ui, "extra", first, previous="again", kind="retry")
                self.assertIsInstance(self.dispatch(ui, extra), ValueError)
                status = ui.call("plan_status", "objective")
                self.assertEqual((status["retries"], status["remaining_retries"]), (1, 0))
                self.assertEqual(status["remaining_corrections"], 1)
                self.assertEqual([c["state"] for c in status["criteria"]], ["exhausted", "initial"])
                self.assertIn("retry", status["criteria"][0]["decision"].lower())
                self.assertEqual([row["reports"][0]["evidence"] for row in status["history"]],
                                 ["test-build", "test-again"])
                self.assertEqual(ui.sent, [original[2], retry[2]])

    def test_last_correction_is_atomic_across_workers_and_never_excludes_stop(self):
        ui = self.project()
        self.complete(ui, self.job(ui, "one", "chat"), "failed")
        self.complete(ui, self.job(ui, "two", "agents", 2), "failed")
        ui.reopen()
        other = ui.open()
        left = self.job(ui, "left", "agents", previous="one", kind="correction", remedy="B", revision="v2")
        right = self.job(ui, "right", "chat", 2, previous="two", kind="correction", remedy="C", revision="v3")
        for api, (run, attempt, launch) in ((ui.api, left), (other, right)):
            self.assertTrue(ui.enqueue("dispatch", launch, run=run, attempt=attempt,
                                       api=api, authorise=lambda *_: True, send=ui.send))
        results = [ui.wait(), ui.wait()]
        self.assertEqual(sum(isinstance(r, ValueError) for r in results), 1, results)
        self.assertEqual(len(ui.sent), 3)
        winner = ui.sent[-1]
        self.assertIn(winner, (left[2], right[2]))
        self.assertEqual(ui.call("receipt", winner, thread=winner.thread, turn="turn").state, "confirmed")
        ui.reopen()
        loser = right if winner == left[2] else left
        self.assertIsInstance(self.dispatch(ui, loser), ValueError)
        self.assertEqual(ui.call("usage", "objective")["assignments"], 3)
        status = ui.call("plan_status", "objective")
        self.assertEqual((status["corrections"], status["remaining_corrections"]), (1, 0))
        self.assertIsNone(ui.call("set_mode", "objective", 1, "paused", caller="local-owner"))
        stop = Action("stop", winner.run_id, winner.caller, "stop", "fresh", winner.thread, "turn")
        self.assertEqual(ui.call("dispatch", stop, authorise=lambda *_: True,
                                 send=ui.send).last_event, "dispatched")
        self.assertEqual(ui.sent[2:], [winner, stop])
        self.assertEqual(ui.call("usage", "objective")["units"], 6)

    def test_pause_between_queue_and_preflight_does_not_spend_twice_on_resume(self):
        ui = self.project()
        initial = self.job(ui, "build", "chat")
        self.complete(ui, initial, "failed")
        other = ui.open()
        job = self.job(ui, "fix", "agents", previous="build", kind="correction",
                       remedy="B", revision="v2")
        run, attempt, launch = job
        self.assertTrue(ui.enqueue("dispatch", launch, run=run, attempt=attempt, send=ui.send,
                                   preflight=lambda _: True, authorise=lambda *_: True))
        # Hold the posted UI callback until another worker has paused the objective.
        preflight = ui.ui.get(timeout=5)
        self.assertIsNone(ui.call("set_mode", "objective", 1, "paused", caller="local-owner", api=other))
        self.assertIs(preflight(), False)
        self.assertIsInstance(ui.wait(), ValueError)
        self.assertEqual(ui.sent, [initial[2]])
        self.assertEqual(ui.call("usage", "objective")["units"], 2)
        ui.reopen()
        self.assertIsNone(ui.call("set_mode", "objective", 1, "active", caller="local-owner"))
        self.running(ui, job)
        self.assertEqual(ui.call("plan_status", "objective")["corrections"], 1)
        self.assertEqual(ui.call("usage", "objective")["assignments"], 2)
        self.assertEqual(ui.call("usage", "objective")["units"], 4)
        self.assertEqual(ui.sent, [initial[2], launch])
