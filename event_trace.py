"""Opt-in, process-local supervision diagnostics. No raw envelope is retained."""
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
from hashlib import blake2b
import json
import os
from pathlib import Path
import secrets


FORMAT = "workbench-events-v2"
MAX_BYTES = 4 * 1024 * 1024
MAX_FRAMES = 1024
MAX_INTENTS = 64
METHODS = frozenset((
    "turn/started", "turn/completed", "thread/status/changed", "serverRequest/resolved",
    "item/started", "item/completed", "item/fileChange/patchUpdated", "error",
    "item/commandExecution/requestApproval", "item/fileChange/requestApproval",
    "item/permissions/requestApproval", "item/tool/requestUserInput",
    "turn/diff/updated", "turn/plan/updated", "thread/started", "thread/closed",
))
ACTIONS = frozenset(("accept", "decline", "cancel", "answer", "skip", "stop", "steer", "launch",
                     "recheck", "checkpoint", "outgoing", "disconnect", "timeout"))
RPC = frozenset(("turn/start", "turn/steer", "turn/interrupt", "thread/resume", "thread/start",
                 "thread/turns/list", "thread/items/list", "thread/unarchive", "review/start"))
RESPONSES = frozenset(("accept", "decline", "cancel", "answer", "skip", "deny", "reject"))
ROUTES = frozenset(("REPLY", "INVALIDATE", "RESOLVE", "RETIRED", "LAUNCH", "RESUME", "DELIVER"))
EVENTS = METHODS | ACTIONS | {"reply", "failure", "notification", "request"}
_active = ContextVar("workbench_trace_frame", default=None)


def encode(data):
    return json.dumps(data, allow_nan=False, separators=(",", ":"), sort_keys=True).encode("ascii")


class Trace:
    def __init__(self):
        self.recording = True
        self.dropped = self._sequence = self._open = 0
        self._frames = []
        self.segment = 1
        self._size = 256
        self._key = secrets.token_bytes(32)
        self._ids = {}

    @property
    def count(self):
        return len(self._frames)

    def alias(self, kind, raw):
        if raw is None or raw == "":
            return None
        if kind not in ("request", "thread", "turn", "connection", "item", "task") or type(raw) not in (str, int):
            raise ValueError("Invalid trace identifier")
        # Use a per-recording secret. Neither identifiers nor digests leave memory.
        digest = blake2b(encode([kind, raw]), key=self._key, digest_size=16).digest()
        if digest not in self._ids:
            if len(self._ids) >= 65535:
                raise ValueError("Identifier capacity reached")
            self._ids[digest] = len(self._ids) + 1
        return self._ids[digest]

    def drop(self):
        self.dropped = min(2147483647, self.dropped + 1)

    def snapshot(self):
        # Use immutable copies so an export cannot modify or acquire live authority.
        return {"format": FORMAT, "dropped": self.dropped + self._open,
                "frames": [json.loads(row) for _, _, row in sorted(self._frames)]}


def current(owner):
    t = getattr(owner, "_event_trace", None)
    return t if isinstance(t, Trace) else None


def start(owner):
    t = current(owner)
    if t is None:
        t = owner._event_trace = Trace()
    if not t.recording and t.count and t.segment == t._frames[-1][1]:
        t.segment += 1
    t.recording = True
    return t


def stop(owner):
    t = current(owner)
    if t is not None:
        t.recording = False


def clear(owner):
    t = current(owner)
    if t is not None:
        t.recording = False
        t._ids.clear()
        t._frames.clear()
        t._key = b""
        owner._event_trace = None


def export(owner):
    from private_state import private_directory
    t = current(owner)
    if t is None or not t.count:
        raise ValueError("No captured events")
    payload = encode(t.snapshot()) + b"\n"
    if len(payload) > MAX_BYTES:
        raise ValueError("Trace too large")
    root = Path(owner.preferences_store.path).parent / "traces"
    name = "workbench-events-" + secrets.token_hex(12) + ".json"
    directory = private_directory(root)
    try:
        fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
        except BaseException:
            os.unlink(name, dir_fd=directory)
            raise
    finally:
        os.close(directory)
    return root / name


@contextmanager
def track_action(owner, job, name, replayed=False):
    """Each boundary gets its own effects, including nested queued deliveries."""
    t = current(owner)
    if t is None or not t.recording:
        if _active.get() is None:
            yield
        else:
            token = _active.set(None)
            try:
                yield
            finally:
                _active.reset(token)
        return
    frame = None
    try:
        from replay_policy import facts, decide
        if t._sequence >= MAX_FRAMES or name not in EVENTS:
            raise ValueError("Trace capacity reached or unknown event")
        t._sequence += 1
        frame = dict(seq=t._sequence, segment=t.segment, event=name, replayed=bool(replayed),
                     before=facts(owner, job, t.alias), intents=[], checkpoints=[], conflict=None)
        t._open += 1
    except Exception:
        t.drop()
    token = _active.set((t, frame, job) if frame is not None else None)
    completed = False
    try:
        yield
        completed = True
    finally:
        _active.reset(token)
        if frame is not None:
            t._open -= 1
            try:
                if not completed or t is not current(owner):
                    raise ValueError("Interrupted observation")
                frame["after"] = facts(owner, job, t.alias)
                frame["decision"] = decide(frame["after"])
                row = encode(frame)
                if t._size + len(row) + 1 > MAX_BYTES:
                    raise ValueError("Trace capacity reached")
                t._frames.append((frame["seq"], frame["segment"], row))
                t._size += len(row) + 1
            except Exception:
                t.drop()


