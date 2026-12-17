"""Offline workflow data and Git review target tests; no model usage."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from agent_activity import TurnActivity
from agent_snapshot import WorkspaceSnapshot
from workflow_model import (WorkflowStore, record, active_task, link_task, review_target,
                            checkpoint, add_checkpoint, report_text)


def replay_interrupts(directory, *, reopen):
    """Exercise the real handlers with disposable storage and no display or CLI."""
    from types import MethodType
    from unittest.mock import Mock
    from workbench import Workbench, WorkflowPanel, SessionController

    class Panel:
        closed=False
        launch_review_id=None
        def __getattr__(self,name):
            return MethodType(getattr(WorkflowPanel,name),self)
        def render(self):pass
        def message(self,text):pass

    results=[]
    for conflict in (False,True):
        for acknowledged in (False,True):
            thread=f"fixture-{conflict}-{acknowledged}"
            session=SessionController();session.select(thread)
            owner=Mock(session=session,thread_id=thread,turn_id="same-id",transport_generation=1)
            owner.ensure_agent_turn.return_value=None
            owner.draft_key.return_value=(directory,thread)
            owner.complete_turn=MethodType(Workbench.complete_turn,owner)
            panel=Panel();panel.owner=owner;owner.workflow=panel
            panel.store=WorkflowStore(Path(directory)/"state",directory)
            panel.board=panel.store.load();panel.capture={}
            turn={"id":owner.turn_id,"status":"inProgress"}
            terminal=dict(turn,status="failed")
            if reopen:
                session.hydrate({"id":thread,"status":{"type":"idle"},"turns":[terminal]})
                panel.observe_history([terminal]);panel.observe_history([terminal])
            else:
                task=record(title="Test",notes="",thread=thread,status="In progress")
                panel.mutate(lambda board:board["tasks"].append(task))
                session.begin_turn();session.observe_started(turn);panel.turn_started(turn)
                Workbench.stop_turn(owner)
                owner.complete_turn(terminal)
                owner.complete_turn(dict(turn,status="completed") if conflict else terminal)
                if acknowledged:owner.request.call_args.args[2]({})
            results.append([bool(active_task(panel.board,thread)),bool(panel.pending_task(turn["id"])),
                            sum(c["thread"]==thread for c in panel.board["checkpoints"])])
    return results


class WorkflowTests(unittest.TestCase):
    def test_private_workspace_storage_and_stale_writer(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); one=root/"one";two=root/"two"
            one.mkdir();two.mkdir()
            a=WorkflowStore(root/"state",one);b=WorkflowStore(root/"state",one)
            board=a.load();stale=b.load()
            board["tasks"].append(record(title="Fixture",notes="Notes",status="To do",thread=""))
            a.save(board)
            self.assertEqual(a.path.stat().st_mode & 0o777,0o600)
            self.assertEqual(a.directory.stat().st_mode & 0o777,0o700)
            self.assertEqual(b.load(),board)
            b.revision=None
            with self.assertRaisesRegex(ValueError,"changed on disk"):b.save(stale)
            self.assertEqual(WorkflowStore(root/"state",two).load()["tasks"],[])
            a.path.write_text("damaged")
            with self.assertRaises(ValueError):a.load()
            self.assertEqual(a.path.read_text(),"damaged")

    def test_pending_checkpoint_outcome_is_optional_and_validated(self):
        with tempfile.TemporaryDirectory() as d:
            store=WorkflowStore(Path(d)/"state",d);board=store.load()
            pending=dict(thread="session",turn="turn",title="Task",notes="",status="In progress")
            board["tasks"].append(record(title="Task",notes="",thread="session",status="In progress",pending=pending))
            store.save(board)
            self.assertEqual(store.load(),board)
            pending["outcome"]="failed";store.save(board)
            self.assertEqual(store.load(),board)
            for invalid in ("inProgress","unknown",42,{}):
                pending["outcome"]=invalid;store.save(board)
                with self.assertRaisesRegex(ValueError,"checkpoint outcome"):store.load()

    def test_pending_history_verification_is_bounded_and_optional(self):
        with tempfile.TemporaryDirectory() as d:
            store=WorkflowStore(Path(d)/"state",d);board=store.load()
            pending=dict(thread="t",turn="live",title="Task",notes="",status="In progress")
            board["tasks"].append(record(title="Task",notes="",thread="t",status="In progress",pending=pending))
            pending["verify_turns"]=["other"]
            store.save(board)
            self.assertEqual(store.load(),board)
            for invalid in ([],[""],"bad",[3],["a","a"],["a"*257],[str(i) for i in range(33)]):
                pending["verify_turns"]=invalid
                store.save(board)
                with self.assertRaisesRegex(ValueError,"verification identities"):store.load()

    def test_disputed_capture_stays_retired_in_fresh_process(self):
        with tempfile.TemporaryDirectory() as d:
            # Rows are matching outcomes before/after the interrupt reply,
            # then conflicting outcomes before/after. All use the same turn ID
            # on different conversations. No Recheck occurs before reopening.
            def run(phase):
                probe=("import json,sys; from test_workflow import replay_interrupts; "
                       "print(json.dumps(replay_interrupts(sys.argv[1],reopen=sys.argv[2]=='read')))")
                output=subprocess.check_output([sys.executable,"-c",probe,d,phase],
                                               cwd=Path(__file__).resolve().parent,text=True,timeout=15)
                return json.loads(output)
            # Each result is [task still linked, pending checkpoint, saved count].
            self.assertEqual(run("write"),[[True,True,0],[True,False,1],[True,False,0],[True,False,0]])
            self.assertEqual(run("read"),[[True,False,1],[True,False,1],[True,False,0],[True,False,0]])

    def test_task_link_exclusive_and_status(self):
        board={"tasks":[record(title="First",notes="",status="To do",thread=""),record(title="Second",notes="",status="Blocked",thread="")]}
        one,two=board["tasks"]
        self.assertIsNone(active_task(board,"t"))
        link_task(board,one["id"],"t")
        self.assertEqual(active_task(board,"t"),one)
        with self.assertRaises(ValueError):link_task(board,two["id"],"t")
        one["status"]="Done"
        self.assertIsNone(active_task(board,"t"))

    def test_checkpoint_scope_evidence_and_deduplication(self):
        with tempfile.TemporaryDirectory() as d:
            task=record(title="Inspection",notes="Verify fixture",status="In progress",thread="thread")
            model=TurnActivity((d,"thread"),"private prompt must not be persisted")
            model.bind({"id":"turn"},"completed")
            model.plan=[("Check fixtures","pending")]
            model.current=WorkspaceSnapshot(d,head="abc",available=True)
            model.reported_paths=lambda **_: {str(Path(d)/"a.py"),"/outside/secret"}
            model.command_counts=lambda:(2,1,1)
            entry=checkpoint(task,d,"thread","turn","completed",model)
            self.assertIn("a.py",entry["text"])
            self.assertNotIn("/outside",entry["text"])
            self.assertNotIn("private prompt",entry["text"])
            self.assertIn("does not establish test coverage",entry["text"])
            self.assertIn("Check fixtures",entry["text"])
            board={"checkpoints":[]}
            self.assertTrue(add_checkpoint(board,entry))
            self.assertFalse(add_checkpoint(board,checkpoint(task,d,"thread","turn","completed",model)))
            wrong=checkpoint(task,d,"other","turn","completed",model)
            self.assertNotIn("Check fixtures",wrong["text"])
            self.assertIn("task-only",wrong["text"])

    def test_final_checkpoint_update_exact_identity_and_no_recreation(self):
        from workflow_model import refresh_checkpoint
        with tempfile.TemporaryDirectory() as d:
            task=record(title="Fixture",notes="",status="In progress",thread="t")
            model=TurnActivity((d,"t"));model.bind({"id":"turn"},"completed")
            model.current=WorkspaceSnapshot(d,head="before",available=True)
            entry=checkpoint(task,d,"t","turn","completed",model)
            board={"checkpoints":[entry.copy(),checkpoint(task,d,"other","turn","completed",None)]}
            model.current=WorkspaceSnapshot(d,head="after",available=True);model.final_snapshot_done=True
            updated=checkpoint(task,d,"t","turn","completed",model)
            self.assertTrue(refresh_checkpoint(board,entry,updated))
            self.assertEqual(board["checkpoints"][0]["id"],entry["id"])
            self.assertIn("Post-turn Git observation",board["checkpoints"][0]["text"])
            self.assertIn("HEAD after",board["checkpoints"][0]["text"])
            self.assertNotIn("HEAD after",board["checkpoints"][1]["text"])
            board["checkpoints"].pop(0)
            self.assertFalse(refresh_checkpoint(board,entry,updated))
            self.assertEqual(len(board["checkpoints"]),1)

    def test_replacement_transfers_only_exact_safe_task_link(self):
        from workflow_model import transfer_replacement_task
        task=record(title="Fixture",notes="Notes",status="In progress",thread="old")
        other=record(title="Other",notes="",status="Blocked",thread="other")
        board={"tasks":[task,other]}
        self.assertTrue(transfer_replacement_task(board,"old","new"))
        self.assertEqual((task["thread"],task["status"],task["notes"]),("new","In progress","Notes"))
        self.assertEqual(other["thread"],"other")
        with self.assertRaises(ValueError):transfer_replacement_task(board,"new","other")
        task["pending"]={"turn":"t"}
        with self.assertRaises(ValueError):transfer_replacement_task(board,"new","later")
        self.assertFalse(transfer_replacement_task(board,"absent","later"))

    def test_git_review_targets_and_scope(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            def git(*args):
                return subprocess.check_output(["git","-C",d,*args],stderr=subprocess.DEVNULL,text=True).strip()
            git("init","-b","main")
            git("config","user.name","Fixture");git("config","user.email","fixture@example.invalid")
            (root/"a").write_text("old");git("add","a");git("commit","-m","fixture")
            sha=git("rev-parse","HEAD")
            self.assertEqual(review_target(d,"commit",sha[:8])[0]["sha"],sha)
            self.assertEqual(review_target(d,"baseBranch","main")[0]["branch"],"refs/heads/main")
            with self.assertRaises(ValueError):review_target(d,"baseBranch","--bad")
            with self.assertRaises(ValueError):review_target(d,"commit","HEAD")
            with self.assertRaises(ValueError):review_target(d,"uncommittedChanges","")
            (root/"a").write_text("new")
            self.assertEqual(review_target(d,"uncommittedChanges","")[0],{"type":"uncommittedChanges"})
            sub=root/"sub";sub.mkdir()
            with self.assertRaises(ValueError):review_target(sub,"uncommittedChanges","")
            self.assertEqual(review_target(sub,"custom","Inspect fixture")[0]["instructions"],"Inspect fixture")

    def test_review_report_bound_and_history(self):
        from session_history import page_messages
        report={"type":"exitedReviewMode","id":"r","review":"**Finding**"}
        self.assertEqual(list(page_messages([{"id":"t","items":[report]}]))[0],(("t","r"),"Codex review","**Finding**"))
        self.assertEqual(report_text({"review":None}),"")
        self.assertIn("Report truncated",report_text({"review":"a"*17000}))


if __name__=="__main__":
    unittest.main()
