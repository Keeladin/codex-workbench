"""Local Codex app-server transport. No credentials are read or copied."""
import itertools
import json
import os
from pathlib import Path
import re
import selectors
import shutil
import signal
import subprocess
import threading
import time
from transport_health import TransportHealth
from rpc_protocol import HistoryOverflow,MAX_FRAME,ProtocolError,parse_frame,encode_frame

DATA = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "codex-workbench"
CLI_PREFIX = DATA / "cli"
WRITE_TIMEOUT=1.0
ITEM_REPLY=re.compile(rb'^\{"id":([1-9][0-9]{0,18}),"result":\{"data":\[\{"turnId":')
DISCARD_LIMIT=32*1024*1024

def locate_codex():
    candidates = [shutil.which("codex"), CLI_PREFIX / "node_modules/.bin/codex",
                  Path.home() / ".local/bin/codex", Path.home() / ".npm-global/bin/codex"]
    for p in candidates:
        if p and os.access(p, os.X_OK):
            return str(p)
    return None

def run(args, **kwargs):
    return subprocess.run(args, text=True, capture_output=True, timeout=20, **kwargs)

class Rpc:
    def __init__(self, executable, on_message, on_exit, cwd, *, env=None, stderr=subprocess.DEVNULL):
        self.proc = subprocess.Popen([executable, "app-server"], cwd=cwd,
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=stderr, env=env, bufsize=65536,start_new_session=True)
        os.set_blocking(self.proc.stdin.fileno(),False)
        self.health = TransportHealth()
        self.ids = itertools.count(1)
        self.lock = threading.Lock()
        self.process_lock=threading.Lock()
        self.stopped=threading.Event()
        self.failure_reason=None
        self.history_reads={}
        self.oversized_turn=None
        self.on_message, self.on_exit = on_message, on_exit
        self.reader=threading.Thread(target=self._read, daemon=True);self.reader.start()

    def _reject_large_read(self,line):
        # A prefix may only reject a specific pending read. Never parse the
        # oversized content, advance a cursor or accept activity from it.
        match=ITEM_REPLY.match(line)
        if not match:raise ProtocolError("Oversized message")
        ident=int(match[1])
        with self.lock:scope=self.history_reads.pop(ident,None)
        if not scope or not line.startswith(json.dumps(scope[1],ensure_ascii=False).encode()+b',"item":{',match.end()):
            raise ProtocolError("Uncorrelated oversized reply")
        self.oversized_turn=scope
        if not line.endswith(b"\n"):
            stream=self.proc.stdout
            fd=stream.fileno()
            remaining=DISCARD_LIMIT-len(line)
            deadline=time.monotonic()+3
            os.set_blocking(fd,False)
            try:
                with selectors.DefaultSelector() as sel:
                    sel.register(fd,selectors.EVENT_READ)
                    while remaining>0:
                        wait=deadline-time.monotonic()
                        if wait<=0:raise ProtocolError("Oversized reply stalled")
                        size=min(65536,remaining)
                        chunk=stream.readline(size)
                        if not chunk:
                            if not sel.select(wait):raise ProtocolError("Oversized reply stalled")
                            chunk=stream.readline(size)
                            if not chunk:raise ProtocolError("Truncated history reply")
                        remaining-=len(chunk)
                        if chunk.endswith(b"\n"):break
                    else:raise ProtocolError("History discard limit")
            finally:os.set_blocking(fd,True)
        self.oversized_turn=None
        return {"id":ident,"error":HistoryOverflow()}

    def _read(self):
        try:
            while not self.stopped.is_set():
                line=self.proc.stdout.readline(MAX_FRAME+1)
                if not line:break
                msg=self._reject_large_read(line) if len(line)>MAX_FRAME else parse_frame(line)
                if "id" in msg and "method" not in msg:
                    with self.lock:self.history_reads.pop(msg["id"],None)
                    self.health.response(msg["id"],"error" in msg)
                self.on_message(msg)
        except ProtocolError:
            self.failure_reason="Invalid or oversized app-server message; reconnect to reconcile."
        except Exception:
            if not self.stopped.is_set():self.failure_reason="App-server input failed; reconnect to reconcile."
        finally:
            self.stopped.set()
            try:
                self._reap()
            finally:
                self.proc.stdout.close()
                with self.lock:self.proc.stdin.close()
                self.on_exit()

    def _terminate(self):
        # A dedicated session ensures only this app-server process group is targeted.
        if self.proc.poll() is None:
            try:os.killpg(self.proc.pid,signal.SIGTERM)
            except ProcessLookupError:pass

    def _reap(self):
        with self.process_lock:
            self._terminate()
            try:self.proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                if self.proc.poll() is None:
                    try:os.killpg(self.proc.pid,signal.SIGKILL)
                    except ProcessLookupError:pass
                self.proc.wait(timeout=2)

    def send(self, message):
        raw=encode_frame(message)  # Size/serialization failures occur before any write.
        with self.lock:
            if self.stopped.is_set() or self.proc.poll() is not None:
                raise RuntimeError("Codex app-server has stopped")
            if message.get("method")=="thread/items/list" and type(message.get("id")) is int:
                params=message.get("params") or {}
                scope=(params.get("threadId"),params.get("turnId"))
                if all(isinstance(v,str) and 0<len(v)<=512 for v in scope):
                    if len(self.history_reads)>=256:self.history_reads.pop(next(iter(self.history_reads)))
                    self.history_reads[message["id"]]=scope
            deadline=time.monotonic()+WRITE_TIMEOUT
            remaining=memoryview(raw)
            try:
                fd=self.proc.stdin.fileno()
                with selectors.DefaultSelector() as sel:
                    sel.register(fd,selectors.EVENT_WRITE)
                    while remaining:
                        wait=deadline-time.monotonic()
                        if wait<=0 or not sel.select(wait):raise TimeoutError("App-server write timed out")
                        try:written=os.write(fd,remaining)
                        except BlockingIOError:continue
                        if written<=0:raise OSError("App-server pipe closed")
                        remaining=remaining[written:]
            except (OSError,ValueError,TimeoutError):
                # A partial frame is never reused or retried. Delivery is uncertain.
                self.failure_reason="App-server write failed or timed out; reconnect to reconcile."
                self.stopped.set();self._terminate()
                raise RuntimeError(self.failure_reason) from None

    def request(self, method, params=None):
        ident = next(self.ids)
        self.health.request(ident)
        try:self.send({"id": ident, "method": method, "params": params or {}})
        except Exception:
            self.health.delivery_failed(ident);raise
        return ident

    def notify(self, method):
        self.send({"method": method, "params": {}})

    def respond(self, ident, result):
        self.send({"id": ident, "result": result})

    def reject(self, ident):
        self.send({"id": ident, "error": {"code": -32601, "message": "This client does not grant requested permissions"}})

    def close(self):
        self.stopped.set()
        self._reap()
        if threading.current_thread() is not self.reader:self.reader.join(timeout=2)
