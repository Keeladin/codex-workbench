"""Offline worktree safety, agent lifecycle and registry tests."""
import tempfile
from pathlib import Path
import subprocess
import unittest
from agent_pool_model import AgentStore,AgentJob,new_agent,verify_thread
from worktree_model import (Worktree,parse_worktrees,inventory,create_plan,create,remove,
                            compare,merge,validate_target)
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
