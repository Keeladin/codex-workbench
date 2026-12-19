"""Private ledger boundaries using isolated SQLite files and fictitious contracts."""
from contextlib import closing
from dataclasses import replace
from pathlib import Path
import sqlite3
import stat
import tempfile
import unittest

from execution_ledger import ExecutionLedger
from objective_contract import ObjectiveContract


class LedgerStorageTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve() / "private ?# state"
        self.workspace = str(self.root.parent / "private workspace")
        self.contract = ObjectiveContract(
            objective_id="obj", workspace=self.workspace, objective="Private owner instruction",
            deliverables=("Private binary",), exclusions=("Private exclusion",),
            criteria=("Private acceptance check",), authority=("Private constraint",),
            max_assignments=3, max_seconds=300,
        )
        self.ledger = self.reopen()
        self.path = self.ledger._store.path
        self.ledger.register(self.contract, caller=self.contract.owner)

    def reopen(self):
        return ExecutionLedger(self.root, self.workspace)

    def assert_preserved(self, path):
        before = path.read_bytes()
        for operation in (self.reopen, self.ledger.changes_since,
                          lambda: self.ledger.register(self.contract, caller=self.contract.owner)):
            with self.assertRaises((ValueError, sqlite3.DatabaseError, OSError)):
                operation()
            self.assertEqual(path.read_bytes(), before)

    def test_private_files_and_scoped_change_feed_survive_restart(self):
        self.assertEqual(stat.S_IMODE(self.path.parent.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        reopened = self.reopen()
        self.assertEqual(reopened.contract("obj"), self.contract)
        events = reopened.changes_since()
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["event"], "registered")
        self.assertEqual(events[0]["objective"], "obj")
        self.assertEqual(reopened.changes_since(events[0]["seq"]), ())
        for private in (self.workspace, self.contract.objective, *self.contract.deliverables,
                        *self.contract.exclusions, *self.contract.criteria, *self.contract.authority):
            self.assertNotIn(private, repr(events))

    def test_workspace_isolation_even_if_database_is_swapped(self):
        other_workspace = self.workspace + " 2"
        other = ExecutionLedger(self.root, other_workspace)
        self.assertNotEqual(other._store.path, self.path)
        self.assertFalse(other.changes_since())
        with self.assertRaises(ValueError):
            other.register(self.contract, caller=self.contract.owner)
        with self.assertRaises(KeyError):
            other.contract("obj")
        foreign = replace(self.contract, workspace=other_workspace, objective="Other objective")
        other.register(foreign, caller=foreign.owner)
        self.path.write_bytes(other._store.path.read_bytes())
        self.assert_preserved(self.path)

    def test_rechecks_unsafe_directory_file_modes_and_hard_links(self):
        for target, mode in ((self.path, 0o640), (self.path.parent, 0o750)):
            with self.subTest(target=target.name):
                original = stat.S_IMODE(target.stat().st_mode)
                target.chmod(mode)
                self.assert_preserved(self.path)
                target.chmod(original)
        (self.root / "other-name").hardlink_to(self.path)
        self.assert_preserved(self.path)

    def test_symlink_database_and_sidecars_never_followed(self):
        alias = self.root.parent / "redirect"
        alias.symlink_to(self.root, target_is_directory=True)
        with self.assertRaises((ValueError, OSError)):
            ExecutionLedger(alias, self.workspace)
        witness = self.root / "witness"
        witness.write_bytes(b"untouched")
        for suffix in ("-journal", "-shm", "-wal"):
            with self.subTest(suffix=suffix):
                link = Path(str(self.path) + suffix)
                link.symlink_to(witness)
                self.assert_preserved(self.path)
                self.assertTrue(link.is_symlink())
                self.assertEqual(witness.read_bytes(), b"untouched")
                link.unlink()
        self.path.replace(witness)
        self.path.symlink_to(witness)
        self.assert_preserved(witness)
        self.assertTrue(self.path.is_symlink())

    def test_missing_file_during_operation_never_recreated(self):
        self.path.unlink()
        with self.assertRaises((OSError, ValueError)):
            self.ledger.register(self.contract, caller=self.contract.owner)
        with self.assertRaises((OSError, ValueError)):
            self.reopen()
        self.assertFalse(self.path.exists())

    def test_empty_corrupted_and_foreign_databases_remain_untouched(self):
        for bad in (b"not a SQLite file", b""):
            with self.subTest(size=len(bad)):
                self.path.write_bytes(bad)
                self.assert_preserved(self.path)
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("CREATE TABLE unrelated(value TEXT)")
        self.assert_preserved(self.path)

    def test_schema_drift_preserves_original_bytes(self):
        original = self.path.read_bytes()
        for statement in ("PRAGMA user_version=999", "PRAGMA application_id=0",
                          "DROP INDEX execution",
                          "CREATE TRIGGER extra AFTER INSERT ON changes BEGIN SELECT 1; END"):
            with self.subTest(statement=statement):
                self.path.write_bytes(original)
                with closing(sqlite3.connect(self.path)) as db:
                    db.execute(statement)
                self.assert_preserved(self.path)

    def test_substituted_contract_scope_or_owner_cannot_be_loaded(self):
        for change in ({"workspace": self.workspace + " 2"}, {"owner": "other-owner"}):
            with self.subTest(field=next(iter(change))):
                substitute = replace(self.contract, **change)
                with closing(sqlite3.connect(self.path)) as db:
                    db.execute("UPDATE contracts SET spec=?", (substitute.to_json(),))
                    db.commit()
                before = self.path.read_bytes()
                with self.assertRaises(ValueError):
                    self.ledger.contract("obj")
                self.assertEqual(self.path.read_bytes(), before)
