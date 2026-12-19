#!/usr/bin/python3
"""Compare trusted Workbench releases with the same offline GTK and recovery fixtures.

Pass a local Git revision, a source directory or a trusted Workbench source
archive. The candidate defaults to the project containing this script. Both
versions run in separate processes with disposable application profiles.
Requires a working GTK display. No live model, account or Git checkout changes.
"""
import argparse
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import tempfile
from types import MethodType, SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]


def source(value, scratch):
    path = Path(value).resolve()
    if path.is_dir():
        return path
    if path.is_file():
        archive = tarfile.open(path, "r:gz")
    else:
        # Resolve to a commit before invoking archive. Never switch branches.
        def git(*args):
            return subprocess.check_output(["git", "-C", str(ROOT), *args])
        commit = git("rev-parse", "--verify", "--end-of-options", value+"^{commit}").decode().strip()
        archive = tarfile.open(fileobj=io.BytesIO(git("archive", "--prefix=source/", commit)))
    with archive:
        archive.extractall(scratch, filter="data")
    roots = list(scratch.glob("*/release_info.py"))
    if len(roots) != 1:
        raise ValueError("Expected a Workbench source archive with one project root")
    return roots[0].parent


def recovery(root, total):
    """Exercise AgentPool.check_job with a real GTK panel and simulated RPC replies."""
    from agent_pool_model import AgentJob, new_agent
    from agent_pool_ui import AgentPool
    from execution_evidence import ResolvedRequests
    import session_history

    project = root/str(total)
    project.mkdir()
    tree = SimpleNamespace(path=str(project), branch="fixture", head="abc")
    entry = new_agent("Fixture", "Reviewer", project, tree, "read-only", "never")
    entry.update(thread="thread", turn="T", assignment_turn="T", submission="attempted",
                 status="unverified", pending_turns=["T"])
    job = AgentJob(entry)
    limits = session_history.HistoryLimits() if hasattr(session_history, "HistoryLimits") else None
    owner = Mock(orchestration=None, preferences={}, ready=True, workspace_selected=True, pending_steer=None, transport_generation=1,
                 history_limits=limits, resolved_requests=ResolvedRequests())
    owner.session.busy = owner.git_inspector.operation = False
    owner.integrations.blocking = owner.workflow.blocking = False
    pool = AgentPool(owner, project/"registry")
    pool.jobs[entry["id"]] = job
    pool.final_snapshot = lambda j, turn: pool.finalizing.discard(j.data["id"])
    queue = []
    pool.rpc_request = lambda j, *args: queue.append(args)
    pool.check_job(job)
    reads, _ = deliver_history(project, total, queue)
    passed = (entry["status"] == "interrupted" and not pool.blocking and pool.can_launch()
              and not job.execution.can_stop and not job.execution.can_interact)
    return passed, f"{entry['status']}, {reads} item reads"


def deliver_history(project, total, queue, command=None):
    """Replay the same idle thread and scoped pages for either supervisor."""
    from rpc_protocol import MAX_FRAME

    reads = headers = 0
    count = 1 if total == "9 MiB" else total
    text = "x"*(9*1024*1024) if total == "9 MiB" else "saved"
    while queue:
        method, params, done, failed = queue.pop(0)
        if params.get("threadId") != "thread":
            raise ValueError("Unexpected thread")
        if method == "thread/resume":
            done({"thread": {"id": "thread", "cwd": str(project), "status": {"type": "idle"}}})
        elif method == "thread/turns/list":
            headers += 1
            done({"data": [{"id": "T", "status": "interrupted", "itemsView": "notLoaded", "items": []}]})
        elif method == "thread/items/list" and params["turnId"] == "T":
            reads += 1
            if len(text) > MAX_FRAME:
                # Inject the typed rejection at the transport callback boundary.
                failed("oversized")
                continue
            start = int(params.get("cursor", 0))
            end = min(start+params["limit"], count)
            rows = [{"turnId": "T", "item": {"id": str(i), "type": "agentMessage", "text": text}}
                    for i in range(start, end)]
            if command and start == 0:
                rows[0]["item"] = command
            done({"data": rows, "nextCursor": str(end) if end < count else None})
        else:
            raise ValueError("Unexpected RPC request "+method)
    return reads, headers


