"""Two independent desktop clients sharing a real private execution store."""
from pathlib import Path
from queue import Queue
import tempfile
from types import SimpleNamespace
import unittest

import desktop_orchestration as desktop


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.project = self.root / "project"
        self.project.mkdir()
        self.ui = Queue()
        self.calls, self.ok, self.bad, self.warnings = [], [], [], []
        self.first = self.client()

    def client(self):
        bridge = desktop.DesktopOrchestration(self.root / "state", self.ui.put, self.warnings.append)
        self.addCleanup(bridge.api.close, wait=True)
        self.addCleanup(bridge.close)
        return SimpleNamespace(project=self.project, preferences={}, transport_generation=1,
                               orchestration=bridge, workflow=SimpleNamespace(directory=self.root / "workflow"),
                               session=SimpleNamespace(finished=set()))

    def drain(self, ready):
        for _ in range(40):
            if ready():
                return
            self.ui.get(timeout=5)()
        self.fail("No desktop callback")

    def runs(self, client):
        rows = []
        client.orchestration.api.list_runs(str(self.project), done=rows.append, failed=rows.append)
        self.drain(lambda: rows)
        if isinstance(rows[0], Exception):
            raise rows[0]
        return rows[0]

    def submit(self, client, prompt=False):
        method = "turn/start" if prompt else "thread/start"
        params = {"threadId": "t"} if prompt else {"cwd": str(self.project)}
        before = len(self.calls) + len(self.bad)
        desktop.rpc(client, None, method, params, self.ok.append, self.bad.append,
                    request=lambda *args: self.calls.append(args), current=lambda: True,
                    policy=("read-only", "on-request"))
        self.drain(lambda: len(self.calls) + len(self.bad) > before)

    def session(self, thread):
        return {"thread": {"id": thread, "cwd": str(self.project), "status": {"type": "idle"}}}

    def test_second_client_cannot_steal_creation_or_automatically_submit(self):
        self.submit(self.first)
        other = self.client()
        self.submit(other)
        self.assertEqual((len(self.calls), len(self.bad)), (1, 1))
        self.assertEqual(sum(e.phase == "starting" for e in self.runs(other)), 1)
        self.first.orchestration.close()
        self.first.orchestration.api.close(wait=True)
        self.calls[0][2](self.session("late"))
        self.assertFalse(self.ok)
        self.submit(other)
        self.assertEqual([c[0] for c in self.calls], ["thread/start"] * 2)
        self.calls[-1][2](self.session("fresh"))
        self.drain(lambda: self.ok)
        self.assertEqual(self.ok, [self.session("fresh")])
        self.assertEqual([e.phase for e in self.runs(other)],
                         ["abandoned-unbound", "created", "retired"])

    def test_replaced_transport_fences_late_callback(self):
        self.submit(self.first)
        self.first.transport_generation += 1
        self.submit(self.first)
        self.calls[0][2](self.session("stale"))
        self.calls[-1][2](self.session("current"))
        self.drain(lambda: self.ok)
        self.assertEqual(self.ok, [self.session("current")])
        self.assertEqual([e.phase for e in self.runs(self.first)], ["abandoned-unbound", "retired"])

    def test_lost_prompt_needs_fresh_idle_and_remains_unattributed(self):
        self.submit(self.first, prompt=True)
        self.first.orchestration.close()
        self.first.orchestration.api.close(wait=True)
        other = self.client()
        desktop.observe_idle(other, None, "t")
        run, = self.runs(other)
        self.assertEqual(run.phase, "starting")
        pending = []
        desktop.lookup_pending(other, "t", pending.append)
        self.drain(lambda: pending)
        self.assertEqual(pending, [("",)])
        desktop.observe_idle(other, None, "wrong")
        self.assertEqual(self.runs(other)[0], run)
        desktop.observe_idle(other, None, "t")
        self.assertEqual(self.runs(other)[0].phase, "idle-unattributed")
        self.assertEqual(len(self.calls), 1)
        self.assertFalse(self.ok or self.warnings)
        self.submit(other, prompt=True)
        self.assertEqual(len(self.calls), 2)
        self.assertEqual([e.phase for e in self.runs(other)], ["idle-unattributed", "starting"])

    def test_stale_idle_cannot_close_a_newly_bound_turn(self):
        self.submit(self.first, prompt=True)
        pending = []
        desktop.lookup_pending(self.first, "t", pending.append)
        self.drain(lambda: pending)
        self.calls[-1][2]({"threadId": "t", "turn": {"id": "u", "status": "inProgress", "items": []}})
        self.drain(lambda: self.ok)
        desktop.observe_idle(self.first, None, "t")
        live, = self.runs(self.first)
        self.assertEqual((live.phase, live.thread, live.turn), ("running", "t", "u"))
        self.assertFalse(self.warnings or self.bad)

    def test_restart_keeps_unconfirmed_work_distinct_from_completed_agent(self):
        from workflow_model import WorkflowStore
        tree = self.root / "agent"
        tree.mkdir()
        agent = SimpleNamespace(data=dict(id="job", origin=str(self.project), cwd=str(tree),
                                          thread="second", turn="u", task="task", sandbox="read-only",
                                          approval="on-request"), evidence=SimpleNamespace(outcomes={}))
        self.first.agents = SimpleNamespace(jobs={"job": agent})
        self.submit(self.first, prompt=True)  # The Chat launch reply never arrives.
        desktop.rpc(self.first, agent, "turn/start", {"threadId": "second"},
                    self.ok.append, self.bad.append, request=lambda *args: self.calls.append(args),
                    current=lambda: True, policy=("read-only", "on-request"), task="task")
        self.drain(lambda: len(self.calls) == 2 or self.bad)
        self.assertFalse(self.bad)
        self.calls[-1][2]({"threadId": "second", "turn": {"id": "u", "status": "inProgress", "items": []}})
        self.drain(lambda: self.ok)
        responses = []
        desktop.decision(self.first, agent, 46, "decline", lambda: True,
                         lambda: responses.append("decline") or True)
        self.drain(lambda: responses)
        desktop.observe_turn(self.first, agent, "second", "u", "completed")
        self.assertEqual([r.phase for r in self.runs(self.first)], ["starting", "completed"])
        store = WorkflowStore(self.first.workflow.directory, str(self.project))
        board = store.load()
        board["checkpoints"] = [dict(id="saved", task="task", thread="second", turn="u",
                                     created="", title="Report", text="Result", workspace=str(tree))]
        store.save(board)
        original = store.read()
        # Simulate exit between the store write and notification to the ledger.
        self.first.orchestration.close()
        self.first.orchestration.api.close(wait=True)
        other = self.client()
        other.agents = SimpleNamespace(jobs={"job": agent})
        pending = []
        for _ in range(2):
            desktop.lookup_pending(other, "second", pending.append, job=agent)
        desktop.lookup_pending(other, "t", pending.append)
        self.drain(lambda: len(pending) == 3)
        self.assertEqual(pending, [(), (), ("",)])
        results = []
        def evidence(db):
            claims = [db.status(row["action"]) for row in db.changes_since()
                      if row["event"] in ("reserved", "observed")]
            return [(s.action.kind, s.state) for s in claims]
        other.orchestration.api.submit(str(self.project), evidence, done=results.append, failed=results.append)
        self.drain(lambda: results)
        self.assertEqual(results[0], [("launch", "uncertain"), ("launch", "confirmed"),
                                      ("reply", "uncertain"), ("checkpoint", "confirmed")])
        self.assertEqual(store.read(), original)
        self.assertEqual((len(self.calls), responses, self.warnings), (2, ["decline"], []))
        desktop.observe_idle(other, None, "t")
        self.assertEqual([r.phase for r in self.runs(other)], ["idle-unattributed", "completed"])

    def test_explicit_stop_after_restart_reclaims_only_unreserved_intent(self):
        from execution_ledger import Action
        self.submit(self.first, prompt=True)
        self.calls[0][2]({"threadId": "t", "turn": {"id": "u", "status": "inProgress", "items": []}})
        self.drain(lambda: self.ok)
        run, = self.runs(self.first)
        stop = Action("first-stop", run.run.run_id, "chat", "stop", "exact", "t", "u")
        saved = []
        self.first.orchestration.api.submit(str(self.project), lambda db: db.queue(stop),
                                            done=saved.append, failed=saved.append)
        self.drain(lambda: saved)
        self.assertEqual(saved[0].state, "queued")
        self.first.orchestration.close()
        self.first.orchestration.api.close(wait=True)
        other = self.client()
        self.assertEqual(self.runs(other), (run,))
        self.assertEqual(len(self.calls), 1)
        def stop_again():
            desktop.rpc(other, None, "turn/interrupt", {"threadId": "t", "turnId": "u"},
                        self.ok.append, self.bad.append, request=lambda *args: self.calls.append(args),
                        current=lambda: True, policy=("read-only", "on-request"))
        stop_again()
        self.drain(lambda: len(self.calls) == 2 or self.bad)
        self.assertEqual([x[0] for x in self.calls], ["turn/start", "turn/interrupt"])
        self.assertFalse(self.bad)
        stop_again()  # The first interrupt may have reached the runtime.
        self.drain(lambda: self.bad or len(self.calls) > 2)
        self.assertEqual(len(self.calls), 2)
