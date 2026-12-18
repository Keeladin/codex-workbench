"""Bounded model checks for approval delivery through both real controllers.

Run 258 traces (3,456 steps) per surface and linkage mode. Only the fixture
adapter touches Workbench. The oracle consumes event names and never
consults application policy, button state or the transport.
"""
from dataclasses import dataclass
from itertools import permutations, product
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import call


CONFLICTS = ("command", "directory", "foreign")
HISTORY = ("empty", "file", "different", "completed", "verified")


@dataclass
class Decision:
    pending: bool = False
    disputed: bool = False
    resolved: bool = False
    sent: bool = False

    @property
    def eligible(self):
        return self.pending and not self.disputed

    def apply(self, event):
        if event == "resolve":
            self.pending = False
            self.resolved = True
        elif event == "request":
            self.pending = not (self.resolved or self.sent)
        elif event in CONFLICTS:
            self.disputed = True
        elif event in HISTORY:
            # An exact live repeat alone never settles a disputed request.
            self.disputed = event != "verified"
        elif event == "click":
            if self.eligible:
                self.pending = False
                self.sent = True
        elif event not in ("exact", "stale"):
            raise ValueError(event)


def traces():
    """Cross each delivery order with repeated evidence and recovery."""
    repeats = ("exact", "request", "command", "directory")
    for conflict, order, repeat, history in product(CONFLICTS, range(3), repeats, HISTORY):
        start = ((conflict, "request"), ("request", conflict),
                 ("exact", "request", conflict))[order]
        failed = () if history == "verified" else (history, "stale", "click")
        yield (start + ("stale", "click", repeat, "request", "click") + failed
               + ("verified", "stale", "click", "click", "request", "stale"))

    # Resolution can precede the request or race with a later contradiction.
    for conflict in CONFLICTS:
        for events in permutations(("request", "exact", conflict, "resolve")):
            yield events + ("request", "stale", "click", "resolve")

    for order in permutations(("request", "exact", "click")):
        yield order + ("request", "click", "click", "resolve", "stale")


def verify_history(fixture, win, job, event):
    if event == "empty":
        items = []
    elif event == "file":
        items = [dict(id=fixture.ITEM_ID, type="fileChange", status="inProgress",
                      changes=[dict(path="test", diff="+fixture")])]
    else:
        variant = {"different": "command", "completed": "completed", "verified": "exact"}[event]
        items = [fixture.command(win, variant)]
    turn = dict(id=fixture.TURN, status="inProgress", itemsView="full", items=items)
    fixture.lookup(win, [turn], True, job=job)


class SupervisionSequences(unittest.TestCase):
    def walk(self, fixture, path, background, linked, trace):
        win, job = fixture.setup(path, background, linked)
        records = job.requests if background else win.approvals
        rid = fixture.REQUEST_ID
        decision = Decision()
        previous = []
        latest = None
        observations = []
        for step, event in enumerate(trace, 1):
            try:
                if event == "request":
                    fixture.queue(win)
                elif event == "resolve":
                    fixture.deliver(win, dict(method="serverRequest/resolved",
                                              params=dict(fixture.SCOPE, requestId=rid)))
                elif event in HISTORY:
                    verify_history(fixture, win, job, event)
                elif event == "stale":
                    # All prior buttons predate a conflict, a fresh check or
                    # resolution in these prefixes. Replay even detached ones.
                    for _, click in previous:
                        click()
                elif event == "click":
                    if rid in records:
                        fixture.snapshot(win, job)[2]()
                    elif latest:
                        latest()
                else:
                    fixture.started(win, event)

                decision.apply(event)
                present = rid in records
                eligible = False
                if present:
                    eligible, token, latest = fixture.snapshot(win, job)
                    # Preserve every earlier callback, even when an implementation
                    # accidentally reuses the same token on the restored button.
                    if event != "verified" and (not previous or token is not previous[-1][0]):
                        previous.append((token, latest))

                replies = list(win.rpc.method_calls)
                expected = [call.respond(rid, {"decision": "accept"})] if decision.sent else []
                self.assertEqual(replies, expected)
                self.assertEqual((present, eligible), (decision.pending, decision.eligible))
                observations.append((present, eligible, len(replies)))
            except Exception as error:
                surface = "Agents" if background else "chat"
                prefix = " -> ".join(trace[:step])
                raise AssertionError(f"{surface}, linked={linked}, prefix {prefix}: {error}") from error
        return observations

    def uncertain_rejection(self, fixture, root, background):
        win, job = fixture.setup(root, background, True)
        fixture.queue(win)
        _, _, old_click = fixture.snapshot(win, job)
        records = job.requests if job else win.approvals
        rid = fixture.REQUEST_ID

        def fail(ident):
            self.assertNotIn(ident, records)
            old_click()
            raise OSError("uncertain")

        win.rpc.reject.side_effect = fail
        from permission_policy import COMMAND_APPROVAL
        conflict = dict(id=rid, method=COMMAND_APPROVAL, params=dict(fixture.SCOPE, command="changed"))
        fixture.deliver(win, conflict)
        fixture.queue(win)
        fixture.deliver(win, conflict)
        old_click()
        self.assertNotIn(rid, records)
        self.assertEqual(win.rpc.method_calls, [call.reject(rid)])

    def replay(self):
        root = Path(__file__).resolve().parent
        sys.path[:0] = [str(root / "packaging"), str(root)]
        import check_approvals as fixture

        for background in (False, True):
            with tempfile.TemporaryDirectory() as directory:
                self.uncertain_rejection(fixture, Path(directory), background)
        cases = tuple(traces())
        self.assertEqual(len(cases), 258)
        self.assertEqual(len(set(cases)), len(cases))
        self.assertEqual(sum(map(len, cases)), 3456)
        runs = 0
        for linked, trace in product((False, True), cases):
            observations = []
            for background in (False, True):
                with tempfile.TemporaryDirectory() as directory:
                    observations.append(self.walk(fixture, Path(directory), background, linked, trace))
                    runs += 1
            self.assertEqual(*observations, msg=f"Interface disagreement, linked={linked}, trace={trace}")

        return runs

    def test_generated_decision_sequences(self):
        # Discovery can import GTK, backend paths and the comparison tools
        # before this test runs. Start clean and keep user data out of scope.
        with tempfile.TemporaryDirectory(prefix="supervision-") as profile:
            env = dict(HOME=profile, TMPDIR=profile, CODEX_HOME=str(Path(profile) / "codex"),
                       PATH=os.defpath, GTK_A11Y="none", GSETTINGS_BACKEND="memory")
            result = subprocess.run([sys.executable, "-IB", str(Path(__file__).resolve()), "--replay"],
                                    cwd=profile, env=env, capture_output=True, text=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("1032 controller runs passed", result.stdout)


if __name__ == "__main__":
    if sys.argv[1:] == ["--replay"]:
        print(f"{SupervisionSequences().replay()} controller runs passed")
    else:
        unittest.main()