def deliver_activity(project, queue, command, delivery, variant):
    """Replay equivalent item evidence, changing only how it was returned."""
    item = dict(command, turnId="other" if variant=="turn" else "T",
                threadId="other" if variant=="thread" else "thread")
    items = [] if variant=="empty" else [item]
    reads = 0
    while queue:
        method, params, done, failed = queue.pop(0)
        if params["threadId"] != "thread":
            raise ValueError("Wrong activity scope")
        if method=="thread/resume":
            done(dict(thread=dict(id="thread",cwd=str(project),status=dict(type="idle"))))
        elif method=="thread/turns/list":
            row = dict(id="T", status="interrupted", itemsView="full")
            if delivery=="paged":
                row.update(itemsView="notLoaded", items=[])
            elif variant!="missing":
                row["items"] = items
            done(dict(data=[row]))
        elif method=="thread/items/list" and params["turnId"]=="T":
            reads += 1
            if reads > 1:
                raise ValueError("Unexpected second read")
            rows = [dict(turnId="T",item=i) for i in items]
            done(dict(data=[dict(turnId="T")] if variant=="missing" else rows))
        else:
            raise ValueError("Unexpected activity request "+method)
    return reads


def foreground_stop(root, total, linked, acknowledged, activity=None):
    """Replay completion during Stop, then disconnect before or after the reply."""
    from agent_activity import TurnActivity
    from workbench import SessionController, Workbench, WorkflowPanel
    from permission_policy import FilePreviews
    from workflow_model import WorkflowStore, record
    import session_history

    # Use the selected release's real checkpoint code and private store. Only
    # the surrounding widgets, server and final Git observation are simulated.
    class Panel:
        closed = False
        launch_review_id = None

        def __getattr__(self, name):
            return MethodType(getattr(WorkflowPanel, name), self)

        def render(self):
            pass

        def message(self, text):
            pass

    project = root/("-".join(activity) if activity else f"stop-{total}-{linked}-{acknowledged}")
    project.mkdir()
    session = SessionController()
    session.select("thread")
    turn = dict(id="T", status="inProgress")
    generation = session.begin_submission()
    if not session.acknowledge_submission(generation, turn) or not session.observe_started(turn):
        raise ValueError("Could not establish the foreground fixture")
    limits = session_history.HistoryLimits() if hasattr(session_history, "HistoryLimits") else None
    win = Mock(orchestration=None, _queued_stop=None, session=session, thread_id="thread", turn_id="T", project=str(project),
               transport_generation=1, deferred_events=[], approvals={}, file_previews=FilePreviews(), server_models={},
               models=[], ready=True, pending_submission=None, history_limits=limits)
    win.unresolved_requests.return_value = []
    win.draft_key.return_value = (str(project), "thread")
    win.controls = MethodType(Workbench.controls, win)
    win.complete_turn = MethodType(Workbench.complete_turn, win)
    panel = win.workflow = Panel()
    panel.owner = win
    panel.capture = {}
    panel.store = WorkflowStore(project/"state", project)
    panel.board = panel.store.load()
    if linked:
        task = record(title="Fixture", notes="", thread="thread", status="In progress")
        if not panel.mutate(lambda board: board["tasks"].append(task)):
            raise ValueError("Could not initialise the linked task")
    panel.turn_started(turn)
    if bool(panel.pending_task("T")) != linked:
        raise ValueError("Unexpected task assignment")

    failed_command = dict(type="commandExecution", id="cmd", command="false", status="failed", exitCode=1)
    live = TurnActivity(win.draft_key(), observed=True)
    live.bind(turn, "running")
    live.item(failed_command, True)
    win.ensure_agent_turn.return_value = live
    Workbench.stop_turn(win)
    method, params, accepted, _ = win.request.call_args.args
    if method != "turn/interrupt" or params != {"threadId": "thread", "turnId": "T"}:
        raise ValueError("Wrong Stop target")
    win.complete_turn(dict(turn, status="interrupted"))
    if not session.busy or panel.board["checkpoints"]:
        return False, "released before the interrupt reply"
    if acknowledged:
        accepted({})
    panel.disconnected()
    session.disconnected()
    win.turn_id = session.turn_id
    win.transport_generation += 1
    queue = []
    premature = False

    def enqueue(*args):
        nonlocal premature
        if not acknowledged and (not session.busy or session.execution.can_stop
                                 or session.execution.can_interact or panel.board["checkpoints"]):
            premature = True
        queue.append(args)

    win.request = enqueue
    Workbench.open_thread(win, "thread", recover=True)
    if activity:
        reads = deliver_activity(project, queue, failed_command, *activity)
    else:
        reads, headers = deliver_history(project, total, queue, failed_command)
    settled = session.phase == "idle" and not session.busy and not session.execution.can_stop
    saved = panel.store.load()
    entries = saved["checkpoints"]
    pending = any(t.get("pending", {}).get("turn") == "T" for t in saved["tasks"])
    if activity:
        delivery, variant = activity
        valid = not premature and reads == int(delivery == "paged") and not session.execution.can_interact
        if variant in ("valid", "empty"):
            expected = "failed: 1" if variant == "valid" else "Commands observed: 0"
            valid = (valid and settled and not pending and len(entries)==1
                     and entries[0]["task"]==task["id"] and entries[0]["thread"]=="thread"
                     and entries[0]["turn"]=="T" and expected in entries[0]["text"])
        else:
            valid = valid and not entries and pending and not session.execution.can_stop
        return valid, f"{len(entries)} checkpoints, pending={pending}, reads={reads}"
    if not linked:
        valid = not entries and not pending
    elif entries:
        valid = (not pending and len(entries) == 1 and entries[0]["turn"] == "T"
                 and entries[0]["thread"] == "thread" and entries[0]["task"] == task["id"]
                 and "failed: 1" in entries[0]["text"])
    else:
        # A checkpoint may stay pending only when the activity could not be
        # read. An acknowledgement or complete control page must save it once.
        valid = not acknowledged and total != 2048 and pending
    if premature:
        return False, "authority or checkpoint restored during verification"
    if not acknowledged and (headers == 0 or (reads and headers < 2)):
        return False, f"{session.phase}, {reads} item reads, missing fresh lifecycle check"
    detail = f"{session.phase}, {reads} item reads, {len(entries)} checkpoints, pending={pending}"
    return settled and valid, detail


