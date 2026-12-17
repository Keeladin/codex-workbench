"""Explicit, narrowly scoped Git actions for the human-operated inspector."""
import hashlib
import os
import re
from pathlib import PurePosixPath
from workspace_data import _git,MAX_STATUS,display_path

def redact_git_text(text):
    text=re.sub(r"(?i)(https?|ssh|git)://[^/\s]+@",r"\1://[redacted]@",text)
    return re.sub(r"(?i)((?:https?|ssh|git)://[^\s?'\"]+)\?[^\s'\"]+",r"\1?[redacted]",text)

def checked(repo,args,limit=MAX_STATUS,timeout=25):
    data,rc,limited=_git(repo,args,limit=limit,timeout=timeout)
    if rc or limited:
        raise RuntimeError("Git operation did not complete: "+redact_git_text(data.decode("utf-8",errors="replace"))[:4000])
    return data

def paths_for(entry):
    values=[entry.path]+([entry.old_path] if entry.old_path else [])
    for value in values:
        p=PurePosixPath(value)
        if p.is_absolute() or ".." in p.parts or not p.parts or p==PurePosixPath("."):
            raise ValueError("Unsafe Git path")
    return values

def stage(repo,entry):
    return checked(repo,["add","-A","--",*paths_for(entry)])

def unstage(repo,entry):
    return checked(repo,["reset","-q","--",*paths_for(entry)])

def commit_plan(repo):
    raw=checked(repo,["diff","--cached","--raw","--no-abbrev","-z","--no-ext-diff","--no-textconv"])
    names=checked(repo,["diff","--cached","--name-only","-z","--no-ext-diff","--no-textconv"])
    if not raw:raise ValueError("No staged changes to commit.")
    head,rc,_=_git(repo,["rev-parse","--verify","HEAD"],limit=8192)
    fingerprint=hashlib.sha256((head if rc==0 else b"UNBORN")+b"\0"+raw).hexdigest()
    return fingerprint,[display_path(os.fsdecode(n)) for n in names.split(b"\0") if n]

def commit(repo,message,fingerprint):
    message=message.strip()
    if not message:raise ValueError("Enter a commit message.")
    if commit_plan(repo)[0]!=fingerprint:raise RuntimeError("The staged changes or HEAD changed. Review again before committing.")
    return checked(repo,["commit","-m",message],timeout=60)

def push_plan(repo):
    branch=os.fsdecode(checked(repo,["symbolic-ref","--short","HEAD"],limit=8192).rstrip(b"\n"))
    head=os.fsdecode(checked(repo,["rev-parse","--verify","HEAD"],limit=8192).rstrip(b"\n"))
    remotes=[os.fsdecode(n) for n in checked(repo,["remote"],limit=8192).splitlines() if n]
    if not remotes:raise ValueError("No Git remote configured. Add a remote using Git first.")
    return branch,head,remotes

def push(repo,remote,branch,head):
    current,tip,remotes=push_plan(repo)
    if branch!=current or head!=tip or remote not in remotes:
        raise RuntimeError("Branch, commit or remote changed. Review again before pushing.")
    # Exact reviewed commit and branch only; no force, tags or submodule pushes.
    return checked(repo,["push","--porcelain","--no-force","--no-follow-tags","--recurse-submodules=no","--",remote,head+":refs/heads/"+branch],timeout=90)
