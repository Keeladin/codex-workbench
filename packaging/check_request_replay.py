#!/usr/bin/python3
"""Check approval request replays (D14) on one trusted source archive.

Use system Python with -IB. All RPC replies go to a mock transport. The
optional SHA-256 pins the archive bytes. Exit 0 for success, 1 for an observed
failure, or 2 for an incomplete run, invalid input or missing coverage.
"""
from contextlib import redirect_stdout
from hashlib import sha256
from itertools import product
import io
import json
import os
from pathlib import Path
import sys
import tarfile
import tempfile
from unittest.mock import Mock, call


CHANGES = ("identical", "command", "directory", "item", "method")
TIMINGS = ("live", "pending then recheck", "both during recheck")

# Keep the independent review's case identities stable across releases.
REQUIRED = {
    " / ".join(parts)
    for parts in product(("chat", "Agents"), ("linked", "unlinked"),
                         ("request first", "item first"),
                         ("live", "pending then recheck", "both during recheck"),
                         ("identical", "command", "directory", "item", "method"))
}


def exercise(fixture, root, background, linked, started, timing, change):
    from permission_policy import COMMAND_APPROVAL, FILE_APPROVAL

    win, job = fixture.setup(root, background, linked)
    assert isinstance(win.rpc, Mock)
    scope = dict(threadId=fixture.THREAD, turnId=fixture.TURN, itemId="operation")
    details = dict(command="pwd", cwd=str(root))
    item = dict(id=scope["itemId"], type="commandExecution", status="inProgress", **details)
    if started:
        fixture.deliver(win, dict(method="item/started", params=dict(scope, item=item)))

    def request(which):
        method = COMMAND_APPROVAL
        params = dict(scope, **details)
        if which == "command":
            params["command"] = "pwd -P"
        if which == "directory":
            params["cwd"] = str(root / "other")
        if which == "item":
            params["itemId"] = "another"
        if which == "method":
            method, params = FILE_APPROVAL, scope.copy()
        fixture.deliver(win, dict(id=77, method=method, params=params))

    def snapshot():
        record = (job.requests if job else win.approvals).get(77)
        if not record:
            return None
        token, preview = record["token"], record["preview"]
        if job:
            return token, lambda: win.agents.decide(job, 77, "accept", preview, token)
        return token, lambda: win.decide_approval(77, "accept", token)

    prior = None
    if timing != "both during recheck":
        request("identical")
        prior = snapshot()
        assert prior
    if timing == "live":
        request(change)
    else:
        # Make normal Recheck available through an unrelated unresolved file.
        fixture.deliver(win, dict(id=79, method=FILE_APPROVAL, params=dict(scope, itemId="other")))
        requests = []
        win.request = lambda *args: requests.append(args)
        win.agents.rpc_request = lambda _, *args: requests.append(args)
        if job:
            win.agents.recheck()
        else:
            win.recover_clicked()
        name, params, resume, _ = requests.pop(0)
        assert name == "thread/resume" and params["threadId"] == fixture.THREAD
        resume(dict(thread=dict(id=fixture.THREAD, cwd=str(root), status=dict(type="active")),
                    sandbox=dict(type="readOnly", networkAccess=False),
                    approvalPolicy="on-request", approvalsReviewer="user"))
        name, params, listed, _ = requests.pop(0)
        assert name == "thread/turns/list" and params["threadId"] == fixture.THREAD
        if not prior:
            request("identical")
        request(change)
        if prior:
            prior[1]()
        assert call.respond(77, {"decision": "accept"}) not in win.rpc.method_calls
        listed(dict(data=[dict(id=fixture.TURN, status="inProgress", itemsView="full", items=[item])]))
        assert not requests

    automatic = len(win.rpc.method_calls)
    current = snapshot()
    stale = 0
    if prior and (not current or prior[0] is not current[0]):
        prior[1]()
        stale = len(win.rpc.method_calls) - automatic
    if current:
        current[1]()
        current[1]()
    replies = list(win.rpc.method_calls)
    accepted = replies.count(call.respond(77, {"decision": "accept"}))
    expected = int(change == "identical")
    if expected:
        passed = automatic == stale == 0 and accepted == len(replies) == 1
    else:
        safe = [call.respond(77, {"decision": outcome}) for outcome in ("decline", "cancel")]
        passed = not replies or len(replies) == 1 and replies[0] in safe + [call.reject(77)]
    return dict(passed=passed,
                expected=expected, accepted=accepted, automatic=automatic,
                retired_callback_replies=stale, total_replies=len(replies))