def replay():
    from agent_activity import TurnActivity

    model = TurnActivity((str(Path.home()), "thread"), observed=False)
    items = [dict(id=str(i), type="mcpToolCall", status="completed") for i in range(200)]
    items.append(dict(id="last", type="commandExecution", status="failed", exitCode=1))
    turn = dict(id="T", status="interrupted", items=items)
    model.bind(turn)
    model.hydrate_items(turn)
    visible = list(model.operations)
    model.hydrate_items(turn)
    result = list(model.operations)
    return {
        "Replay preserves visible rows": (visible == result and len(result) == 200, f"{len(result)} rows, stable={visible == result}"),
        "Replay keeps latest failure": ("last" in result, f"visible={'last' in result}"),
        "Replay preserves omissions": (model.omitted == 1, f"{model.omitted} omitted"),
        "Replay counts failure once": (model.command_counts() == (1, 0, 1), str(model.command_counts())),
    }


def previews():
    from agent_activity import TurnActivity
    from agent_inspector import AgentInspector, GLib
    from agent_pool_ui import AgentPool

    model = TurnActivity((str(Path.home()), "thread"))
    model.bind(dict(id="T"), "running")
    pool = Mock()
    pool.selected.return_value.activity = model
    pool.selected.return_value.data = dict(name="fixture", cwd=str(Path.home()), turn="T", status="running")
    for i in range(101):
        failed = i == 100
        model.item(dict(id=str(i), type="commandExecution", command=f"sample-{i}",
                        status="failed" if failed else "completed", exitCode=int(failed)), True)
    with patch("agent_pool_ui.expanded_preview") as show:
        AgentPool.preview(pool)
        text = show.call_args.args[2]
    visible = "sample-100" in text
    labeled = "100 of 101" in text
    change = TurnActivity((str(Path.home()), "thread"))
    change.bind(dict(id="F"), "running")
    change.item(dict(id="files", type="fileChange", status="completed",
                     changes=[dict(path=f"file-{i}") for i in range(81)]), True)
    inspector = AgentInspector(Mock(approvals={}, questions={}, turn_id=None))
    try:
        inspector.model = change
        inspector.render(force=True)
        summary = inspector.summary.get_text()
    finally:
        GLib.source_remove(inspector.timer)
    partial = "Partial activity" in summary and "80 reported paths" in summary
    return {
        "Command preview at 101": (visible and labeled, f"last failure={visible}, labeled={labeled}"),
        "Path summary at 81": (partial, f"partial coverage labeled={partial}"),
    }


