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


def resume_checkpoint(owner, terminal, newer):
    """Run the actual resume and newest-first verification callbacks."""
    from types import MethodType
    from workbench import Workbench
    owner.turn_id=None
    owner.approvals={};owner.questions={};owner.pending_submission=None
    owner.deferred_events=[];owner.launch_events=[];owner.server_models={};owner.models=[]
    owner.ready=True;owner.project=Path(owner.workflow.store.workspace)
    owner.history_limits=None
    owner.hold_foreground=MethodType(Workbench.hold_foreground,owner)
    owner.unresolved_requests=lambda events:iter(events)
    listed=[dict(id=f"offline-{i}",status="completed") for i in range(newer)]+[dict(terminal,itemsView="notLoaded",items=[])]
    pages=[]
    def request(method,params,done,failed):
        if method=="thread/resume":
            done({"thread":{"id":owner.thread_id,"cwd":str(owner.project),"status":{"type":"idle"}}})
            return
        if method=="thread/items/list":
            assert params["turnId"]==terminal["id"] and not newer
            items=[dict(id="command",type="commandExecution",exitCode=0,status="completed",command="fixture"),
                   dict(id="file",type="fileChange",status="completed",
                        changes=[dict(path="recovered.py",diff="+fixture",kind={"type":"add"})])]
            done({"data":[{"turnId":terminal["id"],"item":item} for item in items]})
            return
        assert method=="thread/turns/list" and params["sortDirection"]=="desc"
        start=int(params.get("cursor",0));stop=start+params["limit"]
        pages.append(start)
        done({"data":listed[start:stop],"nextCursor":str(stop) if stop<len(listed) else None})
    owner.request=request
    Workbench.open_thread(owner,owner.thread_id)
    assert not owner.session.busy
    if newer>=12 and pages:assert pages==[0,12,0]
    # Rendering the same earlier page again must not recreate a retired capture.
    owner.workflow.observe_history(listed)
    owner.workflow.observe_history([terminal])


