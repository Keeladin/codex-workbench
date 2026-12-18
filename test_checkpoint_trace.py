"""D23. Compare recorded checkpoint attempts with a disposable task store."""
from contextlib import contextmanager
from copy import deepcopy
from itertools import count, product
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import event_replay
import event_trace

with patch.object(sys, "path", [str(Path(__file__).resolve().parent / "packaging"), *sys.path]):
    import check_recovery as fixture
    import check_approvals


def captures(record):
    return [effect for frame in record["frames"] for effect in frame["intents"]
            if effect["kind"] == "checkpoint"]


class CheckpointTrace(unittest.TestCase):
    @contextmanager
    def scenario(self, agent, linked=True, *, fail_write=False):
        """Use the real handlers, request tickets and disk-backed workflow store."""
        with tempfile.TemporaryDirectory() as root:
            self.win, self.job = fixture.setup(Path(root), agent, linked)
            w = self.win
            for name in ("finish_streams", "refresh_git", "file_explorer", "refresh_sessions",
                         "refresh_request_controls", "final_activity_snapshot"):
                setattr(w, name, Mock())
            w.agents.final_snapshot = w.agents.say = Mock()
            w.agents.confirm = lambda title, message, confirm, label: confirm()
            w.pending = {}
            w.rpc.request.side_effect = count(101)
            self.turn = dict(id=fixture.TURN, status="interrupted", itemsView="full", items=[])
            self.store = w.workflow.store
            self.task = self.store.load()["tasks"][0]["id"] if linked else None
            self.writes = []
            save = self.store.save

            def observe(board):
                # Count changes at the persistence boundary. Saving a pending
                # outcome or updating a task alone creates no checkpoint intent.
                before = {c["id"]: c for c in self.store.load()["checkpoints"]}
                for entry in board["checkpoints"]:
                    if before.get(entry["id"]) != entry:
                        mode = "refresh" if entry["id"] in before else "create"
                        self.writes.append((mode, deepcopy(entry)))
                        if fail_write:
                            raise OSError("Synthetic checkpoint write failure")
                return save(board)

            with patch.object(self.store, "save", side_effect=observe), \
                    patch("gi.repository.GLib.timeout_add_seconds", return_value=78), \
                    patch("gi.repository.GLib.source_remove"):
                self.trace = event_trace.start(w)
                yield

    def complete(self):
        fixture.deliver(self.win, dict(method="turn/completed",
                                      params=dict(threadId=fixture.THREAD, turn=self.turn)))

    def check_writes(self, *modes):
        self.assertEqual([mode for mode, _ in self.writes], list(modes))
        record = self.trace.snapshot()
        self.assertEqual(record["dropped"], 0)
        effects = captures(record)
        self.assertEqual(len(effects), len(modes))
        for effect, (mode, item) in zip(effects, self.writes):
            self.assertEqual((item["thread"], item["turn"], item["task"]),
                             (fixture.THREAD, fixture.TURN, self.task))
            self.assertIn(" · " + self.turn["status"], item["text"])
            self.assertEqual(effect["mode"], mode)
            self.assertEqual(effect["outcome"], self.turn["status"])
            for kind in ("task", "thread", "turn"):
                self.assertEqual(effect[kind], self.trace.alias(kind, item[kind]))
                if kind != "turn":
                    self.assertNotIn(item[kind], str(record))
        self.assertEqual(len(event_replay.replay(record)), self.trace.count)
        return record

    def rejects(self, original, mutate):
        altered = deepcopy(original)
        mutate(altered)
        with self.assertRaises((ValueError, event_replay.Divergence)):
            event_replay.replay(altered)

    def test_live_binding_and_unlinked_forgeries(self):
        for agent, linked in product((False, True), repeat=2):
            with self.subTest(agent=agent, linked=linked), self.scenario(agent, linked):
                self.turn["status"] = "completed"
                self.complete()
                if linked:
                    doc = self.check_writes("create")
                    for kind in ("thread", "turn", "task", "outcome", "mode"):
                        bad = {"outcome":"failed", "mode":"refresh"}.get(kind, 1111)
                        self.rejects(doc, lambda d: captures(d)[0].update({kind:bad}))
                    self.rejects(doc, lambda d: captures(d)[0].pop("task"))
                    self.rejects(doc, lambda d: d["frames"][0]["checkpoints"].clear())
                    self.rejects(doc, lambda d: d["frames"][0]["intents"].remove(captures(d)[0]))
                else:
                    doc = self.check_writes()
                    base = dict(kind="checkpoint", thread=self.trace.alias("thread", fixture.THREAD),
                                turn=self.trace.alias("turn", fixture.TURN))
                    for override in ({}, {"turn":1111}, {"thread":1111},
                                     dict(task=12, mode="create", outcome="completed")):
                        self.rejects(doc, lambda d: d["frames"][0]["intents"].append({**base, **override}))

    def test_matching_operation_cannot_donate_a_checkpoint_to_an_unlinked_turn(self):
        for agent in (False, True):
            with self.subTest(agent=agent), self.scenario(agent):
                self.complete()
                linked = self.check_writes("create")
            with self.subTest(agent=agent), self.scenario(agent, linked=False):
                self.complete()
                doc = self.check_writes()
                def splice(d):
                    recipient = d["frames"][0]
                    recipient["checkpoints"] = deepcopy(linked["frames"][0]["checkpoints"])
                    recipient["intents"].append(deepcopy(captures(linked)[0]))
                self.rejects(doc, splice)

    def test_checkpoint_must_match_the_supervisor_and_its_capture(self):
        for agent in (False, True):
            with self.subTest(agent=agent), self.scenario(agent):
                self.turn["status"] = "failed"
                self.complete()
                doc = self.check_writes("create")
                for state in (dict(linked_task=False), dict(assignment=None),
                              dict(disputed=True), dict(activity_complete=False)):
                    self.rejects(doc, lambda d: d["frames"][0]["checkpoints"][0]["state"].update(state))
                for change in (dict(surface="chat" if agent else "agent"), dict(task=1111),
                               dict(activity=[1111, 1112]), dict(activity=None)):
                    self.rejects(doc, lambda d: d["frames"][0]["checkpoints"][0].update(change))
                for change in (dict(thread=1111), dict(outcome="interrupted"), dict(excluded=True)):
                    self.rejects(doc, lambda d: d["frames"][0]["checkpoints"][0]["evidence"].update(change))
                self.rejects(doc, lambda d: d["frames"][0]["intents"][0].update(turn=1111))

                def duplicate(d):
                    frame = d["frames"][0]
                    frame["intents"].append(deepcopy(captures(d)[0]))
                    frame["checkpoints"].append(deepcopy(frame["checkpoints"][0]))
                self.rejects(doc, duplicate)

    def test_rejected_storage_still_records_the_attempt(self):
        for agent in (False, True):
            with self.subTest(agent=agent), self.scenario(agent, fail_write=True):
                self.complete()
                self.check_writes("create")
                self.assertEqual(self.store.load()["checkpoints"], [])

    def test_completion_delayed_until_interrupt_reply(self):
        for agent in (False, True):
            with self.subTest(agent=agent), self.scenario(agent):
                if agent:
                    self.win.agents.stop_dialog()
                else:
                    self.win.stop_turn()
                self.win.rpc.request.assert_called_once_with(
                    "turn/interrupt", dict(threadId=fixture.THREAD, turnId=fixture.TURN))
                self.complete()
                self.check_writes()
                fixture.deliver(self.win, dict(id=101, result={}))
                doc = self.check_writes("create")
                self.assertEqual(doc["frames"][-1]["event"], "reply")
                self.rejects(doc, lambda d: captures(d)[0].update(turn=1111))

    def completion_record(self, agent, linked, order):
        """Drive the same interrupted turn to persistence on either side of Stop."""
        with self.scenario(agent, linked):
            if order == "direct":
                self.complete()
            else:
                stop = self.win.agents.stop_dialog if agent else self.win.stop_turn
                stop()
                self.win.rpc.request.assert_called_once_with(
                    "turn/interrupt", dict(threadId=fixture.THREAD, turnId=fixture.TURN))

                def acknowledge():
                    fixture.deliver(self.win, dict(id=101, result={}))

                first, last = ((self.complete, acknowledge) if order == "completion first"
                               else (acknowledge, self.complete))
                first()
                interim = self.check_writes()
                decision = interim["frames"][-1]["decision"]
                self.assertTrue(decision["busy"])
                self.assertFalse(decision["can_checkpoint"])
                self.assertEqual(self.store.load()["checkpoints"], [])
                last()
            doc = self.check_writes("create") if linked else self.check_writes()
            self.assertEqual(len(self.store.load()["checkpoints"]), int(linked))
            final = doc["frames"][-1]
            self.assertEqual(final["event"], "reply" if order == "completion first" else "turn/completed")
            self.assertEqual(final["before"]["state"]["linked_task"], linked)
            return doc

    def test_checkpoint_ownership_at_completion_and_stop_reply(self):
        for agent, order in product((False, True), ("direct", "completion first", "reply first")):
            with self.subTest(agent=agent, order=order):
                linked = self.completion_record(agent, True, order)
                unlinked = self.completion_record(agent, False, order)
                donor = linked["frames"][-1]
                entry = unlinked["frames"][-1]["before"]["state"]
                write, = captures(linked)
                for field in ("thread", "turn"):
                    self.assertEqual(entry[field], write[field])

                # A matching attempt and proof from another task board must not
                # authorise a write for this otherwise identical unlinked turn.
                for parts in ("attempt", "proof", "both"):
                    with self.subTest(parts=parts):
                        def borrow(doc):
                            frame = doc["frames"][-1]
                            if parts != "proof":
                                frame["intents"].append(deepcopy(write))
                            if parts != "attempt":
                                frame["checkpoints"] = deepcopy(donor["checkpoints"])
                        self.rejects(unlinked, borrow)

                # Keep the write and its evidence intact. Only the execution at
                # entry to the handler differs, even when that handler is a reply.
                for field in ("linked_task", "assignment", "thread", "turn"):
                    with self.subTest(field=field):
                        value = False if field == "linked_task" else 1111
                        self.rejects(linked, lambda d: d["frames"][-1]["before"]["state"].update({field: value}))

    def test_write_cannot_move_ahead_of_completion_or_acknowledgement(self):
        for agent, order in product((False, True), ("completion first", "reply first")):
            with self.subTest(agent=agent, order=order):
                doc = self.completion_record(agent, True, order)
                for index in (0, 1):
                    def move(d):
                        target, source = d["frames"][index], d["frames"][-1]
                        write, = captures(d)
                        source["intents"].remove(write)
                        target["intents"].append(write)
                        target["checkpoints"] = source["checkpoints"]
                        source["checkpoints"] = []
                    self.rejects(doc, move)

    def test_assignment_snapshot_independent_of_checkpoint_and_proof(self):
        for agent in (False, True):
            with self.subTest(agent=agent):
                doc = self.completion_record(agent, True, "completion first")

                def retarget(d):
                    captures(d)[0]["task"] = 1111
                    d["frames"][-1]["checkpoints"][0]["task"] = 1111

                self.rejects(doc, retarget)
                self.rejects(doc, lambda d: d["frames"][-1]["assignments"].clear())
                self.rejects(doc, lambda d: d["frames"][-1]["assignments"][0].update(task=True))

    def test_terminal_launch_binds_and_saves_within_a_single_reply(self):
        from test_launch_consistency import LaunchConsistency
        for agent, linked in product((False, True), repeat=2):
            with self.subTest(agent=agent, linked=linked), tempfile.TemporaryDirectory() as home:
                win, job, _, acknowledge = LaunchConsistency().launch(
                    check_approvals, Path(home), agent, linked)
                trace = event_trace.start(win)
                with event_trace.track_action(win, job, "reply"):
                    acknowledge(dict(turn=dict(id=check_approvals.TURN, status="completed",
                                               itemsView="full", items=[])))
                doc = trace.snapshot()
                self.assertEqual(len(win.workflow.store.load()["checkpoints"]), int(linked))
                self.assertEqual(len(captures(doc)), int(linked))
                event_replay.replay(doc)
                if linked:
                    self.rejects(doc, lambda d: d["frames"][0].update(launch=None))
                    self.rejects(doc, lambda d: d["frames"][0]["launch"].update(turn=1111))

    def test_pending_recovery_uses_only_confirmed_work(self):
        for agent, newer in product((False, True), repeat=2):
            with self.subTest(agent=agent, newer=newer), self.scenario(agent):
                w, j = self.win, self.job
                if agent:
                    j.data.update(status="interrupted", runtime_status="idle", activity_incomplete=True)
                    j.live = j.policy_verified = False
                    j.evidence.remember(fixture.TURN, "interrupted")
                    w.agents.changed(True)
                    w.agents.recheck()
                else:
                    self.assertTrue(w.workflow.retain_outcome(fixture.THREAD, fixture.TURN, "interrupted"))
                    w.workflow.capture.clear()
                    w.session.select(fixture.THREAD)
                    w.recover_clicked()
                headers = [dict(self.turn, itemsView="notLoaded")]
                if newer:
                    headers.insert(0, dict(headers[0], id="B"))
                reads = []
                for i, call in enumerate(w.rpc.request.call_args_list):
                    self.assertLess(i, 8)
                    self.check_writes()
                    method, query = call.args
                    self.assertEqual(query["threadId"], fixture.THREAD)
                    if method == "thread/resume":
                        result = dict(thread=dict(id=fixture.THREAD, cwd=str(w.project),
                                                  status=dict(type="idle")),
                                      sandbox=dict(type="readOnly", networkAccess=False),
                                      approvalPolicy="on-request", approvalsReviewer="user")
                    elif method == "thread/turns/list":
                        result = dict(data=headers)
                    else:
                        self.assertEqual(method, "thread/items/list")
                        reads.append(query["turnId"])
                        result = dict(data=[])
                    fixture.deliver(w, dict(id=101 + i, result=result))
                self.assertEqual(reads, [] if newer else [fixture.TURN])
                if newer:
                    self.check_writes()
                else:
                    doc = self.check_writes("create")
                    self.rejects(doc, lambda d: captures(d)[0].update(task=1111))

    def test_delayed_git_observation_only_updates_existing_checkpoint(self):
        for agent, deleted in product((False, True), repeat=2):
            with self.subTest(agent=agent, deleted=deleted), self.scenario(agent):
                self.complete()
                self.check_writes("create")
                w = self.win
                if deleted:
                    self.assertTrue(w.workflow.mutate(lambda b: b["checkpoints"].clear()))
                activity = self.job.activity if agent else w.final_activity_snapshot.call_args.args[0]
                activity.current = SimpleNamespace(available=True, captured=1.0, head="later-observation",
                                                   files=[], partial=False)
                activity.final_snapshot_done = True
                for _ in range(2):
                    if agent:
                        w.agents.task_checkpoint(self.job, self.turn, refresh=True)
                    else:
                        w.workflow.refresh_task_checkpoint(activity)
                saved = self.store.load()["checkpoints"]
                if deleted:
                    self.assertEqual(saved, [])
                    self.check_writes("create")
                else:
                    self.assertEqual(len(saved), 1)
                    self.assertEqual(saved[0]["id"], self.writes[0][1]["id"])
                    self.assertIn("later-observation", saved[0]["text"])
                    doc = self.check_writes("create", "refresh")
                    self.assertNotIn("later-observation", str(doc))
                    self.rejects(doc, lambda d: captures(d)[1].update(thread=1111))


