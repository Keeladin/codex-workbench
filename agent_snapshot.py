"""Bounded read-only before/after observations of the selected Git workspace."""
from dataclasses import dataclass, field
import hashlib
import os
from pathlib import Path
import stat
import time

from workspace_data import _git, parse_status, display_path, MAX_STATUS, open_beneath

MAX_PATHS=250
MAX_FILE=1024*1024
MAX_TOTAL=12*1024*1024
SNAPSHOT_SECONDS=3.0

@dataclass(frozen=True)
class DirtyFile:
    path: str
    status: str
    index: str | None
    working: str | None

@dataclass
class WorkspaceSnapshot:
    workspace: str
    repo: str | None = None
    head: str | None = None
    files: dict = field(default_factory=dict)
    available: bool = False
    partial: bool = False
    note: str = ""
    captured: float = field(default_factory=time.time)

def _fingerprint(workspace,path,budget,deadline):
    """Hash only bounded regular files in the selected scope; never follow symlinks."""
    p=Path(path)
    try:
        parent=open_beneath(workspace,p.parent,os.O_RDONLY|os.O_DIRECTORY)
        try:
            info=os.stat(p.name,dir_fd=parent,follow_symlinks=False)
            if stat.S_ISLNK(info.st_mode):
                return "link:"+hashlib.sha256(os.fsencode(os.readlink(p.name,dir_fd=parent))).hexdigest(),0
        finally:os.close(parent)
        if not stat.S_ISREG(info.st_mode) or info.st_size>min(MAX_FILE,budget):return None,0
        fd=open_beneath(workspace,p,os.O_RDONLY|os.O_NONBLOCK)
        h=hashlib.sha256();size=0
        with os.fdopen(fd,"rb") as f:
            start=os.fstat(f.fileno())
            if not stat.S_ISREG(start.st_mode) or start.st_size>min(MAX_FILE,budget) or (start.st_dev,start.st_ino)!=(info.st_dev,info.st_ino):return None,0
            while True:
                if time.monotonic()>deadline:return None,size
                chunk=f.read(min(65536,MAX_FILE+1-size,budget+1-size))
                if not chunk:break
                size+=len(chunk)
                if size>min(MAX_FILE,budget):return None,size
                h.update(chunk)
            end=os.fstat(f.fileno())
            if (start.st_size,start.st_mtime_ns,start.st_ino)!=(end.st_size,end.st_mtime_ns,end.st_ino):
                return None,size
        return "sha256:"+h.hexdigest(),size
    except FileNotFoundError:return "missing",0
    except (OSError,ValueError):return None,0

def snapshot_workspace(workspace,seconds=SNAPSHOT_SECONDS):
    workspace=str(Path(workspace).resolve())
    result=WorkspaceSnapshot(workspace)
    deadline=time.monotonic()+seconds
    def git(cwd,args,limit=MAX_STATUS):
        remaining=deadline-time.monotonic()
        if remaining<=0:raise TimeoutError("Snapshot time budget exhausted")
        return _git(cwd,args,limit=limit,timeout=remaining)
    try:
        data,rc,limited=git(workspace,["rev-parse","--show-toplevel"],8192)
        if rc or limited:
            result.note="No accessible Git repository in this workspace."
            return result
        repo=Path(os.fsdecode(data.rstrip(b"\n"))).resolve()
        result.repo=str(repo)
        scope=str(Path(workspace).relative_to(repo))
        head,rc,_=git(repo,["rev-parse","--verify","HEAD"],8192)
        result.head=os.fsdecode(head.strip()) if rc==0 else "(unborn)"
        data,rc,limited=git(repo,["status","--porcelain=v1","-z","--untracked-files=all","--",scope])
        if rc and not limited:raise RuntimeError("Could not read Git status")
        if limited:data=data[:data.rfind(b"\0")+1] if b"\0" in data else b""
        _,entries=parse_status(data)
        result.available=True;result.partial=limited or len(entries)>MAX_PATHS
        entries=entries[:MAX_PATHS]
        # Read staged blob IDs in a single, bounded local command.
        index={};index_ok=True
        paths=list(dict.fromkeys(path for entry in entries for path in (entry.path,entry.old_path) if path))
        if paths:
            try:
                raw,rc,cut=git(repo,["ls-files","--stage","-z","--",*paths])
                index_ok=rc==0 and not cut
                if index_ok:
                    for line in raw.split(b"\0"):
                        if b"\t" in line:
                            details,p=line.split(b"\t",1)
                            index.setdefault(os.fsdecode(p),[]).append(details)
            except Exception:index_ok=False
        budget=MAX_TOTAL
        for entry in entries:
            for path in (entry.path,entry.old_path):
                if not path:continue
                absolute=os.path.normpath(str(repo/path))
                if not Path(absolute).is_relative_to(Path(workspace)):
                    # A rename can extend outside the selected workspace.
                    result.partial=True;continue
                staged=None
                if index_ok:staged=hashlib.sha256(b"\0".join(sorted(index.get(path,[])))).hexdigest()
                digest=None
                if budget>0 and time.monotonic()<deadline:
                    digest,spent=_fingerprint(workspace,absolute,budget,deadline);budget-=spent
                if digest is None or staged is None:result.partial=True
                result.files[absolute]=DirtyFile(absolute,entry.status,staged,digest)
        if result.partial:result.note="Bounded observation; some paths or fingerprints are unavailable."
    except Exception:
        result.note="Workspace snapshot unavailable or incomplete (read-only Git check failed)."
        result.partial=True
    result.captured=time.time()
    return result

