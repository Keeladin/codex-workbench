"""Pair planned events with their immutable evidence inside the ledger transaction.

The checksum detects accidental edits, including changes to a run's attribution.
It is not a signature. Ordered admission still verifies each transition.
"""
from dataclasses import asdict
import hashlib
import json

from cycle_policy import Assessment, Attempt


_COLUMNS = """SELECT c.seq,c.observed,c.objective,c.version,c.actor,c.event,c.run,c.action,
                   o.created,v.spec,r.assignment,r.caller,r.worktree,r.task,r.parent,r.depth"""
_BINDINGS = """ JOIN objectives o ON o.id=c.objective
            JOIN contracts v ON v.objective=c.objective AND v.version=c.version
            LEFT JOIN runs r ON r.id=c.run"""
_SCOPE = _COLUMNS + " FROM changes c" + _BINDINGS
_EVENTS = _COLUMNS + """,e.payload,e.digest
            FROM cycle_events e JOIN changes c ON c.seq=e.seq""" + _BINDINGS


def _encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _digest(scope, payload):
    return hashlib.sha256(_encode([scope, payload]).encode("ascii")).hexdigest()


def save(db, seq, detail):
    scope = tuple(db.execute(_SCOPE + " WHERE c.seq=?", (seq,)).fetchone())
    payload = _encode(asdict(detail) if type(detail) in (Attempt, Assessment) else detail)
    db.execute("INSERT INTO cycle_events VALUES(?,?,?)", (seq, payload, _digest(scope, payload)))


def load(db):
    if db.execute("PRAGMA user_version").fetchone()[0] != 3:
        return {}
    records = {}
    for row in db.execute(_EVENTS):
        payload = row["payload"]
        if row["seq"] is None or row["digest"] != _digest(row[:-2], payload):
            raise ValueError("Inconsistent plan evidence")
        data = json.loads(payload)
        event = row["event"]
        if event == "planned" and type(data) is list and all(type(edges) is list for edges in data):
            detail = tuple(tuple(edges) for edges in data)
        elif event in ("planned-assignment", "assessed") and type(data) is dict:
            if event == "assessed":
                if type(data["artifacts"]) is not list:
                    raise ValueError("Missing artifact list")
                data["artifacts"] = tuple(data["artifacts"])
                detail = Assessment(**data)
            else:
                detail = Attempt(**data)
        elif event == "amended" and data == {}:
            detail = {}
        else:
            raise ValueError("Unknown plan event")
        canonical = asdict(detail) if type(detail) in (Attempt, Assessment) else detail
        if _encode(canonical) != payload:
            raise ValueError("Invalid plan encoding")
        records[row["seq"]] = detail
    if len(records) != db.execute("SELECT count(*) FROM cycle_events").fetchone()[0]:
        raise ValueError("Unpaired plan evidence")
    return records