class RecoveredCheckpointTrace(unittest.TestCase):
    """D28. A read failure or changed reviewer can restrict a resumed turn."""

    def resume(self, case, reviewer, outage):
        w, job = case.win, case.job
        w.history, w.report_failure = Mock(), Mock()
        w.rpc.failure_reason = w.rpc.health = None
        w.disconnected()
        w.workflow.board = case.store.load()
        if job is None:
            w.session.select(fixture.THREAD)
            w.agent_activity = None
        w.rpc = Mock()
        w.rpc.request.side_effect = count(101)
        w.ready = True
        event_trace.clear(w)
        case.trace = event_trace.start(w)
        if job:
            w.agents.recheck()
        else:
            w.recover_clicked()

        # Use real RPC callbacks so each response can schedule the next read.
        reads = []
        for ticket, call in enumerate(w.rpc.request.call_args_list, 101):
            self.assertLess(ticket, 109)
            method, params = call.args
            self.assertEqual(params["threadId"], fixture.THREAD)
            if method == "thread/resume":
                result = dict(thread=dict(id=fixture.THREAD, cwd=str(w.project), status=dict(type="active")),
                              sandbox=dict(type="readOnly", networkAccess=False),
                              approvalPolicy="on-request", approvalsReviewer=reviewer)
            elif method == "thread/turns/list":
                result = dict(data=[dict(case.turn, status="inProgress", itemsView="notLoaded")])
            else:
                self.assertEqual(method, "thread/items/list")
                reads.append(params["turnId"])
                if outage:
                    fixture.deliver(w, dict(id=ticket, error=dict(code=-32603, message="No activity")))
                    continue
                result = dict(data=[])
            fixture.deliver(w, dict(id=ticket, result=result))
        self.assertEqual(reads, [fixture.TURN])
        controls = w.agents.controls(job) if job else w.controls()
        self.assertTrue(controls.can_stop)
        self.assertEqual(controls.interactive, reviewer == "user" and not outage)
        if not controls.interactive:
            self.assertFalse(controls.can_steer)
        case.check_writes()

    def recovered_record(self, agent=False, linked=True, outage=True, full=True,
                         order="direct", reviewer="user"):
        case = CheckpointTrace()
        with case.scenario(agent, linked):
            self.resume(case, reviewer, outage)
            w = case.win
            case.turn["itemsView"] = "full" if full else "notLoaded"
            if order == "direct":
                case.turn["status"] = "completed"
                case.complete()
            else:
                ticket = 101 + w.rpc.request.call_count
                stop = w.agents.stop_dialog if agent else w.stop_turn
                stop()
                self.assertEqual(w.rpc.request.call_args.args, (
                    "turn/interrupt", dict(threadId=fixture.THREAD, turnId=fixture.TURN)))

                def acknowledge():
                    fixture.deliver(w, dict(id=ticket, result={}))

                first, last = ((case.complete, acknowledge) if order == "completion first"
                               else (acknowledge, case.complete))
                first()
                case.check_writes()
                last()
            w.rpc.respond.assert_not_called()
            w.rpc.reject.assert_not_called()
            # Chat can hydrate missing activity from the completion itself.
            # Agents with a failed activity read defer to a separate Recheck.
            save = linked and (not outage or (full and not agent))
            self.assertEqual(case.store.load()["checkpoints"], [entry for _, entry in case.writes])
            return case.check_writes("create") if save else case.check_writes()

    def test_recovered_chat_requires_the_matching_link_and_terminal_proof(self):
        for reviewer, order in product(("user", "auto_review"), ("direct", "completion first", "reply first")):
            outage = reviewer == "user"
            doc = self.recovered_record(outage=outage, full=outage, order=order, reviewer=reviewer)
            frame = doc["frames"][-1]
            entry = frame["before"]["state"]
            self.assertTrue(entry["adopted"] and entry["linked_task"])
            self.assertIsNone(entry["assignment"])
            self.assertTrue(frame["checkpoints"][0]["state"]["activity_complete"])
            # Hold the write and other evidence fixed, changing one fact at a time.
            for path, value in (
                (("assignments",), []),
                (("assignments", 0, "task"), 1111),
                (("assignments", 0, "turn"), 1111),
                (("assignments", 0, "thread"), 1111),
                (("before", "state", "linked_task"), False),
                (("before", "state", "adopted"), False),
                (("before", "state", "assignment"), 1111),
                (("before", "state", "turn"), 1111),
                (("before", "state", "thread"), 1111),
                (("before", "state", "superseded"), True),
                (("before", "state", "disputed"), True),
                (("before", "evidence", "excluded"), True),
                (("before", "evidence", "thread"), 1111),
                (("checkpoints", 0, "state", "activity_complete"), False),
                (("checkpoints", 0, "state", "assignment"), None),
                (("checkpoints", 0, "activity"), [1111, 1112]),
                (("checkpoints", 0, "evidence", "outcome"), "failed"),
            ):
                with self.subTest(reviewer=reviewer, order=order, altered=path):
                    mutated = deepcopy(doc)
                    target = mutated["frames"][-1]
                    for key in path[:-1]:
                        target = target[key]
                    target[path[-1]] = value
                    with self.assertRaises(event_replay.Divergence):
                        event_replay.replay(mutated)

    def test_only_adopted_chat_can_lack_a_live_assignment(self):
        for agent in (False, True):
            with self.subTest(agent=agent):
                doc = self.recovered_record(agent=agent, outage=False)
                state = doc["frames"][-1]["before"]["state"]
                self.assertIsNotNone(state["turn"])
                self.assertEqual(state["assignment"], state["turn"])
                state["assignment"] = None
                with self.assertRaises(event_replay.Divergence):
                    event_replay.replay(doc)
                if agent:
                    state["adopted"] = True
                    with self.assertRaises(event_replay.Divergence):
                        event_replay.replay(doc)
                    state.update(turn=None, phase="unverified", adopted=False)
                    with self.assertRaises(event_replay.Divergence):
                        event_replay.replay(doc)

    def test_adopted_turn_cannot_borrow_an_in_memory_capture(self):
        from replay_policy import facts
        case = CheckpointTrace()
        with case.scenario(False, linked=False):
            self.resume(case, "user", outage=True)
            case.win.workflow.capture[(fixture.THREAD, fixture.TURN)] = {"id": "stale"}
            state = facts(case.win, None, case.trace.alias)["state"]
            self.assertTrue(state["adopted"])
            self.assertFalse(state["linked_task"])

    def test_replay_matches_store_across_recovery_and_stop_orders(self):
        for reviewer, order in product(("user", "auto_review"), ("direct", "completion first", "reply first")):
            for agent, linked, outage, full in product((False, True), repeat=4):
                with self.subTest(reviewer=reviewer, order=order, agent=agent, linked=linked,
                                  outage=outage, full=full):
                    self.recovered_record(agent, linked, outage, full, order, reviewer)


if __name__ == "__main__":
    unittest.main()
