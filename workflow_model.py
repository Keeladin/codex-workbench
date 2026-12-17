"""Local, workspace-scoped workflow records. No agent execution or network access."""
import hashlib
import json
import os
import re
import stat
import tempfile
import uuid
import fcntl
from datetime import datetime, timezone
from pathlib import Path

from execution_evidence import TERMINAL
from rpc_protocol import valid_id
from workspace_data import git_status, _git

STATES = ("To do", "In progress", "Blocked", "Done")
LIMIT = 4 * 1024 * 1024
MAX_RECORDS = 100
MAX_GUARD_TURNS = 32


def valid_guard(turns):
    return (isinstance(turns,list) and 0<len(turns)<=MAX_GUARD_TURNS
            and all(isinstance(t,str) and len(t)<=256 and valid_id(t) for t in turns)
            and len(set(turns))==len(turns))


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def record(**fields):
    return dict(id=uuid.uuid4().hex, created=now(), **fields)


class WorkflowStore:
    """Atomic, private persistence; reject stale writers and malformed files."""
    collections = ("tasks", "reviews", "checkpoints")

    def __init__(self, directory, workspace):
        self.directory = Path(directory)
        self.workspace = str(Path(workspace).resolve())
        self.path = self.directory / (hashlib.sha256(self.workspace.encode()).hexdigest() + ".json")
        self.revision = None

    def read(self):
        if self.directory.exists() and (self.directory.is_symlink() or self.directory.stat().st_uid != os.getuid() or self.directory.stat().st_mode & 0o077):
            raise ValueError("Workflow directory must be private (0700).")
        try:
            fd = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError:
            return None
        with os.fdopen(fd, "rb") as f:
            info = os.fstat(f.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077 or info.st_size > LIMIT:
                raise ValueError("Unsafe or oversized workflow file.")
            data = f.read(LIMIT + 1)
        if len(data) > LIMIT:
            raise ValueError("Oversized workflow file.")
        return data

    def load(self):
        data = self.read()
        if data is None:
            self.revision = None
            return dict(version=1, workspace=self.workspace, tasks=[], reviews=[], checkpoints=[])
        value = json.loads(data)
        if not isinstance(value, dict) or value.get("version") != 1 or value.get("workspace") != self.workspace:
            raise ValueError("Workflow file has an unsupported version or workspace.")
        required = {
            "tasks": ("id", "created", "title", "notes", "status", "thread"),
            "reviews": ("id", "created", "title", "source", "thread", "turn", "status", "report"),
            "checkpoints": ("id", "created", "title", "task", "thread", "turn", "text"),
        }
        for key, fields in required.items():
            entries = value.get(key)
            if not isinstance(entries, list) or len(entries) > MAX_RECORDS:
                raise ValueError("Invalid workflow collection.")
            seen = set()
            for item in entries:
                if not isinstance(item, dict) or any(not isinstance(item.get(k), str) for k in fields):
                    raise ValueError("Invalid workflow record.")
                if item["id"] in seen or (key == "tasks" and item["status"] not in STATES):
                    raise ValueError("Invalid workflow identity or task state.")
                if key=="tasks" and "agent" in item and not isinstance(item["agent"],str):
                    raise ValueError("Invalid task agent association.")
                if key=="checkpoints" and "workspace" in item and (not isinstance(item["workspace"],str) or not Path(item["workspace"]).is_absolute()):
                    raise ValueError("Invalid checkpoint workspace.")
                if key=="tasks" and "pending" in item:
                    pending=item["pending"]
                    if not isinstance(pending,dict) or any(not isinstance(pending.get(k),str) for k in ("thread","turn","title","notes","status")):
                        raise ValueError("Invalid pending checkpoint.")
                    if "outcome" in pending and (not isinstance(pending["outcome"],str) or pending["outcome"] not in TERMINAL):
                        raise ValueError("Invalid checkpoint outcome.")
                    if "verify_turns" in pending and not valid_guard(pending["verify_turns"]):
                        raise ValueError("Invalid checkpoint verification identities.")
                if key=="reviews" and not isinstance(item.get("event_turn",""),str):
                    raise ValueError("Invalid review event identity.")
                seen.add(item["id"])
        self.revision = hashlib.sha256(data).digest()
        return value

    def save(self, value):
        data = (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode()
        if len(data) > LIMIT or any(len(value[k]) > MAX_RECORDS for k in self.collections):
            raise ValueError("Workflow storage limit reached; remove obsolete records.")
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.directory.is_symlink() or self.directory.stat().st_uid != os.getuid() or self.directory.stat().st_mode & 0o077:
            raise ValueError("Workflow directory must be private (0700).")
        fd = os.open(self.directory / ".lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "rb") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX|fcntl.LOCK_NB)
            current = self.read()
            if (hashlib.sha256(current).digest() if current is not None else None) != self.revision:
                raise ValueError("Workflow changed on disk. Reload before editing.")
            with tempfile.NamedTemporaryFile(dir=self.directory, delete=False) as tmp:
                path = Path(tmp.name)
                try:
                    tmp.write(data)
                    tmp.flush()
                    os.fsync(tmp.fileno())
                    os.replace(path, self.path)
                finally:
                    path.unlink(missing_ok=True)
            self.revision = hashlib.sha256(data).digest()


def active_task(board, thread):
    return next((t for t in board["tasks"] if thread and t["thread"] == thread and t["status"] == "In progress"), None)


def pending_tasks(board, thread, turns):
    """Select captures by their original identity, independent of later task edits."""
    return [task for task in board["tasks"] if (pending := task.get("pending"))
            and pending["thread"] == thread and pending["turn"] in turns]


def retire_pending(board, thread, turns):
    """Withdraw automatic checkpoint eligibility without unlinking or editing the task."""
    matches = pending_tasks(board, thread, turns)
    for task in matches:
        task.pop("pending")
    return bool(matches)


def link_task(board, task_id, thread):
    if not thread:
        raise ValueError("Select a conversation first.")
    if any(t["thread"] == thread and t["id"] != task_id for t in board["tasks"]):
        raise ValueError("This conversation already has a linked task. Unlink it first.")
    task = next(t for t in board["tasks"] if t["id"] == task_id)
    task.update(thread=thread, status="In progress")
    task.pop("agent",None)


def transfer_replacement_task(board,source,destination):
    """Move the exact local association, never carry a pending turn to a new identity."""
    if not source or not destination or source==destination:
        raise ValueError("Invalid replacement session identity.")
    linked=[t for t in board["tasks"] if t["thread"]==source]
    if not linked:return False
    if len(linked)!=1 or linked[0].get("pending") or any(t["thread"]==destination for t in board["tasks"]):
        raise ValueError("Task linkage cannot safely be transferred; review task board.")
    linked[0]["thread"]=destination
    return True


def review_target(workspace, kind, value):
    value = value.strip()
    if kind == "custom":
        if not value or len(value) > 4000:
            raise ValueError("Enter review instructions (1–4000 characters).")
        return {"type": "custom", "instructions": value}, "Custom review", value
    root = Path(workspace).resolve()
    repo, branch, entries, partial = git_status(root)
    if repo != root:
        raise ValueError("Git reviews require the selected workspace to be the repository root.")
    if kind == "uncommittedChanges":
        if not entries and not partial:
            raise ValueError("No uncommitted changes found.")
        return {"type": kind}, "Uncommitted changes", f"{branch}; {len(entries)}{'+' if partial else ''} observed changed paths."
    if kind == "baseBranch":
        if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_./-]{0,200}", value) or ".." in value or value.endswith("/"):
            raise ValueError("Enter a valid local branch name.")
        ref = "refs/heads/" + value
    elif kind == "commit":
        if not re.fullmatch(r"[0-9a-fA-F]{4,64}", value):
            raise ValueError("Enter a Git commit hash (4–64 hexadecimal characters).")
        ref = value
    else:
        raise ValueError("Unknown review target.")
    data, rc, limited = _git(root, ["rev-parse", "--verify", "--end-of-options", ref + "^{commit}"], 1024)
    sha = data.decode(errors="replace").strip()
    if rc or limited or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", sha):
        raise ValueError("Target does not resolve to a local commit.")
    if kind == "commit":
        return {"type": kind, "sha": sha, "title": None}, "Commit " + sha[:12], sha
    return {"type": kind, "branch": ref}, "Against " + value, "Observed base: " + sha


def report_text(item):
    value = item.get("review")
    if not isinstance(value, str):
        return ""
    return value[:16000] + ("\n[Report truncated]" if len(value) > 16000 else "")


def checkpoint(task, workspace, thread, turn="", phase="manual", model=None):
    """Conservative summary: observed activity, not claims of verified success."""
    lines = [f"# Handover: {task['title']}", "", f"Workspace: {workspace}",
             f"Task state: {task['status']}", f"Source session: {thread or 'none'}",
             f"Source turn: {turn or 'none'} · {phase}", "", "## Objective / task notes",
             task["notes"] or "(No notes supplied.)"]
    if model is not None and model.context == (workspace, thread) and model.turn_id == turn:
        lines += ["", "## Observed activity"]
        if model.summary_partial:
            lines.append("Partial activity summary. Some commands or file changes may be missing.")
        for step, status in model.plan[:24]:
            lines.append(f"- [{status}] {str(step)[:300]}")
        counts = model.command_counts()
        lines += [f"Commands observed: {counts[0]} · exit-zero: {counts[1]} · failed: {counts[2]}. Exit-zero does not establish test coverage."]
        paths = []
        for path in model.reported_paths(completed_only=True):
            try:
                paths.append(str(Path(path).relative_to(workspace)))
            except (ValueError, TypeError):
                continue
        if paths:
            paths=sorted(set(paths))
            lines.append("Reported file changes (not independently verified):")
            if len(paths)>40 or any(len(p)>300 for p in paths):
                lines.append(f"Partial file list. Showing up to 40 of {len(paths)} paths, each limited to 300 characters.")
            lines.extend("- " + (p if len(p)<=300 else p[:299]+"…") for p in paths[:40])
        observation = model.current
        if observation and observation.available:
            timing="Post-turn Git observation" if model.final_snapshot_done else "Latest Git observation (may precede completion)"
            lines += [f"{timing} {datetime.fromtimestamp(observation.captured, timezone.utc).isoformat(timespec='seconds')}: HEAD {observation.head or 'unknown'}; "
                      f"{len(observation.files)} observed paths{' (partial)' if observation.partial else ''}."]
        else:
            lines += ["Post-turn Git observation unavailable; Git state not verified." if model.final_snapshot_done else "Git state not verified in this checkpoint."]
    else:
        lines += ["", "No matching turn activity was available; this is a task-only checkpoint."]
    lines += ["", "## Before continuing",
              "- Re-read local workspace instructions, inspect Git status and outstanding changes.",
              "- Verify relevant tests and incomplete plan items; do not treat this checkpoint as proof of success.",
              "- Ask before changing task scope or permissions.", "",
              "This is a checkpoint for review, not authorization to execute or modify files."]
    text="\n".join(lines)
    if len(text)>20000:
        notice="\n\n[Partial handover. Text truncated at the checkpoint size limit.]"
        text=text[:20000-len(notice)]+notice
    return record(title=task["title"], task=task["id"], thread=thread or "", turn=turn or "", text=text)


def add_checkpoint(board, entry):
    if entry["turn"] and any((c["task"], c["thread"], c["turn"]) == (entry["task"], entry["thread"], entry["turn"]) for c in board["checkpoints"]):
        return False
    board["checkpoints"].insert(0, entry)
    return True


def refresh_checkpoint(board,original,updated):
    """Replace only a matching persisted auto-checkpoint; keep its stable identity."""
    keys=("id","task","thread","turn")
    item=next((c for c in board["checkpoints"] if all(c[k]==original[k] for k in keys)),None)
    if not item or any(item[k]!=updated[k] for k in ("task","thread","turn")):return False
    if item["text"]==updated["text"]:return False
    item["text"]=updated["text"]
    return True
