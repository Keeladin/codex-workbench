"""Validate commitments against the independent ordered observations in the ledger.

This detects contradictions. It cannot authenticate a consistently replaced profile.
"""
import json
from types import SimpleNamespace

import cycle_records
from cycle_policy import Plan
from ledger_admission import Admission, FINAL, STARTS, identifier, require_target
from objective_contract import ObjectiveContract


class InconsistentLedger(ValueError):
    """An observed effect or its ownership requires independent reconciliation."""


def _check(valid):
    if not valid:
        raise InconsistentLedger("Inconsistent execution records. Preserve the ledger and reconcile before continuing.")


def permits_release(phase, thread, event):
    """Use the same occupancy transitions for live and historical evidence."""
    if event == "idle-unattributed":
        return bool(thread) and phase in ("starting", "ready", "running")
    if event == "abandoned-unbound":
        # Only create_session can reserve a start without a thread.
        return not thread and phase == "starting"
    return (event in FINAL and phase == "running") or (event == "retired" and phase == "ready")


def can_supersede(old, new):
    """Only a safer decision or a new lease on the same queued creation."""
    if old.kind == new.kind == "create_session":
        return (old.run_id == new.run_id and old.caller == new.caller
                and old.input_ref != new.input_ref and old.action_id != new.action_id)
    if old.kind != "reply" or new.kind != "reply":
        return False
    identity = ("run_id", "caller", "thread", "turn", "connection", "request_id")
    if any(getattr(old, key) != getattr(new, key) for key in identity):
        return False
    permitted = {"accept": ("decline", "cancel", "deny", "reject"),
                 "answer": ("skip", "reject")}
    return new.decision in permitted.get(old.decision, ())


_TRANSITIONS = {
    None: ("queued", "observed"),
    "queued": ("reserved", "superseded", "withheld", "observed"),
    "reserved": ("dispatched", "uncertain", "confirmed", "rejected", "withdrawn"),
    "dispatched": ("confirmed", "rejected"),
    "uncertain": ("confirmed", "rejected"),
}


def _advance(action, event, row, execution):
    """Derive occupied slots and exact receipt targets from the operation history."""
    starts = action.kind in STARTS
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
        return _verify(db, action_type)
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

    details = cycle_records.load(db)
    admission = Admission()
    versions, modes = admission.versions, admission.modes
    phases, states, claims = {}, {}, {}
    reserved_runs = set()
    stop_inputs = set()
    reply_owners = {}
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
                _check(version == 1)
                admission.register(oid, owners[oid]["created"], change["observed"])
            elif event == "planned":
                _check(oid not in admission.plans and not admission.assignments[oid])
                admission.require_current(contract, change["observed"])
                admission.plans[oid] = Plan(contract, details.pop(index))
            elif event == "amended":
                if oid in admission.plans:
                    admission.plans[oid].check_contract(contract)
                    admission.plans[oid].retire_unsent(reserved_runs)
                    _check(details.pop(index) == {})
                _check(version == versions[oid]+1 and modes[oid] != "revoked")
                versions[oid] = version
            else:
                _check(event in ("paused", "active", "revoked") and modes[oid] != "revoked"
                       and versions[oid] == version)
                modes[oid] = event
            continue
        run = runs[rid]
        if event == "assessed":
            report = details.pop(index)
            _check(aid is None and change["actor"] == contract.owner
                   and (oid, version) == (run["objective"], run["version"]) and report.run_id == rid)
            _check(admission.plans[oid].assess(report, phases[rid][0]))
            continue
        _check((oid, version, change["actor"]) == (run["objective"], run["version"], run["caller"]))
        if aid is None:
            if event in ("assigned", "planned-assignment"):
                _check((oid in admission.plans) == (event == "planned-assignment"))
                _check(rid not in phases)
                for name in (rid, run["assignment"], run["caller"]):
                    identifier(name)
                if run["task"]:
                    identifier(run["task"])
                depth = admission.assign(contract, rid, run["parent"], run["worktree"], change["observed"])
                _check(run["depth"] == depth)
                if oid in admission.plans:
                    admission.plans[oid].assign(contract, rid, run["parent"], details.pop(index))
                phases[rid] = ("created", "", "")
            else:
                phase, thread, turn = phases[rid]
                _check(permits_release(phase, thread, event))
                admission.release(rid)
                phases[rid] = (event, thread, turn)
            continue

        action, row = actions[aid]
        _check(action.run_id == rid and event in _TRANSITIONS.get(states.get(aid), ()))
        key = row["effect"]
        if event in ("queued", "reserved", "observed"):
            require_target(action, *phases[rid], run["task"])
        if event == "observed":
            _check(action.kind == "checkpoint" and row["capacity"] is None
                   and (row["thread"], row["turn"]) == (action.thread, action.turn))
            if aid not in states:
                _check(aid == "observed-" + rid and key not in claims)
                claims[key] = aid
        if event == "queued":
            admission.check_action(contract, action, change["observed"])
            _check(key not in claims)
            if action.kind == "reply":
                _check(reply_owners.setdefault(key, rid) == rid)
            if action.kind == "stop":
                _check((rid, action.input_ref) not in stop_inputs)
                stop_inputs.add((rid, action.input_ref))
            claims[key] = aid
        _check(claims[key] == aid)
        if event in ("superseded", "withheld", "withdrawn"):
            _check(action.kind == "reply" or event == "superseded" and action.kind == "create_session")
            if event == "superseded":
                replacement = action
            del claims[key]
        if event == "rejected" and action.kind == "stop":
            del claims[key]
        if event == "reserved":
            reserved_runs.add(rid)
            # The stored minimum proves an external project ceiling only
            # when it was tighter than the objective's own limit.
            capacity = row["capacity"]
            limit = capacity if capacity is not None and capacity < contract.max_agents else None
            effective = admission.reserve(contract, action, run["worktree"], change["observed"],
                                          project_limit=limit)
            _check(capacity == effective)
        if action.kind in STARTS:
            if event == "confirmed":
                admission.confirm(rid, row["thread"], row["turn"])
            elif event == "rejected":
                admission.release(rid)
        phases[rid] = _advance(action, event, row, phases[rid])
        states[aid] = event

    _check(not details)
    _check(replacement is None and versions.keys() == owners.keys() and sum(versions.values()) == len(contracts))
    for oid, owner in owners.items():
        _check((owner["version"], owner["mode"]) == (versions[oid], modes[oid]))
    for rid, run in runs.items():
        _check((run["phase"], run["thread"], run["turn"]) == phases[rid])
    for aid, (action, row) in actions.items():
        state = {"withheld": "superseded", "withdrawn": "superseded",
                 "observed": "confirmed"}.get(states[aid], states[aid])
        held = state not in ("queued", "superseded")
        _check(row["state"] == state and row["units"] == (action.units if held else 0))
        if state not in ("confirmed", "rejected"):
            _check(not row["thread"] and not row["turn"])
        if not held:
            _check(row["capacity"] is None)
    return admission