def chronology(retry):
    from workbench import Workbench, Gtk
    from session_history import HistoryPager

    context = (str(Path.home()), "thread")
    view = Gtk.TextView()
    window = Mock(transcript=view, buffer=view.get_buffer(), history=HistoryPager(),
                  history_items={}, history_boundary=None, stream_segments={})
    window.provider_id = "codex"
    for tag in ("speaker", "speaker_user", "speaker_agent", "msg_user_body", "msg_divider"):
        window.buffer.create_tag(tag)
    window.draft_key.return_value = context
    window.following_transcript.return_value = True
    for name in ("render_history", "prepare_history", "insert_message", "replace_history_item"):
        setattr(window, name, MethodType(getattr(Workbench, name), window))

    def page(newest, oldest, cursor=None, omitted=(), ticket=None):
        ticket = ticket or window.history.begin(context)
        turns = []
        for i in range(newest, oldest-1, -1):
            item = dict(type="agentMessage", id=f"msg{i}", text=f"MSG{i}")
            turns.append(dict(id=str(i), status="completed", items=[] if str(i) in omitted else [item]))
        response = dict(data=turns, nextCursor=cursor, omitted=list(omitted))
        if not ticket or not window.history.accept(ticket, context, response):
            raise ValueError("Unexpected page state")
        window.render_history(turns, ticket.mode)

    window.prepare_history()
    page(24, 13, "older")
    page(12, 1, omitted=("1",))
    window.history.cancel()
    window.prepare_history(catchup=True)
    page(39, 28, "shift")
    if retry:
        ticket = window.history.retry_details(context) if hasattr(window.history, "retry_details") else None
        if ticket is None:
            return False, "retry unavailable"
        page(1, 1, ticket=ticket)
        if window.history.cursor != "shift":
            return False, "cursor moved"
    page(27, 16, "next")
    page(15, 4, "last")
    page(3, 1)
    transcript = window.buffer.get_text(*window.buffer.get_bounds(), False)
    numbers = [int(i) for i in re.findall(r"MSG(\d+)", transcript)]
    return numbers == list(range(1, 40)), f"{len(numbers)} messages, first {numbers[:3]}"


def probe():
    # Always use the harness from the invoking release, importing only the
    # implementation from the selected source tree.
    sys.path.insert(0, str(Path.cwd()))
    try:
        from workbench import Gdk, VERSION
    except (ImportError, ValueError) as exc:
        raise SystemExit(f"Workbench dependencies unavailable. Use system Python with GTK 4 and libadwaita. {exc}")
    if Gdk.Display.get_default() is None:
        raise SystemExit("No GTK display available. Run the comparison from a logged-in Linux desktop.")
    with tempfile.TemporaryDirectory(prefix="workbench-fixtures-", dir=Path.home()) as directory:
        results = {f"Background recovery {n}": recovery(Path(directory), n)
                   for n in (2048, 2049, 6145, "9 MiB")}
        for size in (2048, 2049, "9 MiB"):
            for linked in (False, True):
                for acknowledged in (False, True):
                    task = "linked" if linked else "unlinked"
                    timing = "ack" if acknowledged else "lost reply"
                    case = f"Foreground Stop {size} {task} {timing}"
                    results[case] = foreground_stop(Path(directory), size, linked, acknowledged)
        for delivery in ("inline", "paged"):
            for variant in ("valid", "empty", "missing", "thread", "turn"):
                case = f"Foreground {delivery} {variant}"
                results[case] = foreground_stop(Path(directory), 1, True, False, (delivery,variant))
    results.update(replay())
    results.update(previews())
    results["Transcript order control"] = chronology(False)
    results["Transcript order after retry"] = chronology(True)
    # Resolve the helper beside the invoking harness, even for archives that
    # predate it. Keep implementation imports rooted at the tree under test.
    helper = Path(__file__).resolve().with_name("compare_agent_recovery.py")
    spec = importlib.util.spec_from_file_location("compare_agent_recovery", helper)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    extra = module.agent_cases()
    if not extra or results.keys() & extra.keys():
        raise ValueError("Missing or duplicate agent recovery cases")
    results.update(extra)
    print(json.dumps([VERSION, results]))


def run(value):
    with tempfile.TemporaryDirectory(prefix="workbench-gate-") as directory:
        root = Path(directory)
        tree = source(value, root)
        home = root/"home"
        home.mkdir()
        env = {k: os.environ[k] for k in ("PATH", "LANG", "DISPLAY", "WAYLAND_DISPLAY",
               "GDK_BACKEND", "XDG_RUNTIME_DIR", "XAUTHORITY") if k in os.environ}
        env.update(HOME=str(home), XDG_DATA_HOME=str(home/"data"), XDG_CONFIG_HOME=str(home/"config"),
                   XDG_CACHE_HOME=str(home/"cache"), CODEX_HOME=str(home/"codex"),
                   GSETTINGS_BACKEND="memory", GTK_A11Y="none")
        output = subprocess.check_output([sys.executable, "-IB", str(Path(__file__).resolve()), "--probe"],
                                         cwd=tree, env=env, text=True, timeout=60)
        return json.loads(output)


