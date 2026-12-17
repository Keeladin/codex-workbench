"""Version-independent starter reference; enrich from the installed CLI help."""
import re
import subprocess
import time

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
_ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_COMMAND = re.compile(r"^[a-z][a-z0-9-]*$")
_FLAG = re.compile(r"^(?:(?:-[a-zA-Z0-9?],\s*)?--[a-zA-Z0-9][a-zA-Z0-9-]*|-[a-zA-Z0-9?])(?=$|[\s=\[])")

def parse_help(text, prefix):
    """Parse Clap short and long help, including multiline descriptions and aliases."""
    section=None
    items=[];children=[]
    current=None

    def flush():
        nonlocal current
        if current:
            syntax,category,description=current
            description=" ".join(part for part in description if part).strip()
            if not description:description="Run "+syntax+". See its --help for details."
            items.append((syntax,category,description))
        current=None

    for raw in _ANSI.sub("",text).expandtabs(4).splitlines():
        line=raw.rstrip()
        stripped=line.strip()
        indent=len(line)-len(line.lstrip())
        if indent==0 and stripped in ("Commands:","Options:","Arguments:"):
            flush();section=stripped;continue
        if line and indent==0:
            flush();section=None;continue
        if not stripped:continue
        if section=="Commands:" and indent==2:
            parts=re.split(r"\s{2,}",stripped,maxsplit=1)
            name=parts[0]
            if _COMMAND.fullmatch(name):
                flush()
                if name!="help":
                    if name not in children:children.append(name)
                    current=[prefix+" "+name,"CLI",parts[1:] or []]
                continue
        if section=="Options:" and 2<=indent<=6 and _FLAG.match(stripped):
            # Clap's option synopsis is followed by a column description OR a newline.
            normalized=re.sub(r"^(-[a-zA-Z0-9?]),\s+(--)",r"\1, \2",stripped)
            parts=re.split(r"\s{2,}",normalized,maxsplit=1)
            signature=parts[0]
            # Prefer the canonical long option, but keep the short alias searchable.
            aliases=re.match(r"^(-[a-zA-Z0-9?]),\s*(--.*)$",signature)
            flag=aliases[2] if aliases else signature
            flush()
            desc=parts[1:] or []
            if aliases:desc=["Short alias: "+aliases[1]+".",*desc]
            current=[prefix+" "+flag,"Flags",desc]
            continue
        if current and section in ("Options:","Commands:"):
            # Preserve wrapped descriptions, possible values, defaults and warnings.
            current[2].append(stripped)
    flush()
    return items,children

def discover(executable, limit=100, seconds=35):
    """Bounded help-only breadth-first discovery; never execute a discovered action."""
    items={}
    queue=[()]
    visited=set()
    deadline=time.monotonic()+seconds
    while queue and len(visited)<limit and time.monotonic()<deadline:
        parts=queue.pop(0)
        if parts in visited:continue
        visited.add(parts)
        try:
            result=subprocess.run([executable,*parts,"--help"],text=True,capture_output=True,
                                  timeout=min(5,max(.1,deadline-time.monotonic())))
        except (OSError,subprocess.TimeoutExpired):continue
        if result.returncode:continue
        entries,children=parse_help(result.stdout or result.stderr," ".join(("codex",*parts)))
        for entry in entries:items[entry[0]]=entry
        if len(parts)<3:queue.extend((*parts,child) for child in children)
    return list(items.values())

def merge_reference(discovered):
    # Avoid two entries for the same top-level flag while retaining offline fallback
    # entries for flags that the installed CLI does not advertise.
    root_flags={syntax.split()[1].split("=")[0].split("[")[0] for syntax,cat,_ in discovered
                if cat=="Flags" and syntax.startswith("codex --")}
    merged={syntax:(syntax,cat,desc) for syntax,cat,desc in STARTER if syntax not in root_flags}
    merged.update({syntax:(syntax,cat,desc) for syntax,cat,desc in discovered})
    return list(merged.values())
