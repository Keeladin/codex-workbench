"""Private SQLite store for the internal execution ledger. No UI or transport imports."""
from contextlib import closing, contextmanager
import fcntl
import hashlib
import os
from pathlib import Path
import sqlite3
import stat

_APP_ID = 0x43574C47  # CWLG
_VERSION = 2
_CYCLE_SCHEMA = """CREATE TABLE cycle_events(
       seq INTEGER PRIMARY KEY REFERENCES changes(seq),
       payload TEXT NOT NULL, digest TEXT NOT NULL) STRICT"""


def enable_cycles(db):
    """Upgrade only when an owner first defines a plan, under the writer lock."""
    if db.execute("PRAGMA user_version").fetchone()[0] == _VERSION:
        db.execute(_CYCLE_SCHEMA)
        db.execute("PRAGMA user_version=3")



_SCHEMA_V1 = (
    "CREATE TABLE scope(workspace TEXT PRIMARY KEY) STRICT",
    """CREATE TABLE objectives(
       id TEXT PRIMARY KEY, owner TEXT NOT NULL, version INTEGER NOT NULL,
       created INTEGER NOT NULL, mode TEXT NOT NULL CHECK(mode IN ('active','paused','revoked'))
       ) STRICT""",
    """CREATE TABLE contracts(
       objective TEXT NOT NULL REFERENCES objectives(id), version INTEGER NOT NULL,
       spec TEXT NOT NULL, PRIMARY KEY(objective,version)) STRICT""",
    """CREATE TABLE runs(
       id TEXT PRIMARY KEY, objective TEXT NOT NULL, version INTEGER NOT NULL,
       assignment TEXT NOT NULL UNIQUE, caller TEXT NOT NULL, worktree TEXT NOT NULL,
       task TEXT NOT NULL, parent TEXT REFERENCES runs(id), depth INTEGER NOT NULL,
       phase TEXT NOT NULL, thread TEXT NOT NULL DEFAULT '', turn TEXT NOT NULL DEFAULT '',
       FOREIGN KEY(objective,version) REFERENCES contracts(objective,version)) STRICT""",
    "CREATE INDEX by_objective ON runs(objective,phase)",
    """CREATE UNIQUE INDEX execution ON runs(thread,turn) WHERE turn!=''""",
    """CREATE TABLE actions(
       id TEXT PRIMARY KEY, run TEXT NOT NULL REFERENCES runs(id),
       intent TEXT NOT NULL, effect TEXT NOT NULL UNIQUE, state TEXT NOT NULL,
       thread TEXT NOT NULL DEFAULT '', turn TEXT NOT NULL DEFAULT '',
       capacity INTEGER, units INTEGER NOT NULL DEFAULT 0 CHECK(units>=0), CHECK(state IN
       ('queued','reserved','dispatched','uncertain','confirmed','rejected'))) STRICT""",
    "CREATE INDEX by_run ON actions(run)",
    """CREATE TABLE changes(
       seq INTEGER PRIMARY KEY, observed INTEGER NOT NULL, objective TEXT NOT NULL,
       version INTEGER NOT NULL, actor TEXT NOT NULL, event TEXT NOT NULL,
       run TEXT REFERENCES runs(id), action TEXT REFERENCES actions(id),
       FOREIGN KEY(objective,version) REFERENCES contracts(objective,version)) STRICT""",
)


_BY_RUN, _CHANGES = _SCHEMA_V1[-2:]
_ACTION = """CREATE TABLE actions(
       id TEXT PRIMARY KEY, run TEXT NOT NULL REFERENCES runs(id),
       intent TEXT NOT NULL, effect TEXT NOT NULL, state TEXT NOT NULL,
       thread TEXT NOT NULL DEFAULT '', turn TEXT NOT NULL DEFAULT '',
       capacity INTEGER, units INTEGER NOT NULL DEFAULT 0 CHECK(units>=0), CHECK(state IN
       ('queued','reserved','dispatched','uncertain','confirmed','rejected','superseded'))) STRICT"""
# Preserve all attempts. A new owner of a slot must also pass the transition
# policy, including the prohibition on retrying even a rejected reply.
_V2_ACTIONS = (_ACTION, _BY_RUN, _CHANGES,
               "CREATE INDEX by_effect ON actions(effect)",
               """CREATE UNIQUE INDEX live_effect ON actions(effect)
                  WHERE state NOT IN ('superseded','rejected')""")
_SCHEMA = _SCHEMA_V1[:-3] + _V2_ACTIONS


