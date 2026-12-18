#!/usr/bin/python3
"""Private findings for this checkout. See FINDINGS_REGISTER.md for the review protocol."""
import argparse
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from private_state import private_directory, read_json, write_json

REGISTER = ROOT / ".workbench-findings"
LEVELS = ("critical", "high", "medium", "low", "improvement")
FIELDS = {"title", "source", "severity", "rule", "repro", "expected", "actual", "control"}
EVENT = {"role", "state", "build", "evidence", "next"}
# Role names record responsibilities. They do not authenticate the operator.
STEPS = {
    "reproduced": ("reviewer", {"discovered", "reopened"}),
    "investigated": ("developer", {"reproduced"}),
    "fixed": ("developer", {"investigated"}),
    "verified": ("reviewer", {"fixed"}),
    "closed": ("reviewer", {"verified"}),
    "reopened": ("reviewer", {"fixed", "verified", "closed", "dismissed"}),
    "dismissed": ("reviewer", {"discovered", "reproduced", "investigated", "reopened"}),
}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def validate(event, previous=None, reviewed=None):
    require(isinstance(event, dict), "Expected one JSON object")
    fields = EVENT | {"at"} | (set() if previous else FIELDS)
    if event.get("state") == "reclassified":
        fields |= {"severity", "source"}
    require(set(event) == fields, f"Check missing or extra fields {sorted(set(event) ^ fields)}")
    require(all(isinstance(v, str) and v.strip() and len(v) <= 2000 for v in event.values()),
            "Each field requires 1 to 2000 characters")
    require(re.fullmatch(r"[0-9a-f]{7,40}", event["build"]), "Use the reviewed Git commit as build")
    role, state = event["role"], event["state"]
    if not previous:
        require(role == "reviewer" and state in ("discovered", "reproduced"), "Reviewer opens a finding")
    elif state == "reclassified":
        require(role == "reviewer" and previous not in ("closed", "dismissed"),
                "Only reviewers can reclassify open findings")
        state = previous
    elif state == "note":
        require(role in ("developer", "reviewer"), "Invalid author role")
        return previous
    else:
        require(state in STEPS and role == STEPS[state][0] and previous in STEPS[state][1],
                f"Invalid role or transition from {previous} to {state}")
        if state == "closed":
            require(event["build"] == reviewed, "Close only the exact build independently verified")
    if "severity" in event:
        require(event["severity"] in LEVELS, "Invalid severity")
        require(event["source"] in ("acceptance", "exploratory"), "Invalid source")
    return state


def replay(events):
    state = reviewed = None
    for event in events:
        state = validate(event, state, reviewed)
        if event["state"] == "verified":
            reviewed = event["build"]
    return state


def load_cases(folder):
    cases = {}
    for name in sorted(os.listdir(folder)):
        if re.fullmatch(r"\.D\d+\.json-[a-f0-9]{24}\.tmp", name):
            continue
        require(re.fullmatch(r"D[0-9]{2,}\.json", name), "Unexpected register entry")
        data = read_json(folder / name, {})
        events = data.get("events")
        require(set(data) == {"events"} and isinstance(events, list) and events, f"Invalid record {name}")
        cases[name[:-5]] = (replay(events), events)
    return cases


def indexed_ids():
    register = (ROOT / "FINDINGS_REGISTER.md").read_text()
    return set(re.findall(r"^\| (D\d+) \|", register, re.MULTILINE))


def run(folder, action, ident=None, event=None):
    if action == "init":
        os.close(private_directory(folder))
        print("Register ready", folder)
        return 0
    require(folder.is_dir() and not folder.is_symlink(), "Register unavailable. See FINDINGS_REGISTER.md")
    lock = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        writing = action in ("add", "update")
        fcntl.flock(lock, fcntl.LOCK_EX if writing else fcntl.LOCK_SH)
        cases = load_cases(folder)
        if action in ("show", "update"):
            require(ident in cases, "Unknown finding ID")
        if action == "show":
            print(json.dumps(cases[ident][1], indent=2, ensure_ascii=False))
            return 0
        if writing:
            require(isinstance(event, dict) and "at" not in event, "Provide a JSON object without a timestamp")
            if action == "add":
                # D01 through D08 already have a permanent historical record.
                reserved = indexed_ids() | cases.keys()
                ident = f"D{max((int(i[1:]) for i in reserved), default=8)+1:02d}"
                require(all(history[0]["title"] != event.get("title") for _, history in cases.values()),
                        "Title already registered. Inspect the existing ID before updating or reopening.")
            _, events = cases.get(ident, (None, []))
            row = dict(event, at=datetime.now(timezone.utc).isoformat(timespec="seconds"))
            state = replay(events + [row])
            write_json(folder / (ident + ".json"), {"events": events + [row]})
            print(ident, state)
            return 0
        if action == "check":
            missing = sorted(indexed_ids() - cases.keys())
            require(not missing, f"Missing recorded IDs {missing}. Restore the primary register.")
        blocked = []
        for key, (state, events) in cases.items():
            first = events[0]
            closed = state in ("closed", "dismissed")
            risk = next(row for row in reversed(events) if "severity" in row)
            if closed and action == "check":
                continue
            if not closed and (risk["severity"] in ("critical", "high") or risk["source"] == "acceptance"):
                blocked.append(key)
            print(key, risk["severity"], risk["source"], state, first["rule"], first["title"], "·", events[-1]["next"])
        print("Open release blockers", ", ".join(blocked) or "none recorded")
        print("Findings only. Required tests, independent review and owner sign-off remain separate.")
        return int(action == "check" and bool(blocked))
    finally:
        os.close(lock)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("init", "list", "show", "check", "add", "update"))
    parser.add_argument("id", nargs="?")
    args = parser.parse_args()
    if bool(args.id) != (args.action in ("show", "update")):
        parser.error("Only show and update require an ID")
    try:
        event = json.load(sys.stdin) if args.action in ("add", "update") else None
        return run(REGISTER, args.action, args.id, event)
    except (OSError, ValueError) as exc:
        print("Findings register unavailable.", exc, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
