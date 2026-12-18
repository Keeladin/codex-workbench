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


if __name__ == "__main__":
    unittest.main()
