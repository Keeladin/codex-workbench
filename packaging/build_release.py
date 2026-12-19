#!/usr/bin/env python3
"""Build release artifacts from an explicit allowlist. No root, network or user data required."""
import argparse
import gzip
import hashlib
import io
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import textwrap
from datetime import datetime, timezone
from email.utils import format_datetime
from xml.etree import ElementTree as ET

ROOT=Path(__file__).resolve().parent.parent
sys.path.insert(0,str(ROOT))
from release_info import VERSION,APP_ID,HOMEPAGE,ICON_NAME,RELEASE_DATE

PACKAGE="codex-workbench"
# Explicit manifest: no Git history, dotfiles, backups, caches, user state or local dependencies.
MODULES=tuple(name+".py" for name in """verified_workflow assignment_queue agent_activity agent_inspector agent_pool_model agent_pool_ui agent_snapshot backend catalog chat_markdown cycle_policy cycle_records desktop_orchestration diagnostics_model event_replay event_trace execution_evidence execution_flow execution_ledger ledger_admission ledger_integrity ledger_storage objective_contract orchestration_api orchestration_artifacts git_actions git_repository inspector_views integrations_model integrations_ui interaction interaction_ui live_events model_catalog permission_policy preferences_model private_state qol_ui reconciliation release_info replay_policy repository_ui rpc_protocol runtime_check session_controller session_history settings_ui supervision terminal_panel transport_health workbench workflow_model workflow_ui workspace_data worktree_model worktree_ui""".split())
DOCS=("README.md","SECURITY.md","INSTALL.md","CHANGELOG.md","RELEASE_CANDIDATE.md","RELEASE_ACCEPTANCE.md","RECOVERY_GUARANTEES.md","LICENSE")
DOCS+=("ROADMAP.md","EVENT_REPLAY.md","EXECUTION_LEDGER.md","ORCHESTRATION.md","INTERNAL_API.md")
ASSETS=("assets/codex-workbench.svg",)
MODULES+=("ui_theme.py",)
TESTS=("smoke_ui.py","test_agents_worktrees.py","test_app_server_lifecycle.py","test_core.py","test_preferences_diagnostics.py","test_security_stability.py","test_workflow.py","test_distribution.py","test_supervision_sequences.py","test_supervision.py","test_transition_replay.py","test_execution_flow.py","test_launch_consistency.py","test_launch_boundaries.py","test_evidence_retention.py","test_file_revisions.py","test_event_trace.py","test_live_events.py","test_replay_policy.py",
       "test_response_trace.py","test_decision_trace.py","test_checkpoint_trace.py","test_question_trace.py")
TESTS+=("test_objective_contract.py","test_execution_ledger.py","test_ledger_storage.py","test_ledger_crash.py","test_ledger_lifetime.py","test_ledger_integrity.py","test_ledger_admission.py")
TESTS+=("test_ledger_idle.py","test_orchestration_api.py","test_orchestration_chat.py",
        "test_orchestration_agents.py","test_orchestration_artifacts.py","test_orchestration_receipts.py",
        "test_orchestration_recovery.py","smoke_orchestration.py")
TESTS+=("test_verified_workflow.py","test_assignment_queue.py","test_cycle_policy.py","test_cycle_api.py","test_cycle_desktop.py","test_cycle_integrity.py")
PACKAGING=("AGENTS.md","SUPERVISION.md","FINDINGS_REGISTER.md","packaging/findings.py","install_launcher.py","packaging/build_release.py","packaging/compare_releases.py","packaging/compare_agent_recovery.py","packaging/check_recovery.py","packaging/check_approvals.py","packaging/check_request_replay.py","packaging/codex-workbench","packaging/codex-workbench.desktop","packaging/maintainer.txt","packaging/metainfo.xml")
SOURCE=tuple(sorted(MODULES+DOCS+ASSETS+TESTS+PACKAGING+(".gitignore",)))
DEPENDS=("python3 (>= 3.12), python3-gi, gir1.2-gtk-4.0 (>= 4.22), "
         "gir1.2-adw-1 (>= 1.9), gir1.2-vte-3.91, python3-markdown-it, python3-pygments, git")
SUGGESTS="nodejs, npm, gh, ptyxis"

def input_bytes(name):
    source=ROOT/name
    if not source.is_file() or source.is_symlink() or any(parent.is_symlink() for parent in source.parents if parent!=ROOT.parent):
        raise ValueError("Missing or unsafe release input: "+name)
    return source.read_bytes()

def epoch():
    value=os.environ.get("SOURCE_DATE_EPOCH")
    if value is None:value=str(int(datetime.fromisoformat(RELEASE_DATE).replace(tzinfo=timezone.utc).timestamp()))
    if not value.isdecimal() or not 0<=int(value)<=0xffffffff:raise ValueError("Invalid SOURCE_DATE_EPOCH")
    return int(value)

def write(root,relative,data,mode=0o644):
    path=root/relative
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_bytes(data);path.chmod(mode)
    return path

def sha(data):return hashlib.sha256(data).hexdigest()

def metadata():
    text=input_bytes("packaging/maintainer.txt").decode().strip()
    if not re.fullmatch(r"[^<>\n]+ <[^<>\s]+@users\.noreply\.github\.com>",text):
        raise ValueError("Maintainer must be the project GitHub noreply identity")
    tree=ET.fromstring(input_bytes("packaging/metainfo.xml"))
    if tree.findtext("id")!=APP_ID or tree.find("releases/release").get("version")!=VERSION:
        raise ValueError("AppStream metadata does not match release_info")
    return text

