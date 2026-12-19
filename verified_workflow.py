"""Owner-defined implementation fan-in and verified test delivery on the API worker."""
from dataclasses import asdict, dataclass, replace
from hashlib import new
import os
import re

from assignment_queue import Assignment, _file, decode_assignment, digest, schedule, view
from cycle_policy import Assessment
from git_actions import checked
from ledger_admission import Conflict, Restricted
from private_state import read_json, write_json
from worktree_model import validate_target


def require(ok, reason):
    if not ok:
        raise Restricted(reason)


def safe(path):
    return (type(path) is str and path.isprintable() and len(path) <= 4096
            and all(p and p.casefold() not in (".", "..", ".git") for p in path.split("/")))


@dataclass(frozen=True, slots=True)
class Step:
    job: Assignment
    commands: tuple[str, ...]
    outputs: tuple[str, ...] = ()  # Empty means a test of the combined snapshot.

    def __post_init__(self):
        require(type(self.job) is Assignment and type(self.commands) is tuple
                and 0 < len(self.commands) <= 64 and all(type(c) is str and c.strip()
                and c.isprintable() and len(c) <= 512 for c in self.commands)
                and len(set(self.commands)) == len(self.commands), "Invalid mandatory commands")
        require(type(self.outputs) is tuple and len(self.outputs) <= 512
                and all(map(safe, self.outputs)), "Invalid output scope")


def git(root, *args):
    return checked(root, ["--no-replace-objects", *args], limit=8 << 20)


def manifest(root, commit):
    require(type(commit) is str and re.fullmatch("[a-f0-9]{40}|[a-f0-9]{64}", commit),
            "Expected full commit")
    require(git(root, "cat-file", "-t", commit) == b"commit\n", "Expected a commit")
    files = {}
    for record in git(root, "ls-tree", "-rz", "--full-tree", commit).split(b"\0")[:-1]:
        meta, name = record.decode().split("\t", 1)
        mode, kind, oid = meta.split()
        require(safe(name) and kind == "blob" and mode in ("100644", "100755")
                and name not in files, "Unsupported or ambiguous Git entry")
        files[name] = (mode, oid)
    return files


@dataclass(frozen=True, slots=True)
class Snapshot:
    root: str
    files: tuple
    revision: str

    def read(self, name):
        """Return exact committed bytes, never checkout contents or filtered output."""
        oid = next((o for path, _, o in self.files if path == name), None)
        if not oid:
            raise KeyError(name)
        return self._blob(oid)

    def _blob(self, oid):
        data = git(self.root, "cat-file", "blob", oid)
        header = f"blob {len(data)}\0".encode()
        require(new("sha1" if len(oid) == 40 else "sha256", header + data).hexdigest() == oid,
                "Blob identity mismatch")
        return data


@dataclass(frozen=True, slots=True)
class Proof:
    run_id: str
    thread: str
    turn: str
    revision: str
    commit: str
    commands: tuple[tuple[str, int], ...]
    evidence: tuple[str, ...]
    unresolved: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Handover:
    step: Step
    proof: Proof
    changed: tuple[str, ...]
    receipt: str


@dataclass(frozen=True, slots=True)
class Delivery:
    step: Step
    snapshot: Snapshot
    parents: tuple[Handover, ...]


@dataclass(frozen=True, slots=True)
class Progress:
    verified: tuple[Handover, ...]
    dispatched: tuple
    complete: bool


def layout(ledger, contract, steps):
    require(contract.sandbox == "workspace-write" and contract.baseline
            and type(steps) is tuple and len(steps) == len(contract.criteria)
            and all(type(s) is Step for s in steps), "Expected full pinned workflow")
    plan = ledger.plan_status(contract.objective_id)
    require(len({s.job.run.task_id for s in steps}) == len(steps), "Duplicate workflow task")
    producers = {s.job.attempt.criterion for s in steps if s.outputs}
    require(0 < len(producers) < len(steps), "Need implementation and testing")
    paths, trees = set(), set()
    for number, (s, row) in enumerate(zip(steps, plan["criteria"]), 1):
        require(s.job.attempt.criterion == number and s.job.tree.path not in trees
                and set(row["dependencies"]) == (set() if s.outputs else producers),
                "Expected ordered isolated steps and all implementation dependencies")
        trees.add(s.job.tree.path)
        for path in s.outputs:
            require(path not in paths, "Overlapping output scope")
            paths.add(path)
    for path in paths:
        parts = path.split("/")
        require(not any("/".join(parts[:i]) in paths for i in range(1, len(parts))),
                "Directory conflicts with output")
    return plan


def binding(steps):
    return digest([asdict(s) for s in steps])


