"""Validate commitments against the independent ordered observations in the ledger.

This detects contradictions. It cannot authenticate a consistently replaced profile.
"""
import json
from types import SimpleNamespace

from objective_contract import ObjectiveContract


class InconsistentLedger(ValueError):
    """An observed effect or its ownership requires independent reconciliation."""


def _check(valid):
    if not valid:
        raise InconsistentLedger("Inconsistent execution records. Preserve the ledger and reconcile before continuing.")


def can_supersede(old, new):
    """Permit only a safer decision, on the very same still-unsent request."""
    if old.kind != "reply" or new.kind != "reply":
        return False
    identity = ("run_id", "caller", "thread", "turn", "connection", "request_id")
    if any(getattr(old, key) != getattr(new, key) for key in identity):
        return False
    permitted = {"accept": ("decline", "cancel", "deny", "reject"),
                 "answer": ("skip", "reject")}
    return new.decision in permitted.get(old.decision, ())


_TRANSITIONS = {
    None: ("queued",),
    "queued": ("reserved", "superseded"),
    "reserved": ("dispatched", "uncertain", "confirmed", "rejected"),
    "dispatched": ("confirmed", "rejected"),
    "uncertain": ("confirmed", "rejected"),
}
_FINAL = ("completed", "interrupted", "failed")


def _target(action, execution):
    phase, thread, turn = execution
    if action.kind == "create_session":
        return phase == "created"
    if action.kind == "launch":
        return phase == "created" or phase == "ready" and action.thread == thread
    if action.kind == "checkpoint":
        return phase in _FINAL and (thread, turn) == (action.thread, action.turn)
    return phase == "running" and (thread, turn) == (action.thread, action.turn)


def _advance(action, event, row, execution):
    """Derive occupied slots and exact receipt targets from the operation history."""
    starts = action.kind in ("create_session", "launch")
    if event in ("queued", "reserved"):
        _check(_target(action, execution))
    if event == "reserved" and starts:
        return ("starting", action.thread, "")
    if event not in ("confirmed", "rejected"):
        return execution
    thread, turn = row["thread"], row["turn"]
    if not starts or event == "rejected":
        _check((thread, turn) == (action.thread, action.turn))
    if not starts:
        return execution  # A Stop receipt never terminates a run.
    _check(execution == ("starting", action.thread, ""))
    if event == "rejected":
        return ("rejected", thread, turn)
    if action.kind == "create_session":
        _check(thread and not turn)
        return ("ready", thread, "")
    _check(thread == action.thread and turn)
    return ("running", thread, turn)


def verify_records(db, action_type):
    try:
        _verify(db, action_type)
    except InconsistentLedger:
        raise
    except (ValueError, TypeError, KeyError, RecursionError, OverflowError):
        raise InconsistentLedger("Invalid execution records. Reconciliation required.") from None