def _upgrade(db):
    """Called only on a validated v1 write. Rename both sides of the foreign key."""
    db.execute("DROP INDEX by_run")
    db.execute("ALTER TABLE changes RENAME TO previous_changes")
    db.execute("ALTER TABLE actions RENAME TO previous_actions")
    for statement in _V2_ACTIONS:
        db.execute(statement)
    db.execute("INSERT INTO actions SELECT * FROM previous_actions")
    db.execute("INSERT INTO changes SELECT * FROM previous_changes")
    db.execute("DROP TABLE previous_changes")
    db.execute("DROP TABLE previous_actions")
    db.execute(f"PRAGMA user_version={_VERSION}")


def _private(path, directory=False):
    info = path.lstat()
    expected = stat.S_ISDIR(info.st_mode) if directory else (
        stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
    if not expected or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("Unsafe execution storage")


class _Connection(sqlite3.Connection):
    """The admission state belongs only to the current verified writer snapshot."""
    admission = None


def _snapshot_digest(db):
    """An exact image check for repeated reads, including changes outside SQLite."""
    if not hasattr(db, "serialize"):
        return None
    pages = db.execute("PRAGMA page_count").fetchone()[0]
    size = db.execute("PRAGMA page_size").fetchone()[0]
    if pages * size > 8 * 1024 * 1024:
        return None
    try:
        return hashlib.sha256(db.serialize()).digest()
    except (sqlite3.NotSupportedError, NotImplementedError):
        return None


class LedgerStore:
    """One database per canonical project in an application-owned state directory."""

    def __init__(self, directory, workspace, verify):
        self._verify = verify
        self._verified_read = None
        self.workspace = workspace
        name = hashlib.sha256(workspace.encode()).hexdigest()
        root = Path(directory).absolute()
        if root.resolve() != root:
            raise ValueError("Unsafe execution storage root")
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        folder = root / "executions"
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        _private(folder, directory=True)
        self.path = folder / name / "ledger.sqlite3"
        # Serialise first creation even when two independent clients start together.
        fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            # An existing project directory with a missing database is data loss.
            # Never treat it as a new project and silently forget dispatch claims.
            try:
                self.path.parent.mkdir(mode=0o700)
            except FileExistsError:
                with self.transaction(write=False):
                    pass
            else:
                db = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
                os.close(db)
                with self.transaction(initial=True) as connection:
                    for statement in _SCHEMA:
                        connection.execute(statement)
                    connection.execute("INSERT INTO scope VALUES(?)", (workspace,))
                    connection.execute(f"PRAGMA application_id={_APP_ID}")
                    connection.execute(f"PRAGMA user_version={_VERSION}")
                os.fsync(fd)
        finally:
            os.close(fd)

    @contextmanager
    def transaction(self, *, write=True, initial=False, reconstruct=False):
        if self.path.parent.resolve() != self.path.parent:
            raise ValueError("Unsafe execution storage root")
        _private(self.path.parent.parent, directory=True)
        _private(self.path.parent, directory=True)
        _private(self.path)
        for suffix in ("-journal", "-wal", "-shm"):
            try:
                _private(Path(str(self.path) + suffix))
            except FileNotFoundError:
                pass
        # Never silently recreate a missing database in the dispatch path.
        uri = self.path.as_uri() + "?mode=rw"
        with closing(sqlite3.connect(uri, uri=True, timeout=3, isolation_level=None,
                                     factory=_Connection)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            try:
                if not initial:
                    version = db.execute("PRAGMA user_version").fetchone()[0]
                    expected = _SCHEMA_V1 if version == 1 else _SCHEMA
                    if version == 3:
                        expected += (_CYCLE_SCHEMA,)
                    if (db.execute("PRAGMA application_id").fetchone()[0] != _APP_ID
                            or version not in (1, _VERSION, 3)
                            or {r[0] for r in db.execute(
                                "SELECT sql FROM sqlite_schema WHERE sql IS NOT NULL AND name NOT GLOB 'sqlite_*'"
                            )} != set(expected)
                            or [r[0] for r in db.execute("SELECT workspace FROM scope")] != [self.workspace]):
                        raise ValueError("Wrong execution database, project or schema")
                    # Validate on the same snapshot used by the caller, before any
                    # migration, budget calculation, policy callback or dispatch.
                    if write or reconstruct:
                        db.admission = self._verify(db)
                    else:
                        # Never trust sequence numbers or mtimes to detect bit faults.
                        # Cache no records, authority or live admission state.
                        digest = _snapshot_digest(db)
                        if digest is None or digest != self._verified_read:
                            self._verify(db)
                            self._verified_read = digest
                    if version == 1 and write:
                        _upgrade(db)
                yield db
                db.commit()
            except BaseException:
                db.rollback()
                raise