def replay_interrupts(directory, *, reopen, newer=0, delivery="duplicate"):
    """Exercise the real handlers with disposable storage and no display or CLI."""
    from types import MethodType
    from unittest.mock import Mock
    from workbench import Workbench, WorkflowPanel, SessionController
    from permission_policy import FilePreviews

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
            owner=Mock(orchestration=None,_queued_stop=None,session=session,thread_id=thread,turn_id="same-id",transport_generation=1,
                       file_previews=FilePreviews())
            owner.ensure_agent_turn.return_value=None
            owner.draft_key.return_value=(directory,thread)
            owner.controls=MethodType(Workbench.controls,owner)
            owner.complete_turn=MethodType(Workbench.complete_turn,owner)
            panel=Panel();panel.owner=owner;owner.workflow=panel
            panel.store=WorkflowStore(Path(directory)/"state",directory)
            panel.board=panel.store.load();panel.capture={}
            turn={"id":owner.turn_id,"status":"inProgress"}
            terminal=dict(turn,status="failed",items=[])
            if reopen:
                resume_checkpoint(owner,terminal,newer)
            else:
                task=record(title="Test",notes="",thread=thread,status="In progress")
                panel.mutate(lambda board:board["tasks"].append(task))
                session.begin_turn();session.observe_started(turn);panel.turn_started(turn)
                Workbench.stop_turn(owner)
                if conflict or acknowledged or delivery!="lost":owner.complete_turn(terminal)
                if conflict or acknowledged or delivery=="duplicate":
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

    def replay_in_process(self,directory,**options):
        script=("import json,sys; from test_workflow import replay_interrupts; "
                "print(json.dumps(replay_interrupts(sys.argv[1],**json.loads(sys.argv[2]))))")
        output=subprocess.check_output([sys.executable,"-c",script,directory,json.dumps(options)],
                                       cwd=Path(__file__).resolve().parent,text=True,timeout=15)
        return json.loads(output)

    def test_disputed_capture_stays_retired_in_fresh_process(self):
        with tempfile.TemporaryDirectory() as d:
            # Rows are matching outcomes before/after the interrupt reply,
            # then conflicting outcomes before/after. All use the same turn ID
            # on different conversations. No Recheck occurs before reopening.
            # Each result is [task still linked, pending checkpoint, saved count].
            self.assertEqual(self.replay_in_process(d,reopen=False),
                             [[True,True,0],[True,False,1],[True,False,0],[True,False,0]])
            self.assertEqual(self.replay_in_process(d,reopen=True),
                             [[True,False,1],[True,False,1],[True,False,0],[True,False,0]])

    def test_newer_work_during_shutdown_retires_only_pending_checkpoint(self):
        for delivery,newer in (("single",1),("lost",13),("lost",0)):
            with self.subTest(delivery=delivery,newer=newer),tempfile.TemporaryDirectory() as d:
                before=self.replay_in_process(d,reopen=False,delivery=delivery)
                self.assertEqual(before[0],[True,True,0])
                after=self.replay_in_process(d,reopen=True,newer=newer)
                if not newer:
                    board=WorkflowStore(Path(d)/"state",d).load()
                    rows=[r for r in board["checkpoints"] if r["thread"]=="fixture-False-False"]
                    self.assertEqual(len(rows),1)
                    self.assertIn("Commands observed: 1",rows[0]["text"])
                    self.assertIn("recovered.py",rows[0]["text"])
                self.assertEqual(after[0],[True,False,int(not newer)])
                self.assertEqual(after[1:],before[1:])
                # Reopening yet again, without the competing history, cannot
                # resurrect a pending checkpoint removed from disk.
                self.assertEqual(self.replay_in_process(d,reopen=True),after)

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

    def test_checkpoint_evidence_outlives_visible_rows(self):
        from agent_activity import MAX_ITEMS
        workspace="/fixture"
        task=record(title="Long turn",notes="",status="In progress",thread="thread")
        for size in (200,201,202,2288):
            for live in (False,True):
                with self.subTest(size=size,live=live):
                    model=TurnActivity((workspace,"thread"))
                    model.bind(dict(id="turn"),"running")
                    items=[dict(id="error",type="commandExecution",status="failed",exitCode=1),
                           dict(id="file",type="fileChange",status="completed",
                                changes=[dict(path="old.py",kind=dict(type="update",move_path="new.py"))]),
                           dict(id="ok",type="commandExecution",status="completed",exitCode=0),
                           dict(id="proposal",type="fileChange",status="declined",changes=[dict(path="declined.py")])]
                    items.extend(dict(id=str(i),type="mcpToolCall",status="completed") for i in range(size-len(items)))
                    turn=dict(id="turn",status="completed",items=items)
                    if live:
                        for item in items:
                            model.event("item/completed",dict(threadId="thread",turnId="turn",item=item))
                    else:model.hydrate_items(turn)
                    model.bind(turn)
                    for _ in range(2):
                        self.assertEqual(len(model.operations),MAX_ITEMS)
                        self.assertEqual(model.command_counts(),(2,1,1))
                        self.assertEqual(model.reported_paths(True),{"/fixture/old.py","/fixture/new.py"})
                        self.assertIn("/fixture/declined.py",model.reported_paths())
                        text=checkpoint(task,workspace,"thread","turn","completed",model)["text"]
                        self.assertIn("Commands observed: 2 · exit-zero: 1 · failed: 1",text)
                        self.assertIn("new.py",text)
                        self.assertNotIn("declined.py",text)
                        self.assertNotIn("Partial",text)
                        model.hydrate_items(turn)
                        model.event("item/commandExecution/outputDelta",dict(threadId="thread",turnId="turn",itemId="error",delta="late"))

    def test_all_evicted_operation_types_stay_retired_on_replay(self):
        from agent_activity import KINDS,MAX_ITEMS
        for first in KINDS:
            with self.subTest(first=first):
                model=TurnActivity(("/fixture","thread"))
                items=[dict(id=str(i),type=first if i==0 else "mcpToolCall",status="completed")
                       for i in range(MAX_ITEMS)]
                items.append(dict(id="last",type="commandExecution",status="failed",exitCode=1))
                turn=dict(id="turn",status="completed",items=items)
                model.bind(turn);model.hydrate_items(turn)
                counts=model.command_counts()
                for replay in range(3):
                    model.hydrate_items(turn)
                    for method in ("item/mcpToolCall/progress","item/commandExecution/outputDelta","item/fileChange/patchUpdated"):
                        model.event(method,dict(threadId="thread",turnId="turn",itemId="0",delta="late"))
                    self.assertEqual(list(model.operations),[str(i) for i in range(1,MAX_ITEMS)]+["last"])
                    self.assertEqual(model.omitted,1)
                    self.assertEqual(model.command_counts(),counts)
                    self.assertEqual(counts[2],1)
                    self.assertTrue(model.operations["last"].failed)

    def test_running_overflow_deltas_count_once(self):
        from agent_activity import MAX_ITEMS
        model=TurnActivity(("/fixture","thread"))
        model.bind({"id":"turn"},"running")
        for i in range(MAX_ITEMS):
            model.item(dict(id=str(i),type="mcpToolCall",status="inProgress"))
        for _ in range(10):
            model.event("item/commandExecution/outputDelta",dict(threadId="thread",turnId="turn",itemId="late",delta="text"))
        for _ in range(2):model.item(dict(id="late",type="commandExecution",status="failed",exitCode=2),True)
        self.assertEqual(model.command_counts(),(1,0,1))
        self.assertEqual(model.omitted,1)

    def test_activity_preview_prioritizes_failures_and_labels_limits(self):
        from unittest.mock import Mock,patch
        from workbench import AgentPool
        model=TurnActivity(("/fixture","thread"))
        model.bind(dict(id="turn"),"running")
        pool=Mock()
        pool.selected.return_value.activity=model
        pool.selected.return_value.data=dict(name="test",cwd="/fixture",turn="turn",status="running")
        def preview():
            with patch("agent_pool_ui.expanded_preview") as show:
                AgentPool.preview(pool)
                return show.call_args.args[2]
        for i in range(101):
            model.item(dict(id=str(i),type="commandExecution",status="completed",
                            exitCode=int(i in (0,100)),command=f"run-{i:03d}"),True)
        text=preview()
        self.assertIn("Showing 100 of 101 operations",text)
        self.assertIn("failed · run-100",text)
        self.assertLess(text.index("run-100"),text.index("run-000"))
        self.assertLess(text.index("run-000"),text.index("run-099"))
        self.assertNotIn("run-001",text)
        model.item(dict(id="file",type="fileChange",status="completed",
                        changes=[dict(path=f"test-{i}") for i in range(81)]),True)
        self.assertIn("Partial activity",model.activity_summary())
        self.assertIn("80 reported paths",model.activity_summary())
        self.assertIn("some paths may be missing",preview())
        model.item(dict(id="other",type="fileChange",status="completed",
                        changes=[dict(path=f"other-{i}") for i in range(21)]),True)
        model.diff="+"*32001
        with patch("agent_pool_ui.format_comparison",return_value="x"*24001):
            text=preview()
            self.assertIn("Showing 100 of 101 paths",text)
            self.assertIn("Turn diff truncated",text)
            self.assertIn("Workspace comparison truncated",text)

    def test_checkpoint_partial_limits_are_visible(self):
        from unittest.mock import patch
        from agent_activity import MAX_ITEMS
        model=TurnActivity(("/fixture","thread"))
        model.bind(dict(id="turn"),"running")
        task=record(title="Limited",notes="",status="In progress",thread="thread")
        def text():return checkpoint(task,"/fixture","thread","turn","completed",model)["text"]
        model.item(dict(id="files",type="fileChange",status="completed",
                        changes=[dict(path="file"+str(n)) for n in range(41)]),True)
        self.assertIn("Partial file list",text())
        with patch("agent_activity.MAX_SUMMARY_IDS",2),patch("agent_activity.MAX_SUMMARY_PATHS",3):
            for i in range(MAX_ITEMS+5):
                model.item(dict(id=str(i),type="commandExecution",status="completed",exitCode=0),True)
            self.assertEqual(len(model.operations),MAX_ITEMS)
            self.assertEqual(len(model._retired),2)
            self.assertEqual(len(model.reported_paths(True)),3)
            self.assertIn("Partial activity summary",text())
        task["notes"]="x"*20010
        self.assertEqual(len(text()),20000)
        self.assertIn("Partial handover",text())

    def test_checkpoint_with_all_visible_operations_still_running(self):
        from agent_activity import MAX_ITEMS
        model=TurnActivity(("/fixture","thread"))
        model.bind(dict(id="turn"),"running")
        for i in range(MAX_ITEMS):
            model.item(dict(id=str(i),type="mcpToolCall",status="inProgress"))
        for _ in range(2):
            model.item(dict(id="last",type="commandExecution",status="failed",exitCode=1),True)
        self.assertEqual(len(model.operations),MAX_ITEMS)
        self.assertEqual(model.command_counts(),(1,0,1))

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
