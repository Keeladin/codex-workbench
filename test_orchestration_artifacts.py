"""Synthetic assignment receipts. All worktrees and private stores are disposable."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import hashlib
import os
from pathlib import Path
from queue import Queue
import tempfile
import unittest
from unittest.mock import patch

from execution_ledger import Action, Conflict, ExecutionLedger, Restricted, Run
from objective_contract import ObjectiveContract
import orchestration_artifacts as receipts
from orchestration_artifacts import inspect_artifact, register_artifact


class ArtifactTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.file = self.repo / "private-name.bin"
        self.file.write_bytes(b"private-content")
        self.sha = hashlib.sha256(self.file.read_bytes()).hexdigest()
        self.db = self.reopen()
        self.contract = ObjectiveContract(
            objective_id="build", workspace=str(self.repo), objective="Build",
            deliverables=("binary",), criteria=("verified",), authority=("local",),
            max_assignments=8, max_seconds=3600)
        self.db.register(self.contract, caller=self.contract.owner)
        self.producer = self.run_task("first")

    def reopen(self):
        return ExecutionLedger(self.root / "state", str(self.repo))

    def run_task(self, name, caller="chat", *, task="linked", outcome="completed"):
        run = Run(name, "build", 1, "assignment-" + name, caller, str(self.repo), task)
        self.db.create_run(run)
        launch = Action("start-" + name, name, caller, "launch", "ref", "thread")
        self.db.queue(launch)
        self.db.dispatch(launch, authorise=lambda *_: True, send=lambda _: None)
        self.db.receipt(launch, thread=launch.thread, turn=name)
        if outcome:
            self.db.finish(name, thread=launch.thread, turn=name, outcome=outcome)
        return self.db.get_run(name)

    def register(self, **kwargs):
        return register_artifact(self.db, self.producer, "binary", self.file.name, **kwargs)

    def test_idempotent_receipt_is_private_and_survives_removal(self):
        events = self.db.changes_since()
        self.assertEqual(self.register(expected_sha256=self.sha), self.register())
        record = inspect_artifact(self.reopen(), self.producer, "binary")
        self.assertEqual(record.sha256, self.sha)
        self.assertEqual(record.size, self.file.stat().st_size)
        self.assertEqual((record.assignment_id, record.task_id, record.thread, record.turn),
                         ("assignment-first", "linked", "thread", "first"))
        saved, = self.db._store.path.parent.glob("artifact-*")
        self.assertEqual(saved.stat().st_mode & 0o777, 0o600)
        content = saved.read_bytes()
        self.assertNotIn(self.file.name.encode(), content)
        self.assertNotIn(self.file.read_bytes(), content)
        self.file.write_bytes(b"changed")
        with self.assertRaises(Conflict):
            self.register()
        self.assertEqual(saved.read_bytes(), content)
        self.file.unlink()
        self.assertEqual(inspect_artifact(self.reopen(), self.producer, "binary"), record)
        self.assertEqual(self.db.changes_since(), events)

    def test_rejects_wrong_identity_unlinked_and_unfinished(self):
        run = self.producer.run
        for key, value in (("run_id", "other"), ("task_id", "other"), ("version", 2),
                           ("caller", "agents"), ("assignment_id", "other"),
                           ("worktree", str(self.root)), ("objective_id", "wrong")):
            with self.subTest(key=key), self.assertRaises((Conflict, KeyError)):
                changed = replace(self.producer, run=replace(run, **{key: value}))
                register_artifact(self.db, changed, "binary", self.file.name)
        for bad in (replace(self.producer, turn="wrong"), replace(self.producer, thread="foreign"),
                    self.run_task("failed", outcome="failed"), self.run_task("unlinked", task=""),
                    self.run_task("active", outcome=None)):
            with self.subTest(turn=bad.turn), self.assertRaises((Restricted, Conflict)):
                register_artifact(self.db, bad, "binary", self.file.name)
        self.assertFalse(list(self.db._store.path.parent.glob("artifact-*")))

    def test_historical_inspection_retains_original_contract_and_producer(self):
        original = self.register()
        current = self.run_task("second", caller="agents")
        with self.assertRaises(Restricted):
            register_artifact(self.db, self.producer, "obsolete", self.file.name)
        with self.assertRaises(Conflict):
            register_artifact(self.db, current, "binary", self.file.name)
        with self.assertRaises(Conflict):
            inspect_artifact(self.db, current, "binary")
        self.assertEqual(register_artifact(self.db, current, "replacement", self.file.name).caller, "agents")
        self.db.amend(replace(self.contract, version=2), caller=self.contract.owner)
        with self.assertRaises(Restricted):
            register_artifact(self.db, current, "stale", self.file.name)
        self.assertEqual(inspect_artifact(self.db, self.producer, "binary"), original)

    def test_only_regular_in_tree_outputs(self):
        (self.repo / "sym").symlink_to(self.file)
        (self.repo / "sub").symlink_to(self.repo)
        os.mkfifo(self.repo / "pipe")
        (self.repo / "dir").mkdir()
        for path in ("", ".", "./private-name.bin", "..", str(self.file), "dir/../private-name.bin",
                     "sub/private-name.bin", "dir", "pipe", "sym", "missing"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                register_artifact(self.db, self.producer, "binary", path)
        with self.assertRaises(Conflict):
            self.register(expected_sha256="0"*64)
        os.link(self.file, self.root / "alias")
        with self.assertRaises(Restricted):
            self.register()
        with self.assertRaises(KeyError):
            inspect_artifact(self.db, self.producer, "binary")

    def test_substitution_and_worktree_reuse_during_hashing(self):
        original = receipts._digest
        for change in ("swap", "reuse"):
            def raced(path):
                result = original(path)
                if change == "swap":
                    path.rename(self.repo / "earlier")
                    path.write_bytes(b"replacement")
                else:
                    self.run_task("later", caller="agents")
                return result

            with self.subTest(change=change), patch.object(receipts, "_digest", raced):
                with self.assertRaises((Conflict, Restricted)):
                    self.register()
                with self.assertRaises(KeyError):
                    inspect_artifact(self.db, self.producer, "binary")

    def test_corrupt_record_cannot_be_replaced(self):
        self.register()
        saved, = self.db._store.path.parent.glob("artifact-*")
        data = saved.read_bytes().replace(self.sha.encode(), b"0"*64)
        saved.write_bytes(data)
        with self.assertRaises(Conflict):
            self.register()
        self.assertEqual(saved.read_bytes(), data)
        saved.chmod(0o640)
        with self.assertRaises(Restricted):
            inspect_artifact(self.db, self.producer, "binary")

    def test_competing_clients_preserve_one_claim(self):
        second = self.repo / "second"
        second.write_bytes(b"different bytes")

        def compete(path):
            try:
                return register_artifact(self.reopen(), self.producer, "binary", path.name)
            except Conflict:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(compete, (self.file, second)))
        winner, = [item for item in results if item is not None]
        self.assertEqual(inspect_artifact(self.db, self.producer, "binary"), winner)

    def test_worker_scopes_both_commands_and_keeps_hashing_off_ui_thread(self):
        from orchestration_api import OrchestrationAPI
        from threading import get_ident

        posts = Queue()
        worker = OrchestrationAPI(self.root / "state", posts.put)
        self.addCleanup(worker.close, wait=True)

        def call(command, caller, *args, **kwargs):
            results = []
            self.assertTrue(command(str(self.repo), self.producer, "binary", *args, caller=caller,
                                    done=results.append, failed=results.append, **kwargs))
            self.assertFalse(posts.get(timeout=5)())
            result, = results
            return result

        original = receipts._digest
        worker_ids = []

        def measured(path):
            worker_ids.append(get_ident())
            return original(path)

        with patch.object(receipts, "_digest", measured):
            self.assertIsInstance(call(worker.register_artifact, "agents", self.file.name), Restricted)
            saved = call(worker.register_artifact, "chat", self.file.name, expected_sha256=self.sha)
        self.assertEqual(saved.sha256, self.sha)
        self.assertEqual(len(worker_ids), 1)
        self.assertNotEqual(worker_ids[0], get_ident())
        self.assertIsInstance(call(worker.inspect_artifact, "agents"), Restricted)
        self.assertEqual(call(worker.inspect_artifact, "chat"), saved)
