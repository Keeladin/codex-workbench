"""Independent storage faults, process loss and scope changes in disposable plans."""
from contextlib import closing
from dataclasses import asdict, replace
import json
from multiprocessing import get_context
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import cycle_records
from cycle_policy import Assessment, Attempt
from execution_ledger import Action, ExecutionLedger, Run
from ledger_integrity import InconsistentLedger
from objective_contract import ObjectiveContract


def _lost_writer(root, run, attempt, when):
    ledger = ExecutionLedger(root / "private", str(root))
    if when == "before":
        original = cycle_records.save

        def crash(*args):
            original(*args)
            os._exit(74)

        cycle_records.save = crash
    ledger.create_run(run, attempt=attempt)
    os._exit(75)


class CycleIntegrityTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.spec = ObjectiveContract(objective_id="project", workspace=str(self.root),
                                      objective="Produce a build", criteria=("build", "check"),
                                      authority=("local",), deliverables=("package",),
                                      max_assignments=8, max_seconds=600, max_corrections=1,
                                      max_retries=1, max_depth=2)
        self.db = self.open()
        self.db.register(self.spec, caller=self.spec.owner)
        self.path = self.db._store.path
        self.run = Run("one", "project", 1, "task1", "chat", str(self.root))
        self.attempt = Attempt(1, "build", "revision", "toolchain", "success")
        self.replacement = replace(self.run, run_id="two", assignment_id="task2", caller="agents")
        self.fix = replace(self.attempt, previous="one", kind="correction", remedy="upgrade")
        self.report = Assessment("one", "failed", "receipt", "still broken", "build failed")

    def open(self):
        return ExecutionLedger(self.root / "private", str(self.root))

    def plan(self):
        return self.db.define_plan("project", 1, ((), (1,)), caller=self.spec.owner)

    def failed_build(self):
        self.plan()
        self.db.create_run(self.run, attempt=self.attempt)
        action = Action("start", "one", "chat", "launch", "revision", "thread")
        self.db.queue(action)
        self.db.dispatch(action, authorise=lambda *_: True, send=lambda _: None)
        self.db.receipt(action, thread="thread", turn="turn")
        self.db.finish("one", thread="thread", turn="turn", outcome="completed")
        self.db.assess(self.report, caller=self.spec.owner)

    def test_legacy_upgrade_and_atomic_rollback(self):
        legacy = replace(self.spec, objective_id="legacy")
        self.db.register(legacy, caller=legacy.owner)
        old = replace(self.run, objective_id="legacy", run_id="old", assignment_id="old")
        self.db.create_run(old)
        with self.assertRaises(ValueError):
            self.db.define_plan("legacy", 1, ((), ()), caller=legacy.owner)
        before = self.db.changes_since()
        with patch.object(cycle_records, "save", side_effect=OSError("full")):
            with self.assertRaises(OSError):
                self.plan()
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone(), (2,))
        self.assertEqual(self.open().changes_since(), before)
        self.plan()
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone(), (3,))
        self.assertIsNone(self.open().expected_attempt("old"))
        self.assertEqual(self.open().get_run("old").run, old)

    def test_crash_at_correction_commit_never_restores_spent_budget(self):
        self.failed_build()
        for when, code, count in (("before", 74, 0), ("after", 75, 1)):
            child = get_context("spawn").Process(target=_lost_writer,
                                                  args=(self.root, self.replacement, self.fix, when))
            child.start()
            child.join(10)
            if child.is_alive():
                child.kill()
                child.join()
            self.assertEqual(child.exitcode, code)
            self.assertEqual(self.open().plan_status("project")["corrections"], count)
        self.assertEqual(self.open().expected_attempt("two"), self.fix)
        self.db.create_run(self.replacement, attempt=self.fix)
        with self.assertRaises(ValueError):
            self.open().create_run(replace(self.replacement, run_id="three", assignment_id="three"),
                                   attempt=self.fix)
        status = self.open().plan_status("project")
        self.assertEqual((status["remaining_assignments"], status["remaining_corrections"]), (6, 0))

    def test_incompatible_amendments_cannot_reuse_a_pass(self):
        self.failed_build()
        for fields in (dict(deliverables=("different",)), dict(baseline="a" * 40)):
            with self.assertRaises(ValueError):
                self.db.amend(replace(self.spec, version=2, **fields), caller=self.spec.owner)
        self.assertEqual(self.open().contract("project"), self.spec)

    def test_owner_renewal_preserves_usage_and_evidence(self):
        self.failed_build()
        self.db.create_run(self.replacement, attempt=self.fix)
        self.db.amend(replace(self.spec, version=2, max_corrections=2), caller=self.spec.owner)
        status = self.open().plan_status("project")
        self.assertEqual(status["remaining_corrections"], 1)
        self.assertEqual(status["history"][0]["reports"][0]["evidence"], "receipt")
        status["history"][0]["reports"][0]["evidence"] = "edited"
        self.assertEqual(self.db.plan_status("project")["history"][0]["reports"][0]["evidence"], "receipt")
        with self.assertRaises(ValueError):
            self.db.queue(Action("open", "two", "agents", "launch", "revision", "thread2"))

    def assert_damage_blocked(self, query, values=()):
        self.db.get_run("one")  # Populate the verified read cache.
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute(query, values).rowcount, 1)
            db.commit()
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone(), ("ok",))
        before = self.path.read_bytes()
        with self.assertRaises(InconsistentLedger):
            self.open()
        with self.assertRaises(InconsistentLedger):
            self.db.get_run("one")
        with self.assertRaises(InconsistentLedger):
            self.db.plan_status("project")
        calls = []
        with self.assertRaises(InconsistentLedger):
            self.db.dispatch(Action("fix", "two", "agents", "launch", "revision", "thread2"),
                             authorise=lambda *args: calls.append(args), send=calls.append)
        self.assertEqual(calls, [])
        self.assertEqual(self.path.read_bytes(), before)

    def test_lost_assessment_cannot_restore_a_budget(self):
        self.failed_build()
        self.assert_damage_blocked("DELETE FROM cycle_events WHERE seq=(SELECT max(seq) FROM cycle_events)")

    def test_changed_failure_receipt_is_detected(self):
        self.failed_build()
        self.assert_damage_blocked("UPDATE cycle_events SET payload=replace(payload,'receipt','changed') "
                                   "WHERE payload LIKE '%receipt%'")

    def test_modified_assignment_breaks_its_evidence_binding(self):
        self.failed_build()
        self.assert_damage_blocked("UPDATE runs SET assignment='altered' WHERE id='one'")

    def test_amended_limit_cannot_change_under_queued_work(self):
        self.failed_build()
        self.db.amend(replace(self.spec, version=2, max_corrections=5), caller=self.spec.owner)
        self.assert_damage_blocked("""UPDATE contracts SET spec=replace(spec,'"max_corrections":5',
                                   '"max_corrections":6') WHERE version=2""")

    def test_historical_admission_detects_resealed_remedy_loop(self):
        self.failed_build()
        self.db.create_run(self.replacement, attempt=self.fix)
        with closing(sqlite3.connect(self.path)) as db:
            db.row_factory = sqlite3.Row
            row = db.execute(cycle_records._SCOPE + " WHERE c.run='two'").fetchone()
        payload = json.dumps(asdict(replace(self.fix, remedy="ＢＵＩＬＤ")),
                             sort_keys=True, separators=(",", ":"))
        self.assert_damage_blocked("UPDATE cycle_events SET payload=?,digest=? WHERE seq=?",
                                   (payload, cycle_records._digest(tuple(row), payload), row["seq"]))