def _verify(db, action_type):
    """Scan in event order once per consistent snapshot. Never attempt repair."""
    workspace = db.execute("SELECT workspace FROM scope").fetchone()[0]
    owners = {r["id"]: r for r in db.execute("SELECT * FROM objectives")}
    contracts = {}
    for r in db.execute("SELECT * FROM contracts ORDER BY objective,version"):
        key = r["objective"], r["version"]
        contract = ObjectiveContract.from_json(r["spec"])
        _check(key == (contract.objective_id, contract.version)
               and contract.workspace == workspace and owners[key[0]]["owner"] == contract.owner)
        if key[1] != 1:
            contracts[key[0], key[1]-1].validate_successor(contract)
        contracts[key] = contract
    runs = {r["id"]: r for r in db.execute("SELECT * FROM runs")}
    actions = {}
    for r in db.execute("SELECT * FROM actions"):
        fields = json.loads(r["intent"])
        intent = action_type(**fields)
        run = runs[r["run"]]
        _check(intent.action_id == r["id"] and intent.run_id == run["id"]
               and intent.caller == run["caller"]
               and fields.keys() == action_type.__dataclass_fields__.keys()
               and json.dumps(fields, sort_keys=True, separators=(",", ":")) == r["intent"]
               and intent.effect_key(SimpleNamespace(task_id=run["task"])) == r["effect"])
        if intent.kind == "checkpoint":
            _check(run["task"])
        actions[r["id"]] = (intent, r)

    versions, modes, phases, states, claims, spent = {}, {}, {}, {}, {}, {}
    stop_inputs = set()
    replacement = None
    for index, change in enumerate(db.execute("SELECT * FROM changes ORDER BY seq"), 1):
        oid, version = change["objective"], change["version"]
        rid, aid, event = change["run"], change["action"], change["event"]
        contract = contracts[oid, version]
        _check(change["seq"] == index)
        if replacement is not None:
            _check(aid is not None and event == "queued" and can_supersede(replacement, actions[aid][0]))
            replacement = None
        if rid is None:
            _check(aid is None and change["actor"] == contract.owner)
            if event == "registered":
                _check(oid not in versions and version == 1)
                versions[oid], modes[oid] = 1, "active"
            elif event == "amended":
                _check(version == versions[oid]+1 and modes[oid] != "revoked")
                versions[oid] = version
            else:
                _check(event in ("paused", "active", "revoked") and modes[oid] != "revoked"
                       and versions[oid] == version)
                modes[oid] = event
            continue
        run = runs[rid]
        _check((oid, version, change["actor"]) == (run["objective"], run["version"], run["caller"]))
        if aid is None:
            if event == "assigned":
                _check(rid not in phases and versions[oid] == version and modes[oid] == "active")
                parent = run["parent"]
                if parent is not None:
                    _check(parent in phases and runs[parent]["objective"] == oid and runs[parent]["version"] == version)
                _check(run["depth"] == (runs[parent]["depth"]+1 if parent else 0))
                phases[rid] = ("created", "", "")
            else:
                phase, thread, turn = phases[rid]
                _check((event in _FINAL and phase == "running") or (event == "retired" and phase == "ready"))
                phases[rid] = (event, thread, turn)
            continue

        action, row = actions[aid]
        _check(action.run_id == rid and event in _TRANSITIONS.get(states.get(aid), ()))
        key = row["effect"]
        if event == "queued":
            _check(key not in claims)
            if action.kind == "stop":
                _check((rid, action.input_ref) not in stop_inputs)
                stop_inputs.add((rid, action.input_ref))
            claims[key] = aid
        _check(claims[key] == aid)
        if event == "superseded":
            _check(action.kind == "reply")
            replacement = action
            del claims[key]
        if event == "rejected" and action.kind == "stop":
            del claims[key]
        if event == "reserved":
            if action.kind not in ("stop", "checkpoint"):
                _check(versions[oid] == version and modes[oid] == "active")
            if action.units:
                spent[oid] = spent.get(oid, 0) + action.units
                _check(spent[oid] <= contract.max_units)
        phases[rid] = _advance(action, event, row, phases[rid])
        states[aid] = event

    _check(replacement is None and versions.keys() == owners.keys() and sum(versions.values()) == len(contracts))
    for oid, owner in owners.items():
        _check((owner["version"], owner["mode"]) == (versions[oid], modes[oid]))
    for rid, run in runs.items():
        _check((run["phase"], run["thread"], run["turn"]) == phases[rid])
    for aid, (action, row) in actions.items():
        state = states[aid]
        held = state not in ("queued", "superseded")
        _check(row["state"] == state and row["units"] == (action.units if held else 0))
        if state not in ("confirmed", "rejected"):
            _check(not row["thread"] and not row["turn"])
        if held and action.kind in ("create_session", "launch"):
            run = runs[action.run_id]
            ceiling = contracts[run["objective"], run["version"]].max_agents
            _check(row["capacity"] is not None and 1 <= row["capacity"] <= ceiling)
        else:
            _check(row["capacity"] is None)