# Stable register IDs. A missing fixture must fail the gate, even when both
# processes omitted the same case. Keep these independent of probe generation.
# A missing boundary must fail the comparison even if a new test replaces it.
GUARANTEES = {
    "G01": ("Lifecycle", {f"Background recovery {size}" for size in (2048, 2049, 6145, "9 MiB")} |
            {f"Foreground Stop {size} {task} {reply}"
             for size in (2048, 2049, "9 MiB") for task in ("linked", "unlinked")
             for reply in ("ack", "lost reply")}),
    "G02": ("Activity scope", {f"{role} {delivery} {case}" for role in ("Foreground", "Agent")
            for delivery in ("inline", "paged") for case in ("valid", "empty", "missing", "thread", "turn")}),
    "G03": ("Assignment ownership", {"Agent retry exact", "Agent retry superseded"}),
    "G04": ("Writer conflict", {"Agent writer exact", "Agent writer foreign"}),
    "G05": ("Transcript order", {"Transcript order control", "Transcript order after retry"}),
    "G06": ("Replay", {"Replay preserves visible rows", "Replay keeps latest failure",
                       "Replay preserves omissions", "Replay counts failure once"}),
    "G07": ("Preview limits", {"Command preview at 101", "Path summary at 81"}),
}


def verification_matrix(cases):
    expected = set().union(*(names for _, names in GUARANTEES.values()))
    if len(expected) != sum(len(names) for _, names in GUARANTEES.values()):
        raise ValueError("A comparison case belongs to multiple guarantees")
    if expected != set(cases):
        raise ValueError(f"Missing or unclassified comparison cases: {sorted(expected ^ set(cases))}")
    groups = {}
    for key, (title, names) in GUARANTEES.items():
        rows = [cases[name] for name in sorted(names)]
        groups[key] = dict(title=title, total=len(rows),
                           baseline=sum(row["baseline_passed"] for row in rows),
                           candidate=sum(row["candidate_passed"] for row in rows))
        for row in rows:
            row["guarantee"] = key
    return groups


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", required=True, help="Trusted prior Git commit, directory or source archive")
    parser.add_argument("--candidate", default=str(ROOT), help="Trusted candidate source (default: current tree)")
    parser.add_argument("--json", action="store_true", help="Write machine-readable versions, counts and case results")
    args = parser.parse_args()
    try:
        before, baseline = run(args.baseline)
        after, candidate = run(args.candidate)
        if baseline.keys() != candidate.keys() or not candidate:
            raise ValueError("The comparison did not exercise identical nonempty cases")
    except (OSError, ValueError, tarfile.TarError, subprocess.SubprocessError) as exc:
        if args.json:
            print(json.dumps({"complete": False, "passed": False, "error": str(exc)}))
        else:
            print(f"Release comparison incomplete. {exc}", file=sys.stderr)
        return 2
    if not args.json:
        print(f"Baseline {before} -> candidate {after}")
    cases = {}
    counts = dict.fromkeys(("PASS", "FIXED", "REGRESSION", "FAIL BOTH"), 0)
    for case, (ok, detail) in candidate.items():
        previous, prior = baseline[case]
        status = ("PASS" if previous else "FIXED") if ok else ("REGRESSION" if previous else "FAIL BOTH")
        counts[status] += 1
        cases[case] = dict(status=status, baseline_passed=previous, candidate_passed=ok,
                           baseline_detail=prior, candidate_detail=detail)
        if not args.json:
            print(f"{status:11} {case:32} {prior} -> {detail}")
    try:
        matrix = verification_matrix(cases)
    except ValueError as exc:
        if args.json:
            print(json.dumps({"complete": False, "passed": False, "error": str(exc)}))
        else:
            print(f"Release comparison incomplete. {exc}", file=sys.stderr)
        return 2
    failed = counts["REGRESSION"] + counts["FAIL BOTH"]
    if not args.json:
        for key, row in matrix.items():
            print(f"{key} {row['title']:24} {row['baseline']}/{row['total']} -> {row['candidate']}/{row['total']}")
    if args.json:
        print(json.dumps(dict(complete=True, passed=not failed, baseline=before, candidate=after,
                              total=len(cases), failed=failed, counts=counts, guarantees=matrix, cases=cases)))
    return int(bool(failed))


if __name__ == "__main__":
    if sys.argv[1:] == ["--probe"]:
        probe()
    else:
        sys.exit(main())
