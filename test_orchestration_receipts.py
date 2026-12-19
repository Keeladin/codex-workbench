"""Exercise asynchronous launch receipts across real controllers and worker restarts."""
from pathlib import Path
from queue import Queue
import sys
import tempfile
from threading import Event
import unittest
from unittest.mock import Mock, patch

import desktop_orchestration as orchestration
from execution_evidence import ExecutionEvidence


class ReceiptTests(unittest.TestCase):
    def setUp(self):
        with patch.object(sys, "path", [str(Path(__file__).parent / "packaging"), *sys.path]):
            import check_recovery
        self.fixture = check_recovery
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def open(self, name, background):
        project = self.root / name
        project.mkdir(exist_ok=True)
        self.workspace = str(project)
        self.win, self.job = self.fixture.setup(project, background, linked=False)
        self.win.pending = {}
        self.win.rpc.failure_reason = "Disconnected during receipt"
        self.win.preferences = {}
        self.win.history = Mock()
        self.win.workflow.directory = project / "workflow"
        self.ui = Queue()
        self.warnings, self.successes, self.failures = [], [], []
        self.win.orchestration = orchestration.DesktopOrchestration(
            self.root / "state", self.ui.put, self.warnings.append)
        self.api = self.win.orchestration.api
        self.addCleanup(self.api.close, wait=True)
        self.thread = self.fixture.THREAD
        if self.job:
            self.job.data.update(turn="", assignment_turn="", status="starting")
            self.job.evidence = ExecutionEvidence(self.thread)
            self.job.launch_pending = True
        else:
            self.win.session.select(self.thread)
            self.win.session.begin_submission(self.win.transport_generation)

    def drain(self, ready):
        for _ in range(30):
            if ready():
                return
            self.ui.get(timeout=5)()
        self.fail("Worker did not settle")

    def ledger(self, operation):
        results = []
        self.assertTrue(self.api.submit(self.workspace, operation, done=results.append,
                                        failed=results.append))
        self.drain(lambda: results)
        if isinstance(results[0], Exception):
            raise results[0]
        return results[0]

    def submit(self):
        request = self.win.request
        if self.job:
            request = lambda *args: self.win.agents.rpc_request(self.job, *args)
        self.win.rpc.request.return_value = 52
        orchestration.rpc(self.win, self.job, "turn/start", {"threadId": self.thread},
                          self.successes.append, self.failures.append,
                          request=request, current=lambda: self.win.ready,
                          policy=("read-only", "on-request"), task="task")
        self.drain(lambda: self.win.rpc.request.called or self.failures)
        self.win.rpc.request.assert_called_once_with("turn/start", {"threadId": self.thread})

    def acknowledge(self, turn):
        self.fixture.deliver(self.win, {"id": 52, "result": {
            "threadId": self.thread, "turn": {"id": turn, "status": "inProgress", "items": []}}})

    def test_omitted_historical_turn_must_not_claim_new_launch(self):
        for caller in ("chat", "agents"):
            for duplicate in (False, True):
                with self.subTest(caller=caller, duplicate=duplicate):
                    name = caller + str(duplicate)
                    self.open(name, caller == "agents")
                    self.submit()
                    self.acknowledge("retired")
                    original, = self.ledger(lambda db: db.list_runs())
                    self.assertEqual((len(self.successes), original.phase), (1, "running"))
                    self.ledger(lambda db: db.finish(original.run.run_id, thread=self.thread,
                                                     turn="retired", outcome="completed"))
                    self.api.close(wait=True)

                    # A new worker and controller retain the ledger but have no
                    # earlier pages in the in-memory retirement set.
                    self.open(name, caller == "agents")
                    self.submit()
                    self.acknowledge("retired" if duplicate else "fresh")
                    prior, current = self.ledger(lambda db: db.list_runs())
                    self.assertEqual((prior.turn, prior.phase), ("retired", "completed"))
                    if duplicate:
                        self.assertFalse(self.successes)
                        self.assertEqual(self.failures, ["response"])
                        self.assertEqual((current.phase, current.turn), ("starting", ""))
                        self.assertTrue(self.warnings)
                    else:
                        self.assertEqual(len(self.successes), 1)
                        self.assertEqual((current.phase, current.turn), ("running", "fresh"))
                        self.assertFalse(self.failures or self.warnings)

    def test_disconnect_during_receipt_cannot_update_a_new_generation(self):
        for caller in ("chat", "agents"):
            with self.subTest(caller=caller):
                self.open(caller, caller == "agents")
                self.submit()
                held, release = Event(), Event()

                def pause(db):
                    held.set()
                    release.wait(5)

                self.assertTrue(self.api.submit(self.workspace, pause, done=lambda _: None,
                                               failed=self.failures.append))
                try:
                    self.assertTrue(held.wait(3))
                    self.acknowledge("fresh")
                    generation = self.win.transport_generation
                    self.win.disconnected(generation)
                    self.assertEqual(self.win.transport_generation, generation + 1)
                finally:
                    release.set()
                current, = self.ledger(lambda db: db.list_runs())
                self.assertEqual((current.phase, current.turn), ("running", "fresh"))
                self.assertFalse(self.successes or self.failures or self.warnings)
                self.assertFalse(self.win.ready)
