"""Offline worktree safety, agent lifecycle and registry tests."""
import tempfile
from pathlib import Path
import subprocess
import unittest
from agent_pool_model import AgentStore,AgentJob,new_agent,verify_thread
from worktree_model import (Worktree,parse_worktrees,inventory,create_plan,create,remove,
                            compare,merge,validate_target,watch_target)
from workflow_model import record


class WorktreeTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)/"repo";self.root.mkdir()
        self.git(self.root,"init","-b","main")
        self.git(self.root,"config","user.name","Fixture")
        self.git(self.root,"config","user.email","fixture@example.invalid")
        (self.root/"fixture").write_text("original")
        self.git(self.root,"add","fixture");self.git(self.root,"commit","-m","fixture")
        self.dest=self.root.parent/"worker tree"
    def git(self,cwd,*args):
        return subprocess.check_output(["git","-C",str(cwd),*args],stderr=subprocess.DEVNULL,text=True).strip()

    def packed_tree(self):
        tree = create(self.root, create_plan(self.root, self.dest, "codex/review"))
        self.peer = self.root.parent / "peer"
        self.git(self.root, "worktree", "add", "-b", "codex/peer", str(self.peer))
        self.git(self.root, "pack-refs", "--all", "--prune")
        directory = self.root / ".git" / "refs" / "heads" / "codex"
        self.assertFalse(directory.exists())
        return tree, directory

    def test_peer_commit_during_worker_validation_extends_watch(self):
        tree, directory = self.packed_tree()
        checks = []

        def validate():
            checks.append(validate_target(self.root, tree.path, tree, True))
            if len(checks) == 1:
                self.git(self.peer, "commit", "--allow-empty", "-m", "Advance peer")
            return True

        with watch_target(self.root, tree) as watch:
            self.assertTrue(watch.recheck(validate))
            self.assertEqual(checks, [tree, tree])
            self.assertTrue((directory / "peer").is_file())
            (directory / "review").write_text(tree.head + "\n")
            self.assertFalse(watch.unchanged())
            self.assertFalse(watch.needs_refresh)

    def test_new_target_ref_even_at_same_commit_is_not_peer_evidence(self):
        tree, directory = self.packed_tree()
        with watch_target(self.root, tree) as watch:
            directory.mkdir()
            (directory / "review").write_text(tree.head + "\n")
            self.assertEqual(validate_target(self.root, tree.path, tree, True), tree)
            self.assertFalse(watch.recheck(lambda: True))

    def test_peer_creation_does_not_mask_a_transient_lock(self):
        tree, directory = self.packed_tree()
        with watch_target(self.root, tree) as watch:
            directory.mkdir()
            self.git(self.root, "worktree", "lock", tree.path)
            self.git(self.root, "worktree", "unlock", tree.path)
            self.assertFalse(watch.unchanged())
            self.assertFalse(watch.needs_refresh)

    def test_create_isolate_compare_merge_remove_retains_branch(self):
        item=create(self.root,create_plan(self.root,self.dest,"agent-one"))
        self.assertEqual(item.branch,"agent-one");self.assertEqual(len(inventory(self.root)),2)
        self.assertEqual(validate_target(self.root,item.path,item,True),item)
        (self.dest/"fixture").write_text("updated")
        self.assertEqual((self.root/"fixture").read_text(),"original")
        with self.assertRaises(ValueError):remove(self.root,item)
        self.git(self.dest,"add","fixture");self.git(self.dest,"commit","-m","change")
        with self.assertRaises(ValueError):compare(self.root,item)
        item=next(t for t in inventory(self.root) if t.path==str(self.dest))
        plan=compare(self.root,item);self.assertIn("change",plan[3])
        merge(self.root,plan)
        self.assertEqual((self.root/"fixture").read_text(),"updated")
        remove(self.root,item)
        self.assertFalse(self.dest.exists());self.assertEqual(self.git(self.root,"rev-parse","refs/heads/agent-one"),item.head)

    def test_worktree_root_branch_path_and_ignored_guards(self):
        with self.assertRaises(ValueError):create_plan(self.root,self.root/"nested","agent")
        with self.assertRaises(ValueError):create_plan(self.root,self.dest,"main",True)
        with self.assertRaises(ValueError):validate_target(self.root,str(self.root),writable=True)
        self.git(self.root,"branch","existing")
        item=create(self.root,create_plan(self.root,self.dest,"existing",True))
        (self.dest/"ignored").write_text("valuable")
        ignore=Path(self.git(self.dest,"rev-parse","--path-format=absolute","--git-common-dir"))/"info/exclude"
        ignore.write_text("ignored\n")
        with self.assertRaises(ValueError):remove(self.root,item)
        self.assertTrue((self.dest/"ignored").exists())
        (self.dest/"ignored").unlink()
        self.git(self.root,"worktree","lock",str(self.dest))
        with self.assertRaises(ValueError):remove(self.root,item)
        self.git(self.root,"worktree","unlock",str(self.dest))
        remove(self.root,item)
        self.assertEqual(self.git(self.root,"rev-parse","refs/heads/existing"),item.head)

    def test_stale_create_and_nul_path(self):
        plan=create_plan(self.root,self.dest,"agent")
        (self.root/"fixture").write_text("changed")
        self.git(self.root,"commit","-am","advance")
        with self.assertRaises(ValueError):create(self.root,plan)
        self.assertFalse(self.dest.exists())
        item=parse_worktrees(b"worktree /tmp/path with space\0HEAD "+b"a"*40+b"\0branch refs/heads/main\0\0")[0]
        self.assertEqual(item.path,"/tmp/path with space")


