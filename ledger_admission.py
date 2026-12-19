"""Shared admission rules for live operations and ordered ledger reconstruction.

One instance belongs to one SQLite snapshot. Replaying a history reconstructs
the claims needed to admit the next operation in that same transaction.
"""
from collections import Counter
from pathlib import PurePosixPath


class Conflict(ValueError):
    """An identity is already bound to a different intent or observation."""


class Restricted(ValueError):
    """The current state does not authorise this operation."""


STARTS = ("create_session", "launch")
FINAL = ("completed", "interrupted", "failed")


def identifier(value):
    if (type(value) is not str or not 0 < len(value) <= 512 or not value.isprintable()
            or any(c.isspace() for c in value)):
        raise ValueError("Invalid execution identifier")
    return value


def affordable(limit, spent, charge):
    """An amendment can reduce the ceiling without invalidating free work."""
    return charge == 0 or spent + charge <= limit


def require_target(action, phase, thread, turn, task):
    if action.kind == "create_session":
        valid = phase == "created"
    elif action.kind == "launch":
        valid = phase == "created" or phase == "ready" and thread == action.thread
    else:
        valid = (action.thread, action.turn) == (thread, turn)
        if action.kind == "checkpoint":
            valid = valid and bool(task) and phase in FINAL
        else:
            valid = valid and phase == "running"
    if not valid:
        raise Restricted("Action outside current execution")


class Admission:
    def __init__(self):
        self.plans = {}
        self.versions = {}
        self.modes = {}
        self.starts = {}
        self.assignments = Counter()
        self.spent = Counter()
        self.lineage = {}
        self.active = {}
        self.turns = set()

    def register(self, oid, created, observed):
        # Older writers sampled the two timestamps separately.
        if oid in self.versions or not 0 <= created <= observed:
            raise Conflict("Invalid objective start")
        self.starts[oid] = created, observed
        self.versions[oid] = 1
        self.modes[oid] = "active"

    def require_current(self, contract, observed, kind=None):
        if kind in ("stop", "checkpoint"):
            return
        oid = contract.objective_id
        created, registered = self.starts[oid]
        if (self.modes[oid] != "active" or self.versions[oid] != contract.version
                or not registered <= observed < created + contract.max_seconds * 1_000_000_000):
            raise Restricted("Objective inactive, expired or amended")

    def assign(self, contract, rid, parent, worktree, observed):
        self.require_current(contract, observed)
        # Old paths need not exist. Live callers separately resolve the worktree.
        path = PurePosixPath(worktree)
        if (path.anchor != "/" or str(path) != worktree or ".." in path.parts
                or not worktree.isprintable() or len(worktree) > 4096):
            raise Conflict("Invalid worktree identity")
        oid = contract.objective_id
        depth = 0
        if parent is not None:
            owner, version, level = self.lineage[parent]
            if (owner, version) != (oid, contract.version):
                raise Conflict("Parent outside contract")
            depth = level + 1
        if self.assignments[oid] >= contract.max_assignments or depth > contract.max_depth:
            raise Restricted("Assignment or delegation limit reached")
        self.assignments[oid] += 1
        self.lineage[rid] = oid, contract.version, depth
        return depth

    def check_action(self, contract, action, observed):
        self.require_current(contract, observed, action.kind)
        plan = self.plans.get(contract.objective_id)
        if plan is not None:
            plan.check_action(action)

    def reserve(self, contract, action, worktree, observed, *, project_limit=None):
        self.check_action(contract, action, observed)
        oid = contract.objective_id
        if not affordable(contract.max_units, self.spent[oid], action.units):
            raise Restricted("Insufficient objective usage budget")
        effective = None
        if action.kind in STARTS:
            effective = contract.max_agents
            if project_limit is not None:
                if type(project_limit) is not int or not 0 <= project_limit <= 100:
                    raise ValueError("Invalid project capacity")
                effective = min(effective, project_limit)
            # A ready session keeps its own slot when it launches the turn.
            others = [v for key, v in self.active.items() if key != action.run_id]
            if any(tree == worktree or action.thread and action.thread == thread
                   for _, tree, thread in others):
                raise Restricted("Worktree or conversation already occupied")
            if project_limit is not None and len(others) >= project_limit:
                raise Restricted("Project concurrency limit reached")
            if sum(owner == oid for owner, _, _ in others) >= effective:
                raise Restricted("Objective concurrency limit reached")
            self.active[action.run_id] = oid, worktree, action.thread
        self.spent[oid] += action.units
        return effective

    def confirm(self, rid, thread, turn):
        oid, tree, previous = self.active[rid]
        identifier(thread)
        if turn:
            identifier(turn)
        if (previous and previous != thread
                or any(other != rid and held == thread for other, (_, _, held) in self.active.items())
                or (thread, turn) in self.turns):
            raise Conflict("Execution already claimed or mismatched")
        if turn:
            self.turns.add((thread, turn))
        self.active[rid] = oid, tree, thread

    def release(self, rid):
        # Completed turns remain claimed. Spent units and assignments are cumulative.
        del self.active[rid]
