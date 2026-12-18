#!/usr/bin/python3
"""Reproduce D09–D12 against one trusted Workbench source archive.

Run with system Python and -IB. The fixtures exercise real controllers and
private stores with simulated widgets and RPCs. No app-server is launched.
The JSON report distinguishes passing cases (exit 0), observed failures (exit 1)
and incomplete or invalid coverage (exit 2). Run each trusted archive separately.
"""
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import sys
import tarfile
import tempfile
from types import SimpleNamespace
from unittest.mock import Mock

THREAD = "01910000-0000-7000-8000-000000000001"
TURN = "A"


def controller(cls, **state):
    """Bind the implementation without constructing a GTK surface."""
    methods = {k: v for k, v in vars(cls).items() if not k.startswith("__")
               and (callable(v) or isinstance(v, (property, staticmethod)))}
    instance = type("Controller", (), methods)()
    vars(instance).update(state)
    return instance


def setup(root, background=False, linked=True):
    from workbench import Workbench, SessionController, WorkflowPanel, ResolvedRequests, DraftStore
    from agent_pool_model import AgentJob, AgentStore, new_agent
    from agent_pool_ui import AgentPool
    from permission_policy import FilePreviews
    from session_history import HistoryLimits
    from workflow_model import WorkflowStore, record

    win = controller(Workbench, session=SessionController(), drafts=DraftStore(), project=root, ready=True,
                     workspace_selected=True, closing=False, auth_state="authenticated",
                     transport_generation=1, deferred_events=[], launch_events=[], rpc=Mock(),
                     pending_steer=None, pending_submission=None, history_limits=HistoryLimits(),
                     agent_activity=None, history_view_context=None, server_models={}, models=[],
                     active_sandbox_mode="read-only",
                     active_approval_policy="on-request", approvals={}, questions={}, review_items={},
                     file_previews=FilePreviews(), resolved_requests=ResolvedRequests(),
                     archived_draft_keys=set(), history_items={}, stream_segments={}, stream_entries={},
                     git_inspector=Mock(operation=False), integrations=Mock(blocking=False))
    for attr in ("save_draft switch_thread update_controls log set_status render_approvals "
                 "notify_turn open_agents reset_transcript render_history prepare_history "
                 "load_history request_activity_snapshot say agent_inspector finish_stream").split():
        setattr(win, attr, Mock())
    store = WorkflowStore(root / "workflow", root)
    win.workflow = controller(WorkflowPanel, owner=win, closed=False, launch_review_id=None,
                              capture={}, blocking=False, store=store, board=store.load(),
                              render=Mock(), message=Mock())
    pool = win.agents = controller(AgentPool, owner=win, store=AgentStore(root / "agents"),
                                  closed=False, jobs={}, working=False, finalizing=set(), error="",
                                  chosen=None, pending={}, request_widgets={}, view_request_key=None,
                                  render_requests=Mock(), detail=Mock(), status=Mock(), summary=Mock(),
                                  activity_btn=Mock(), output_btn=Mock())
    pool.store.load()
    pool.buttons = {key: Mock() for key in ("add", "open", "remove", "stop", "steer", "recheck")}
    for button in pool.buttons.values():
        button.get_sensitive.side_effect = lambda b=button: b.set_sensitive.call_args.args[0]
    pool.render = pool.update_actions
    task = record(title="Fixture", notes="", thread="" if background else THREAD, status="In progress")
    running = dict(id=TURN, status="inProgress", items=[], itemsView="full")
    job = None
    if background:
        tree = SimpleNamespace(path=str(root), branch="fixture", head="abc")
        data = new_agent("Fixture", "Reviewer", root, tree, "read-only", "on-request", task if linked else None)
        data.update(thread=THREAD, turn=TURN, assignment_turn=TURN, submission="attempted",
                    runtime_status="active", status="starting")
        task["agent"] = pool.chosen = data["id"]
        job = pool.jobs[data["id"]] = AgentJob(data)
        job.live = job.policy_verified = True
        pool.turn(job, running)
        assert job.assignment_verified
    else:
        s = win.session
        s.select(THREAD)
        assert s.acknowledge_submission(s.begin_submission(), running, policy=("read-only", "on-request"))
        assert s.observe_started(running)
        win.ensure_agent_turn(running)
    if linked:
        win.workflow.board["tasks"].append(task)
        store.save(win.workflow.board)
        if not background:
            win.workflow.turn_started(running)
            assert win.workflow.pending_task(TURN)
    return win, job


def deliver(win, event):
    from rpc_protocol import encode_frame, parse_frame
    win.handle_message(parse_frame(encode_frame(event)))


