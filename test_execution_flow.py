"""State and effect contracts. These tests need no transport, display or storage."""
import unittest
from itertools import permutations

from execution_evidence import RequestLedger
from execution_flow import (END, RUNTIME, START, ExecutionFlow, Launch, Phase, validated_ack,
                            observe_review_event)
from permission_policy import COMMAND_APPROVAL, FILE_APPROVAL, FilePreviews
from reconciliation import RecheckHistory
from rpc_protocol import ProtocolError


LIVE = dict(id="a", status="inProgress", items=[])
DONE = dict(LIVE, status="interrupted")
JOIN = dict(thread=dict(id="t", status=dict(type="active")))


def event(method, **kwargs):
    return dict(method=method, params={"threadId":"t", **kwargs})


def request(ident, turn="a"):
    return dict(event("item/commandExecution/requestApproval", turnId=turn, itemId="op"), id=ident)


def runtime(status):
    return event(RUNTIME, status=dict(type=status))


class ExecutionFlowTests(unittest.TestCase):
    def test_launch_scope_before_admission(self):
        self.assertEqual(validated_ack(dict(turn=LIVE), "t", set()), LIVE)
        for result in (None, {}, dict(threadId="other", turn=LIVE), dict(turn=dict(LIVE, threadId="x")),
                       dict(turn=dict(LIVE, items=[dict(id="i", type="fileChange", turnId="b")]))):
            with self.assertRaises(ValueError):
                validated_ack(result, "t", set())
        with self.assertRaises(ValueError):
            validated_ack(dict(turn=LIVE), "t", {"a"})

    def test_inspect_unfamiliar_id_even_if_request_resolved(self):
        for sequence in permutations((event(START, turn=LIVE), event(END, turn=DONE), request(3, "b"))):
            flow = ExecutionFlow(Phase.LAUNCH, "t", 4, 3)
            ledger = RequestLedger()
            for frame in sequence:
                flow.collect(frame)
            ledger.remember(dict(threadId="t", turnId="b", requestId=3))
            self.assertIs(flow.launch_plan(LIVE, retired=set()), Launch.INSPECT)
            self.assertIs(flow.launch_plan(LIVE, retired=set(), fresh_thread=True), Launch.RECHECK)
            self.assertIs(flow.launch_plan(LIVE, retired={"b"}), Launch.BIND)
            actions = flow.drain(ledger, verified=True, turn="a")
            self.assertEqual([a.event for a in actions], [event(END, turn=DONE)])
            self.assertFalse(flow.drain(ledger, verified=True, turn="a"))

    def test_initial_idle_and_later_idle_are_distinct(self):
        start, end = event(START, turn=LIVE), event(END, turn=DONE)
        active, idle = runtime("active"), runtime("idle")
        for prefix in ((idle, active, start), (start, active, active), (active, start)):
            flow = ExecutionFlow(Phase.LAUNCH, "t", 4, 8)
            for frame in prefix:
                flow.collect(frame)
            self.assertIs(flow.launch_plan(LIVE, retired=set()), Launch.BIND)
            flow.collect(idle)
            self.assertEqual(flow.launch_runtime("a"), ("idle", False))
            flow.collect(active)
            self.assertIs(flow.launch_plan(DONE, retired=set()), Launch.RECHECK)
        for prefix in ((start, end), (start, end, idle), (start, idle), (end,)):
            flow = ExecutionFlow(Phase.LAUNCH, "t", 4, 8)
            for frame in (*prefix, active):
                flow.collect(frame)
            for ack in (LIVE, DONE):
                self.assertIs(flow.launch_plan(ack, retired=set()), Launch.RECHECK)

    def test_request_identity_is_scoped_and_survives_resolution(self):
        for method in (COMMAND_APPROVAL, FILE_APPROVAL, "item/permissions/requestApproval",
                       "item/tool/requestUserInput"):
            for status in ("idle", "systemError"):
                flow = ExecutionFlow(Phase.LAUNCH, "t", 1, 6)
                flow.collect(dict(request(4), method=method))
                flow.collect(event("serverRequest/resolved", requestId=4, turnId="a"))
                flow.collect(runtime(status))
                self.assertEqual(flow.launch_runtime("a"), (status, False))
                flow.collect(runtime("active"))
                self.assertEqual(flow.launch_runtime("a"), ("active", True))
                self.assertEqual(flow.launch_runtime("b"), ("active", False))
                for ack in (LIVE, DONE):
                    self.assertIs(flow.launch_plan(ack, retired=set()), Launch.RECHECK)

    def test_launch_preserves_latest_patch_and_disputes(self):
        scope = dict(threadId="t", turnId="a", itemId="op")
        item = dict(id="op", type="fileChange", status="inProgress",
                    changes=[dict(path="demo", diff="+old")])
        turn = dict(LIVE, items=[item])
        revision = [dict(path="demo", diff="+latest")]
        for disputed in (False, True):
            flow = ExecutionFlow(Phase.LAUNCH, "t", 1, 5)
            previews = FilePreviews()
            if disputed:
                previews.invalidate(scope)
            flow.collect(dict(request(4), method=FILE_APPROVAL))
            flow.collect(event("item/fileChange/patchUpdated", **scope, changes=revision))
            flow.collect(event(START, turn=turn))
            flow.prepare_reviews(turn, previews)
            self.assertEqual(previews.preview(FILE_APPROVAL, scope)[2], not disputed)
            if disputed:
                previews.reconcile("t", turn)
                self.assertFalse(previews.available(scope))
                previews.reconcile("t", dict(LIVE, items=[dict(item, changes=revision)]))
            self.assertEqual(previews.item(scope)["changes"], revision)
            flow.close()
            with self.assertRaises(ProtocolError):
                flow.prepare_reviews(turn, previews)

    def test_ambiguous_operation_cannot_reopen_on_a_late_start(self):
        scope = dict(threadId="t", turnId="a", itemId="op", command="pwd", cwd="/tmp")
        command = dict(id="op", type="commandExecution", status="inProgress",
                       command="pwd", cwd="/tmp")
        live = dict(LIVE, items=[command])
        for turn in (dict(live, itemsView="summary"), dict(live, status="completed"),
                     dict(LIVE, items=[{k:v for k,v in command.items() if k!="status"}]),
                     dict(LIVE, items=[dict(command, completedAtMs=1)]),
                     dict(LIVE, items=[dict(id="op", type="agentMessage")])):
            with self.subTest(turn=turn):
                previews = FilePreviews()
                flow = ExecutionFlow(Phase.LAUNCH, "t", 1, 4)
                flow.collect(event("item/started", **scope, item=command))
                flow.prepare_reviews(turn, previews)
                self.assertFalse(previews.preview(COMMAND_APPROVAL, scope)[2])
                previews.reconcile("t", turn)
                self.assertFalse(previews.preview(COMMAND_APPROVAL, scope)[2])
                previews.reconcile("t", live)
                self.assertTrue(previews.preview(COMMAND_APPROVAL, scope)[2])

    def test_launch_observes_only_the_bound_operation_before_dispatch(self):
        scope = dict(threadId="t", turnId="a", itemId="op", command="pwd", cwd="/tmp")
        command = dict(id="op", type="commandExecution", status="inProgress",
                       command="pwd", cwd="/tmp")
        live = dict(LIVE, items=[command])
        for identity, allowed in (("a", False), ("older", True)):
            flow = ExecutionFlow(Phase.LAUNCH, "t", 1, 4)
            previews = FilePreviews()
            flow.collect(request(1))
            flow.collect(event("item/started", turnId=identity, item=dict(command, cwd="/other")))
            flow.prepare_reviews(live, previews)
            self.assertEqual(previews.preview(COMMAND_APPROVAL, scope)[2], allowed)
            self.assertNotIn(("t", "older", "op"), previews.observed)

    def test_launch_cache_eviction_cannot_erase_a_contradiction(self):
        scope = dict(threadId="t", turnId="a", itemId="op", command="pwd", cwd="/tmp")
        command = dict(id="op", type="commandExecution", status="inProgress",
                       command="pwd", cwd="/tmp")
        items = [dict(command, cwd="/other")] + [dict(id=f"m{i}", type="agentMessage")
                                                for i in range(512)]
        flow = ExecutionFlow(Phase.LAUNCH, "t", 1, 4)
        previews = FilePreviews()
        flow.prepare_reviews(dict(LIVE, items=items), previews)
        self.assertLessEqual(len(previews.observed), 512)
        self.assertFalse(previews.preview(COMMAND_APPROVAL, scope)[2])
        previews.reconcile("t", dict(LIVE, items=[command]))
        self.assertTrue(previews.preview(COMMAND_APPROVAL, scope)[2])

    def test_late_snapshot_is_scoped_and_atomic(self):
        previews = FilePreviews()
        scope = dict(threadId="t", turnId="a", itemId="op", command="pwd", cwd="/tmp")
        command = dict(id="op", type="commandExecution", status="inProgress",
                       command="pwd", cwd="/tmp")
        previews.observe_turn("t", dict(LIVE, items=[command]))
        self.assertTrue(previews.preview(COMMAND_APPROVAL, scope)[2])
        changed = dict(command, command="pwd -P")
        notice = event(START, turn=dict(LIVE, items=[changed]))
        for foreign in (event(START, threadId="other", turn=notice["params"]["turn"]),
                        event(START, turn=dict(LIVE, id="older", items=[changed]))):
            self.assertFalse(observe_review_event(previews, foreign, "t", "a"))
        for bad in (changed, dict(command, id="op2", threadId="other"),
                    dict(command, id="op2", turnId="older")):
            with self.assertRaises(ValueError):
                observe_review_event(previews, event(START, turn=dict(LIVE, items=[changed, bad])), "t", "a")
        with self.assertRaises(ProtocolError):
            observe_review_event(previews, event(START, turnId="older", turn=LIVE), "t", "a")
        self.assertTrue(previews.preview(COMMAND_APPROVAL, scope)[2])
        self.assertEqual(observe_review_event(previews, notice, "t", "a"), (("t", "a", "op"),))
        # Replaying the original exact value cannot lift a dispute.
        observe_review_event(previews, event(START, turn=dict(LIVE, items=[command])), "t", "a")
        self.assertFalse(previews.preview(COMMAND_APPROVAL, scope)[2])
        previews.reconcile("t", dict(LIVE, items=[command]))
        self.assertTrue(previews.preview(COMMAND_APPROVAL, scope)[2])

    def test_late_turn_cannot_overwrite_a_newer_explicit_patch(self):
        scope = dict(threadId="t", turnId="a", itemId="op")
        updated = [dict(path="example", diff="+latest")]
        old = dict(id="op", type="fileChange", status="inProgress",
                   changes=[dict(path="example", diff="+old")])
        previews = FilePreviews()
        observe_review_event(previews, event("item/fileChange/patchUpdated", **scope, changes=updated),
                             "t", "a")
        self.assertTrue(previews.preview(FILE_APPROVAL, scope)[2])
        keys = observe_review_event(previews, event(START, turn=dict(LIVE, items=[old])), "t", "a")
        self.assertEqual(keys, (("t", "a", "op"),))
        self.assertEqual(previews.item(scope), dict(changes=updated))

    def test_recovery_uses_scoped_headers_and_discards_stale_activity(self):
        flow = ExecutionFlow(Phase.RESUME, "t", 5, 12)
        latest = event("item/agentMessage/delta", turnId="a", delta="current")
        startup = event("mcpServer/startupStatus/updated", status="ready")
        for frame in (event(START, turn=LIVE), runtime("active"),
                      event(END, turn=dict(DONE, id="older", items=[dict(id="private")])),
                      event("item/agentMessage/delta", turnId="older", delta="obsolete"),
                      startup, latest, request(1), request(2)):
            flow.collect(frame)
        self.assertNotIn("private", repr(flow.events))
        ledger = RequestLedger()
        ledger.remember(dict(threadId="t", requestId=1))
        effects = flow.drain(ledger, turn="a", verified=True)
        self.assertEqual([(e.request, e.event) for e in effects],
                         [(False, startup), (False, latest), (True, request(2))])
        self.assertFalse(flow.open or flow.events)

    def test_no_foreign_events_or_unbounded_queue(self):
        flow = ExecutionFlow(Phase.RESUME, "t", 5, 1)
        with self.assertRaises(ProtocolError):
            flow.collect(event(START, threadId="other", turn=LIVE))
        with self.assertRaises(ValueError):
            flow.collect(event(END, turn=dict(DONE, threadId="other")))
        flow.collect(request(1))
        with self.assertRaises(ProtocolError):
            flow.collect(request(2))
        self.assertEqual([e.event for e in flow.drain(RequestLedger())], [request(1)])
        with self.assertRaises(ProtocolError):
            flow.collect(request(1))

    def test_recovery_disagreement_inspects_history(self):
        flow = ExecutionFlow(Phase.RESUME, "t", 5, 4)
        self.assertFalse(flow.resume_plan([], "idle").inspect)
        self.assertFalse(flow.resume_plan([LIVE], "active").inspect)
        for rows, status in (([], "active"), ([LIVE], "idle"), ([LIVE, dict(LIVE, id="b")], "active")):
            self.assertTrue(flow.resume_plan(rows, status).inspect)
        self.assertTrue(flow.resume_plan([LIVE], "active", retired={"a"}).inspect)
        flow.collect(request(1, "b"))
        plan = flow.resume_plan([LIVE], "active")
        self.assertTrue(plan.inspect)
        self.assertEqual(plan.active, {"a"})

    def test_repeated_history_reads_are_one_shot_even_within_a_round(self):
        flow = ExecutionFlow(Phase.RESUME, "t", 5, 4)
        queued, attempts, effects = [], [], []
        flow.rounds(lambda: True, lambda: 3, lambda *args: attempts.append(args), effects.append)
        attempt, retry, failed = attempts[0]
        read = attempt.scoped(lambda *args: queued.append(args))
        read("thread/items/list", {}, effects.append, effects.append)
        queued[0][2]("page")
        queued[0][3]("late timeout")
        read("thread/items/list", {}, effects.append, effects.append)
        retry()
        queued[1][2]("stale page")
        failed("old error")
        self.assertEqual(effects, ["page"])
        self.assertEqual(len(attempts), 2)
        self.assertFalse(attempt.current())

    def test_retries_have_a_budget_and_a_generation(self):
        for cancel in ("disconnect", "finish", "limit"):
            flow = ExecutionFlow(Phase.RESUME, "t", 5, 4)
            calls, attempts, errors = [], [], []
            gen = 5
            flow.resume(lambda: flow.matches("t", gen), lambda: 0,
                        lambda *args: calls.append(args), lambda *args: attempts.append(args), errors.append)
            for i in range(3):
                self.assertEqual(len(calls), i + 1)
                method, params, done, failed = calls[i]
                self.assertEqual((method, params["threadId"]), ("thread/resume", "t"))
                done(JOIN)
                failed("timeout")
                done(JOIN)
                self.assertEqual(len(attempts), i + 1)
                _, attempt, retry, error = attempts[i]
                if i == 2:
                    if cancel == "disconnect":
                        gen += 1
                    if cancel == "finish":
                        flow.close()
                retry()
                retry()
                error("obsolete")
                self.assertFalse(attempt.current())
            self.assertEqual(errors, ["conflict"] if cancel == "limit" else [])
            self.assertEqual(len(calls), 3)

    def test_latest_evidence_is_observed_after_history_starts(self):
        flow = ExecutionFlow(Phase.RESUME, "t", 5, 4)
        rounds, disputes = [], []
        flow.rounds(lambda: True, lambda: 9, lambda r, *_: rounds.append(r), self.fail)
        history = RecheckHistory("t")
        history.append(dict(data=[DONE], nextCursor="older"))
        def check(epoch=9):
            return rounds[0].classify(history, "idle", epoch, "a", (), dispute=disputes.append)[0]
        self.assertEqual(check(), "terminal")
        self.assertEqual(check(10), "retry")
        flow.collect(request(1, "earlier"))
        self.assertEqual(check(), "scan")
        flow.collect(event(END, turn=dict(DONE, status="failed")))
        self.assertEqual(check(), "retry")
        self.assertEqual(disputes, [{"a"}])


if __name__ == "__main__":
    unittest.main()