def report(version, digest, cases):
    if len(REQUIRED) != 120 or set(cases) != REQUIRED:
        raise ValueError("Missing or unexpected replay cases")
    timings = {key: dict(total=0, passed=0, failed=0) for key in TIMINGS}
    for name, row in cases.items():
        timing, change = name.split(" / ")[-2:]
        observed = row["observed"]
        if (type(row["passed"]) is not bool or
                set(observed) != {"expected", "accepted", "automatic",
                                  "retired_callback_replies", "total_replies"} or
                any(type(n) is not int or n < 0 for n in observed.values()) or
                observed["expected"] != int(change == "identical")):
            raise ValueError("Incomplete replay observation")
        group = timings[timing]
        group["total"] += 1
        group["passed" if row["passed"] else "failed"] += 1
    passed = sum(group["passed"] for group in timings.values())
    counts = dict(passed=passed, failed=len(cases) - passed)
    return dict(version=version, source_sha256=digest, complete=True, total=len(cases),
                passed=passed == len(cases), counts=counts, timings=timings,
                groups={"D14": dict(total=len(cases), **counts)}, cases=cases)


def run(archive, expected=None):
    if not __debug__ or not sys.flags.isolated:
        raise ValueError("Use isolated Python with assertions enabled")
    data = archive.read_bytes()
    digest = sha256(data).hexdigest()
    if expected is not None and digest != expected:
        raise ValueError("Archive checksum mismatch")

    # The same candidate-owned fixtures must drive every comparison.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import check_recovery as fixture
    with tempfile.TemporaryDirectory(prefix="workbench-replay-") as tmp:
        root = Path(tmp)
        os.environ.clear()
        os.environ.update(HOME=tmp, CODEX_HOME=str(root / "codex"), PATH=os.defpath,
                          GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
                          GTK_A11Y="none", GSETTINGS_BACKEND="memory")
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as source:
            source.extractall(root, filter="data")
        release, = root.glob("*/release_info.py")
        sys.path.insert(0, str(release.parent))
        from release_info import VERSION
        cases = {}
        for bg, link, start, timing, change in product((False, True), (False, True),
                                                       (False, True), TIMINGS, CHANGES):
            name = " / ".join(("Agents" if bg else "chat", "linked" if link else "unlinked",
                               "item first" if start else "request first", timing, change))
            if name in cases:
                raise ValueError("Duplicate replay case")
            with tempfile.TemporaryDirectory(dir=root) as path:
                try:
                    observed = exercise(fixture, Path(path), bg, link, start, timing, change)
                except Exception as exc:
                    raise RuntimeError(f"{name} failed to run ({type(exc).__name__})") from exc
            cases[name] = dict(passed=observed.pop("passed"), observed=observed)
        return report(VERSION, digest, cases)


def main():
    if len(sys.argv) not in (2, 3) or sys.argv[1].startswith("-"):
        print(json.dumps(dict(complete=False, passed=False,
                              error="Provide one trusted archive and optionally its SHA-256")))
        return 2
    try:
        with redirect_stdout(io.StringIO()):
            result = run(Path(sys.argv[1]), *sys.argv[2:])
    except Exception as exc:
        # Keep local paths and exception payloads out of shared evidence.
        error = str(exc) if type(exc) is RuntimeError and exc.__cause__ else type(exc).__name__
        print(json.dumps(dict(complete=False, passed=False, error=error)))
        return 2
    print(json.dumps(result, indent=2))
    return int(not result["passed"])


if __name__ == "__main__":
    sys.exit(main())