@dataclass
class Comparison:
    before: list = field(default_factory=list)
    unchanged: list = field(default_factory=list)
    changed: list = field(default_factory=list)
    unattributed: list = field(default_factory=list)
    cleared: list = field(default_factory=list)
    uncertain: list = field(default_factory=list)
    current: list = field(default_factory=list)
    note: str = ""
    comparable: bool = False

def compare_snapshots(before,current,reported_paths):
    """Path overlap is evidence of a reported patch, never proof of file authorship."""
    out=Comparison()
    if not current:
        out.note="Waiting for a read-only workspace observation.";return out
    out.current=sorted(current.files)
    if not current.available:
        out.note=current.note or "Current workspace observation unavailable.";return out
    if not before or not before.available or before.repo!=current.repo or before.workspace!=current.workspace:
        out.note="No comparable pre-turn baseline. Current dirty paths are not attributed to the agent."
        if current.partial:out.note+=" "+current.note
        return out
    out.comparable=True;out.before=sorted(before.files)
    for path in sorted(set(before.files)|set(current.files)):
        a=before.files.get(path);b=current.files.get(path)
        if a and not b:
            (out.uncertain if current.partial else out.cleared).append(path)
            continue
        if b and not a:
            if before.partial:
                out.uncertain.append(path);continue
            (out.changed if path in reported_paths else out.unattributed).append(path)
            continue
        if a and b:
            different=a.status!=b.status or (a.index is not None and b.index is not None and a.index!=b.index) or (a.working is not None and b.working is not None and a.working!=b.working)
            if different:
                (out.changed if path in reported_paths else out.unattributed).append(path)
            elif None in (a.index,b.index,a.working,b.working):
                out.uncertain.append(path)
            else:out.unchanged.append(path)
    notes=["Read-only working tree/index observations; timestamps bracket the turn, not authorship."]
    if before.head!=current.head:notes.append("HEAD changed; committed changes may no longer appear in dirty status.")
    if before.partial or current.partial:notes.append("Partial snapshot; missing paths and fingerprints are not assumed clean.")
    out.note=" ".join(notes)
    return out

def format_comparison(comparison,workspace):
    def path_text(path):
        try:return display_path(Path(path).relative_to(Path(workspace)))
        except ValueError:return display_path(path)
    groups=[("Pre-existing dirty paths",comparison.before),
            ("Unchanged pre-existing",comparison.unchanged),
            ("Changed since baseline · overlaps completed agent patch",comparison.changed),
            ("Changed since baseline · no matching agent patch; origin unknown",comparison.unattributed),
            ("No longer dirty · origin unknown",comparison.cleared),
            ("Incomplete evidence",comparison.uncertain)] if comparison.comparable else [("Currently dirty · origin unknown",comparison.current)]
    sections=[comparison.note]
    for title,paths in groups:
        if paths:sections.append(title+f" ({len(paths)})\n"+"\n".join("  "+path_text(p) for p in paths))
    if comparison.comparable and not comparison.before and not comparison.current:sections.append("No dirty paths in either snapshot.")
    return "\n\n".join(sections)
