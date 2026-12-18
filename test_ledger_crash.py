"""Black-box crash boundaries for the ledger and an independent effect store."""
import multiprocessing
import os
from pathlib import Path
import tempfile
import unittest

from execution_ledger import Action, ExecutionLedger, Restricted, Run
from objective_contract import ObjectiveContract
from workflow_model import WorkflowStore, add_checkpoint, checkpoint


LAUNCH = Action("a-1", "run-1", "chat", "launch", "input-1", thread="thread-1", units=7)
SAVE = Action("a-2", "run-1", "chat", "checkpoint", "entry-id",
              thread="thread-1", turn="turn-1")
REPLY = Action("a-3", "run-1", "chat", "reply", "decision-1", "thread-1", "turn-1",
               "a8b2f53c-6bcf-4744-8577-5d5f53a6b9bd", 5, "decline")
CRASH = 75


def ledger(root):
    return ExecutionLedger(root / "ledger", str(root / "workspace"))


def workflow(root):
    return WorkflowStore(root / "workflow", root / "workspace")


def allow(run, action, contract):
    return True


def witness(root):
    # This independent append-only transport has no deduplication of its own.
    with (root / "sends").open("ab") as stream:
        stream.write(b"launch\n")
        stream.flush()
        os.fsync(stream.fileno())


def contender(root, index, barrier):
    db = ledger(root)
    action = Action("claim-" + str(index), "run-" + str(index), "chat",
                    "launch", "input-" + str(index), thread="thread-" + str(index))
    db.queue(action)
    barrier.wait()
    try:
        db.dispatch(action, authorise=allow, capacity=1, send=lambda _: witness(root))
    except Restricted:
        if db.status(action.action_id).state != "queued":
            raise


def worker(root, edge, barrier=None):
    db = ledger(root)
    db.queue(LAUNCH)
    if edge == "queued":
        os._exit(CRASH)
    if barrier is not None:
        barrier.wait()

    def send(action):
        if edge == "claimed":
            os._exit(CRASH)
        witness(root)
        if edge == "sent":
            os._exit(CRASH)

    db.dispatch(LAUNCH, authorise=allow, send=send)
    if edge == "race":
        return
    db.receipt(LAUNCH, thread="thread-1", turn="turn-1")
    if edge == "confirmed":
        os._exit(CRASH)

    if edge == "reply":
        db.queue(REPLY)

        def answer(action):
            with (root / "replies").open("ab") as stream:
                stream.write(b"decline\n")
                stream.flush()
                os.fsync(stream.fileno())
            os._exit(CRASH)

        db.dispatch(REPLY, authorise=allow, send=answer, connection=REPLY.connection)
    db.finish("run-1", thread="thread-1", turn="turn-1", outcome="completed")
    db.queue(SAVE)

    def save(action):
        store = workflow(root)
        board = store.load()
        task = board["tasks"][0]
        entry = checkpoint(task, store.workspace, "thread-1", "turn-1", "completed")
        entry["id"] = "entry-id"
        if not add_checkpoint(board, entry):
            raise AssertionError("Unexpected duplicate checkpoint")
        store.save(board)
        # The workflow has committed but the ledger has no receipt.
        os._exit(CRASH)

    db.dispatch(SAVE, authorise=allow, send=save)


class LedgerCrashTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        project = self.root / "workspace"
        project.mkdir()
        workspace = str(project)
        db = ledger(self.root)
        db.register(ObjectiveContract(
            objective_id="obj-1", owner="owner", workspace=workspace,
            objective="Deliver tool", deliverables=("tool.deb",),
            criteria=("Tests pass",), authority=("Read project files",),
            max_assignments=10, max_seconds=3600, max_units=7), caller="owner")
        db.create_run(Run(run_id="run-1", objective_id="obj-1", version=1,
                          assignment_id="assignment-1", caller="chat",
                          worktree=workspace, task_id="task-1"))

    def children(self, edge, count=1):
        ctx = multiprocessing.get_context("spawn")
        barrier = ctx.Barrier(count, timeout=10) if count > 1 else None
        children = []
        try:
            for i in range(count):
                child = (ctx.Process(target=contender, args=(self.root, i + 1, barrier))
                         if edge == "capacity" else ctx.Process(target=worker, args=(self.root, edge, barrier)))
                child.start()
                children.append(child)
            for child in children:
                child.join(15)
                self.assertEqual(child.exitcode, 0 if edge in ("race", "capacity") else CRASH)
        finally:
            for child in children:
                if child.is_alive():
                    child.kill()
                child.join()
                child.close()

    def assert_sends(self, count):
        path = self.root / "sends"
        self.assertEqual(path.read_bytes() if path.exists() else b"", b"launch\n" * count)

    def restart(self, edge, expected, sends):
        self.children(edge)
        db = ledger(self.root)
        self.assertEqual(db.status("a-1").state, expected)
        self.assert_sends(sends)
        self.assertEqual(db.usage("obj-1")["units"], 0 if edge == "queued" else 7)
        db.queue(LAUNCH)
        db.dispatch(LAUNCH, authorise=allow, send=lambda action: witness(self.root))
        self.assert_sends(1 if edge == "queued" else sends)
        self.assertEqual(ledger(self.root).status("a-1").state,
                         "uncertain" if edge == "queued" else expected)

    def test_crash_before_dispatch(self):
        self.restart("queued", "queued", 0)

    def test_crash_after_claim_before_send(self):
        self.restart("claimed", "uncertain", 0)

    def test_crash_after_send_before_receipt(self):
        self.restart("sent", "uncertain", 1)

    def test_crash_after_receipt(self):
        self.restart("confirmed", "confirmed", 1)

    def test_timeout_after_send_cannot_trigger_resubmission(self):
        db = ledger(self.root)
        db.queue(LAUNCH)

        def timeout(action):
            witness(self.root)
            raise TimeoutError("No acknowledgement")

        try:
            db.dispatch(LAUNCH, authorise=allow, send=timeout)
        except TimeoutError:
            pass
        reopened = ledger(self.root)
        self.assertEqual(reopened.status("a-1").state, "uncertain")
        reopened.dispatch(LAUNCH, authorise=allow, send=lambda action: witness(self.root))
        self.assert_sends(1)

    def test_reply_is_never_replayed_after_transport_write(self):
        self.children("reply")
        db = ledger(self.root)
        self.assertEqual(db.status("a-3").state, "uncertain")
        db.dispatch(REPLY, authorise=allow, connection=REPLY.connection,
                    send=lambda action: self.fail("Repeated decision"))
        self.assertEqual((self.root / "replies").read_bytes(), b"decline\n")

    def test_two_processes_one_launch(self):
        self.children("race", count=2)
        self.assertEqual(ledger(self.root).usage("obj-1")["units"], 7)
        self.assert_sends(1)
        self.assertEqual(ledger(self.root).status("a-1").state, "uncertain")

    def test_two_processes_compete_for_last_slot(self):
        ledger(self.root).create_run(Run("run-2", "obj-1", 1, "assignment-2", "chat",
                                         str(self.root / "other")))
        self.children("capacity", count=2)
        self.assert_sends(1)
        db = ledger(self.root)
        self.assertCountEqual([db.status(k).state for k in ("claim-1", "claim-2")],
                              ["queued", "uncertain"])
        self.assertCountEqual([e.phase for e in db.list_runs()], ["created", "starting"])

    def test_recover_committed_checkpoint_without_rewriting_workflow(self):
        store = workflow(self.root)
        board = store.load()
        board["tasks"].append(dict(id="task-1", created="2026-12-18", title="Deliver",
                                   notes="", status="In progress", thread="thread-1"))
        store.save(board)
        self.children("checkpoint")
        committed = store.path.read_bytes()
        db = ledger(self.root)
        self.assertEqual(db.status("a-2").state, "uncertain")
        self.assertEqual(db.reconcile_checkpoint(SAVE, store).state, "confirmed")
        reopened = ledger(self.root)
        self.assertEqual(reopened.status("a-2").state, "confirmed")
        attempted = []
        reopened.dispatch(SAVE, authorise=allow, send=attempted.append)
        self.assertEqual(attempted, [])
        self.assertEqual(store.path.read_bytes(), committed)
        self.assertEqual([c["id"] for c in workflow(self.root).load()["checkpoints"]], ["entry-id"])
        self.assert_sends(1)


if __name__ == "__main__":
    unittest.main()
