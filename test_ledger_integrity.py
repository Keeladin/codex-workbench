"""Fault injection for the execution ledger on disposable databases only."""
from contextlib import closing
from dataclasses import replace
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock

from execution_ledger import Action, ExecutionLedger, Restricted, Run
from ledger_integrity import InconsistentLedger
from ledger_storage import _SCHEMA_V1
from objective_contract import ObjectiveContract


def allow(*args):
    return True


class LedgerIntegrityTests(unittest.TestCase):
    def open(self):
        return ExecutionLedger(self.root, self.project)

    def start(self, actor):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.project = str(self.root / "project")
        self.db = self.open()
        self.path = self.db._store.path
        self.spec = ObjectiveContract(objective_id="obj", workspace=self.project,
                                      objective="Build tool", deliverables=("binary",),
                                      criteria=("installs",), authority=("local",),
                                      max_assignments=2, max_seconds=600, max_units=9)
        self.db.register(self.spec, caller=self.spec.owner)
        run = Run("run", "obj", 1, "assignment", actor, self.project)
        self.db.create_run(run)
        self.launch = Action("start", "run", actor, "launch", "draft", "thread", units=7)
        self.sent = []
        self.db.queue(self.launch)
        self.db.dispatch(self.launch, authorise=allow, send=self.sent.append)
        self.db.receipt(self.launch, thread="thread", turn="turn")
        self.db.create_run(replace(run, run_id="other", assignment_id="second",
                                   worktree=str(self.root / "other")))
        self.later = replace(self.launch, action_id="later", run_id="other", thread="next", units=5)
        self.db.queue(self.later)
        self.steer = Action("steer", "run", actor, "steer", "revision", "thread", "turn")
        self.db.queue(self.steer)
        self.db.dispatch(self.steer, authorise=allow, send=self.sent.append)
        self.assertEqual(self.sent, [self.launch, self.steer])

    def modify(self, statement):
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute(statement).rowcount, 1)
            db.commit()
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone(), ("ok",))

    def assert_quarantined(self):
        snapshot = self.path.read_bytes()
        check = Mock(return_value=True)
        with self.assertRaises(InconsistentLedger):
            self.open()
        for action in (self.steer, self.later):
            with self.assertRaises(InconsistentLedger):
                self.db.dispatch(action, authorise=check, send=self.sent.append)
        for read in (lambda: self.db.status("steer"), lambda: self.db.usage("obj"),
                     self.db.changes_since, self.db.list_runs):
            with self.assertRaises(InconsistentLedger):
                read()
        check.assert_not_called()
        self.assertEqual(self.sent, [self.launch, self.steer])
        self.assertEqual(self.path.read_bytes(), snapshot)

    def test_consistent_controls(self):
        for caller in ("chat", "agents"):
            with self.subTest(caller=caller):
                self.start(caller)
                db = self.open()
                self.assertEqual(db.dispatch(self.steer, authorise=allow,
                                             send=self.sent.append).state, "uncertain")
                with self.assertRaises(Restricted):
                    db.dispatch(self.later, authorise=allow, send=self.sent.append)
                self.assertEqual(db.usage("obj")["units"], 7)
                self.assertEqual(self.sent, [self.launch, self.steer])

    def test_inconsistent_records_block_open_and_existing_dispatch_without_writes(self):
        mutations = (
            "UPDATE actions SET units=3 WHERE id='start'",
            "UPDATE actions SET state='queued' WHERE id='steer'",
            "UPDATE actions SET effect='renamed' WHERE id='steer'",
            "UPDATE actions SET units=1 WHERE id='later'",
            "UPDATE actions SET turn='replacement' WHERE id='start'",
            "UPDATE runs SET phase='completed' WHERE id='run'",
            "UPDATE runs SET thread='other' WHERE id='run'",
            "UPDATE objectives SET mode='paused'",
            "UPDATE changes SET actor='other' WHERE action='steer' AND event='reserved'",
            "UPDATE changes SET event='queued' WHERE action='steer' AND event='reserved'",
            "UPDATE changes SET run='other' WHERE action='steer' AND event='queued'",
            "DELETE FROM changes WHERE action='steer' AND event='reserved'",
            "DELETE FROM changes WHERE action='steer' AND event='dispatched'",
            "DELETE FROM actions WHERE id='start'",
        )
        for caller in ("chat", "agents"):
            for statement in mutations:
                with self.subTest(caller=caller, statement=statement):
                    self.start(caller)
                    self.modify(statement)
                    self.assert_quarantined()

    def test_single_accounting_bit_is_detected(self):
        self.start("agents")
        self.db.status("start")  # Warm the verified snapshot before the bit changes.
        # Derive the byte offset from a second copy, without depending on page layout.
        before = self.path.read_bytes()
        with closing(sqlite3.connect(":memory:")) as image:
            image.deserialize(before)
            image.execute("UPDATE actions SET units=3 WHERE id='start'")
            image.commit()
            altered = image.serialize()
        position, = [i for i in range(100, len(before)) if altered[i] != before[i]]
        self.assertEqual((before[position], altered[position]), (7, 3))
        with self.path.open("r+b") as target:
            target.seek(position)
            target.write(bytes([before[position] ^ 4]))
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone(), ("ok",))
        with self.assertRaises(InconsistentLedger):
            self.db.status("start")
        self.assert_quarantined()

    def legacy(self):
        """Write a pre-correction profile using the original table definitions."""
        old = self.root / "old"
        with closing(sqlite3.connect(old)) as db:
            for sql in _SCHEMA_V1:
                db.execute(sql)
            db.execute("ATTACH DATABASE ? AS source", (str(self.path),))
            for name in ("scope", "objectives", "contracts", "runs", "actions", "changes"):
                db.execute(f"INSERT INTO {name} SELECT * FROM source.{name}")
            db.execute("PRAGMA application_id=0x43574C47")
            db.execute("PRAGMA user_version=1")
            db.commit()
        old.chmod(0o600)
        old.replace(self.path)

    def test_old_profile_reads_are_inert_and_first_successful_write_preserves_receipts(self):
        self.start("agents")
        history = self.db.changes_since()
        self.legacy()
        snapshot = self.path.read_bytes()
        db = self.open()
        self.assertEqual(db.changes_since(), history)
        self.assertEqual(db.status("start").state, "confirmed")
        self.assertEqual(snapshot, self.path.read_bytes())
        with self.assertRaises(Restricted):
            db.dispatch(self.later, authorise=allow, send=self.sent.append)
        self.assertEqual(snapshot, self.path.read_bytes())
        db.receipt(self.steer, thread="thread", turn="turn")
        db = self.open()
        self.assertEqual(db.changes_since()[:-1], history)
        self.assertEqual(db.status("steer").state, "confirmed")
        self.assertEqual(db.usage("obj")["units"], 7)
        with closing(sqlite3.connect(self.path)) as connection:
            self.assertEqual(connection.execute("PRAGMA user_version").fetchone(), (2,))
            self.assertEqual(list(connection.execute("PRAGMA foreign_key_check")), [])

    def test_damaged_legacy_profile_never_migrates(self):
        self.start("chat")
        self.legacy()
        self.modify("UPDATE actions SET units=3 WHERE id='start'")
        self.assert_quarantined()


if __name__ == "__main__":
    unittest.main()
