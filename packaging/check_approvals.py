#!/usr/bin/python3
"""Check D10 and D13 on a trusted source archive using mock transport.

Run with system Python and -IB once per archive. The same release fixtures
exercise both supervisors, including the original and current button callbacks.
Exit 0 for all passing, 1 for observed failures and 2 for incomplete coverage.
"""
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import sys
import tarfile
import tempfile
from unittest.mock import call

# Use the candidate runner's fixtures consistently across the two releases.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_recovery import THREAD, TURN, setup, deliver, lookup

SCOPE = dict(threadId=THREAD, turnId=TURN)
REQUEST_ID = 77
ITEM_ID = "review"
ACCEPT = [call.respond(REQUEST_ID, {"decision": "accept"})]


def queue(win):
    from permission_policy import COMMAND_APPROVAL
    params = dict(SCOPE, itemId=ITEM_ID, command="pwd", cwd=str(win.project))
    deliver(win, dict(id=REQUEST_ID, method=COMMAND_APPROVAL, params=params))


def command(win, variant):
    item = dict(SCOPE, id=ITEM_ID, type="commandExecution", status="inProgress",
                command="pwd", cwd=str(win.project))
    if variant == "command":
        item["command"] = "pwd -P"
    elif variant == "directory":
        item["cwd"] = str(win.project / "elsewhere")
    elif variant == "completed":
        item["status"] = "completed"
    elif variant == "foreign":
        item["turnId"] = "B"
    elif variant != "exact":
        raise ValueError("Unknown command control")
    return item


def started(win, variant):
    deliver(win, dict(method="item/started", params=dict(SCOPE, item=command(win, variant))))


def snapshot(win, job):
    """Capture the arguments bound when the button was rendered."""
    if job:
        req = job.requests[REQUEST_ID]
        preview, token = req["preview"], req["token"]
        enabled = bool(preview[2] and win.agents.can_answer_questions(REQUEST_ID))

        def click():
            win.agents.decide(job, REQUEST_ID, "accept", preview, token)
    else:
        req = win.approvals[REQUEST_ID]
        token = req["token"]
        enabled = bool(req["accept"] and win.session.execution.can_interact)

        def click():
            win.decide_approval(REQUEST_ID, "accept", token)
    return enabled, token, click


def decisions(win, job, prior, expect):
    """A stale click must send nothing. Only an eligible current click may send once."""
    current, token, click = snapshot(win, job)
    assert not win.rpc.method_calls
    replaced = prior[1] is not token
    if replaced or not expect:
        prior[2]()
    stale_sent = bool(win.rpc.method_calls)
    click()
    click()
    sent = list(win.rpc.method_calls)
    good = current == expect and not stale_sent and sent == (ACCEPT if expect else [])
    observed = dict(eligible=current, replaced=replaced, stale_sent=stale_sent,
                    replies=len(sent), accepted=sent == ACCEPT)
    return good, observed


def recheck(win, job, timing, variant):
    """A same-ID file cannot establish command ownership on Recheck."""
    if timing == "before":
        started(win, "foreign")
    queue(win)
    prior = snapshot(win, job)
    if timing == "after":
        started(win, "foreign")
    blocked = not snapshot(win, job)[0]
    if variant == "file":
        items = [dict(SCOPE, id=ITEM_ID, type="fileChange", status="inProgress",
                      changes=[dict(path="file.txt", kind={"type": "update"}, diff="+fixture")])]
    elif variant == "empty":
        items = []
    else:
        items = [command(win, variant)]
    turn = dict(id=TURN, status="inProgress", itemsView="full", items=items)
    lookup(win, [turn], True, job=job)
    ok, evidence = decisions(win, job, prior, variant == "exact")
    evidence.update(blocked=blocked, initial=prior[0])
    return ok and blocked and prior[0] == (timing == "after") and evidence["replaced"], evidence