def track_event(owner, job, message, *, replayed=False):
    method = message.get("method")
    if not method:
        name = "failure" if "error" in message else "reply"
    elif method in METHODS:
        name = method
    else:
        name = "request" if "id" in message else "notification"
    return track_action(owner, job, name, replayed)


def _append(build):
    active = _active.get()
    if active:
        t, frame, _ = active
        if not t.recording:
            return
        try:
            if len(frame["intents"]) >= MAX_INTENTS:
                raise ValueError("Intent capacity reached")
            frame["intents"].append(build(t.alias))
        except Exception:
            t.drop()


def route(name, event=None, *, phase=None, retired=False, delegated=False):
    def project(alias):
        if name not in ROUTES or event is None:
            raise ValueError("Unknown dispatch")
        return dict(kind="route", action=name, envelope=event.kind.name, valid=bool(event.valid),
                    phase=phase.name if phase else None, retired=bool(retired), agent=bool(delegated),
                    thread=alias("thread", event.thread), turn=alias("turn", event.turn),
                    identity=alias("turn", event.identity),
                    request=alias("request", event.ident if event.request else
                                  event.params.get("requestId") if event.kind.name == "RESOLUTION" else None))
    _append(project)


def conflict(ident):
    """Retain the ledger's obligation even if the transport observation is absent."""
    active = _active.get()
    if active:
        t, frame, _ = active
        try:
            frame["conflict"] = t.alias("request", ident)
        except Exception:
            t.drop()


def response(ident, payload):
    def project(alias):
        action = "reject"
        if isinstance(payload, dict):
            if payload.get("decision") in ("accept", "decline", "cancel"):
                action = payload["decision"]
            elif "answers" in payload:
                action = "skip" if payload["answers"] == {} else "answer"
            elif "permissions" in payload:
                action = "deny"
        return dict(kind="response", action=action, request=alias("request", ident))
    _append(project)


def outgoing(owner, job, method, params):
    t = current(owner)
    if method not in RPC or t is None or not t.recording:
        return
    def add():
        _append(lambda alias: dict(kind="rpc", action=method, thread=alias("thread", params.get("threadId")),
                                   turn=alias("turn", params.get("turnId") or params.get("expectedTurnId"))))
    active = _active.get()
    if active and active[0] is t and active[2] is job:
        add()
    else:
        with track_action(owner, job, "outgoing"):
            add()


def checkpoint(owner, job, entry, *, outcome, activity, task, state=None, original=None):
    """Observe a selected write immediately before the store attempt.

    Keep authorising inputs separate from the entry handed to persistence.
    Asynchronous Git refreshes can arrive outside an active dispatch.
    """
    t = current(owner)
    if t is None or not t.recording:
        return

    def project(alias):
        from replay_policy import execution_facts
        from execution_evidence import TERMINAL
        if outcome not in TERMINAL:
            raise ValueError("Invalid checkpoint outcome")
        if original is None:
            subject = job if job is not None else owner.session
            inputs = execution_facts(state, subject.evidence, alias)
            source = dict(thread=state.thread, turn=state.assignment, task=task)
            mode = "create"
        else:
            inputs = dict(state=None, evidence=None)
            source, mode = original, "refresh"
        proof = dict(**inputs, surface="agent" if job is not None else "chat",
                     mode=mode, task=alias("task", source["task"]), outcome=outcome,
                     thread=alias("thread", source["thread"]), turn=alias("turn", source["turn"]),
                     activity=[alias("thread", activity[0]), alias("turn", activity[1])])
        intent = dict(kind="checkpoint", mode=mode, outcome=outcome, task=alias("task", entry["task"]),
                      thread=alias("thread", entry["thread"]), turn=alias("turn", entry["turn"]))
        _active.get()[1]["checkpoints"].append(proof)
        return intent

    active = _active.get()
    if active and active[0] is t and active[2] is job:
        _append(project)
    else:
        with track_action(owner, job, "checkpoint"):
            _append(project)


def observe(name, *, agent=False):
    """Wrap UI actions that can originate outside an app-server callback."""
    def wrap(fn):
        @wraps(fn)
        def recorded(self, *args, **kwargs):
            owner = self.owner if agent else self
            t = current(owner)
            if (t is None or not t.recording) and not _active.get():
                return fn(self, *args, **kwargs)
            try:
                if agent:
                    if name == "answer":
                        card = kwargs.get("card")
                        job = self.jobs.get(card.job_id) if card is not None else self.request_job(args[0])
                    elif name == "recheck":
                        job = self.selected()
                    else:
                        job = args[0]
                    if job is None and name != "answer":
                        raise ValueError("Missing job")
                else:
                    job = None
                action = name
                if name == "answer" and (kwargs.get("skip", False) or len(args) > 2 and args[2]):
                    action = "skip"
                if name == "decision":
                    action = args[2 if agent else 1]
                    if action not in ("accept", "decline", "cancel"):
                        raise ValueError("Unknown decision")
            except Exception:
                if t is not None:
                    t.drop()
                return fn(self, *args, **kwargs)
            if agent and job is None:
                # Never attribute a retired callback to the selected agent.
                return fn(self, *args, **kwargs)
            with track_action(owner, job, action):
                return fn(self, *args, **kwargs)
        return recorded
    return wrap
