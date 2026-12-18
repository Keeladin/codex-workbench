"""Admission and recovery for owner-planned attempts. No scheduler or model calls."""
from collections import defaultdict
from dataclasses import asdict, dataclass
import unicodedata

from ledger_admission import Conflict, FINAL, Restricted, identifier


def normalise(text):
    if type(text) is not str or not text.isprintable() or not text.strip() or len(text) > 1024:
        raise ValueError("Expected a short printable observation")
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


@dataclass(frozen=True, slots=True)
class Attempt:
    """One proposed way of satisfying a stable owner criterion."""
    criterion: int
    remedy: str
    revision: str
    hypothesis: str
    expected: str
    previous: str = ""
    kind: str = "initial"
    progress: str = ""

    def __post_init__(self):
        if type(self.criterion) is not int or self.criterion < 1:
            raise ValueError("Invalid criterion")
        for text in (self.remedy, self.hypothesis, self.expected):
            normalise(text)
        identifier(self.revision)
        if type(self.kind) is not str or self.kind not in ("initial", "correction", "retry"):
            raise ValueError("Unknown attempt kind")
        if self.kind != "initial":
            identifier(self.previous)
        elif self.previous != "":
            raise ValueError("Initial attempt has no predecessor")
        if self.progress != "":
            identifier(self.progress)
            if self.kind != "correction":
                raise ValueError("Progress applies only to corrections")


@dataclass(frozen=True, slots=True)
class Assessment:
    """Receipt references provided by the trusted evaluation adapter."""
    run_id: str
    result: str
    evidence: str
    effect: str
    failure: str = ""
    progress: str = ""
    artifacts: tuple[str, ...] = ()

    def __post_init__(self):
        identifier(self.run_id)
        identifier(self.evidence)
        normalise(self.effect)
        if type(self.result) is not str or self.result not in ("passed", "failed", "disputed", "transient"):
            raise ValueError("Unknown assessment")
        if self.result != "passed":
            normalise(self.failure)
        elif self.failure != "":
            raise ValueError("A pass cannot carry a failure")
        if self.progress != "":
            identifier(self.progress)
            if self.result != "failed" or self.progress == self.evidence:
                raise ValueError("Expected distinct material evidence for a failed criterion")
        if type(self.artifacts) is not tuple or len(self.artifacts) > 256:
            raise ValueError("Invalid artifact references")
        for ref in self.artifacts:
            identifier(ref)


def validate_graph(criteria, dependencies):
    n = len(criteria)
    if type(dependencies) is not tuple or len(dependencies) != n:
        raise ValueError("Expected prerequisites for each numbered criterion")
    for edges in dependencies:
        if (type(edges) is not tuple or len(edges) > n
                or any(type(i) is not int or not 1 <= i <= n for i in edges)
                or len(set(edges)) != len(edges)):
            raise ValueError("Unknown or repeated prerequisite")
    visiting, done = set(), set()

    def visit(number):
        if number in visiting:
            raise Restricted("Dependency cycle")
        if number not in done:
            visiting.add(number)
            for parent in dependencies[number - 1]:
                visit(parent)
            visiting.remove(number)
            done.add(number)

    for number in range(1, n + 1):
        visit(number)