def live(win, job, timing, variant):
    """Compare the same command details before, after or repeated after a request."""
    if timing == "before":
        started(win, variant)
    elif timing == "repeat":
        started(win, "exact")
    queue(win)
    prior = snapshot(win, job)
    if timing != "before":
        started(win, variant)
    expected = variant == "exact"
    ok, evidence = decisions(win, job, prior, expected)
    evidence["initial"] = prior[0]
    # A visible decision on changed details must receive a fresh token.
    retired = expected or timing == "before" or evidence["replaced"]
    return ok and retired and prior[0] == (expected or timing != "before"), evidence


# Deliberately independent of dispatch to detect missing or substituted controls.
REQUIRED = {
    "D10": {f"D10 {role} {link} {order} {kind}" for role in ("chat", "agents")
            for link in ("linked", "unlinked") for order in ("before", "after")
            for kind in ("file", "empty", "command", "completed", "exact")},
    "D13": {f"D13 {role} {link} {order} {kind}" for role in ("chat", "agents")
            for link in ("linked", "unlinked") for order in ("before", "after", "repeat")
            for kind in ("command", "directory", "exact")},
}


def report(version, cases):
    expected = set().union(*REQUIRED.values())
    if len(expected) != 76 or expected != set(cases):
        raise ValueError("Missing or unexpected approval cases")
    for name, result in cases.items():
        fields = {"initial", "eligible", "replaced", "stale_sent", "accepted", "replies"}
        if name.startswith("D10 "):
            fields.add("blocked")
        details = result["observed"]
        if (type(result["passed"]) is not bool or set(details) != fields
                or type(details["replies"]) is not int
                or any(type(details[k]) is not bool for k in fields - {"replies"})):
            raise ValueError("Incomplete approval observation")
    groups = {}
    for key, names in REQUIRED.items():
        passed = sum(cases[name]["passed"] for name in names)
        groups[key] = dict(total=len(names), passed=passed, failed=len(names) - passed)
    failures = sum(group["failed"] for group in groups.values())
    return dict(version=version, complete=True, passed=failures == 0, total=len(cases),
                counts=dict(passed=len(cases) - failures, failed=failures), groups=groups, cases=cases)


def checks(root):
    from release_info import VERSION
    cases = {}
    for background in (False, True):
        role = "agents" if background else "chat"
        for linked in (False, True):
            link = "linked" if linked else "unlinked"
            for group, test, timings, variants in (
                ("D10", recheck, ("before", "after"), ("empty", "exact", "command", "completed", "file")),
                ("D13", live, ("before", "after", "repeat"), ("exact", "command", "directory")),
            ):
                for order in timings:
                    for kind in variants:
                        name = f"{group} {role} {link} {order} {kind}"
                        if name in cases:
                            raise ValueError("Duplicate approval case")
                        with tempfile.TemporaryDirectory(dir=root) as path:
                            try:
                                win, job = setup(Path(path), background, linked)
                                passed, observed = test(win, job, order, kind)
                            except Exception as exc:
                                raise RuntimeError(f"{name} failed to run ({type(exc).__name__})") from exc
                        cases[name] = dict(passed=passed, observed=observed)
    return report(VERSION, cases)


def run(archive):
    if not __debug__:
        raise ValueError("Fixture checks require assertions")
    with tempfile.TemporaryDirectory(prefix="workbench-approvals-") as directory:
        root = Path(directory)
        with tarfile.open(archive, "r:gz") as source:
            source.extractall(root, filter="data")
        release, = root.glob("*/release_info.py")
        os.environ.clear()
        os.environ.update(HOME=directory, PATH=os.defpath, GTK_A11Y="none",
                          GSETTINGS_BACKEND="memory", CODEX_HOME=str(root / "codex"))
        sys.path.insert(0, str(release.parent))
        return checks(root)


def main():
    if len(sys.argv) != 2 or sys.argv[1].startswith("-"):
        print(json.dumps(dict(complete=False, passed=False, error="Provide one trusted source archive")))
        return 2
    try:
        with redirect_stdout(io.StringIO()):
            result = run(Path(sys.argv[1]))
        print(json.dumps(result, indent=2))
    except Exception as exc:
        error = str(exc) if type(exc) is RuntimeError and exc.__cause__ else type(exc).__name__
        print(json.dumps(dict(complete=False, passed=False, error=error)))
        return 2
    return int(not result["passed"])


if __name__ == "__main__":
    sys.exit(main())