def lookup(win, rows, active, outage=False, job=None, inline=False):
    """Stop at the start of transcript rendering. Count only verification reads."""
    calls = []
    reads = []
    win.request = lambda *args: calls.append(args)
    win.load_history.reset_mock()
    if job:
        win.agents.rpc_request = lambda _, *args: calls.append(args)
        win.agents.recheck()
    else:
        win.recover_clicked()
    assert calls
    rounds = 0
    while calls:
        rounds += 1
        assert rounds <= 32, "Unexpected repeat requests"
        method, params, done, failed = calls.pop(0)
        assert params["threadId"] == THREAD
        if method == "thread/resume":
            thread = dict(id=THREAD, cwd=str(win.project), status=dict(type="active" if active else "idle"))
            if inline:
                thread["turns"] = rows
            done(dict(thread=thread, sandbox=dict(type="readOnly", networkAccess=False),
                      approvalPolicy="on-request", approvalsReviewer="user"))
        elif method == "thread/turns/list":
            cursor = params.get("cursor")
            assert cursor in (None, "older")
            limit = params["limit"]
            if cursor:
                done(dict(data=rows[limit:]))
            else:
                done(dict(data=rows[:limit], nextCursor="older" if len(rows) > limit else None))
        elif method == "thread/items/list":
            reads.append(params["turnId"])
            if outage:
                failed("rpc")
            else:
                done(dict(data=[]))
        else:
            raise AssertionError(method)
    assert not win.rpc.method_calls and win.load_history.call_count == int(job is None)
    return reads


def active_check(root, background, linked, variant):
    from permission_policy import COMMAND_APPROVAL
    win, job = setup(root, background, linked)
    if job:
        win.agents.disconnected()
    else:
        win.session.disconnected()
    row = dict(id=TURN, status="inProgress", itemsView="notLoaded", items=[])
    inline = variant.startswith("inline")
    if inline:
        row["itemsView"] = "full"
        if variant == "inline missing":
            del row["items"]
    reads = lookup(win, [row], True, outage=True, job=job, inline=inline)
    params = dict(threadId=THREAD, turnId=TURN, itemId="command", command="pwd", cwd=str(root))
    deliver(win, dict(id=77, method=COMMAND_APPROVAL, params=params))
    if variant.startswith("retry"):
        row["itemsView"] = "full"
        if variant == "retry missing":
            del row["items"]
        reads = lookup(win, [row], True, outage=True, job=job)
    if job:
        execution, turn = job.execution, job.data["turn"]
        decision = win.agents.can_answer_questions(77)
        assert 77 in job.requests
    else:
        execution, turn = win.session.execution, win.turn_id
        decision = bool(win.approvals[77]["accept"] and execution.can_interact)
    assert not win.rpc.method_calls
    expected = variant.endswith("empty")
    passed = (execution.can_stop and turn == TURN and execution.can_interact == expected
              and decision == expected)
    return passed, dict(reads=reads, stop=execution.can_stop, interactive=execution.can_interact,
                        decision=decision)


def live_check(root, background, linked, scope):
    from permission_policy import FILE_APPROVAL
    win, job = setup(root, background, linked)
    owner = dict(threadId="other" if scope == "thread" else THREAD,
                 turnId="B" if scope == "turn" else TURN)
    outer = dict(threadId=THREAD, turnId=TURN)
    message = dict(id="reply", type="agentMessage", text="marker", **owner)
    command = dict(id="command", type="commandExecution", command="pwd", cwd=str(root), **owner)
    deliver(win, dict(method="item/completed", params=dict(outer, item=message)))
    deliver(win, dict(method="item/started", params=dict(outer, item=command)))
    item = dict(id="file", type="fileChange", **owner,
                changes=[dict(path="fixture.txt", kind={"type": "update"}, diff="+fixture")])
    deliver(win, dict(method="item/started", params=dict(outer, item=item)))
    deliver(win, dict(id=77, method=FILE_APPROVAL, params=dict(outer, itemId="file")))
    if job:
        prompt = job.requests.get(77, {})
        eligible = bool(prompt and prompt["preview"][2] and win.agents.can_answer_questions(77))
        activity, previews = job.activity, job.file_previews
        rendered, cached = "marker" in job.output, "command" in job.items
    else:
        prompt = win.approvals.get(77, {})
        eligible = bool(prompt.get("accept") and win.session.execution.can_interact)
        activity, previews = win.agent_activity, win.file_previews
        rendered, cached = win.finish_stream.called, (THREAD, TURN, "command") in win.review_items
    actual = dict(recorded="file" in activity.operations, rendered=rendered, cached=cached, eligible=eligible,
                  preview=previews.available(dict(outer, itemId="file")))
    assert not win.rpc.method_calls
    return all(value == (scope == "valid") for value in actual.values()), actual