class Plan:
    """Rebuilt in order on one SQLite snapshot. No state crosses transactions."""

    def __init__(self, contract, dependencies):
        validate_graph(contract.criteria, dependencies)
        self.dependencies = dependencies
        self.criteria = contract.criteria
        self.scope = contract.criteria, contract.deliverables, contract.baseline
        self.obsolete = set()
        self.latest = {}
        self.attempts = {}
        self.parents = {}
        self.remedies = defaultdict(set)
        self.reports = defaultdict(list)
        self.receipts = set()
        self.passed = set()
        self.corrections = self.retries = 0

    def check_contract(self, contract):
        if (contract.criteria, contract.deliverables, contract.baseline) != self.scope:
            raise Conflict("A planned objective must preserve its criteria, deliverables and baseline")

    def retire_unsent(self, reserved):
        """An amendment closes only never-reserved work. Never refund a debit."""
        for number, rid in tuple(self.latest.items()):
            if rid in reserved or self.reports[rid]:
                continue
            self.obsolete.add(rid)
            previous = self.attempts[rid].previous
            if previous:
                self.latest[number] = previous
            else:
                del self.latest[number]
            self.remedies[number] = {normalise(a.remedy) for key, a in self.attempts.items()
                                     if a.criterion == number and key not in self.obsolete}

    def next_step(self, contract, number):
        missing = set(self.dependencies[number - 1]) - self.passed
        if missing:
            return "blocked", "Verify prerequisites " + ", ".join(map(str, sorted(missing)))
        previous = self.latest.get(number)
        if not previous:
            return "initial", "Propose an initial approach"
        if number in self.passed:
            return "passed", "Preserve the verified result"
        if not self.reports[previous]:
            return "pending", "Reconcile the exact execution and verify its result"
        report = self.reports[previous][-1]
        if report.result == "disputed":
            return "disputed", "Resolve the disputed result with fresh evidence"
        if report.result == "transient":
            if self.retries >= contract.max_retries:
                return "exhausted", "Owner must revise the retry limit or end this work"
            return "retry", "Retry only the verified transient failure on the same input"
        if self.corrections >= contract.max_corrections:
            return "exhausted", "Owner must revise the correction limit or end this work"
        return "correction", "Choose an untried remedy or cite verified progress"

    def assign(self, contract, rid, parent, attempt):
        if type(attempt) is not Attempt or attempt.criterion > len(self.criteria):
            raise Restricted("Expected a planned attempt for an existing criterion")
        number = attempt.criterion
        ancestor = parent
        while ancestor is not None:
            if self.attempts[ancestor].criterion == number:
                raise Restricted("Cannot delegate back to an ancestor criterion")
            ancestor = self.parents[ancestor]
        kind, reason = self.next_step(contract, number)
        if kind != attempt.kind:
            raise Restricted(reason)
        if attempt.previous != self.latest.get(number, ""):
            raise Conflict("Attempt must follow the last assignment for this criterion")
        remedy = normalise(attempt.remedy)
        if kind == "retry":
            prior = self.attempts[attempt.previous]
            if (attempt.revision, remedy) != (prior.revision, normalise(prior.remedy)):
                raise Restricted("A transient retry must preserve input and remedy")
            self.retries += 1
        elif kind == "correction":
            report = self.reports[attempt.previous][-1]
            if attempt.progress and attempt.progress != report.progress:
                raise Restricted("No matching evidence of progress on the preceding failure")
            if remedy in self.remedies[number] and not attempt.progress:
                raise Restricted("Already attempted. Choose a new remedy or cite verified progress")
            self.corrections += 1
        self.parents[rid] = parent
        self.latest[number] = rid
        self.attempts[rid] = attempt
        self.remedies[number].add(remedy)

    def check_action(self, action):
        if action.kind == "launch" and self.attempts[action.run_id].revision != action.input_ref:
            raise Conflict("Launch input differs from admitted revision")

    def assess(self, report, phase):
        rid = report.run_id
        number = self.attempts[rid].criterion
        prior = self.reports[rid]
        if prior:
            if prior[-1] == report:
                return False
            if prior[-1].result != "disputed" or report.result == "disputed":
                raise Conflict("Assessment already recorded")
        if phase not in FINAL and not (phase in ("rejected", "retired") and report.result == "transient"):
            raise Restricted("An exact terminal result is required before assessment")
        if report.result == "passed" and phase != "completed":
            raise Restricted("Only completed work may satisfy a criterion")
        if report.evidence in self.receipts or report.progress in self.receipts:
            raise Conflict("Assessment requires fresh evidence")
        self.receipts.add(report.evidence)
        if report.progress:
            self.receipts.add(report.progress)
        if report.result == "passed":
            self.passed.add(number)
        prior.append(report)
        return True

    def summary(self, contract, admission, now, runs):
        oid = contract.objective_id
        created, registered = admission.starts[oid]
        seconds = max(0, contract.max_seconds - (max(now, registered) - created) / 1e9)
        slots = max(0, contract.max_assignments - len(self.attempts))
        criteria = []
        for number, label in enumerate(self.criteria, 1):
            state, decision = self.next_step(contract, number)
            if state in ("initial", "correction", "retry"):
                if admission.modes[oid] != "active" or not seconds or now < registered:
                    state, decision = "inactive", "Check objective authority and time limit"
                elif not slots:
                    state, decision = "exhausted", "Owner must revise the assignment limit or end this work"
            criteria.append(dict(number=number, criterion=label, dependencies=self.dependencies[number-1],
                                 latest=self.latest.get(number), state=state, decision=decision))
        history = []
        for rid, attempt in self.attempts.items():
            reports = tuple(dict(**asdict(r), normalised_failure=normalise(r.failure) if r.failure else "")
                            for r in self.reports[rid])
            history.append(dict(**asdict(attempt), **runs[rid], reports=reports, obsolete_unsent=rid in self.obsolete))
        return dict(objective_id=oid, version=contract.version, objective=contract.objective,
                    mode=admission.modes[oid], corrections=self.corrections, retries=self.retries,
                    remaining_corrections=max(0, contract.max_corrections - self.corrections),
                    remaining_retries=max(0, contract.max_retries - self.retries),
                    remaining_assignments=slots, remaining_seconds=seconds,
                    remaining_units=max(0, contract.max_units - admission.spent[oid]),
                    criteria=tuple(criteria), history=tuple(history))