class AgentTests(unittest.TestCase):
    def test_exact_scope_and_late_completion(self):
        tree=Worktree("/tmp/fixture","a"*40,"branch")
        one=new_agent("A","Implementer","/tmp/root",tree,"workspace-write","never")
        two=new_agent("B","Reviewer","/tmp/root",tree,"read-only","on-request")
        one.update(thread="thread-a",status="starting");two.update(thread="thread-b",status="starting")
        a,b=AgentJob(one),AgentJob(two);a.live=b.live=True;a.policy_verified=b.policy_verified=True
        self.assertTrue(a.started({"id":"turn-a","status":"inProgress"}))
        self.assertTrue(b.started({"id":"turn-b","status":"inProgress"}))
        self.assertFalse(a.event_scope({"threadId":"thread-b","turnId":"turn-a"}))
        self.assertFalse(a.completed({"id":"turn-b","status":"completed"}))
        self.assertTrue(a.completed({"id":"turn-a","status":"interrupted"}))
        self.assertFalse(a.started({"id":"turn-a","status":"inProgress"}))
        self.assertTrue(b.active)
        b.usage({"tokenUsage":{"total":{"totalTokens":432}}});self.assertEqual(b.tokens,432)
        b.append("a"*40000);self.assertEqual(len(b.output),32000)

    def test_delayed_completion_preserves_each_unresolved_identity(self):
        from agent_pool_model import disconnected_status
        tree=Worktree("/tmp/fixture","a"*40,"branch")
        item=new_agent("A","Planner","/tmp/root",tree,"read-only","never")
        item.update(thread="thread",turn="old",assignment_turn="old",status="unverified",
                    submission="attempted",pending_turns=["old","new","another"])
        job=AgentJob(item)
        self.assertTrue(job.completed({"id":"old","status":"completed"}))
        self.assertEqual(item["pending_turns"],["new","another"])
        self.assertEqual(item["status"],"unverified")
        self.assertTrue(job.active and job.needs_recheck)
        self.assertFalse(job.assignment_verified)
        self.assertFalse(job.completed({"id":"unknown","status":"completed"}))
        # Even a terminal status accidentally persisted by an earlier version
        # cannot override independently stored runtime evidence.
        item["status"]="completed"
        self.assertTrue(AgentJob(item).active)
        self.assertEqual(disconnected_status(item),"unverified")
        item["pending_turns"]=[];item["pending_overflow"]=True
        self.assertTrue(AgentJob(item).active)
        # A runtime-active hint without a turn ID must also survive a delayed
        # completion for the old identity until the next coherent Recheck.
        item.update(status="unverified",pending_overflow=False,untracked_turn=True)
        job=AgentJob(item);job.active_hint=True
        self.assertTrue(job.completed({"id":"old","status":"completed"}))
        self.assertTrue(job.active and job.needs_recheck)
        job.reconciling=True
        self.assertTrue(job.completed({"id":"old","status":"completed"}))
        self.assertFalse(job.active)

    def test_assignment_identity_is_not_current_turn_identity(self):
        tree=Worktree("/tmp/fixture","a"*40,"branch")
        item=new_agent("A","Planner","/tmp/root",tree,"read-only","never")
        item.update(thread="thread",status="starting",submission="attempted")
        job=AgentJob(item);job.live=job.policy_verified=True
        self.assertTrue(job.started({"id":"unknown","status":"inProgress"}))
        self.assertFalse(job.assignment_verified)
        self.assertFalse(job.acknowledge_launch({"id":"unknown"}))
        job.launch_pending=True
        self.assertTrue(job.acknowledge_launch({"id":"unknown"}))
        self.assertTrue(job.assignment_verified)
        item.update(turn="replacement",untracked_turn=True)
        self.assertFalse(job.assignment_verified)
        self.assertEqual(item["assignment_turn"],"unknown")
        self.assertFalse(AgentJob(item).assignment_verified)
        legacy=dict(item);legacy.pop("assignment_turn")
        self.assertEqual(AgentJob(legacy).data["assignment_turn"],"")
        legacy=dict(item,untracked_turn=False);legacy.pop("assignment_turn")
        self.assertEqual(AgentJob(legacy).data["assignment_turn"],"")

    def test_lifecycle_fallback_requires_fresh_consistent_headers(self):
        from unittest.mock import patch
        from agent_pool_model import inspect_execution_history,reconcile_agent
        row=dict(id="T",status="interrupted",itemsView="notLoaded",items=[])
        header=dict(data=[row],threadId="thread")
        variants=[
            ("same",header,"terminal"),
            ("foreign",dict(header,threadId="another"),"history"),
            ("invalid",dict(data=[dict(row,items=[{}])]),"history"),
            ("duplicate",dict(data=[row,row]),"history"),
            ("cursor",dict(header,nextCursor="new"),"retry"),
            ("changed",dict(data=[dict(row,id="different")]),"retry"),
            ("running",dict(data=[dict(row,status="inProgress")]),"retry"),
            ("expired",header,"limit"),
            ("cancelled",header,None),
            ("foreign-item",header,"history"),
            ("no-header",header,"rpc"),
        ]
        for label,reply,expected in variants:
            with self.subTest(label=label),patch("reconciliation.time.monotonic") as clock:
                clock.return_value=0
                callbacks=[];outcomes=[];current=True
                def classify(history):
                    self.assertTrue(history.details_unavailable)
                    return reconcile_agent("idle",history.turns,history.cursor,[],0,"T",["T"])
                def commit(state,turn,history):
                    self.assertEqual(turn,row)
                    outcomes.append(state)
                inspect_execution_history("thread",lambda *a:callbacks.append(a),lambda:current,
                    classify,commit,lambda:outcomes.append("retry"),outcomes.append,lambda _:None)
                method,params,got,error=callbacks.pop()
                self.assertEqual((method,params["threadId"]),("thread/turns/list","thread"))
                if label=="no-header":error("rpc")
                else:
                    got(header)
                    method,params,got,error=callbacks.pop()
                    self.assertEqual((method,params["turnId"]),("thread/items/list","T"))
                    if label=="foreign-item":got({"threadId":"foreign","data":[]})
                    else:
                        clock.return_value=45
                        error("timeout")
                        self.assertEqual(outcomes,[])
                        method,params,got,_=callbacks.pop()
                        self.assertEqual((method,params["itemsView"]),("thread/turns/list","notLoaded"))
                        current=label!="cancelled"
                        clock.return_value=81 if label=="expired" else 46
                        got(reply)
                self.assertEqual(outcomes,[expected] if expected else [])
                self.assertEqual(callbacks,[])

    def test_paginated_recheck_boundary_and_bounded_history(self):
        from agent_pool_model import RecheckHistory,reconcile_agent,RECHECK_PAGE_SIZE,RECHECK_MAX_PAGES
        original={"id":"old","status":"interrupted"}
        for newer in (11,12,13):
            with self.subTest(newer=newer):
                turns=[{"id":f"new-{i}","status":"completed"} for i in range(newer)]+[original]
                head={"data":turns[:RECHECK_PAGE_SIZE],"nextCursor":"next" if len(turns)>RECHECK_PAGE_SIZE else None}
                scan=RecheckHistory();scan.append(head)
                classify=lambda:reconcile_agent("idle",scan.turns,scan.cursor,[],0,"old",["old"])
                if newer>=12:
                    self.assertEqual(classify(),("scan",None))
                    scan.append({"data":turns[RECHECK_PAGE_SIZE:],"nextCursor":None})
                    self.assertTrue(scan.verify_head(head))
                    self.assertFalse(scan.verify_head({"data":[{"id":"different","status":"completed"}],"nextCursor":"next"}))
                self.assertEqual(classify(),("terminal",original))
        scan=RecheckHistory();scan.append({"data":[original],"nextCursor":"loop"})
        with self.assertRaises(ValueError):scan.append({"data":[{"id":"second","status":"completed"}],"nextCursor":"loop"})
        with self.assertRaises(ValueError):scan.append({"data":[original],"nextCursor":None})
        scan=RecheckHistory()
        for i in range(RECHECK_MAX_PAGES):
            scan.append({"data":[{"id":str(i),"status":"completed"}],"nextCursor":str(i)})
        with self.assertRaises(ValueError):scan.append({"data":[original],"nextCursor":None})
        self.assertEqual(reconcile_agent("idle",[],None,[],0,"old",["old"]),("retry",None))

    def test_unbound_runtime_edge_survives_old_completion_and_restart(self):
        from agent_pool_model import disconnected_status,reconcile_agent
        with tempfile.TemporaryDirectory() as directory:
            tree=Worktree(directory,"a"*40,"branch")
            entry=new_agent("A","Planner",directory,tree,"read-only","never")
            entry.update(thread="thread",turn="old",assignment_turn="old",status="running",
                         submission="attempted",runtime_status="active")
            job=AgentJob(entry);job.live=job.policy_verified=True
            self.assertFalse(job.observe_runtime("active"))
            job.observe_runtime("idle");job.observe_runtime("active")
            self.assertTrue(job.unresolved and job.active and job.needs_recheck)
            self.assertFalse(job.assignment_verified)
            self.assertTrue(job.completed({"id":"old","status":"completed"}))
            self.assertEqual(entry["status"],"unverified")
            self.assertTrue(entry["unbound_activity"])
            self.assertFalse(entry.get("pending_turns"))
            store=AgentStore(Path(directory)/"agents");board=store.load();board["agents"].append(entry);store.save(board)
            restarted=AgentJob(store.load()["agents"][0])
            self.assertTrue(restarted.active and restarted.unresolved)
            self.assertEqual(disconnected_status(restarted.data),"unverified")
            status={"method":"thread/status/changed","params":{"status":{"type":"active"}}}
            done={"method":"turn/completed","params":{"turn":{"id":"old","status":"completed"}}}
            self.assertEqual(reconcile_agent("idle",[done["params"]["turn"]],None,[status,done],0,"old"),("retry",None))
            restarted.reconciling=True;restarted.confirm_runtime("idle")
            self.assertTrue(restarted.completed({"id":"old","status":"completed"}))
            self.assertFalse(restarted.active)

    def test_request_identity_never_selects_a_resumed_turn(self):
        from agent_pool_model import reconcile_agent
        from itertools import permutations
        active={"id":"B","status":"inProgress"}
        old={"id":"A","status":"interrupted"}
        for method in ("item/commandExecution/requestApproval","item/fileChange/requestApproval",
                       "item/permissions/requestApproval","item/tool/requestUserInput"):
            events=[{"id":n,"method":method,"params":{"threadId":"t","turnId":ident}}
                    for n,ident in enumerate(("A","B"))]
            for pair in permutations(events):
                for start in (0,1,2):
                    self.assertEqual(reconcile_agent("active",[active,old],None,pair,start,None),("active",active))
                    self.assertEqual(reconcile_agent("active",[active],"next",pair,start,None),("scan",None))
                    self.assertEqual(reconcile_agent("active",[active],None,pair,start,None),("retry",None))
                    self.assertEqual(reconcile_agent("active",[active],None,pair,start,None,retired={"A"}),("active",active))
                    self.assertEqual(reconcile_agent("active",[],None,pair,start,None),("retry",None))

    def test_shared_control_and_checkpoint_permissions(self):
        from execution_evidence import ExecutionEvidence
        evidence=ExecutionEvidence("thread")
        self.assertFalse(evidence.record("t","inProgress",verified=False,assigned=True).can_stop)
        only_stop=evidence.record("t","inProgress",verified=True,assigned=False)
        self.assertTrue(only_stop.can_stop)
        self.assertFalse(only_stop.can_interact or only_stop.can_checkpoint)
        evidence.remember("t","failed")
        self.assertFalse(evidence.record("t","inProgress",verified=True,assigned=True).can_interact)
        self.assertFalse(evidence.record("t","completed",verified=True,assigned=True).can_checkpoint)
        self.assertTrue(evidence.record("t","failed",verified=True,assigned=True).can_checkpoint)
        evidence.remember("t","completed")
        self.assertFalse(evidence.record("t","failed",verified=True,assigned=True).can_checkpoint)
        self.assertTrue(evidence.record("other","inProgress",verified=True,assigned=True).can_interact)

    def test_terminal_history_cannot_revive_an_execution(self):
        from agent_pool_model import terminal_conflict,reconcile_agent
        from session_controller import TERMINAL
        running={"id":"A","status":"inProgress"}
        for outcome in TERMINAL:
            prior={"id":"A","status":outcome}
            finished={"method":"turn/completed","params":{"turn":prior}}
            self.assertTrue(terminal_conflict([running],[],prior))
            self.assertTrue(terminal_conflict([running],[],prior,withheld=True))
            mixed=[dict(running,id="B"),dict(prior,status="completed")]
            self.assertFalse(terminal_conflict(mixed,[],prior,withheld=True))
            self.assertTrue(terminal_conflict([running],[finished]))
            self.assertEqual(reconcile_agent("active",[running],None,[finished],1,"A"),("retry",None))
            # A launch acknowledgment can be delivered after completion.
            self.assertFalse(terminal_conflict([running],[finished],fresh=False))
            self.assertFalse(terminal_conflict([prior,dict(running,id="B")],[],prior))
            self.assertFalse(terminal_conflict([prior],[finished],prior))
            data=dict(status="running",turn="A",assignment_turn="A",observed_terminal=prior)
            job=AgentJob(data);job.live=job.policy_verified=True
            self.assertFalse(job.assignment_verified)
            self.assertFalse(job.started(running))
            self.assertTrue(job.needs_recheck and not job.live and not job.policy_verified)
            self.assertEqual(data["observed_terminal"],prior)

    def test_conflicting_terminal_evidence_is_never_last_writer_wins(self):
        from agent_pool_model import reconcile_agent
        for first in ("failed","interrupted","completed"):
            event={"method":"turn/completed","params":{"turn":{"id":"A","status":first}}}
            for second in ("failed","interrupted","completed"):
                turn={"id":"A","status":second}
                duplicate={"method":"turn/completed","params":{"turn":turn}}
                for buffer in ([event],[event,duplicate],[duplicate,event]):
                    state,_=reconcile_agent("idle",[turn],None,buffer,len(buffer),"A")
                    self.assertEqual(state,"terminal" if first==second else "retry")
        other={"id":"B","status":"failed"}
        self.assertEqual(reconcile_agent("idle",[other,turn],None,[event],0,"B"),("terminal",other))

    def test_recheck_conflicting_status_and_event_order(self):
        from agent_pool_model import reconcile_agent
        active={"id":"t","status":"inProgress"};terminal={"id":"t","status":"completed"}
        start={"method":"turn/started","params":{"turn":active}}
        done={"method":"turn/completed","params":{"turn":terminal}}
        new={"method":"turn/started","params":{"turn":{"id":"other","status":"inProgress"}}}
        approval={"id":17,"method":"item/commandExecution/requestApproval","params":{"turnId":"other"}}
        check=lambda status,turns,events=(),start_at=0,known="t":reconcile_agent(status,turns,None,list(events),start_at,known)
        self.assertEqual(check("idle",[active])[0],"retry")
        self.assertEqual(check("active",[terminal])[0],"retry")
        self.assertEqual(check("idle",[terminal],[new])[0],"retry")
        self.assertEqual(check("idle",[terminal],[approval])[0],"retry")
        self.assertEqual(check("active",[active],[start])[0],"active")
        self.assertEqual(check("active",[active],[done])[0],"retry")
        self.assertEqual(check("idle",[terminal],[start,done]),("terminal",terminal))
        self.assertEqual(check("idle",[terminal],[start],1),("terminal",terminal))
        self.assertEqual(check("idle",[terminal],[new],1)[0],"retry")
        self.assertEqual(check("active",[active,{"id":"other","status":"inProgress"}])[0],"retry")
        self.assertEqual(check("idle",[],[],0,""),("empty",None))
        self.assertEqual(reconcile_agent("idle",[],"next",[],0,"")[0],"retry")
        self.assertEqual(check("idle",[terminal],[done,approval])[0],"retry")
        self.assertEqual(reconcile_agent("idle",[terminal],None,[],0,"t",["other"])[0],"retry")
        self.assertEqual(reconcile_agent("idle",[terminal,{"id":"other","status":"completed"}],None,[],0,"t",["other"])[0],"terminal")

    def test_unsent_marker_survives_registry_roundtrip_and_legacy_is_uncertain(self):
        from agent_pool_model import disconnected_status,restore_failed_delegation
        with tempfile.TemporaryDirectory() as d:
            task=record(title="Fixture",notes="",status="Blocked",thread="",agent="prior")
            entry=new_agent("A","Planner",d,Worktree(d,"a"*40,"branch"),"read-only","never",task)
            entry.update(thread="empty",status="starting")
            store=AgentStore(Path(d)/"agents");board=store.load();board["agents"].append(entry);store.save(board)
            item=store.load()["agents"][0]
            self.assertEqual(disconnected_status(item),"not-started")
            self.assertEqual(disconnected_status(item,True),"unverified")
            item["pending_turns"]=["known-active-hint"]
            self.assertEqual(disconnected_status(item),"unverified")
            item.pop("pending_turns")
            task.update(agent=item["id"],status="In progress")
            tasks={"tasks":[task]}
            self.assertTrue(restore_failed_delegation(tasks,item))
            self.assertEqual((task["status"],task["agent"]),("Blocked","prior"))
            self.assertFalse(restore_failed_delegation(tasks,item))
            item["submission"]="attempted";task.update(agent=item["id"],status="In progress")
            self.assertEqual(disconnected_status(item),"unverified")
            self.assertFalse(restore_failed_delegation(tasks,item))
            item["submission"]="rejected";self.assertTrue(restore_failed_delegation(tasks,item))
            item.pop("submission");self.assertEqual(disconnected_status(item),"unverified")
            item["submission"]="not-sent";item["turn"]="observed";self.assertEqual(disconnected_status(item),"unverified")

    def test_verified_policy_and_private_registry(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);tree=Worktree(d,"a"*40,"branch")
            entry=new_agent("A","Planner",d,tree,"read-only","never")
            result={"thread":{"id":"thread","cwd":d,"status":{"type":"idle"}},"sandbox":{"type":"readOnly","networkAccess":False},"approvalPolicy":"never","approvalsReviewer":"user"}
            self.assertEqual(verify_thread(result,entry),"thread")
            with self.assertRaises(ValueError):verify_thread(result,entry,["thread"])
            result["sandbox"]["networkAccess"]=True
            with self.assertRaises(ValueError):verify_thread(result,entry)
            store=AgentStore(root/"agents");board=store.load();board["agents"].append(entry);store.save(board)
            self.assertEqual(store.path.stat().st_mode & 0o777,0o600)
            self.assertEqual(store.load(),board)

if __name__=="__main__":unittest.main()
