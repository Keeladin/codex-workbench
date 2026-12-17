"""Local Codex app-server transport. No credentials are read or copied."""
import itertools
import json
import os
from pathlib import Path
import shutil
import subprocess
import threading
from transport_health import TransportHealth

DATA = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "codex-workbench"
CLI_PREFIX = DATA / "cli"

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
    def __init__(self, executable, on_message, on_exit, cwd):
        self.proc = subprocess.Popen([executable, "app-server"], cwd=cwd,
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, text=True, bufsize=1)
        self.health = TransportHealth()
        self.ids = itertools.count(1)
        self.lock = threading.Lock()
        self.on_message, self.on_exit = on_message, on_exit
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        try:
            for line in self.proc.stdout:
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                if isinstance(msg, dict):
                    if isinstance(msg.get("id"),(int,str)) and "method" not in msg:self.health.response(msg["id"],"error" in msg)
                    self.on_message(msg)
        finally:
            self.on_exit()

    def send(self, message):
        with self.lock:
            if self.proc.poll() is not None:
                raise RuntimeError("Codex app-server has stopped")
            self.proc.stdin.write(json.dumps(message) + "\n")
            self.proc.stdin.flush()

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
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
