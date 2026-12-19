"""Independent expectations for sanitised, display-independent replay."""
from collections import Counter
from copy import deepcopy
from itertools import product
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

if __name__ == "__main__" and sys.argv[1:] in (["--compare-approvals"], ["--compare-transitions"]):
    source = Path(__file__).resolve().parent
    sys.path[:0] = [str(source), str(source / "packaging")]

from agent_pool_model import AgentJob, MAX_ROSTER
from execution_evidence import RequestLedger
from permission_policy import COMMAND_APPROVAL, FILE_APPROVAL, FilePreviews
from replay_policy import (facts, decide, check_decision, request_allowed, _ROSTER)
from session_controller import SessionController
from supervision import Controls, DEFAULT_AGENT_LIMIT


THREAD, TURN = "secret-thread", "secret-turn"


class Fixture:
    def __init__(self, agent=False):
        self.names = {}
        self.generation = 0
        self.online = self.workspace_selected = True
        self.pending_steer = None
        self.git_inspector = NS(operation=False)
        self.integrations = NS(blocking=False)
        self.workflow = NS(blocking=False, pending_outcomes=lambda _: {})
        self.approvals, self.questions = {}, {}
        self.resolved_requests = RequestLedger()
        self.file_previews = FilePreviews()
        self.session = SessionController()
        self.agents = NS(jobs={}, controls=self.controls, working=False, finalizing=False,
                         error=None, connected=lambda: self.online)
        self.job = None
        if agent:
            self.job = self.add(THREAD)
        else:
            self.session.select(THREAD)
            self.session.phase = "running"
            self.session.turn_id = self.session.assignment_turn = TURN

    def add(self, thread):
        job = AgentJob(dict(thread=thread, status="running", turn=TURN,
                            assignment_turn=TURN, task="secret-task"))
        job.policy_verified = job.live = True
        self.agents.jobs[thread] = job
        return job

    def controls(self, job=None):
        subject = job or self.session
        blocked = job.requests if job else self.approvals or self.questions
        return Controls(authority=subject.authority, connected=self.online,
                        generation=self.generation, steering=False, blocked=bool(blocked),
                        sandbox="read-only", approval="on-request")

    def alias(self, kind, raw):
        if raw is None:
            return None
        return self.names.setdefault((kind, raw), len(self.names) + 1)

    def snapshot(self):
        return json.loads(json.dumps(facts(self, self.job, self.alias)))

    def outcome(self):
        return decide(self.snapshot())

    def queue(self, method, ident=0):
        p = dict(threadId=THREAD, turnId=TURN, itemId="secret-item",
                 command="secret-command", cwd="/secret-path")
        previews = (self.job or self).file_previews
        if method == FILE_APPROVAL:
            previews.observe("item/fileChange/patchUpdated",
                             dict(p, changes=[dict(path="secret-name", diff="secret-patch")]))
        view = previews.preview(method, p)
        assert view[2]
        record = dict(method=method, params=p, token=object())
        if self.job:
            self.job.requests[ident] = dict(record, turn=TURN, preview=view)
        else:
            self.approvals[ident] = dict(record, title=view[0], preview=view[1],
                                         accept=view[2], warning=view[3])
        return p


