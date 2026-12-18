"""Cross-release fixtures for delegated activity, passive retries and writer scope."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock

THREAD = "01910000-0000-7000-8000-000000000001"


def _case(project, mode, case):
    from agent_pool_model import AgentJob, new_agent
    from agent_pool_ui import AgentPool
    from execution_evidence import ResolvedRequests
    import session_history
    from workflow_model import WorkflowStore, record

    if mode == "retry" and not hasattr(AgentPool, "retry_checkpoint"):
        return False, "passive retry unavailable"
    project.mkdir()
    tree = SimpleNamespace(path=str(project), branch="fixture", head="abc")
    task = record(title="Fixture", notes="", status="In progress", thread="")
    data = new_agent("Fixture", "Reviewer", project, tree, "read-only", "never", task)
    data.update(thread=THREAD, turn="A", assignment_turn="A", status="unverified", submission="attempted")
    if mode == "retry":
        data.update(status="interrupted", runtime_status="idle", activity_incomplete=True)
    task["agent"] = data["id"]
    owner = Mock(orchestration=None, preferences={}, ready=True, workspace_selected=True, pending_steer=None, transport_generation=1,
                 history_limits=getattr(session_history, "HistoryLimits", lambda: None)(), resolved_requests=ResolvedRequests())
    owner.session.busy = owner.git_inspector.operation = False
    owner.integrations.blocking = owner.workflow.blocking = False
    owner.workflow.directory = project/"workflow"
    owner.workflow.board = None
    store = WorkflowStore(owner.workflow.directory, data["origin"])
    board = store.load()
    board["tasks"].append(task)
    store.save(board)

    pool = AgentPool(owner, project/"registry")
    job = pool.jobs[data["id"]] = AgentJob(data)
    pool.final_snapshot = lambda j, turn: pool.finalizing.discard(j.data["id"])
    pool.changed(True)
    # Drive real request routing, error handling and controls. Never contact a server.
    owner.rpc.request.side_effect = range(1, 21)
    pool.recheck()
    items = [dict(id="cmd", type="commandExecution", command="fixture", status="failed", exitCode=1),
             dict(id="file", type="fileChange", status="completed", changes=[dict(path="scope.py")])]
    for item in items:
        item.update(threadId="foreign" if case == "thread" else THREAD, turnId="B" if case == "turn" else "A")
    reads = []
    for rid, call in enumerate(owner.rpc.request.call_args_list, 1):
        method, params = call.args
        if rid >= 20 or params["threadId"] != THREAD:
            raise ValueError("Unexpected agent request sequence or scope")
        if method == "thread/resume" and mode == "writer":
            target = THREAD if case == "exact" else THREAD[:-1]+"2"
            pool.message(dict(id=rid, error=dict(message=f"thread {target} already has an active writer")))
            continue
        if method == "thread/resume" and mode != "retry":
            result = dict(thread=dict(id=THREAD, cwd=str(project), status=dict(type="idle")))
        elif method == "thread/turns/list":
            row = dict(id="A", status="interrupted", itemsView="full")
            if mode != "inline":
                row.update(itemsView="notLoaded", items=[])
            elif case != "missing":
                row["items"] = [] if case == "empty" else items
            rows = [row]
            if case == "superseded":
                rows.insert(0, dict(id="B", status="completed", itemsView="notLoaded", items=[]))
            result = dict(threadId=THREAD, data=rows)
        elif method == "thread/items/list":
            target = params["turnId"]
            reads.append(target)
            rows = [dict(turnId=target, item=item) for item in items] if case != "empty" else []
            if case == "superseded":
                rows = [dict(turnId=target, item=dict(item, turnId=target)) for item in items]
            if case == "missing":
                rows = [dict(turnId=target)]
            result = dict(threadId=THREAD, turnId=target, data=rows)
        else:
            raise ValueError("Unexpected request "+method)
        pool.message(dict(id=rid, result=result))

    saved = store.load()["checkpoints"]
    retry = pool.buttons["recheck"].get_sensitive()
    notice = (pool.status.get_text()+" "+pool.detail.get_text()).replace(str(project), "").lower()
    if not owner.rpc.request.called or pool.pending or pool.error:
        return False, "agent check did not finish"
    if job.execution.can_interact or pool.buttons["steer"].get_sensitive():
        return False, "unexpected interactive authority"
    if mode == "writer":
        scoped = "another" in notice or "writer" in notice
        safe = pool.blocking and retry and not pool.can_launch() and not saved
        return bool(safe and scoped == (case == "exact")), f"writer notice={scoped}, guarded={safe}"
    if case == "superseded":
        manual = "manual" in notice or "review" in notice
        ok = not (reads or saved or retry or pool.blocking) and manual
        return ok, f"read={reads}, retry={retry}, manual={manual}"
    if case in ("missing", "thread", "turn"):
        safe = not saved and retry and (pool.blocking or getattr(job, "checkpoint_pending", False))
        return bool(safe), f"saved={len(saved)}, recheck={retry}"
    entry = saved[0] if saved else {}
    text = entry.get("text", "")
    exact = (entry.get("task"), entry.get("thread"), entry.get("turn")) == (task["id"], THREAD, "A")
    content = ("Commands observed: 0" in text if case == "empty" else
               "Commands observed: 1" in text and "failed: 1" in text and "scope.py" in text)
    ok = len(saved) == 1 and exact and content and not pool.blocking and not retry
    return ok and reads == ([] if mode == "inline" else ["A"]), f"saved={len(saved)}, scoped={exact and content}"


def agent_cases() -> dict[str, tuple[bool, str]]:
    activity = ("valid", "empty", "missing", "thread", "turn")
    cases = {"inline": activity, "paged": activity, "retry": ("exact", "superseded"), "writer": ("exact", "foreign")}
    with TemporaryDirectory(prefix="agent-comparison-", dir=Path.home()) as root:
        return {f"Agent {mode} {case}": _case(Path(root)/f"{mode}-{case}", mode, case)
                for mode, variants in cases.items() for case in variants}
