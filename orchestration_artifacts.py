"""Immutable assignment receipts for the private orchestration worker.

The adapter selects an output under the producer's worktree. Registration
describes bytes observed there. It confers no permission or acceptance.
"""
from contextlib import contextmanager
from dataclasses import asdict, dataclass
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat

from execution_ledger import Conflict, Execution, Restricted, Run, _run
from ledger_admission import identifier


@dataclass(frozen=True, slots=True)
class Artifact:
    artifact_id: str
    run_id: str
    assignment_id: str
    task_id: str
    objective_id: str
    version: int
    caller: str
    thread: str
    turn: str
    sha256: str
    size: int


@contextmanager
def _open(path, *, directory=False):
    """Walk from / without following links in any component, including the root."""
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    fd = os.open("/", flags | os.O_DIRECTORY)
    try:
        for i, part in enumerate(path.parts[1:], 2):
            child = os.open(part, flags | (os.O_DIRECTORY if directory or i < len(path.parts) else 0),
                            dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def _identity(fd):
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid():
        raise Restricted("Unsafe artifact file")
    return info.st_dev, info.st_ino, info.st_ctime_ns, info.st_mtime_ns, info.st_size


def _digest(path):
    with _open(path) as fd:
        initial = _identity(fd)
        digest = hashlib.sha256()
        remaining = initial[-1]
        while remaining:
            chunk = os.read(fd, min(remaining, 1024 * 1024))
            if not chunk:
                raise Conflict("Artifact changed during hashing")
            digest.update(chunk)
            remaining -= len(chunk)
        if initial != _identity(fd):
            raise Conflict("Artifact changed during hashing")
        return digest.hexdigest(), initial


def _scope(db, execution):
    if (type(execution) is not Execution or type(execution.run) is not Run
            or execution.phase != "completed" or not execution.run.task_id):
        raise Restricted("Artifact requires a completed task assignment")
    if _run(db, execution.run.run_id) != execution:
        raise Conflict("Wrong artifact producer")


def _eligible(db, run):
    # Register only while the original assignment is still the latest producer.
    # Later checkpoint writes and a queued launch alone do not change ownership.
    current = db.execute("SELECT version,mode FROM objectives WHERE id=?", (run.objective_id,)).fetchone()
    if tuple(current) != (run.version, "active"):
        raise Restricted("Artifact contract is inactive or superseded")
    # A reserved launch may have changed the tree even if recovery later
    # releases its slot without an outcome. Only a definitive refusal clears
    # that possibility. Also keep the temporary hold during session startup.
    if db.execute("""SELECT 1 FROM changes c JOIN runs r ON c.run=r.id
                     JOIN actions a ON c.action=a.id
                     WHERE r.worktree=? AND r.id!=?
                     AND c.seq>(SELECT seq FROM changes WHERE run=? AND event='completed')
                     AND c.event='reserved' AND a.state!='rejected'
                     AND (json_extract(a.intent,'$.kind')='launch' OR r.phase='starting')
                     LIMIT 1""", (run.worktree, run.run_id, run.run_id)).fetchone():
        raise Restricted("Artifact worktree has since been reused")


def _encode(workspace, execution, artifact):
    # Persist only the digest, length and a binding checksum. No output path,
    # task content or file bytes. A binding detects corruption within a trusted profile.
    scope = json.dumps([workspace, asdict(execution), asdict(artifact)], sort_keys=True).encode()
    return f"v1 {artifact.sha256} {artifact.size} {hashlib.sha256(scope).hexdigest()}\n".encode()


def _lookup(folder, name, workspace, execution, artifact_id):
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
    except FileNotFoundError:
        return None
    try:
        if _identity(fd)[-1] > 256 or os.fstat(fd).st_mode & 0o077:
            raise Restricted("Unsafe artifact receipt")
        data = os.read(fd, 257)
    finally:
        os.close(fd)
    match = re.fullmatch(rb"v1 ([a-f0-9]{64}) ([0-9]{1,19}) [a-f0-9]{64}\n", data)
    if not match:
        raise Conflict("Malformed artifact receipt")
    artifact = _receipt(execution, artifact_id, match[1].decode(), int(match[2]))
    if _encode(workspace, execution, artifact) != data:
        raise Conflict("Damaged or mismatched artifact receipt")
    return artifact


def _receipt(execution, artifact_id, digest, size):
    run = execution.run
    return Artifact(artifact_id, run.run_id, run.assignment_id, run.task_id, run.objective_id,
                    run.version, run.caller, execution.thread, execution.turn, digest, size)


@contextmanager
def _registry(ledger, execution, artifact_id):
    name = "artifact-" + hashlib.sha256(identifier(artifact_id).encode()).hexdigest()
    with _open(ledger._store.path.parent, directory=True) as folder:
        info = os.fstat(folder)
        if info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise Restricted("Unsafe artifact registry")
        # Cooperating processes serialize publication. Keep the ledger read
        # snapshot through publication, never during the potentially long hash.
        fcntl.flock(folder, fcntl.LOCK_EX)
        with ledger._store.transaction(write=False) as db:
            _scope(db, execution)
            yield db, folder, name, _lookup(folder, name, ledger.workspace, execution, artifact_id)


def inspect_artifact(ledger, execution, artifact_id):
    """Return the original scoped receipt even after the worktree has moved on."""
    try:
        with _registry(ledger, execution, artifact_id) as (_, _, _, existing):
            if existing is None:
                raise KeyError("Unknown artifact")
            return existing
    except OSError:
        raise Restricted("Private registry unavailable") from None


def register_artifact(ledger, execution, artifact_id, relative_path, *, expected_sha256=None):
    """Hash a stable file. A duplicate ID must still name the same bytes."""
    identifier(artifact_id)
    if expected_sha256 is not None and (type(expected_sha256) is not str
                                         or not re.fullmatch("[0-9a-f]{64}", expected_sha256)):
        raise ValueError("Invalid expected SHA-256")
    if (type(relative_path) is not str or not relative_path or not relative_path.isprintable()
            or Path(relative_path).is_absolute() or any(p in ("", ".", "..") for p in relative_path.split("/"))):
        raise ValueError("Expected a canonical worktree-relative output")
    with ledger._store.transaction(write=False) as db:
        _scope(db, execution)
        _eligible(db, execution.run)
    path = Path(execution.run.worktree) / relative_path
    if path.is_relative_to(ledger._store.path.parent.parent):
        raise Restricted("Private execution state cannot be registered")
    try:
        digest, identity = _digest(path)
        if expected_sha256 is not None and digest != expected_sha256:
            raise Conflict("Artifact digest mismatch")
        artifact = _receipt(execution, artifact_id, digest, identity[-1])
        with _registry(ledger, execution, artifact_id) as (db, folder, name, existing):
            _eligible(db, execution.run)
            with _open(path) as fd:
                if _identity(fd) != identity:
                    raise Conflict("Artifact path changed during registration")
            if existing is not None:
                if existing != artifact:
                    raise Conflict("Artifact ID already names a different digest")
                return existing
            temp = ".artifact-" + secrets.token_hex(16)
            fd = os.open(temp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600, dir_fd=folder)
            try:
                with os.fdopen(fd, "wb") as stream:
                    stream.write(_encode(ledger.workspace, execution, artifact))
                    stream.flush()
                    os.fsync(stream.fileno())
                os.rename(temp, name, src_dir_fd=folder, dst_dir_fd=folder)
                os.fsync(folder)
            except BaseException:
                try:
                    os.unlink(temp, dir_fd=folder)
                except FileNotFoundError:
                    pass
                raise
            return artifact
    except OSError:
        raise Restricted("Artifact or private registry unavailable") from None