def context(contract, steps):
    # Original schedules remain byte-compatible. A continuation also records
    # the excluded jobs so a later amendment can reconstruct this definition.
    retained = [asdict(s.job) for s in steps if s.job.run.version < contract.version]
    if retained:
        return dict(definition=binding(steps), retained=retained)
    return binding(steps)


def origins(ledger, contract, steps, plan):
    """Recover schedule keys for evidence only. Never use these keys for admission."""
    sources = {}
    cache = {}
    for step, row in zip(steps, plan["criteria"]):
        job = step.job
        version = job.run.version
        if version == contract.version:
            continue
        require(version < contract.version and row["latest"] == job.run.run_id
                and row["state"] == "passed", "Only verified predecessors can be retained")
        if version not in cache:
            prior = ledger.contract(contract.objective_id, version)
            limits = {k: v for k, v in asdict(contract).items() if k.startswith("max_")}
            require(replace(prior, version=contract.version, **limits) == contract,
                    "Only compatible limit amendments can inherit results")
            body = read_json(_file(ledger, prior), None)
            require(body and body["contract"] == digest(prior.to_json())
                    and body["dependencies"] == digest([r["dependencies"] for r in plan["criteria"]]),
                    "Missing or incompatible predecessor schedule")
            scope = body["workflow"]
            extra = scope["retained"] if type(scope) is dict else []
            jobs = [decode_assignment(j) for j in body["assignments"] + extra]
            jobs.sort(key=lambda j: j.attempt.criterion)
            original = tuple(replace(s, job=j) for s, j in zip(steps, jobs, strict=True))
            require(context(prior, original) == scope, "Changed workflow scope or commands")
            cache[version] = original, digest(body)
        original, key = cache[version]
        require(original[job.attempt.criterion - 1] == step, "Changed predecessor identity")
        sources[job.run.run_id] = key
    return sources


def define(ledger, contract, steps, *, caller):
    require(caller == contract.owner and ledger.contract(contract.objective_id) == contract,
            "Expected current owner")
    plan = layout(ledger, contract, steps)
    sources = origins(ledger, contract, steps, plan)
    if sources:
        # Reject missing or altered evidence before installing an immutable schedule.
        assemble(ledger, contract, None, steps, plan, sources, None, None)
    else:
        manifest(contract.workspace, contract.baseline)
    pending = tuple(s.job for s in steps if s.job.run.run_id not in sources)
    require(pending, "No outstanding work")
    return schedule(ledger, contract, pending, caller, workflow=context(contract, steps))


