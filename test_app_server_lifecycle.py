"""Opt-in protocol test against installed Codex using only an isolated loopback provider."""
import json
import os
from pathlib import Path
import queue
import subprocess
import tempfile
import threading
import time
import uuid
import zlib
import struct
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from backend import locate_codex
from release_info import VERSION
from rpc_protocol import HistoryOverflow
from session_controller import SessionController,archived_resume_error


def main():
    executable=locate_codex()
    if not executable:
        raise RuntimeError("Installed Codex CLI required")
    with tempfile.TemporaryDirectory(prefix="workbench-protocol-") as directory:
        root=Path(directory)
        home=root/"home";home.mkdir()
        codex_home=root/"codex";codex_home.mkdir()
        project=root/"project";project.mkdir()
        release=threading.Event()
        entered=threading.Event()
        images_seen=threading.Event()
        skill_seen=threading.Event()
        parallel_seen={marker:threading.Event() for marker in (b"WB_PARALLEL_A",b"WB_PARALLEL_B")}
        skill_file=home/".agents/skills/workbench-fixture/SKILL.md"
        skill_file.parent.mkdir(parents=True)
        skill_file.write_text("---\nname: workbench-fixture\ndescription: Isolated protocol fixture.\n---\nWB_FIXTURE_INSTRUCTION_MARKER_040\n")
        mcp_fixture=root/"fixture_mcp.py"
        mcp_fixture.write_text('''import json,sys
for line in sys.stdin:
    message=json.loads(line)
    if "id" not in message:continue
    method=message.get("method")
    if method=="initialize":
        result={"protocolVersion":message["params"]["protocolVersion"],"capabilities":{"tools":{},"resources":{}},"serverInfo":{"name":"fixture","version":"1"}}
    elif method=="tools/list":result={"tools":[{"name":"fixture_tool","description":"Offline fixture","inputSchema":{"type":"object","properties":{}}}]}
    elif method=="resources/list":result={"resources":[{"uri":"fixture://local/resource","name":"Fixture resource"}]}
    elif method=="resources/templates/list":result={"resourceTemplates":[]}
    elif method=="prompts/list":result={"prompts":[]}
    else:result={}
    print(json.dumps({"jsonrpc":"2.0","id":message["id"],"result":result}),flush=True)
''')
        # Valid synthetic PNG; never read any personal images or files.
        def chunk(kind,data):return struct.pack(">I",len(data))+kind+data+struct.pack(">I",zlib.crc32(kind+data)&0xffffffff)
        image=project/"fixture.png"
        image.write_bytes(b"\x89PNG\r\n\x1a\n"+chunk(b"IHDR",struct.pack(">IIBBBBB",64,64,8,2,0,0,0))+
                          chunk(b"IDAT",zlib.compress((b"\x00"+b"\x10\x20\x30"*64)*64))+chunk(b"IEND",b""))
        class Provider(BaseHTTPRequestHandler):
            def do_POST(self):
                body=self.rfile.read(int(self.headers.get("Content-Length","0")))
                if b"input_image" in body:images_seen.set()
                if b"WB_FIXTURE_INSTRUCTION_MARKER_040" in body:skill_seen.set()
                for marker,event in parallel_seen.items():
                    if marker in body:event.set()
                entered.set()
                # Hold the local request long enough to resume the active thread.
                release.wait(25)
                try:self.send_error(503,"Offline test provider")
                except (OSError,BrokenPipeError):pass
            def log_message(self,*_):pass
        server=ThreadingHTTPServer(("127.0.0.1",0),Provider)
        server.daemon_threads=True
        threading.Thread(target=server.serve_forever,daemon=True).start()
        port=server.server_address[1]
        config=f'''model = "fixture-model"
model_provider = "fixture"
approval_policy = "never"
sandbox_mode = "read-only"
[model_providers.fixture]
name = "Offline fixture"
base_url = "http://127.0.0.1:{port}/v1"
wire_api = "responses"
requires_openai_auth = false
request_max_retries = 0
stream_max_retries = 0
'''
        (codex_home/"config.toml").write_text(config)
        env={k:v for k,v in os.environ.items() if not any(word in k.upper() for word in ("API_KEY","ACCESS_TOKEN","AUTH_TOKEN","CODEX_HOME","CHATGPT"))}
        env.update({"HOME":str(home),"CODEX_HOME":str(codex_home),
                    "XDG_CONFIG_HOME":str(root/"config"),"XDG_DATA_HOME":str(root/"data"),
                    "XDG_CACHE_HOME":str(root/"cache"),"NO_PROXY":"127.0.0.1,localhost",
                    "no_proxy":"127.0.0.1,localhost",
                    "HTTP_PROXY":"http://127.0.0.1:9","HTTPS_PROXY":"http://127.0.0.1:9",
                    "ALL_PROXY":"http://127.0.0.1:9","http_proxy":"http://127.0.0.1:9",
                    "https_proxy":"http://127.0.0.1:9","all_proxy":"http://127.0.0.1:9"})
        messages=queue.Queue()
        with (root/"stderr").open("w+") as stderr:
            from backend import Rpc
            rpc=Rpc(executable,messages.put,lambda:None,project,env=env,stderr=stderr)
            counter=0
            notifications=[]
            def send(msg):
                rpc.send(msg)
            def request(method,params):
                nonlocal counter
                counter+=1;ident=counter
                send({"id":ident,"method":method,"params":params})
                deadline=time.monotonic()+15
                while time.monotonic()<deadline:
                    message=messages.get(timeout=max(.1,deadline-time.monotonic()))
                    if message.get("id")==ident and "method" not in message:
                        if isinstance(message.get("error"),HistoryOverflow):raise OverflowError()
                        if "error" in message:raise RuntimeError(method+": "+str(message["error"].get("message")))
                        return message["result"]
                    notifications.append(message)
                raise TimeoutError(method)
            try:
                request("initialize",{"clientInfo":{"name":"workbench_offline_test","version":"0.8.0"},"capabilities":{"experimentalApi":True,"requestAttestation":False}})
                send({"method":"initialized","params":{}})
                probe=request("thread/list",{"cwd":str(project),"limit":1,"archived":False})
                assert isinstance(probe.get("data"),list) and len(probe["data"])<=1
                print("PASS installed app-server read-only scoped diagnostics probe",flush=True)
                from integrations_model import config_view,write_params,skills_view,runtime_servers
                def view():
                    return config_view(request("config/read",{"cwd":str(project),"includeLayers":True}))
                def mutate(method,params):
                    response=request(method,params)
                    assert response["status"]=="ok" and response["filePath"]==str(codex_home/"config.toml")
                    return response
                initial=view()
                method,params=write_params(initial,"workbench-fixture",{"enabled":False,"command":"/usr/bin/python3","args":[str(mcp_fixture)],"env_vars":[]},add=True)
                mutate(method,params)
                updated=view();cfg=next(s for s in updated.servers if s.name=="workbench-fixture")
                assert cfg.editable and not cfg.enabled and updated.version!=initial.version
                # Old configuration version must not overwrite the new entry.
                stale_method,stale_params=write_params(initial,"other-fixture",{"enabled":False,"command":"/bin/true"},add=True)
                try:request(stale_method,stale_params)
                except RuntimeError:pass
                else:raise AssertionError("Stale configuration version was accepted")
                mutate(*write_params(updated,cfg.name,{"enabled":True}))
                assert next(s for s in view().servers if s.name==cfg.name).enabled
                request("config/mcpServer/reload",{})
                inventory=request("mcpServerStatus/list",{"serverName":cfg.name,"detail":"full","limit":10})
                registration=next(r for r in runtime_servers(inventory["data"]) if r.name==cfg.name)
                assert any(name=="fixture_tool" for name,_ in registration.tools),"Installed app-server did not discover local fixture tool"
                print("PASS installed app-server version-checked MCP add/enable/reload and local tool inventory",flush=True)
                mutate(*write_params(view(),cfg.name,{"enabled":False}))
                mutate(*write_params(view(),cfg.name,remove=True))
                assert cfg.name not in {s.name for s in view().servers}
                request("config/mcpServer/reload",{})
                print("PASS installed app-server disable/remove isolated MCP configuration",flush=True)
                def catalog():
                    return skills_view(request("skills/list",{"cwds":[str(project)],"forceReload":True}),project)[0]
                skill=next(s for s in catalog() if s.ref.path==str(skill_file))
                assert skill.enabled
                assert request("skills/config/write",{"path":str(skill_file),"enabled":False})["effectiveEnabled"] is False
                assert not next(s for s in catalog() if s.ref.path==str(skill_file)).enabled
                assert request("skills/config/write",{"path":str(skill_file),"enabled":True})["effectiveEnabled"] is True
                assert next(s for s in catalog() if s.ref.path==str(skill_file)).enabled
                print("PASS installed app-server workspace skill discovery and exact-path enable/disable",flush=True)
                start=request("thread/start",{"cwd":str(project),"sandbox":"read-only","approvalPolicy":"never","model":"fixture-model"})
                ident=start["thread"]["id"]
                turn=request("turn/start",{"threadId":ident,"input":[{"type":"text","text":"Offline fixture; no tools."}],
                      "approvalPolicy":"never","approvalsReviewer":"user","sandboxPolicy":{"type":"readOnly","networkAccess":False},"cwd":str(project)})["turn"]
                if not entered.wait(6):raise RuntimeError("Local fixture provider did not receive the request")
                resume=request("thread/resume",{"threadId":ident,"excludeTurns":True})
                resumed=resume["thread"]
                assert resumed["turns"]==[],"Metadata-only resume unexpectedly loaded all history"
                from permission_policy import verified_resume_policy
                assert verified_resume_policy(resume,project)==("read-only","never"), "Foreground resume policy not verified"
                controller=SessionController();controller.hydrate(resumed)
                if controller.turn_id is None and controller.active_hint:
                    listed=request("thread/turns/list",{"threadId":ident,"limit":10,"sortDirection":"desc","itemsView":"notLoaded"})
                    from agent_pool_model import reconcile_agent
                    from execution_evidence import validated_page
                    turns,cursor,_=validated_page(listed,ident,10)
                    state,current=reconcile_agent(resumed["status"]["type"],turns,cursor,[],0,None)
                    assert state=="active" and not controller.execution.can_stop
                    controller.hydrate({**resumed,"turns":[current]})
                assert controller.busy and controller.turn_id==turn["id"], "Active resume failed"
                assert controller.execution.can_stop and not controller.execution.can_interact
                assert controller.activity_incomplete
                print("PASS installed app-server active resume and exact turn identity",flush=True)
                from session_history import request_turn_page
                reads=[];pages=[];failures=[]
                def history_request(method,params,done,failed):
                    reads.append(method)
                    try:result=request(method,params)
                    except OverflowError:failed("oversized");return
                    done(result)
                request_turn_page(history_request,{"threadId":ident,"itemsView":"full","limit":12,"sortDirection":"desc"},
                                  lambda:True,pages.append,failures.append)
                assert not failures and reads==["thread/turns/list","thread/items/list","thread/turns/list"],(failures,reads)
                latest=pages[0]["data"][0]
                assert latest["id"]==turn["id"] and latest["status"]=="inProgress"
                assert any(item["type"]=="userMessage" for item in latest["items"])
                controller.hydrate({**resumed,"turns":[latest]})
                assert not controller.activity_incomplete and controller.execution.can_stop
                print("PASS D09 installed CLI metadata stays Stop-only until verified activity",flush=True)
                print("PASS installed app-server turn headers, scoped item page and active identity revalidation",flush=True)
                policy=verified_resume_policy(resume,project)
                controller.verify_policy(policy)
                assert controller.bound_policy==(turn["id"],policy) and controller.execution.can_interact
                controller.verify_policy(verified_resume_policy({**resume,"approvalPolicy":"on-request"},project))
                assert controller.execution.can_stop and not controller.execution.can_interact
                controller.verify_policy(policy)
                assert controller.execution.can_interact
                print("PASS installed app-server policy binding with simulated drift and exact recovery",flush=True)
                # Steering has an exact-turn precondition and cannot create a new turn.
                try:
                    request("turn/steer",{"threadId":ident,"expectedTurnId":"not-active","input":[{"type":"text","text":"Offline stale steering","text_elements":[]}]})
                except RuntimeError:pass
                else:raise AssertionError("Stale steering was accepted")
                steered=request("turn/steer",{"threadId":ident,"expectedTurnId":turn["id"],"clientUserMessageId":"offline-steer",
                    "input":[{"type":"text","text":"Offline steering fixture; no tools.","text_elements":[]}]})
                assert steered["turnId"]==turn["id"]
                print("PASS installed app-server steering exact-turn precondition and acknowledgement",flush=True)
                request("turn/interrupt",{"threadId":ident,"turnId":controller.turn_id})
                deadline=time.monotonic()+10
                while time.monotonic()<deadline:
                    if notifications:message=notifications.pop(0)
                    else:message=messages.get(timeout=max(.1,deadline-time.monotonic()))
                    if message.get("method")=="turn/completed" and message["params"]["threadId"]==ident:
                        if controller.observe_completed(message["params"]["turn"]):break
                assert not controller.busy,"Interrupt did not reach terminal state"
                delayed_completion=message["params"]["turn"]
                print("PASS installed app-server terminal interruption",flush=True)
                resumed=request("thread/resume",{"threadId":ident,"excludeTurns":True})["thread"]
                controller.hydrate(resumed)
                assert not controller.busy,"Completed thread resumed as active"
                print("PASS installed app-server idle resume",flush=True)
                # Exercise the exact 24-item overflow in a disposable second CLI profile.
                src=next(codex_home.rglob("*"+ident+"*.jsonl"))
                rows=[json.loads(line) for line in src.read_text().splitlines()]
                final=rows.pop()
                assert final["payload"]["type"]=="turn_aborted"
                template=next(r for r in rows if r["payload"].get("type")=="item_completed")
                base=rows
                def large_conversation(turn_count,item_count,padding):
                    # Reuse only the synthetic session and lifecycle envelopes.
                    started=next(row for row in base if row["payload"].get("type")=="task_started")
                    context=next(row for row in base if row["type"]=="turn_context")
                    history=[base[0]]
                    expected=[]
                    for number in range(turn_count):
                        target=str(uuid.uuid4())
                        def add(row):
                            cloned=json.loads(json.dumps(row).replace(turn["id"],target))
                            history.append(dict(cloned,ordinal=len(history)))
                        add(started);add(context)
                        for n in range(item_count):
                            text=f"sample-{number}-{n} "+"x"*padding
                            expected.append(text)
                            item={"type":"UserMessage","id":f"message-{number}-{n}",
                                  "content":[{"type":"text","text":text,"text_elements":[]}]}
                            add(dict(template,payload=dict(template["payload"],item=item)))
                        add(final)
                    return history,expected

                budgets={"many":(13,176,0),"bytes":(12,1,2_250_000),"boundary":(1,2048,0),"over":(1,2049,0)}
                for scenario in ("concentrated","image","single",*budgets):
                    rows=base.copy()
                    if scenario in budgets:
                        rows,expected=large_conversation(*budgets[scenario])
                    elif scenario=="concentrated":
                        for n in range(22):
                            text=f"sample-{n} "+("x"*450000 if n<20 else "end")
                            item={"type":"UserMessage","id":f"turn-message-{n}","content":[{"type":"text","text":text,"text_elements":[]}]}
                            rows.append(dict(template,ordinal=len(rows),payload=dict(template["payload"],item=item)))
                    else:
                        if scenario=="image":
                            import base64
                            encoded=base64.b64encode(image.read_bytes()+bytes(7*1024*1024)).decode()
                            content=[{"type":"text","text":"Image fixture","text_elements":[]},
                                     {"type":"image","image_url":"data:image/png;base64,"+encoded}]
                        else:
                            content=[{"type":"text","text":"x"*(9*1024*1024),"text_elements":[]}]
                        item={"type":"UserMessage","id":"large-item","content":content}
                        rows.append(dict(template,ordinal=len(rows),payload=dict(template["payload"],item=item)))
                    if scenario not in budgets:rows.append(dict(final,ordinal=len(rows)))
                    probe=root/scenario;probe.mkdir()
                    path=probe/src.relative_to(codex_home);path.parent.mkdir(parents=True)
                    path.write_text("".join(json.dumps(r)+"\n" for r in rows))
                    (probe/"config.toml").write_text(config)
                    saved=rpc;old_messages=messages;messages=queue.Queue()
                    notifications_before=notifications;notifications=[]
                    rpc=Rpc(executable,messages.put,lambda:None,project,env=dict(env,CODEX_HOME=str(probe)),stderr=stderr)
                    try:
                        request("initialize",{"clientInfo":{"name":"offline","version":VERSION},"capabilities":{"experimentalApi":True}})
                        rpc.notify("initialized")
                        resume_result=request("thread/resume",{"threadId":ident,"excludeTurns":True})
                        if scenario in ("single","boundary","over"):
                            # Exercise actual app-server paging and the same lifecycle
                            # verifier used by both the composer and the Agents panel.
                            from agent_pool_model import inspect_execution_history,reconcile_agent
                            from session_history import MAX_ITEM_PAGES
                            state=resume_result["thread"]["status"]["type"]
                            assert state=="idle"
                            known=request("thread/turns/list",dict(threadId=ident,limit=1,itemsView="notLoaded"))["data"][0]
                            assert known["status"]=="interrupted"
                            known_id=known["id"]
                            pending=[];commits=[];failures=[];reads=[]
                            def classify(history):
                                return reconcile_agent(state,history.turns,history.cursor,[],0,known_id,[known_id])
                            inspect_execution_history(ident,lambda *args:pending.append(args),lambda:True,classify,
                                lambda *args:commits.append(args),lambda:failures.append("retry"),failures.append,lambda _:None)
                            while pending:history_request(*pending.pop())
                            assert not failures and len(commits)==1,(scenario,failures)
                            phase,verified,history=commits[0]
                            assert phase=="terminal" and verified["id"]==known_id and verified["status"]=="interrupted"
                            assert history.details_unavailable==(scenario!="boundary"),scenario
                            assert reads[-1]=="thread/turns/list" and reads.count("thread/turns/list")==2
                            if scenario!="single":assert reads.count("thread/items/list")==MAX_ITEM_PAGES
                            if history.details_unavailable:assert not verified["items"] and verified["itemsView"]=="notLoaded"
                            else:assert len(verified["items"])==2048
                            print("PASS installed CLI background recovery",scenario,"with",len(verified["items"]),"verified items",flush=True)
                            if scenario!="single":continue
                        if scenario in budgets:
                            from session_history import page_messages,MAX_ITEM_PAGES
                            params=dict(threadId=ident,itemsView="full",limit=12,sortDirection="desc")
                            loaded=[];sizes=[]
                            # Dispatch callbacks iteratively, as the desktop event loop does.
                            for _ in range(15):
                                pending=[];pages=[];failures=[];reads=[]
                                request_turn_page(lambda *args:pending.append(args),params,
                                                  lambda:True,pages.append,failures.append,transcript=True)
                                while pending:history_request(*pending.pop())
                                assert len(pages)==1 and not failures
                                assert reads.count("thread/items/list")<=MAX_ITEM_PAGES
                                page=pages[0];sizes.append(len(page["data"]))
                                loaded[:0]=[text for _,_,text in page_messages(page["data"])]
                                if not page.get("nextCursor"):break
                                params["cursor"]=page["nextCursor"]
                            assert loaded==expected and sizes==([6,7] if scenario=="many" else [6,6])
                            oldest=page["data"][-1]
                            pending=[];pages=[];reads=[]
                            request_turn_page(lambda *args:pending.append(args),dict(threadId=ident,itemsView="full",limit=1),
                                              lambda:True,pages.append,failures.append,transcript=True,
                                              detail=(oldest["id"],oldest["status"]))
                            while pending:history_request(*pending.pop())
                            assert not failures and set(reads)=={"thread/items/list"}
                            assert [text for _,_,text in page_messages(pages[0]["data"])]==expected[:budgets[scenario][1]]
                            print("PASS adaptive CLI history",scenario,len(loaded),"messages, exact retry",flush=True)
                            continue
                        if scenario=="concentrated":
                            oversized=rpc.request("thread/items/list",{"threadId":ident,"turnId":turn["id"],"limit":24,"sortDirection":"asc"})
                            while True:
                                reply=messages.get(timeout=5)
                                if reply.get("id")==oversized and "method" not in reply:break
                            assert isinstance(reply.get("error"),HistoryOverflow)
                            print("PASS oversize reply rejected and drained",flush=True)
                        pages=[];reads=[];failures=[]
                        request_turn_page(history_request,{"threadId":ident,"itemsView":"full","limit":12,"sortDirection":"desc"},
                                          lambda:True,pages.append,failures.append,transcript=True)
                        from session_history import page_messages
                        assert not failures and len(pages)==1
                        loaded=list(page_messages(pages[0]["data"]))
                        if scenario=="image":
                            assert len(loaded)==2 and "[Image attachment]" in loaded[-1][2]
                            assert "imageRef" in str(pages) and len(str(pages))<32000
                            print("PASS oversized attachment returned as a reference by the installed CLI",flush=True)
                        elif scenario=="single":
                            assert not loaded and pages[0]["omitted"]==[turn["id"]]
                            assert request("thread/turns/list",{"threadId":ident,"limit":1,"itemsView":"notLoaded"})["data"]
                            print("PASS installed CLI single 9 MiB item omitted with connection available",flush=True)
                        else:
                            assert len(loaded)==23 and len(reads)>3
                            for n,(_,_,text) in enumerate(loaded[1:]):
                                assert text==f"sample-{n} "+("x"*450000 if n<20 else "end")
                            print("PASS installed CLI loaded 23 messages in one turn including twenty 450 KB items",flush=True)
                    finally:
                        rpc.close();rpc=saved;messages=old_messages;notifications=notifications_before
                # A deliberately malformed first input must be definitively
                # rejected by the isolated app-server, without calling a provider.
                fresh=request("thread/start",{"cwd":str(project),"sandbox":"read-only","approvalPolicy":"never","model":"fixture-model"})["thread"]
                rejection=SessionController();rejection.select(fresh["id"]);rejection.mark_fresh()
                rejected_generation=rejection.begin_turn()
                try:request("turn/start",{"threadId":fresh["id"],"input":[{"type":"text","text":123}]})
                except RuntimeError:rejection.start_failed(rejected_generation,True)
                else:raise AssertionError("Malformed first prompt unexpectedly accepted")
                assert rejection.rejected_first and not rejection.busy
                rejection.disconnected();assert rejection.abandon_unsent() and rejection.replacement_required
                print("PASS installed app-server definitive first-input rejection and safe local replacement",flush=True)
                # Create two more fixture turns, without involving any real provider,
                # then exercise exact opaque continuation cursors with a page size of one.
                turn_ids=[turn["id"]]
                for number in (2,3):
                    entered.clear()
                    inputs=[{"type":"text","text":f"Offline fixture {number}; no tools."}]
                    if number==2:inputs.append({"type":"localImage","path":str(image)})
                    if number==3:inputs.append({"type":"skill","name":"workbench-fixture","path":str(skill_file)})
                    new_turn=request("turn/start",{"threadId":ident,"input":inputs,
                        "approvalPolicy":"never","sandboxPolicy":{"type":"readOnly","networkAccess":False},"cwd":str(project)})["turn"]
                    turn_ids.append(new_turn["id"])
                    assert entered.wait(6),"Local fixture request missing"
                    if number==2:
                        # Real CLI status read taken before turn/start and a later
                        # listing taken during the new turn must not unlock supervision.
                        from agent_pool_model import reconcile_agent
                        race_list=request("thread/turns/list",{"threadId":ident,"limit":10,"sortDirection":"desc","itemsView":"full"})
                        assert reconcile_agent(resumed["status"]["type"],race_list["data"],race_list.get("nextCursor"),[],0,turn["id"])[0]=="retry"
                        active_observation=request("thread/resume",{"threadId":ident,"excludeTurns":True})["thread"]
                        state,live_turn=reconcile_agent(active_observation["status"]["type"],race_list["data"],race_list.get("nextCursor"),[],0,turn["id"])
                        assert state=="active" and live_turn["id"]==new_turn["id"]
                        # Leave the historical page unopened. Only the actual
                        # launch reply may own the new foreground submission.
                        provisional=SessionController();provisional.select(ident)
                        ticket=provisional.begin_submission()
                        assert not provisional.observe_started(turn)
                        assert not provisional.observe_completed(delayed_completion)
                        assert provisional.busy and provisional.turn_id is None
                        from agent_pool_model import RecheckHistory
                        scan=RecheckHistory(ident);scan.append(race_list)
                        early={"id":801,"method":"item/commandExecution/requestApproval",
                               "params":{"threadId":ident,"turnId":turn["id"]}}
                        batch=[early,{"method":"turn/completed","params":{"threadId":ident,"turn":delayed_completion}}]
                        assert provisional.classify_launch(new_turn,batch,scan)==("verified",new_turn)
                        other={**early,"params":{"threadId":ident,"turnId":new_turn["id"]}}
                        assert provisional.classify_launch(turn,[other,batch[1]],scan)==("mixed",None)
                        provisional.evidence.history(ident,scan.turns[1:])
                        assert provisional.acknowledge_submission(ticket,new_turn,batch)
                        assert provisional.observe_started(new_turn) and provisional.execution.can_interact
                        print("PASS real CLI launch reply after an unseen historical start and completion",flush=True)
                        # Check both possible directions of an unfamiliar request
                        # using the same actual CLI history and turn identities.
                        for owned,unfamiliar,expected in ((live_turn,turn,"verified"),(turn,live_turn,"mixed")):
                            held=SessionController();held.select(ident)
                            generation=held.begin_submission()
                            assert held.acknowledge_submission(generation,owned)
                            assert held.observe_started(owned)
                            assert held.observe_identity(unfamiliar["id"],request=True)
                            assert held.provisional_turn==owned["id"] and not held.execution.can_stop
                            assert held.busy and not held.execution.can_interact and not held.excluded_turns
                            assert held.assignment_status(owned["id"],scan,held.pending_turns)==expected
                        print("PASS post-ack request verification against older and newer real CLI turns",flush=True)
                        # A remembered ID must stay inert across an unsuccessful
                        # history request, including delivery of its late completion.
                        stale=SessionController();stale.select(ident);stale.begin_turn()
                        assert stale.observe_started(turn)
                        stale.disconnected();stale.begin_operation("reconcile",ident)
                        stale.suspend_execution();stale.end_operation()
                        assert not stale.execution.can_stop and not stale.observe_completed(delayed_completion)
                        assert stale.busy and not stale.can_checkpoint(delayed_completion,assigned=True)
                        assert reconcile_agent("active",race_list["data"],race_list.get("nextCursor"),[],0,None)==("active",live_turn)
                        try:request("turn/interrupt",{"threadId":ident,"turnId":turn["id"]})
                        except RuntimeError as exc:assert str(exc).startswith("turn/interrupt:")
                        else:raise AssertionError("CLI accepted an interrupt for a previous turn")
                        still_live=request("thread/turns/list",{"threadId":ident,"limit":1,"sortDirection":"desc","itemsView":"notLoaded"})
                        assert still_live["data"][0]["id"]==new_turn["id"] and still_live["data"][0]["status"]=="inProgress"
                        print("PASS stale Stop and late completion withheld while the CLI runs a new turn",flush=True)
                        print("PASS CLI history separates older requests from a newer live turn after interrupt rejection",flush=True)
                        # Load the real interrupted ID from a separate CLI page,
                        # then replay its original delayed completion before B binds.
                        from execution_evidence import validated_page
                        saved,_,_=validated_page(race_list,ident,10)
                        paged=SessionController();paged.hydrate(resumed)
                        assert paged.remember_page(ident,saved) and turn["id"] in paged.finished
                        paged.begin_turn()
                        assert not paged.observe_completed(delayed_completion)
                        assert paged.busy and not paged.execution.can_stop
                        buffered={"id":850,"method":"item/commandExecution/requestApproval",
                                  "params":{"threadId":ident,"turnId":turn["id"]}}
                        assert reconcile_agent("active",saved,race_list.get("nextCursor"),[buffered],0,None)==("active",live_turn)
                        assert paged.observe_started(live_turn) and paged.execution.can_interact
                        assert not paged.observe_identity(turn["id"],request=True)
                        assert paged.execution.turn_id==new_turn["id"]
                        print("PASS real CLI paginated retirement and delayed completion with a synthetic stale approval",flush=True)
                        # Real execution identities, deliberately injected requests.
                        from session_controller import execution_identity
                        from agent_pool_model import terminal_conflict
                        for method in ("item/commandExecution/requestApproval","item/tool/requestUserInput"):
                            foreground=SessionController();foreground.select(ident);foreground.begin_turn()
                            foreground.observe_started({"id":turn["id"],"status":"inProgress"})
                            event={"id":900,"method":method,"params":{"threadId":ident,"turnId":new_turn["id"]}}
                            assert foreground.observe_identity(execution_identity(event),request=True)
                            assert not foreground.observe_completed(delayed_completion)
                            assert foreground.busy and foreground.pending_turns=={new_turn["id"]}
                        assert not terminal_conflict(race_list["data"],[],delayed_completion)
                        assert terminal_conflict([dict(live_turn,id=turn["id"])],[],delayed_completion)
                        print("PASS real CLI identities with synthetic early requests and contradictory history",flush=True)
                        for before_id in (True,False):
                            foreground=SessionController();foreground.select(ident);foreground.begin_turn()
                            assert foreground.observe_started({"id":turn["id"],"status":"inProgress"})
                            if before_id:
                                foreground.observe_runtime(resumed["status"]["type"])
                                foreground.observe_runtime(active_observation["status"]["type"])
                            else:foreground.observe_started(live_turn)
                            assert not foreground.observe_completed(delayed_completion)
                            assert foreground.busy and foreground.phase=="uncertain" and not foreground.turn_id
                            foreground.confirm_runtime(race_list["data"])
                            foreground.hydrate({**active_observation,"turns":[live_turn]})
                            assert foreground.busy and foreground.turn_id==new_turn["id"]
                            assert not foreground.observe_completed(delayed_completion)
                        print("PASS foreground retains lock across reordered real events before and after the new turn ID",flush=True)
                        # Replay a real earlier terminal notification while the
                        # installed runtime demonstrably executes the newer turn.
                        from agent_pool_model import AgentJob
                        job=AgentJob({"thread":ident,"turn":turn["id"],"assignment_turn":turn["id"],
                                      "cwd":str(project),"status":"unverified","submission":"attempted",
                                      "pending_turns":[new_turn["id"]],"untracked_turn":True})
                        assert job.completed(delayed_completion)
                        assert job.active and job.needs_recheck and job.data["pending_turns"]==[new_turn["id"]]
                        assert not job.assignment_verified
                        verified=request("thread/turns/list",{"threadId":ident,"limit":10,"sortDirection":"desc","itemsView":"full"})
                        assert any(t["id"]==new_turn["id"] and t["status"]=="inProgress" for t in verified["data"])
                        print("PASS installed app-server delayed real terminal event preserves newer active identity and lock",flush=True)
                        # Real idle/active observations before the newer identity
                        # is delivered: the same delayed old completion is unsafe.
                        edge=AgentJob({"thread":ident,"turn":turn["id"],"assignment_turn":turn["id"],
                                       "cwd":str(project),"status":"running","submission":"attempted",
                                       "runtime_status":"active"})
                        edge.live=edge.policy_verified=True
                        edge.observe_runtime(resumed["status"]["type"])
                        edge.observe_runtime(active_observation["status"]["type"])
                        assert edge.completed(delayed_completion)
                        assert edge.active and edge.unresolved and edge.data["unbound_activity"]
                        assert not edge.data.get("pending_turns") and not edge.assignment_verified
                        print("PASS installed app-server real idle-to-active observation preserves lock before the new turn ID",flush=True)
                        assert images_seen.is_set(),"Native image not observed by offline provider"
                        print("PASS installed app-server native image input to isolated provider",flush=True)
                    if number==3:
                        assert skill_seen.is_set(),"Native skill instructions not observed by offline provider"
                        print("PASS installed app-server native skill input to isolated provider",flush=True)
                    request("turn/interrupt",{"threadId":ident,"turnId":new_turn["id"]})
                    deadline=time.monotonic()+10
                    while time.monotonic()<deadline:
                        message=notifications.pop(0) if notifications else messages.get(timeout=max(.1,deadline-time.monotonic()))
                        params=message.get("params") or {}
                        if message.get("method")=="turn/completed" and params.get("turn",{}).get("id")==new_turn["id"]:break
                    else:raise AssertionError("Fixture turn did not complete")
                    if number==2:
                        race_list=request("thread/turns/list",{"threadId":ident,"limit":10,"sortDirection":"desc","itemsView":"full"})
                        assert reconcile_agent(active_observation["status"]["type"],race_list["data"],race_list.get("nextCursor"),[],0,new_turn["id"])[0]=="retry"
                        idle_observation=request("thread/resume",{"threadId":ident,"excludeTurns":True})["thread"]
                        state,ended_turn=reconcile_agent(idle_observation["status"]["type"],race_list["data"],race_list.get("nextCursor"),[],0,new_turn["id"])
                        assert state=="terminal" and ended_turn["id"]==new_turn["id"]
                        print("PASS installed app-server real idle-to-active and active-to-terminal Recheck observations",flush=True)
                resume=request("thread/resume",{"threadId":ident,"excludeTurns":True})
                assert resume["thread"]["turns"]==[]
                cursor=resume.get("turnsBackwardsCursor")
                from session_history import page_messages
                ids=[];prompts=[];cursors=set()
                while True:
                    params={"threadId":ident,"limit":1,"sortDirection":"desc","itemsView":"full"}
                    if cursor:params["cursor"]=cursor
                    response=request("thread/turns/list",params)
                    assert len(response["data"])<=1
                    ids.extend(t["id"] for t in response["data"])
                    prompts.extend(text for _,who,text in page_messages(response["data"]) if who=="You")
                    cursor=response.get("nextCursor")
                    if not cursor:break
                    assert cursor not in cursors,"Repeated cursor"
                    cursors.add(cursor)
                    assert len(cursors)<=6
                assert ids==list(reversed(turn_ids)), (ids,turn_ids)
                assert 3<=len(prompts)<=4 and "fixture 3" in prompts[0] and "fixture 2" in prompts[1]
                print("PASS installed app-server metadata-only resume and three distinct paged turns",flush=True)
                # Exercise the real archive/restore API on the isolated thread.
                request("thread/archive",{"threadId":ident})
                for attempt in range(5):
                    archived=request("thread/list",{"cwd":str(project),"archived":True,"limit":50,"sourceKinds":["cli","vscode","appServer"]})
                    if any(t["id"]==ident for t in archived["data"]):break
                    time.sleep(.1)
                else:raise AssertionError("Archived fixture not listed: "+str([(t.get("id"),t.get("source")) for t in archived["data"]]))
                try:
                    request("thread/resume",{"threadId":ident,"excludeTurns":True})
                except RuntimeError as exc:
                    assert archived_resume_error(exc,ident),str(exc)
                else:raise AssertionError("Archived conversation unexpectedly resumed")
                unarchived=request("thread/unarchive",{"threadId":ident})["thread"]
                assert unarchived["id"]==ident and Path(unarchived["cwd"]).resolve()==project.resolve()
                restored=request("thread/resume",{"threadId":ident,"excludeTurns":True})
                assert restored["thread"]["id"]==ident and restored["thread"]["status"]["type"]=="idle"
                copied=request("thread/start",{"cwd":str(project),"sandbox":"read-only","approvalPolicy":"never","approvalsReviewer":"user","model":"fixture-model"})
                assert copied["thread"]["id"]!=ident and copied["thread"]["status"]["type"]=="idle"
                assert copied["approvalsReviewer"]=="user" and verified_resume_policy(copied,project)==("read-only","never")
                print("PASS installed app-server archive/restore and distinct read-only draft destination policy",flush=True)
                # Extend the actual saved history to the review's precise
                # boundary: original interrupted turn with 11/12/13 newer turns.
                from agent_pool_model import RecheckHistory,RECHECK_PAGE_SIZE
                original=turn_ids[0]
                for number in range(4,15):
                    entered.clear()
                    later=request("turn/start",{"threadId":ident,"cwd":str(project),
                        "input":[{"type":"text","text":f"Offline history boundary fixture {number}; no tools."}],
                        "approvalPolicy":"never","sandboxPolicy":{"type":"readOnly","networkAccess":False}})["turn"]
                    assert entered.wait(6),"Local history fixture request missing"
                    request("turn/interrupt",{"threadId":ident,"turnId":later["id"]})
                    deadline=time.monotonic()+10
                    while time.monotonic()<deadline:
                        ev=notifications.pop(0) if notifications else messages.get(timeout=max(.1,deadline-time.monotonic()))
                        if ev.get("method")=="turn/completed" and ev.get("params",{}).get("turn",{}).get("id")==later["id"]:break
                    else:raise AssertionError("History fixture turn did not stop")
                    if number<12:continue
                    runtime=request("thread/resume",{"threadId":ident,"excludeTurns":True})["thread"]["status"]["type"]
                    assert runtime=="idle"
                    params={"threadId":ident,"limit":RECHECK_PAGE_SIZE,"sortDirection":"desc","itemsView":"full"}
                    history=RecheckHistory();history.append(request("thread/turns/list",params))
                    classify=lambda:reconcile_agent(runtime,history.turns,history.cursor,[],0,original,[original])
                    state,found=classify()
                    if number>=13:
                        assert state=="scan" and history.cursor
                        history.append(request("thread/turns/list",{**params,"itemsView":"notLoaded","cursor":history.cursor}))
                        assert history.verify_head(request("thread/turns/list",params))
                        state,found=classify()
                        assert history.pages==2
                    else:assert history.pages==1
                    assert state=="terminal" and found["id"]==original and found["status"]=="interrupted",(number,state,found)
                    print(f"PASS installed app-server reconciliation of original turn with {number-1} newer turns ({history.pages} page(s))",flush=True)

                    # Run the foreground capture reader on these same real cursors.
                    # A scanned older turn may settle lifecycle state, but only
                    # the exact head can supply activity for a pending handover.
                    from agent_pool_model import inspect_execution_history
                    checked=[];reads.clear()
                    def inspect(page):
                        return reconcile_agent(runtime,page.turns,page.cursor,[],0,original,{original})
                    def unexpected(*args):
                        raise AssertionError(("Unexpected checkpoint verification result",args))
                    inspect_execution_history(ident,history_request,lambda:True,inspect,
                        lambda state,row,page:checked.append((state,row["id"],page.pages)),unexpected,
                        unexpected,lambda _:None,capture_scope={original:"interrupted"})
                    assert checked==[("terminal",original,history.pages)],checked
                    assert reads==["thread/turns/list"]*(3 if number>=13 else 1),reads
                    print(f"PASS D11 installed CLI {number-1} newer turns · zero unrelated detail reads",flush=True)


                # Native review uses a distinct verified read-only session and the supplied thread.
                fresh=request("thread/start",{"cwd":str(project),"sandbox":"read-only","approvalPolicy":"never","model":"fixture-model"})
                review_id=fresh["thread"]["id"]
                assert review_id!=ident and fresh["thread"]["cwd"]==str(project)
                assert fresh["sandbox"]=={"type":"readOnly","networkAccess":False}, fresh["sandbox"]
                assert fresh["approvalPolicy"]=="never" and fresh["thread"]["status"]["type"]=="idle", fresh["thread"]["status"]
                entered.clear()
                review=request("review/start",{"threadId":review_id,"target":{"type":"custom","instructions":"Review isolated fixture only; do not modify files."},"delivery":"inline"})
                assert review["reviewThreadId"]==review_id and review["turn"]["id"]
                assert entered.wait(6),"Native review did not reach offline provider"
                active=request("thread/turns/list",{"threadId":review_id,"limit":10,"sortDirection":"desc","itemsView":"full"})
                actual=[t for t in active["data"] if t["status"]=="inProgress"]
                assert len(actual)==1, actual
                assert any(m.get("method")=="turn/started" and m.get("params",{}).get("threadId")==review_id and m["params"]["turn"]["id"]==actual[0]["id"] for m in notifications)
                request("turn/interrupt",{"threadId":review_id,"turnId":actual[0]["id"]})
                deadline=time.monotonic()+10
                exit_review_seen=False
                while time.monotonic()<deadline:
                    message=notifications.pop(0) if notifications else messages.get(timeout=max(.1,deadline-time.monotonic()))
                    params=message.get("params") or {}
                    if message.get("method")=="item/completed" and params.get("threadId")==review_id and params.get("item",{}).get("type")=="exitedReviewMode":
                        assert params["turnId"]==review["turn"]["id"] or params["turnId"]==actual[0]["id"]
                        assert isinstance(params["item"].get("review"),str)
                        exit_review_seen=True
                    if message.get("method")=="turn/completed" and params.get("threadId")==review_id and params.get("turn",{}).get("id") in (actual[0]["id"],review["turn"]["id"]):break
                else:raise AssertionError("Native review did not reach terminal state")
                assert exit_review_seen,"No explicit native review exit item observed"
                print("PASS installed app-server isolated read-only native review, event/active identity correlation and exact-turn interruption",flush=True)
                # Two distinct registered Git worktrees, two independently active real app-server turns.
                from worktree_model import create,create_plan
                from agent_pool_model import new_agent,verify_thread
                from permission_policy import turn_permissions
                def git(*args):
                    return subprocess.check_output(["git","-C",str(project),*args],stderr=subprocess.DEVNULL,text=True)
                git("init","-b","main");git("config","user.name","Fixture");git("config","user.email","fixture@example.invalid")
                git("add","fixture.png");git("commit","-m","fixture")
                pairs=[]
                for marker,branch,mode in ((b"WB_PARALLEL_A","parallel-a","workspace-write"),(b"WB_PARALLEL_B","parallel-b","read-only")):
                    worktree=create(project,create_plan(project,root/branch,branch))
                    data=new_agent(branch,"Implementer",str(project),worktree,mode,"never")
                    fresh=request("thread/start",{"cwd":worktree.path,"sandbox":mode,"approvalPolicy":"never","approvalsReviewer":"user","model":"fixture-model"})
                    thread_id=verify_thread(fresh,data,[i for i,_ in pairs])
                    params={"threadId":thread_id,"cwd":worktree.path,"input":[{"type":"text","text":marker.decode()+" isolated fixture; no tools."}],"approvalsReviewer":"user"}
                    params.update(turn_permissions(mode,"never",worktree.path))
                    turn_id=request("turn/start",params)["turn"]["id"]
                    assert parallel_seen[marker].wait(6),"Parallel fixture provider not reached"
                    pairs.append((thread_id,turn_id))
                assert len({t for t,_ in pairs})==2
                for thread_id,turn_id in pairs:
                    live=request("thread/turns/list",{"threadId":thread_id,"limit":4,"sortDirection":"desc","itemsView":"notLoaded"})
                    assert any(t["id"]==turn_id and t["status"]=="inProgress" for t in live["data"])
                for index,(thread_id,turn_id) in enumerate(pairs):
                    request("turn/interrupt",{"threadId":thread_id,"turnId":turn_id})
                    deadline=time.monotonic()+10
                    while time.monotonic()<deadline:
                        message=notifications.pop(0) if notifications else messages.get(timeout=max(.1,deadline-time.monotonic()))
                        p=message.get("params") or {}
                        if message.get("method")=="turn/completed" and p.get("threadId")==thread_id and p.get("turn",{}).get("id")==turn_id:break
                    else:raise AssertionError("Parallel fixture turn did not terminate")
                    if index==0:
                        other,other_turn=pairs[1]
                        live=request("thread/turns/list",{"threadId":other,"limit":4,"sortDirection":"desc","itemsView":"notLoaded"})
                        assert any(t["id"]==other_turn and t["status"]=="inProgress" for t in live["data"])
                print("PASS installed app-server simultaneous independent worktree sessions, explicit user approval reviewer and isolated interruption",flush=True)
            finally:
                release.set()
                rpc.close()
                server.shutdown();server.server_close()

if __name__=="__main__":
    main()