class ReplayPolicy(unittest.TestCase):
    def test_offline_boundary_and_roster_limits(self):
        self.assertEqual(_ROSTER, MAX_ROSTER)
        code = """import sys
sys.path.insert(0, sys.argv[1])
import replay_policy
assert not {'gi','agent_pool_ui','backend','workbench','private_state','preferences_model','workflow_ui'} & sys.modules.keys()
"""
        subprocess.run([sys.executable, "-IB", "-c", code, str(Path(__file__).resolve().parent)],
                       check=True, timeout=10)

    def test_mirrored_stop_and_interaction_oracle(self):
        for agent, online, policy, matched, unresolved, complete, waiting, excluded in product(
                (False, True), repeat=8):
            f = Fixture(agent)
            f.online = online
            subject = f.job or f.session
            if excluded:
                subject.evidence.excluded.add(TURN)
            if waiting:
                subject.evidence.begin_interrupt(TURN, f.generation)
            if agent:
                subject.policy_verified = policy
                subject.data.update(assignment_turn=TURN if matched else "older",
                                    pending_turns=["other"] if unresolved else [],
                                    activity_incomplete=not complete)
            else:
                subject.required_policy = None if policy else ("read-only", "never")
                subject.assignment_turn = TURN if matched else "older"
                subject.activity_incomplete = not complete
                if unresolved:
                    subject.pending_turns.add("other")
            observed = f.outcome()
            stop = online and not (unresolved or waiting)
            interactive = stop and policy and matched and complete and not excluded
            target = [f.alias("connection", 0), f.alias("thread", THREAD), f.alias("turn", TURN)]
            self.assertEqual(observed["stop_target"], target if stop else None)
            self.assertEqual(observed["can_stop"], stop)
            self.assertEqual(observed["can_interact"], interactive)
            self.assertEqual(observed["can_steer"], interactive)
            self.assertEqual(observed["can_launch"], agent and interactive)
            self.assertTrue(observed["occupied"] and observed["busy"])
            self.assertFalse(observed["can_checkpoint"])

    def test_aliased_scope_and_generation_do_not_cross_reconnect(self):
        f = Fixture()
        first = f.snapshot()
        f.generation += 1
        second = f.snapshot()
        self.assertNotEqual(decide(first)["stop_target"], decide(second)["stop_target"])
        second["evidence"]["thread"] = f.alias("thread", "other")
        self.assertIsNone(decide(second)["stop_target"])
        first["evidence"]["outcome"] = "failed"
        self.assertFalse(decide(first)["can_stop"])

    def test_agent_checkpoint_eligibility_and_chat_retry(self):
        f = Fixture(True)
        f.job.data.update(status="interrupted", activity_incomplete=True)
        f.job.evidence.remember(TURN, "interrupted")
        self.assertTrue(f.outcome()["checkpoint_pending"])
        self.assertTrue(f.outcome()["can_recheck"])
        self.assertFalse(f.outcome()["busy"])
        f.job.data.update(activity_incomplete=False)
        self.assertTrue(f.outcome()["can_checkpoint"])
        f.job.data.update(checkpoint_superseded=True)
        self.assertFalse(f.outcome()["can_checkpoint"])
        chat = Fixture()
        chat.workflow.pending_outcomes = lambda _: {TURN: "failed"}
        self.assertFalse(chat.outcome()["checkpoint_pending"])
        chat.session.turn_id, chat.session.phase = None, "idle"
        self.assertTrue(chat.outcome()["checkpoint_pending"])
        self.assertTrue(chat.outcome()["can_recheck"])

    def test_busy_and_parallel_launch_are_distinct(self):
        f = Fixture(True)
        self.assertTrue(f.outcome()["can_launch"] and f.outcome()["busy"])
        for n in range(DEFAULT_AGENT_LIMIT - 1):
            peer = f.add("peer" + str(n))
        self.assertFalse(f.outcome()["can_launch"])
        peer.data["status"] = "completed"
        self.assertTrue(f.outcome()["can_launch"])
        f.agents.jobs["peer0"].policy_verified = False
        self.assertFalse(f.outcome()["can_launch"])
        chat = Fixture()
        chat.session.select(None)
        chat.git_inspector.operation = True
        self.assertFalse(chat.outcome()["busy"] or chat.outcome()["can_launch"])

    def test_concurrency_changes_are_local_to_each_snapshot(self):
        import event_trace
        from event_replay import replay

        for agent in (False, True):
            f = Fixture(agent)
            if not agent:
                f.session.select(None)
            for n in range(4 - len(f.agents.jobs)):
                f.add("peer" + str(n))
            f.preferences = {"agent_limit": 5}
            t = event_trace.start(f)
            with event_trace.track_action(f, f.job, "notification"):
                f.preferences["agent_limit"] = 1
            with event_trace.track_action(f, f.job, "notification"):
                f.preferences["agent_limit"] = 100
            f.preferences.clear()
            doc = t.snapshot()
            self.assertEqual(doc["format"], "workbench-events-v4")
            self.assertEqual([frame[side]["workspace"]["capacity"] for frame in doc["frames"]
                              for side in ("before", "after")], [5, 1, 1, 100])
            first, second = replay(doc)
            self.assertTrue(first["before"]["can_launch"])
            self.assertFalse(first["after"]["can_launch"])
            self.assertEqual(first["after"], second["before"])
            self.assertEqual(first["before"], second["after"])
            self.assertEqual(first["before"], dict(first["after"], can_launch=True))

    def test_privacy_and_decision_gates(self):
        for agent, method in product((False, True), (COMMAND_APPROVAL, FILE_APPROVAL)):
            f = Fixture(agent)
            p = f.queue(method)
            data = f.snapshot()
            rid = f.alias("request", 0)
            self.assertNotIn("secret", json.dumps([data, decide(data)]))
            self.assertTrue(request_allowed(decide(data), rid, "accept"))
            self.assertFalse(request_allowed(decide(data), rid, "answer"))
            self.assertFalse(decide(data)["can_steer"])
            for key, value in (("token", False), ("matches", False), ("shown", False),
                               ("missing", True), ("item", None)):
                candidate = deepcopy(data)
                candidate["requests"][0][key] = value
                self.assertFalse(request_allowed(decide(candidate), rid, "accept"))
                self.assertTrue(request_allowed(decide(candidate), rid, "decline"))
            data["controls"]["approval"] = "never"
            self.assertFalse(request_allowed(decide(data), rid, "accept"))
            self.assertTrue(request_allowed(decide(data), rid, "cancel"))
            f.resolved_requests.remember(dict(threadId=p["threadId"], requestId=0))
            for action in ("accept", "cancel", "decline"):
                self.assertFalse(request_allowed(f.outcome(), rid, action))

    def test_old_preview_does_not_gain_authority_or_change_live_maps(self):
        for agent in (False, True):
            f = Fixture(agent)
            p = f.queue(FILE_APPROVAL)
            previews = (f.job or f).file_previews
            previews.observe("item/fileChange/patchUpdated",
                             dict(p, changes=[dict(path="secret-name", diff="replacement")]))
            previews.expected.clear()
            state = repr(vars(previews))
            observed = f.outcome()
            self.assertEqual(repr(vars(previews)), state)
            self.assertFalse(request_allowed(observed, f.alias("request", 0), "accept"))
            self.assertTrue(request_allowed(observed, f.alias("request", 0), "decline"))

    def test_question_scope_and_held_request(self):
        for agent in (False, True):
            f = Fixture(agent)
            if agent:
                f.job.requests["0"] = dict(questions=["secret"], turn=TURN)
            else:
                f.questions["0"] = dict(questions=["secret"], threadId=THREAD, turnId=TURN)
            data = f.snapshot()
            rid = f.alias("request", "0")
            self.assertNotIn("secret", json.dumps(data))
            self.assertTrue(request_allowed(decide(data), rid, "answer"))
            self.assertFalse(request_allowed(decide(data), rid, "accept"))
            data["requests"][0]["held"] = True
            self.assertFalse(request_allowed(decide(data), rid, "answer"))
            data["requests"][0].update(held=False, turn=f.alias("turn", "another"))
            self.assertFalse(request_allowed(decide(data), rid, "answer"))
            data["state"]["activity_complete"] = False
            self.assertTrue(decide(data)["hold_request"])

    def test_shapes_are_closed_at_every_level(self):
        f = Fixture()
        f.queue(COMMAND_APPROVAL)
        data = f.snapshot()
        expected = decide(data)
        for row, check, key in ((data, decide, "requests"), (expected, check_decision, "decisions")):
            objects = [row, row[key][0]] + [v for v in row.values() if isinstance(v, dict)]
            for mapping in objects:
                mapping["extra"] = "secret"
                with self.assertRaises(ValueError):
                    check(row)
                del mapping["extra"]
                for name in list(mapping):
                    value = mapping.pop(name)
                    with self.assertRaises(ValueError):
                        check(row)
                    mapping[name] = True if type(value) is int else 1 if type(value) is bool else {}
                    with self.assertRaises(ValueError):
                        check(row)
                    mapping[name] = value
            row[key] *= 2
            with self.assertRaises(ValueError):
                check(row)

    def test_reject_malformed_aliases_and_unbounded_inputs(self):
        f = Fixture()
        f.queue(COMMAND_APPROVAL)
        data = f.snapshot()
        for bad in (True, False, -1, 0, 65536, 1.5, "private", [], {}):
            expected = decide(data)
            expected["stop_target"][0] = bad
            with self.assertRaises(ValueError):
                check_decision(expected)
            with self.assertRaises(ValueError):
                request_allowed(decide(data), bad, "accept")
            with self.assertRaises(ValueError):
                decide(dict(data, controls=dict(data["controls"], connection=bad)))
        for changes in (dict(workspace=dict(data["workspace"], peers=101)),
                        dict(requests=data["requests"] * 17),
                        dict(state=dict(data["state"], phase="secret")),
                        dict(controls=dict(data["controls"], approval="always"))):
            with self.assertRaises(ValueError):
                decide(dict(data, **changes))

    def _isolated(self, suite, verdict):
        # Use the same isolated, simulated-transport controllers as the
        # permanent comparison suites. Keep tracing instrumentation local to this
        # child process, including imports and GTK initialisation.
        with tempfile.TemporaryDirectory(prefix="replay-" + suite + "-") as directory:
            env = dict(HOME=directory, TMPDIR=directory, PATH=os.defpath,
                       GSETTINGS_BACKEND="memory", GTK_A11Y="none",
                       CODEX_HOME=str(Path(directory) / "codex"))
            result = subprocess.run([sys.executable, "-IB", str(Path(__file__).resolve()),
                                     "--compare-" + suite], env=env, cwd=directory,
                                    capture_output=True, text=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(verdict, result.stdout)

    def test_traced_approval_controllers(self):
        self._isolated("approvals", "76 approval comparisons passed")

    def test_traced_transition_controllers(self):
        self._isolated("transitions", "320 transition comparisons passed")

    def compare_transitions(self):
        import check_approvals as fixture
        import event_trace
        from event_replay import replay
        from test_transition_replay import TransitionReplay

        setup = fixture.setup
        traces = []

        def start(*args):
            win, job = setup(*args)
            traces.append(event_trace.start(win))
            return win, job

        # Reuse the original independent oracle for observable live effects.
        # Direct, malformed RPC callbacks can legitimately bypass ingress in
        # the 36 boundary cases. Every ordinary transition must be recorded.
        with patch.object(fixture, "setup", start):
            self.assertEqual(TransitionReplay().replay(), 320)
        self.assertEqual(len(traces), 36 + 320)
        self.assertTrue(all(t.count for t in traces[36:]))
        for trace in traces:
            self.assertEqual(trace.dropped, 0)
            if trace.count:
                self.assertEqual(len(replay(trace.snapshot())), trace.count)

    def compare_approvals(self):
        import check_approvals as fixture
        import event_trace
        from event_replay import replay

        setup, snapshot = fixture.setup, fixture.snapshot
        traces = []
        observations = Counter()

        def compare(win, job):
            trace = event_trace.current(win)
            self.assertEqual(trace.dropped, 0)
            replayed = decide(facts(win, job, trace.alias))
            c = win.agents.controls(job) if job else win.controls()
            self.assertEqual(replayed["occupied"], c.authority.occupied)
            self.assertEqual(replayed["can_stop"], c.can_stop)
            self.assertEqual(replayed["can_steer"], c.can_steer)
            self.assertEqual(replayed["can_interact"], c.interactive)
            self.assertEqual(replayed["can_checkpoint"], c.authority.execution.can_checkpoint)
            self.assertEqual(replayed["busy"], win.busy)
            self.assertEqual(replayed["can_launch"], win.agents.can_launch())
            if job:
                self.assertEqual(replayed["can_recheck"], win.agents.can_recheck(job))
            observations["controls"] += 1
            return replayed

        def start(root, background, linked):
            win, job = setup(root, background, linked)
            traces.append(event_trace.start(win))
            compare(win, job)
            observations[background, linked] += 1
            return win, job

        def inspect(win, job):
            enabled, token, click = snapshot(win, job)
            request = event_trace.current(win).alias("request", fixture.REQUEST_ID)
            self.assertEqual(request_allowed(compare(win, job), request, "accept"), enabled)
            observations["buttons"] += 1
            return enabled, token, click

        with patch.object(fixture, "setup", start), patch.object(fixture, "snapshot", inspect):
            result = fixture.checks(Path.cwd())
        self.assertEqual(result["counts"], {"passed": 76, "failed": 0})
        for scenario in product((False, True), repeat=2):
            self.assertEqual(observations[scenario], 19)
        for trace in traces:
            self.assertEqual(trace.dropped, 0)
            self.assertGreater(trace.count, 0)
            record = trace.snapshot()
            self.assertEqual(len(replay(record)), trace.count)
            for frame in record["frames"]:
                before = decide(frame["before"])
                self.assertEqual(decide(frame["after"]), frame["decision"])
                for raw in (str(Path.cwd()), fixture.THREAD, "pwd", "elsewhere"):
                    self.assertNotIn(raw, json.dumps(frame))
                for intent in frame["intents"]:
                    if intent["kind"] == "response" and intent["action"] == "accept":
                        self.assertTrue(request_allowed(before, intent["request"], "accept"))
                        observations["accepted"] += 1
        self.assertEqual(observations["controls"], 268)
        self.assertEqual(observations["buttons"], 192)
        self.assertEqual(observations["accepted"], 20)


if __name__ == "__main__":
    if sys.argv[1:] == ["--compare-approvals"]:
        ReplayPolicy().compare_approvals()
        print("76 approval comparisons passed")
    elif sys.argv[1:] == ["--compare-transitions"]:
        ReplayPolicy().compare_transitions()
        print("320 transition comparisons passed")
    else:
        unittest.main()