def store(ledger, path, body):
    with ledger._store.transaction():
        old = read_json(path, None)
        if old is not None:
            if digest(old) != digest(body):
                raise Conflict("Conflicting handover")
        else:
            write_json(path, body)
        fd = os.open(path.parent, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def inspect(delivery, execution, proof, base, first):
    step, snapshot = delivery.step, delivery.snapshot
    require(type(proof) is Proof and (proof.run_id, proof.thread, proof.turn, proof.revision)
            == (execution.run.run_id, execution.thread, execution.turn, snapshot.revision),
            "Evidence does not identify this execution and input")
    require(type(proof.commands) is tuple and len(proof.commands) == len(step.commands)
            and all(type(pair) is tuple and pair == (cmd, 0) and type(pair[1]) is int
                    for pair, cmd in zip(proof.commands, step.commands))
            and proof.unresolved == () and type(proof.evidence) is tuple
            and 0 < len(proof.evidence) <= 64 and all(type(ref) is str and ref.strip()
            and ref.isprintable() and len(ref) <= 512 for ref in proof.evidence),
            "Missing, unsuccessful or unresolved checks")
    if not step.outputs:
        require(proof.commit == "", "Test may only attest its input")
        return (), {}
    root = snapshot.root
    after = manifest(root, proof.commit)
    baseline = step.job.tree.head
    require(git(root, "rev-list", "--parents", "-1", proof.commit).decode().split()
            == [proof.commit, baseline], "Require one direct implementation commit")
    if first:
        validate_target(root, execution.run.worktree, replace(step.job.tree, head=proof.commit),
                        execution.run.caller == "agents")
    changes = {p: after.get(p) for p in base.keys() | after.keys() if base.get(p) != after.get(p)}
    require(changes and changes.keys() <= set(step.outputs), "Empty or out-of-scope change")
    return tuple(sorted(changes)), changes


def reconcile(ledger, key, contract, delivery, history, base, collect, verify):
    job = delivery.step.job
    rid = job.run.run_id
    execution = ledger.get_run(rid)
    status = ledger.status(job.action.action_id)
    require(execution.run == job.run and execution.phase == "completed"
            and ledger.expected_attempt(rid) == job.attempt and status.action == job.action
            and status.state == "confirmed" and (status.thread, status.turn)
            == (execution.thread, execution.turn), "Wrong workflow execution")
    path = ledger._store.path.parent / ("proof-" + digest([key, rid]) + ".json")
    old = read_json(path, None)
    reports = history["reports"]
    if old is None:
        require(not reports, "Missing verified receipt")
        proof = collect(delivery, execution)
        if proof is None:
            return None
    else:
        data = old["proof"]
        proof = Proof(**(data | dict(commands=tuple(map(tuple, data["commands"])),
                                      evidence=tuple(data["evidence"]), unresolved=tuple(data["unresolved"]))))
    changed, delta = inspect(delivery, execution, proof, base, not reports)
    body = dict(schedule=key, proof=asdict(proof), changes=changed,
                parents=[h.receipt for h in delivery.parents])
    token = digest(body)
    require(old is None or digest(old) == token, "Changed receipt")
    if reports:
        require(len(reports) == 1 and reports[0]["result"] == "passed"
                and reports[0]["evidence"] == token, "Unverified assessment")
    else:
        require(verify(delivery, execution, proof) is True, "Evidence not independently confirmed")
        store(ledger, path, body)
        ledger.assess(Assessment(rid, "passed", token, "Verified workflow checks"),
                      caller=contract.owner)
    return Handover(delivery.step, proof, changed, token), delta


def prepare(ledger, contract, key, steps, collect, verify):
    view(ledger, contract, key, 0, workflow=context(contract, steps))
    plan = layout(ledger, contract, steps)
    sources = origins(ledger, contract, steps, plan)
    return assemble(ledger, contract, key, steps, plan, sources, collect, verify)


def assemble(ledger, contract, key, steps, plan, sources, collect, verify):
    history = {r["run_id"]: r for r in plan["history"]}
    root = contract.workspace
    base = manifest(root, contract.baseline)
    combined = base.copy()
    parents, receipts, deliveries = [], [], {}
    for producing in (True, False):
        if not producing and len(parents) != sum(bool(s.outputs) for s in steps):
            break
        files = tuple(sorted((p, *entry) for p, entry in combined.items()))
        revision = (contract.baseline if producing else
                    digest([contract.baseline, files, [h.receipt for h in parents]]))
        snapshot = Snapshot(root, files, revision)
        for step in steps:
            if bool(step.outputs) != producing:
                continue
            job = step.job
            rid = job.run.run_id
            delivery = Delivery(step, snapshot, () if producing else tuple(parents))
            if rid not in sources:
                if key is None:
                    continue
                deliveries[job] = delivery
            row = history.get(rid)
            if row is None or row["phase"] != "completed":
                continue
            result = reconcile(ledger, sources.get(rid, key), contract, delivery, row,
                               base, collect, verify)
            if result is None:
                continue
            receipt, delta = result
            receipts.append(receipt)
            if producing:
                parents.append(receipt)
                for name, entry in delta.items():
                    if entry is None:
                        del combined[name]
                    else:
                        combined[name] = entry
    require(sources.keys() <= {h.proof.run_id for h in receipts}, "Incomplete predecessor chain")
    return deliveries, tuple(receipts)


def advance(api, contract, key, steps, *, collect, verify, current_capacity, current,
            authorise, send, done, failed, terminal=None):
    """Call on adapter startup, evidence availability, capacity and lifecycle events."""
    root = contract.workspace

    capacity = current_capacity()

    def operation(ledger):
        if terminal is not None:
            rid, thread, turn, outcome = terminal
            view(ledger, contract, key, 0, workflow=context(contract, steps))
            require(any(s.job.run == ledger.get_run(rid).run for s in steps), "Foreign terminal")
            ledger.finish(rid, thread=thread, turn=turn, outcome=outcome)
        return prepare(ledger, contract, key, steps, collect, verify)

    def ready(result):
        deliveries, receipts = result

        def check_input(job):
            # Executed on the worker after queue selection and before reservation.
            delivery = deliveries.get(job)
            require(delivery is not None, "Missing verified inputs")
            if delivery.parents:
                checked_blobs = set()
                for _, _, oid in delivery.snapshot.files:
                    if oid not in checked_blobs:
                        delivery.snapshot._blob(oid)
                        checked_blobs.add(oid)

        api.fill_slots(root, contract, key, capacity=capacity,
                       current_capacity=current_capacity, _workflow=context(contract, steps),
                       _check_input=check_input,
                       current=lambda job: job in deliveries and current(job) is True,
                       authorise=authorise, send=lambda job: send(deliveries[job]),
                       done=lambda results: done(Progress(receipts, results, len(receipts) == len(steps))),
                       failed=failed)

    return api.submit(root, operation, done=ready, failed=failed)
