"""Version-independent starter reference; enrich from the installed CLI help."""
import re
from backend import run

# Authored summaries, checked against the public developer command reference.
STARTER = [
    ("codex", "CLI", "Start an interactive Codex terminal session."),
    ("codex --help", "CLI", "Show available commands and invocation options."),
    ("codex --version", "CLI", "Print the installed Codex version."),
    ("codex login", "Setup", "Sign in to Codex."),
    ("codex login status", "Setup", "Check current authentication status."),
    ("codex logout", "Setup", "Remove active Codex authentication."),
    ("codex doctor", "Diagnostics", "Inspect local setup and diagnose issues."),
    ("codex exec", "CLI", "Run a non-interactive Codex task."),
    ("codex resume", "Sessions", "Continue a previous session."),
    ("codex fork", "Sessions", "Copy a prior session into a new thread."),
    ("codex review", "Git", "Review code changes non-interactively."),
    ("codex mcp", "Integrations", "Manage Model Context Protocol connections."),
    ("codex app-server", "Integration", "Start the local app-server protocol."),
    ("--model", "Flags", "Choose a model when starting a supported invocation."),
    ("--sandbox", "Permissions", "Select filesystem sandbox policy."),
    ("--ask-for-approval", "Permissions", "Configure when approval is requested."),
    ("--add-dir", "Permissions", "Add a directory to allowed workspace writes."),
    ("--cd", "Flags", "Choose the working directory."),
    ("--config", "Flags", "Override a configuration value for this invocation."),
    ("/plan", "Slash", "Enter or toggle planning mode."),
    ("/status", "Slash", "Inspect the active session and usage details."),
    ("/compact", "Slash", "Condense long conversation history."),
    ("/review", "Slash", "Request a review of code changes."),
    ("/init", "Slash", "Generate initial project instructions."),
    ("/mcp", "Slash", "Inspect MCP integrations."),
    ("/fork", "Slash", "Branch into a new chat from existing history."),
    ("/goal", "Slash", "Set or inspect a persistent objective, if supported."),
    ("/help", "Slash", "Use the terminal's command menu to discover supported slash actions."),
]
# CLI help is the authority for installed binary subcommands/options, not slash actions.
def parse_help(text, prefix):
    section = None
    items = []
    children = []
    for line in text.splitlines():
        if line.strip() in ("Commands:", "Options:", "Arguments:"):
            section = line.strip()
            continue
        if line and not line[0].isspace():
            section = None
        if section == "Commands:":
            m = re.match(r"^\s{2,}([a-z][a-z0-9-]+)\s{2,}(.+)", line)
            if m and m[1] != "help":
                children.append(m[1])
                items.append((prefix + " " + m[1], "CLI", m[2].strip()))
        elif section == "Options:":
            m = re.match(r"^\s{2,}((?:-\w,\s+)?--[a-zA-Z0-9-]+(?:[ =][^ ]+)?)\s{2,}(.+)", line)
            if m:
                flag = m[1].split(", ")[-1]
                items.append((prefix + " " + flag, "Flags", m[2].strip()))
    return items, children

def discover(executable, limit=50):
    items = {}
    queue = [()]
    visited = set()
    while queue and len(visited) < limit:
        parts = queue.pop(0)
        if parts in visited:
            continue
        visited.add(parts)
        try:
            result = run([executable, *parts, "--help"])
        except Exception:
            continue
        if result.returncode:
            continue
        entries, children = parse_help(result.stdout, " ".join(("codex", *parts)))
        for entry in entries:
            items[entry[0]] = entry
        if len(parts) < 2:
            queue.extend((*parts, child) for child in children)
    return list(items.values())