def build_deb(directory,stamp,maintainer):
    root=directory/"deb-root";root.mkdir()
    app="usr/lib/"+PACKAGE
    for name in MODULES+ASSETS:write(root,app+"/"+name,input_bytes(name))
    for name in DOCS:write(root,"usr/share/doc/"+PACKAGE+"/"+name,input_bytes(name))
    write(root,"usr/bin/"+PACKAGE,input_bytes("packaging/codex-workbench"),0o755)
    write(root,"usr/share/applications/"+APP_ID+".desktop",input_bytes("packaging/codex-workbench.desktop"))
    write(root,"usr/share/icons/hicolor/scalable/apps/"+ICON_NAME+".svg",input_bytes(ASSETS[0]))
    write(root,"usr/share/metainfo/"+APP_ID+".metainfo.xml",input_bytes("packaging/metainfo.xml"))
    write(root,"usr/share/doc/"+PACKAGE+"/copyright",input_bytes("LICENSE"))
    changes=input_bytes("CHANGELOG.md").decode()
    header=re.search(r"^## "+re.escape(VERSION)+r"\s+—\s+\d{4}-\d{2}-\d{2}\s*$",changes,re.M)
    if not header:raise ValueError("Missing changelog section for release "+VERSION)
    section=re.split(r"^## ",changes[header.end():],maxsplit=1,flags=re.M)[0]
    bullets=[line[2:].strip() for line in section.splitlines() if line.startswith("- ") and line[2:].strip()]
    if not bullets:raise ValueError("Missing release changelog entries")
    body="\n".join(textwrap.fill(bullet,width=79,initial_indent="  * ",subsequent_indent="    ") for bullet in bullets)
    changelog=f"{PACKAGE} ({VERSION}) unstable; urgency=medium\n\n{body}\n\n -- {maintainer}  {format_datetime(datetime.fromtimestamp(stamp,timezone.utc))}\n"
    write(root,"usr/share/doc/"+PACKAGE+"/changelog.gz",gzip.compress(changelog.encode(),mtime=stamp))
    # No package scripts: dpkg-managed files only; user homes/configuration untouched.
    files=sorted(p for p in root.rglob("*") if p.is_file())
    size=(sum(p.stat().st_size for p in files)+1023)//1024
    control=(f"Package: {PACKAGE}\nVersion: {VERSION}\nArchitecture: all\n"
             f"Maintainer: {maintainer}\nSection: devel\nPriority: optional\nInstalled-Size: {size}\n"
             f"Depends: {DEPENDS}\nSuggests: {SUGGESTS}\nHomepage: {HOMEPAGE}\n"
             "Description: native GTK engineering workspace for the Codex CLI\n"
             " A local, independent desktop application with conversation management,\n"
             " Git and worktrees, integrated terminal, and human-supervised agents.\n"
             " The separately installed official Codex CLI provides the app-server.\n")
    write(root,"DEBIAN/control",control.encode())
    checksums="".join(hashlib.md5(p.read_bytes(),usedforsecurity=False).hexdigest()+"  "+p.relative_to(root).as_posix()+"\n" for p in files)
    write(root,"DEBIAN/md5sums",checksums.encode())
    for path in root.rglob("*"):
        if path.is_dir():path.chmod(0o755)
        os.utime(path,(stamp,stamp),follow_symlinks=False)
    root.chmod(0o755);os.utime(root,(stamp,stamp))
    result=directory/f"{PACKAGE}_{VERSION}_all.deb"
    env={**os.environ,"SOURCE_DATE_EPOCH":str(stamp)}
    subprocess.run(["dpkg-deb","--root-owner-group","--threads-max=1","-Zxz","-z9","--build",str(root),str(result)],check=True,env=env)
    return result

def build_source(directory,stamp):
    result=directory/f"{PACKAGE}-{VERSION}.tar.gz"
    prefix=f"{PACKAGE}-{VERSION}/"
    with result.open("wb") as raw,gzip.GzipFile(filename="",mode="wb",fileobj=raw,mtime=stamp) as zipped:
        with tarfile.open(fileobj=zipped,mode="w",format=tarfile.PAX_FORMAT) as archive:
            for name in SOURCE:
                data=input_bytes(name)
                info=tarfile.TarInfo(prefix+name);info.size=len(data);info.mtime=stamp
                info.uid=info.gid=0;info.uname=info.gname="root"
                info.mode=0o755 if name=="packaging/codex-workbench" else 0o644
                archive.addfile(info,io.BytesIO(data))
    return result

def build(output):
    if not re.fullmatch(r"\d+\.\d+\.\d+",VERSION):raise ValueError("Unexpected version")
    maintainer=metadata();stamp=epoch()
    # Check every allowlisted input first; do not publish a partial release.
    for name in SOURCE:input_bytes(name)
    output=Path(output).resolve();output.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".workbench-release-",dir=output) as temp:
        stage=Path(temp);deb=build_deb(stage,stamp,maintainer);source=build_source(stage,stamp)
        manifest=stage/"SHA256SUMS"
        manifest.write_text("".join(f"{sha(path.read_bytes())}  {path.name}\n" for path in (deb,source)))
        for path in (deb,source,manifest):os.replace(path,output/path.name)
    return output

if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output",type=Path,default=ROOT/"dist")
    args=parser.parse_args()
    print("Release artifacts: "+str(build(args.output)))
