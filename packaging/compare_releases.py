#!/usr/bin/python3
"""Compare trusted Workbench releases with the same offline GTK and recovery fixtures.

Pass a local Git revision, a source directory or a trusted Workbench source
archive. The candidate defaults to the project containing this script. Both
versions run in separate processes with disposable application profiles.
Requires a working GTK display. No live model, account or Git checkout changes.
"""
import argparse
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
    from rpc_protocol import MAX_FRAME
    import session_history

    project = root/str(total)
    project.mkdir()
    tree = SimpleNamespace(path=str(project), branch="fixture", head="abc")
    entry = new_agent("Fixture", "Reviewer", project, tree, "read-only", "never")
    entry.update(thread="thread", turn="T", assignment_turn="T", submission="attempted",
                 status="unverified", pending_turns=["T"])
    job = AgentJob(entry)
    limits = session_history.HistoryLimits() if hasattr(session_history, "HistoryLimits") else None
    owner = Mock(ready=True, workspace_selected=True, pending_steer=None, transport_generation=1,
                 history_limits=limits, resolved_requests=ResolvedRequests())
    owner.session.busy = owner.git_inspector.operation = False
    owner.integrations.blocking = owner.workflow.blocking = False
    pool = AgentPool(owner, project/"registry")
    pool.jobs[entry["id"]] = job
    pool.final_snapshot = lambda j, turn: pool.finalizing.discard(j.data["id"])
    queue = []
    pool.rpc_request = lambda j, *args: queue.append(args)
    pool.check_job(job)
    reads = 0
    count = 1 if total == "9 MiB" else total
    text = "x"*(9*1024*1024) if total == "9 MiB" else "saved"
    while queue:
        method, params, done, failed = queue.pop(0)
        if params.get("threadId") != "thread":
            raise ValueError("Unexpected thread")
        if method == "thread/resume":
            done({"thread": {"id": "thread", "cwd": str(project), "status": {"type": "idle"}}})
        elif method == "thread/turns/list":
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
            done({"data": rows, "nextCursor": str(end) if end < count else None})
        else:
            raise ValueError("Unexpected RPC request "+method)
    passed = (entry["status"] == "interrupted" and not pool.blocking and pool.can_launch()
              and not job.execution.can_stop and not job.execution.can_interact)
    return passed, f"{entry['status']}, {reads} item reads"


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
    window.buffer.create_tag("speaker")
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
    results.update(replay())
    results.update(previews())
    results["Transcript order control"] = chronology(False)
    results["Transcript order after retry"] = chronology(True)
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", required=True, help="Trusted prior Git commit, directory or source archive")
    parser.add_argument("--candidate", default=str(ROOT), help="Trusted candidate source (default: current tree)")
    args = parser.parse_args()
    try:
        before, baseline = run(args.baseline)
        after, candidate = run(args.candidate)
    except (OSError, ValueError, tarfile.TarError, subprocess.SubprocessError) as exc:
        print(f"Release comparison incomplete. {exc}", file=sys.stderr)
        return 2
    if baseline.keys() != candidate.keys():
        raise RuntimeError("The comparison did not exercise identical cases")
    print(f"Baseline {before} -> candidate {after}")
    for case, (ok, detail) in candidate.items():
        previous, prior = baseline[case]
        status = ("PASS" if previous else "FIXED") if ok else ("REGRESSION" if previous else "FAIL BOTH")
        print(f"{status:11} {case:32} {prior} -> {detail}")
    return int(any(not ok for ok, _ in candidate.values()))


if __name__ == "__main__":
    if sys.argv[1:] == ["--probe"]:
        probe()
    else:
        sys.exit(main())