def retry_check(root, newer):
    from workflow_model import active_task
    win, _ = setup(root)
    assert win.workflow.retain_outcome(THREAD, TURN, "interrupted")
    win.session.select(THREAD)
    assert win.workflow.pending_outcomes(THREAD) == {TURN: "interrupted"}
    rows = [dict(id=f"B{n}", status="completed", itemsView="notLoaded", items=[])
            for n in range(newer, 0, -1)]
    rows.append(dict(id=TURN, status="interrupted", itemsView="notLoaded", items=[]))
    reads = lookup(win, rows, False)
    saved = win.workflow.store.load()
    checkpoints = [c["turn"] for c in saved["checkpoints"]]
    good = bool(active_task(saved, THREAD)) and not win.session.busy
    good &= (reads, checkpoints) == (([], []) if newer else ([TURN], [TURN]))
    return good, dict(reads=reads, checkpoints=checkpoints)


def timing_check(root, timing):
    win, job = setup(root, background=True)
    pool = win.agents
    job.data.update(status="interrupted", runtime_status="idle", activity_incomplete=True)
    job.live = job.policy_verified = False
    job.evidence.remember(TURN, "interrupted")
    pool.changed(True)
    assert job.checkpoint_pending
    requests = []
    pool.rpc_request = lambda _, *args: requests.append(args)
    pool.recheck()
    method, params, done, failed = requests.pop()
    assert method == "thread/turns/list" and params["threadId"] == THREAD
    event = dict(method="turn/started", params=dict(threadId=THREAD, turn=dict(id="B", status="inProgress")))
    if timing != "after":
        deliver(win, event)
    if timing == "during reply":
        done(dict(data=[dict(id=TURN, status="interrupted", itemsView="full", items=[])]))
    else:
        failed("rpc")
    if timing == "after":
        deliver(win, event)
    # Deliberately do not refresh the buttons in the test.
    enabled = pool.buttons["recheck"].get_sensitive()
    pool.recheck()
    target = [(name, query["threadId"]) for name, query, *_ in requests]
    passed = (enabled and target == [("thread/resume", THREAD)] and pool.blocking
              and not job.execution.can_stop and not win.workflow.store.load()["checkpoints"])
    return passed, dict(enabled=enabled, requests=[name for name, _ in target])


# Keep this inventory independent of fixture dispatch. Replacing a control
# with a different case must fail the run even if the totals are unchanged.
REQUIRED = {
    "D09": {f"D09 {role} {task} {case}" for role in ("chat", "agents")
            for task in ("linked", "unlinked")
            for case in ("outage", "inline missing", "inline empty", "retry missing", "retry empty")},
    "D10": {f"D10 {role} {task} {case}" for role in ("chat", "agents")
            for task in ("linked", "unlinked") for case in ("valid", "turn", "thread")},
    "D11": {"D11 0 newer", "D11 1 newer", "D11 13 newer"},
    "D12": {"D12 after", "D12 during reply", "D12 during error"},
}


def report(version, cases):
    expected = set().union(*REQUIRED.values())
    if len(expected) != 38 or expected != set(cases):
        raise ValueError("Missing or unexpected recovery cases")
    for result in cases.values():
        if (not isinstance(result.get("passed"), bool) or not isinstance(result.get("observed"), dict)
                or not result["observed"]):
            raise ValueError("Incomplete recovery observation")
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

    def add(name, test, *args):
        if name in cases:
            raise ValueError("Duplicate recovery case")
        with tempfile.TemporaryDirectory(dir=root) as path:
            try:
                ok, evidence = test(Path(path), *args)
            except Exception as exc:
                raise RuntimeError(f"{name} failed to run ({type(exc).__name__})") from exc
            cases[name] = dict(passed=ok, observed=evidence)

    for linked in (False, True):
        link = "linked" if linked else "unlinked"
        for background in (False, True):
            role = "agents" if background else "chat"
            for variant in ("outage", "retry missing", "retry empty", "inline missing", "inline empty"):
                add(f"D09 {role} {link} {variant}", active_check, background, linked, variant)
            for scope in ("valid", "thread", "turn"):
                add(f"D10 {role} {link} {scope}", live_check, background, linked, scope)
    for newer in (0, 1, 13):
        add(f"D11 {newer} newer", retry_check, newer)
    for timing in ("after", "during reply", "during error"):
        add("D12 " + timing, timing_check, timing)
    return report(VERSION, cases)


def run(archive):
    if not __debug__:
        raise ValueError("Fixture checks require assertions")
    with tempfile.TemporaryDirectory(prefix="workbench-review-") as directory:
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
        # Keep local paths and exception payloads out of shared evidence.
        error = str(exc) if type(exc) is RuntimeError and exc.__cause__ else type(exc).__name__
        print(json.dumps(dict(complete=False, passed=False, error=error)))
        return 2
    return int(not result["passed"])


if __name__ == "__main__":
    sys.exit(main())
