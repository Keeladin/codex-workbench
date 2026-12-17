"""Opt-in protocol test against installed Codex using only an isolated loopback provider."""
import json
import os
from pathlib import Path
import queue
import subprocess
import tempfile
import threading
import time
import zlib
import struct
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from backend import locate_codex
from session_controller import SessionController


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
        # Valid synthetic PNG; never read any personal images or files.
        def chunk(kind,data):return struct.pack(">I",len(data))+kind+data+struct.pack(">I",zlib.crc32(kind+data)&0xffffffff)
        image=project/"fixture.png"
        image.write_bytes(b"\x89PNG\r\n\x1a\n"+chunk(b"IHDR",struct.pack(">IIBBBBB",64,64,8,2,0,0,0))+
                          chunk(b"IDAT",zlib.compress((b"\x00"+b"\x10\x20\x30"*64)*64))+chunk(b"IEND",b""))
        class Provider(BaseHTTPRequestHandler):
            def do_POST(self):
                body=self.rfile.read(int(self.headers.get("Content-Length","0")))
                if b"input_image" in body:images_seen.set()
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
            proc=subprocess.Popen([executable,"app-server"],cwd=project,env=env,
                stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=stderr,text=True,bufsize=1)
            def read():
                for line in proc.stdout:
                    try:messages.put(json.loads(line))
                    except ValueError:pass
            threading.Thread(target=read,daemon=True).start()
            counter=0
            notifications=[]
            def send(msg):
                proc.stdin.write(json.dumps(msg)+"\n");proc.stdin.flush()
            def request(method,params):
                nonlocal counter
                counter+=1;ident=counter
                send({"id":ident,"method":method,"params":params})
                deadline=time.monotonic()+15
                while time.monotonic()<deadline:
                    message=messages.get(timeout=max(.1,deadline-time.monotonic()))
                    if message.get("id")==ident and "method" not in message:
                        if "error" in message:raise RuntimeError(method+": "+str(message["error"].get("message")))
                        return message["result"]
                    notifications.append(message)
                raise TimeoutError(method)
            try:
                request("initialize",{"clientInfo":{"name":"workbench_offline_test","version":"0.3.0"},"capabilities":{"experimentalApi":True,"requestAttestation":False}})
                send({"method":"initialized","params":{}})
                start=request("thread/start",{"cwd":str(project),"sandbox":"read-only","approvalPolicy":"never","model":"fixture-model"})
                ident=start["thread"]["id"]
                turn=request("turn/start",{"threadId":ident,"input":[{"type":"text","text":"Offline fixture; no tools."}],
                      "approvalPolicy":"never","sandboxPolicy":{"type":"readOnly","networkAccess":False},"cwd":str(project)})["turn"]
                if not entered.wait(6):raise RuntimeError("Local fixture provider did not receive the request")
                resume=request("thread/resume",{"threadId":ident,"excludeTurns":True})
                resumed=resume["thread"]
                assert resumed["turns"]==[],"Metadata-only resume unexpectedly loaded all history"
                controller=SessionController();controller.hydrate(resumed)
                if controller.turn_id is None and controller.active_hint:
                    listed=request("thread/turns/list",{"threadId":ident,"limit":10,"sortDirection":"desc","itemsView":"notLoaded"})
                    active=[t for t in listed["data"] if t["status"]=="inProgress"]
                    if len(active)==1:controller.observe_started(active[0])
                assert controller.busy and controller.turn_id==turn["id"], "Active resume failed"
                print("PASS installed app-server active resume and exact turn identity",flush=True)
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
                print("PASS installed app-server terminal interruption",flush=True)
                resumed=request("thread/resume",{"threadId":ident,"excludeTurns":True})["thread"]
                controller.hydrate(resumed)
                assert not controller.busy,"Completed thread resumed as active"
                print("PASS installed app-server idle resume",flush=True)
                # Create two more fixture turns, without involving any real provider,
                # then exercise exact opaque continuation cursors with a page size of one.
                turn_ids=[turn["id"]]
                for number in (2,3):
                    entered.clear()
                    inputs=[{"type":"text","text":f"Offline fixture {number}; no tools."}]
                    if number==2:inputs.append({"type":"localImage","path":str(image)})
                    new_turn=request("turn/start",{"threadId":ident,"input":inputs,
                        "approvalPolicy":"never","sandboxPolicy":{"type":"readOnly","networkAccess":False},"cwd":str(project)})["turn"]
                    turn_ids.append(new_turn["id"])
                    assert entered.wait(6),"Local fixture request missing"
                    if number==2:
                        assert images_seen.is_set(),"Native image not observed by offline provider"
                        print("PASS installed app-server native image input to isolated provider",flush=True)
                    request("turn/interrupt",{"threadId":ident,"turnId":new_turn["id"]})
                    deadline=time.monotonic()+10
                    while time.monotonic()<deadline:
                        message=notifications.pop(0) if notifications else messages.get(timeout=max(.1,deadline-time.monotonic()))
                        params=message.get("params") or {}
                        if message.get("method")=="turn/completed" and params.get("turn",{}).get("id")==new_turn["id"]:break
                    else:raise AssertionError("Fixture turn did not complete")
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
            finally:
                release.set()
                if proc.poll() is None:
                    proc.terminate()
                    try:proc.wait(timeout=3)
                    except subprocess.TimeoutExpired:proc.kill();proc.wait()
                proc.stdin.close();proc.stdout.close()
                server.shutdown();server.server_close()

if __name__=="__main__":
    main()
