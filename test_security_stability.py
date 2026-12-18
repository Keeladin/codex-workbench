"""Security and failure-boundary regression tests, with disposable fixtures only."""
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, call, patch
from backend import Rpc
from execution_evidence import ResolvedRequests,unresolved_events
from rpc_protocol import parse_frame,encode_frame,ProtocolError
from private_state import read_json,write_json
from workspace_data import preview_file,directory_entries,_git,git_status
from interaction import attachment,validate_attachments,build_input,MAX_PROMPT_BYTES
from permission_policy import approval_preview,COMMAND_APPROVAL,FILE_APPROVAL,verified_resume_policy

class SecurityTests(unittest.TestCase):
    def test_malformed_frames(self):
        self.assertEqual(parse_frame(encode_frame({"id":1,"result":{}})),{"id":1,"result":{}})
        cases=[b'{"id":1,"id":2,"result":{}}\n',b'{"id":true,"result":{}}\n',
               b'{"id":[],"result":{}}\n',b'{"id":1,"result":{},"error":{}}\n',
               b'{"method":"x","params":[]}\n',b'{"method":"x","params":{"threadId":3}}\n',
               b'{"id":1,"result":NaN}\n',b'{"id":1,"result":1e999}\n',
               b'{"id":1,"result":"\\ud800"}\n',b'{"id":1,"result":"\xff"}\n',
               b'{"id":1,"result":{}}',b'{"method":"x","params":{"data":'+b'['*70+b'0'+b']'*70+b'}}\n']
        for raw in cases:
            with self.subTest(raw=raw[:48]),self.assertRaises(ProtocolError):parse_frame(raw)
        with patch("rpc_protocol.MAX_FRAME",64):
            with self.assertRaises(ProtocolError):encode_frame({"method":"x","params":{"data":"a"*64}})
            with self.assertRaises(ProtocolError):parse_frame(b' '*64+b'\n')

    def test_invalid_rpc_stops_and_reaps(self):
        with tempfile.TemporaryDirectory() as directory:
            script=Path(directory)/"fake-cli"
            script.write_text("#!/usr/bin/python3\nimport time\nprint('{bad json}',flush=True)\ntime.sleep(10)\n");script.chmod(0o700)
            closed=threading.Event();messages=[]
            rpc=Rpc(str(script),messages.append,closed.set,directory)
            try:
                self.assertTrue(closed.wait(5))
                self.assertEqual(messages,[])
                self.assertIsNotNone(rpc.failure_reason)
                self.assertIsNotNone(rpc.proc.poll())
            finally:rpc.close()

    def test_large_read_exception_only_for_exact_pending_history(self):
        with tempfile.TemporaryDirectory() as directory,patch("backend.MAX_FRAME",1024):
            script=Path(directory)/"fake-cli"
            script.write_text("""#!/usr/bin/python3
import sys,json
for line in sys.stdin:
    q=json.loads(line)
    mode=q['params']['fixture']
    turn='wrong' if mode=='foreign' else 'same'
    row={'turnId':turn,'item':{'id':'i','text':'x'*4096}}
    message={'id':q['id'],'result':{'data':[row]}}
    if mode=='event':message={'method':'turn/completed','params':row}
    data=json.dumps(message,separators=(',',':'))
    if mode=='truncated':
        sys.stdout.write(data[:-1]);sys.stdout.flush();break
    print(data,flush=True)
    print(json.dumps({'method':'test/next','params':{}}),flush=True)
""")
            script.chmod(0o700)
            for mode in ("foreign","other-method","truncated","event","exact"):
                closed=threading.Event();next_event=threading.Event();messages=[]
                def received(message):
                    messages.append(message)
                    if message.get("method")=="test/next":next_event.set()
                rpc=Rpc(str(script),received,closed.set,directory)
                try:
                    method="thread/resume" if mode=="other-method" else "thread/items/list"
                    ident=rpc.request(method,{"fixture":mode,"threadId":"thread","turnId":"same"})
                    if mode=="exact":
                        from rpc_protocol import HistoryOverflow
                        self.assertTrue(next_event.wait(4))
                        self.assertEqual(len(messages),2)
                        self.assertEqual(messages[0]["id"],ident)
                        self.assertIsInstance(messages[0]["error"],HistoryOverflow)
                        self.assertFalse(closed.is_set())
                    else:
                        self.assertTrue(closed.wait(4),mode)
                        self.assertFalse(messages)
                        self.assertTrue(rpc.failure_reason)
                finally:rpc.close()

    def test_stalled_rpc_write_aborts(self):
        with tempfile.TemporaryDirectory() as directory:
            script=Path(directory)/"fake-cli"
            script.write_text("#!/usr/bin/python3\nimport time\ntime.sleep(10)\n");script.chmod(0o700)
            closed=threading.Event();rpc=Rpc(str(script),lambda m:None,closed.set,directory)
            try:
                start=time.monotonic()
                with self.assertRaises(RuntimeError):rpc.request("fixture",{"text":"x"*262144})
                self.assertLess(time.monotonic()-start,4)
                self.assertTrue(closed.wait(5))
                self.assertIsNotNone(rpc.failure_reason)
                self.assertIsNotNone(rpc.proc.poll())
            finally:rpc.close()

    def test_private_state_atomic_and_symlink(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);data=root/"state";data.mkdir();data.chmod(0o775)
            target=root/"outside";target.write_text("untouched")
            path=data/"layout.json";path.write_text("{}");path.chmod(0o664)
            (data/"layout.json.tmp").symlink_to(target)
            write_json(path,{"width":400})
            self.assertEqual(read_json(path,{}),{"width":400})
            self.assertEqual(stat.S_IMODE(path.stat().st_mode),0o600)
            self.assertEqual(stat.S_IMODE(data.stat().st_mode),0o700)
            self.assertEqual(target.read_text(),"untouched")
            path.unlink();path.symlink_to(target)
            with self.assertRaises((ValueError,OSError)):write_json(path,{})
            with self.assertRaises((ValueError,OSError)):read_json(path,{})
            self.assertEqual(target.read_text(),"untouched")
            path.unlink();path.write_text("["*3000)
            with self.assertRaises((ValueError,RecursionError)):read_json(path,{})
            path.write_text(" "*262145)
            with self.assertRaises(ValueError):read_json(path,{})

    def test_file_preview_no_symlink_components(self):
        with tempfile.TemporaryDirectory() as directory:
            base=Path(directory);root=base/"project";root.mkdir();outside=base/"outside";outside.mkdir()
            (outside/"private").write_text("outside-secret")
            (root/"link").symlink_to(outside,target_is_directory=True)
            (root/"direct").symlink_to(outside/"private")
            (root/"normal").write_text("normal")
            self.assertEqual(preview_file(root,root/"normal")[0],"normal")
            for path in (root/"link"/"private",root/"direct",outside/"private"):
                self.assertNotIn("outside-secret",preview_file(root,path)[0])
            with self.assertRaises(ValueError):directory_entries(root,root/"link")

    def test_git_ignores_inherited_repository_and_config(self):
        with tempfile.TemporaryDirectory() as directory:
            base=Path(directory);a=base/"a";b=base/"b";a.mkdir();b.mkdir()
            for path in (a,b):subprocess.run(["git","init","-q",str(path)],check=True)
            with patch.dict(os.environ,{"GIT_DIR":str(b/".git"),"GIT_WORK_TREE":str(b),"GIT_INDEX_FILE":str(b/".git"/"index"),
                 "GIT_CONFIG_COUNT":"1","GIT_CONFIG_KEY_0":"core.fsmonitor","GIT_CONFIG_VALUE_0":"true"}):
                result,rc,_=_git(a,["rev-parse","--show-toplevel"])
                self.assertEqual(rc,0);self.assertEqual(Path(os.fsdecode(result.strip())),a)
                _git(a,["config","--local","fixture.test","yes"])
            result,rc,_=_git(b,["config","--local","--get","fixture.test"])
            self.assertEqual(rc,1)

    def test_git_local_filter_blocked(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);subprocess.run(["git","init","-q",str(root)],check=True)
            marker=root/"filter-ran"
            subprocess.run(["git","-C",str(root),"config","filter.fixture.clean","touch "+str(marker)+"; cat"],check=True)
            (root/".gitattributes").write_text("*.txt filter=fixture\n")
            (root/"document.txt").write_text("content")
            with self.assertRaisesRegex(RuntimeError,"filters are blocked"):_git(root,["add","--","document.txt"])
            with self.assertRaisesRegex(RuntimeError,"filters are blocked"):git_status(root)
            self.assertFalse(marker.exists())

    def test_changed_attachments_and_prompt_bound(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);image=root/"image.png";image.write_bytes(b"fake")
            selected=attachment(image);image.write_bytes(b"modified")
            with self.assertRaises(ValueError):validate_attachments([selected])
            doc=root/"document.txt";doc.write_text("original");selected=attachment(doc)
            doc.write_text("same file edited");self.assertEqual(validate_attachments([selected])[0].path,str(doc))
            replacement=root/"replacement";replacement.write_text("same file edited");replacement.replace(doc)
            with self.assertRaises(ValueError):validate_attachments([selected])
            with self.assertRaises(ValueError):build_input("x"*(MAX_PROMPT_BYTES+1),[])

    def test_approval_complete_scope(self):
        p={"threadId":"t","turnId":"u","itemId":"i","command":"echo fixture","cwd":"/tmp"}
        self.assertTrue(approval_preview(COMMAND_APPROVAL,p,{} )[2])
        for bad,item in (({**p,"command":None},{"command":"echo fixture","cwd":"/tmp"}),
                         (p,{"command":"echo different","cwd":"/tmp"}),
                         ({**p,"cwd":"relative"},{}),({**p,"networkApprovalContext":{}},{}),
                         ({**p,"networkApprovalContext":{"host":"x\n","protocol":"https"}},{}),
                         ({**p,"command":"a"*160000},{}),({**p,"threadId":""},{})):
            with self.subTest(bad=tuple(bad.keys())):self.assertFalse(approval_preview(COMMAND_APPROVAL,bad,item)[2])
        self.assertFalse(approval_preview(FILE_APPROVAL,p,{"changes":[{"path":"x","diff":"a"*160000}]})[2])

    def test_resolution_across_failed_checks(self):
        scope={"threadId":"thread","turnId":"turn"}
        for method in (COMMAND_APPROVAL,FILE_APPROVAL,"item/tool/requestUserInput"):
            request={"id":17,"method":method,"params":scope}
            resolved={"method":"serverRequest/resolved","params":{**scope,"requestId":17}}
            for events in ([request,resolved],[resolved,request],[request,request,resolved,resolved]):
                with self.subTest(method=method,order=[e["method"] for e in events]):
                    connection=ResolvedRequests()
                    drained=list(unresolved_events(events,resolutions=connection))
                    self.assertNotIn(request,drained)
                    # Either RPC may fail. Discard the entire batch, then
                    # replay the same request on two later history attempts.
                    for _ in range(2):
                        self.assertEqual(list(unresolved_events([request],resolutions=connection)),[])
                    self.assertEqual(list(unresolved_events([request],resolutions=ResolvedRequests())),[request])

    def test_reply_reserved_before_send_and_scoped_to_connection(self):
        params={"threadId":"thread","turnId":"turn","command":"private"}
        for payload in (None,{"decision":"decline"},{"permissions":{},"scope":"turn"},{"answers":{"q":"private"}}):
            with self.subTest(payload=payload):
                connection=ResolvedRequests();rpc=Mock()
                def uncertain(*args):
                    self.assertTrue(connection.matches(17,params))
                    self.assertFalse(connection.reply_once(rpc,17,params))
                    raise OSError("uncertain")
                target=rpc.reject if payload is None else rpc.respond
                target.side_effect=uncertain
                with self.assertRaises(OSError):connection.reply_once(rpc,17,params,payload)
                target.side_effect=None
                self.assertFalse(connection.reply_once(rpc,17,params,payload))
                self.assertEqual(len(rpc.mock_calls),1)
                self.assertEqual(connection.keys,{("thread","turn",17)})
                self.assertFalse(connection.matches(17,{**params,"threadId":"other"}))
                self.assertFalse(connection.matches(17,{**params,"turnId":"other"}))
                self.assertTrue(ResolvedRequests().reply_once(rpc,17,params,payload))

    def test_failed_recheck_rejects_each_new_request_only_once(self):
        from workbench import Workbench,SessionController
        class Fixture:
            known_request=Workbench.known_request
            unresolved_requests=Workbench.unresolved_requests
        scope={"threadId":"thread","turnId":"turn"}
        methods=(COMMAND_APPROVAL,FILE_APPROVAL,"item/tool/requestUserInput","item/permissions/requestApproval")
        batch=[{"id":i,"method":m,"params":scope} for i,m in enumerate(methods)]
        owner=Fixture();owner.thread_id="thread";owner.session=SessionController()
        owner.session.select("thread")
        owner.resolved_requests=ResolvedRequests()
        owner.rpc=Mock();owner.log=Mock()
        owner.approvals={11:scope};owner.questions={}
        owner.resolved_requests.remember({**scope,"requestId":12})
        for attempt in range(2):
            from execution_flow import ExecutionFlow, Phase
            owner.session.flow=ExecutionFlow(Phase.RESUME,"thread",1,500)
            for event in batch*2+[dict(batch[0],id=11),dict(batch[0],id=12)]:
                owner.session.flow.collect(event)
            Workbench.reject_deferred_requests(owner)
            self.assertFalse(owner.session.flow.events or owner.session.flow.open)
            self.assertEqual(owner.session.evidence.requests,{"turn"})
            self.assertEqual(list(owner.unresolved_requests(batch)),[])
            for msg in batch:Workbench.handle_server_request(owner,msg)
        self.assertEqual(owner.rpc.mock_calls,[call.reject(i) for i in range(len(batch))])
        self.assertEqual(owner.approvals,{11:scope})

    def test_request_resolution_scope(self):
        scope={"threadId":"first","turnId":"turn"}
        connection=ResolvedRequests()
        connection.remember({**scope,"requestId":0})
        self.assertTrue(connection.matches(0,scope))
        self.assertFalse(connection.matches("0",scope))
        self.assertFalse(connection.matches(0,{**scope,"threadId":"second"}))
        self.assertFalse(connection.matches(0,{**scope,"turnId":"other"}))
        connection.remember({"threadId":"first","requestId":"server-id"})
        self.assertTrue(connection.matches("server-id",scope))
        self.assertFalse(connection.matches("server-id",{**scope,"threadId":"second"}))
        request={"method":COMMAND_APPROVAL,"id":13,"params":scope}
        for other in ({"threadId":"second","turnId":"turn"},{**scope,"turnId":"other"},{"threadId":"second"},{}):
            event={"method":"serverRequest/resolved","params":{**other,"requestId":13}}
            self.assertEqual(list(unresolved_events([request,event])),[request,event])

    def test_resume_policy_fail_closed(self):
        base={"sandbox":{"type":"workspaceWrite","networkAccess":False,"writableRoots":["/tmp/fixture"]},"approvalPolicy":"on-request","approvalsReviewer":"user"}
        self.assertEqual(verified_resume_policy(base,"/tmp/fixture"),("workspace-write","on-request"))
        for bad in ({},{**base,"sandbox":{**base["sandbox"],"networkAccess":True}},
                    {**base,"sandbox":{**base["sandbox"],"writableRoots":["/tmp"]}},
                    {**base,"approvalsReviewer":"other"}):
            self.assertEqual(verified_resume_policy(bad,"/tmp/fixture"),("unknown","never"))

if __name__=="__main__":unittest.main()
