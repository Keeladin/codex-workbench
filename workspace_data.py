"""Bounded, read-only workspace inspection without executing Git diff drivers."""
from dataclasses import dataclass
import os
from pathlib import Path
import selectors
import stat
import subprocess
import time

MAX_PREVIEW=256*1024
MAX_DIFF=512*1024
MAX_STATUS=512*1024
MAX_DIRECTORY_ITEMS=1500

def display_path(value):
    return str(value).encode("utf-8","backslashreplace").decode("utf-8").replace("\n","\\n").replace("\r","\\r").replace("\t","\\t")

@dataclass(frozen=True)
class FileEntry:
    path:Path
    kind:str

def directory_entries(root,directory,show_hidden=False):
    root=Path(root).resolve()
    directory=Path(directory)
    if directory.is_symlink() or not directory.resolve().is_relative_to(root):
        raise ValueError("Directory is outside the workspace or is a symlink")
    entries=[]
    truncated=False
    with os.scandir(directory) as it:
        for entry in it:
            if entry.name==".git" or (not show_hidden and entry.name.startswith(".")):continue
            if len(entries)>=MAX_DIRECTORY_ITEMS:
                truncated=True;break
            try:
                kind="link" if entry.is_symlink() else "directory" if entry.is_dir(follow_symlinks=False) else "file" if entry.is_file(follow_symlinks=False) else "special"
                entries.append(FileEntry(Path(entry.path),kind))
            except OSError:
                continue
    entries.sort(key=lambda x:(x.kind!="directory",x.path.name.casefold()))
    return entries,truncated

def preview_file(root,path,limit=MAX_PREVIEW):
    root=Path(root).resolve()
    path=Path(path)
    if path.is_symlink() or not path.resolve().is_relative_to(root):
        return "Symbolic link or outside workspace; not followed.",False
    try:
        fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
        with os.fdopen(fd,"rb") as f:
            if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                return "Not a regular file.",False
            data=f.read(limit+1)
    except OSError as e:
        return "Cannot read file: "+str(e),False
    if b"\0" in data:
        return "Binary file — text preview unavailable.",False
    truncated=len(data)>limit
    return data[:limit].decode("utf-8",errors="replace"),truncated

@dataclass(frozen=True)
class GitEntry:
    status:str
    path:str
    old_path:str|None=None

def parse_status(data):
    branch=""
    entries=[]
    tokens=data.split(b"\0")
    if tokens and not tokens[-1]:tokens.pop()
    i=0
    while i<len(tokens):
        token=os.fsdecode(tokens[i]);i+=1
        if token.startswith("## "):
            branch=token[3:];continue
        if len(token)<4 or token[2]!=" ":continue
        status,path=token[:2],token[3:]
        old=None
        if "R" in status or "C" in status:
            if i>=len(tokens):break
            old=os.fsdecode(tokens[i]);i+=1
        entries.append(GitEntry(status,path,old))
    return branch,entries

def _git(cwd,args,limit=MAX_DIFF,timeout=12):
    cmd=["git","--no-pager","--no-optional-locks","-c","core.fsmonitor=false",
         "-c","core.untrackedCache=false","-C",str(cwd),*args]
    env={**os.environ,"GIT_OPTIONAL_LOCKS":"0","GIT_TERMINAL_PROMPT":"0","GIT_LITERAL_PATHSPECS":"1"}
    p=subprocess.Popen(cmd,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,env=env)
    data=bytearray();truncated=False
    deadline=time.monotonic()+timeout
    try:
        with selectors.DefaultSelector() as sel:
            sel.register(p.stdout,selectors.EVENT_READ)
            while True:
                remain=deadline-time.monotonic()
                if remain<=0 or not sel.select(remain):
                    raise TimeoutError("Git inspection timed out.")
                chunk=os.read(p.stdout.fileno(),min(65536,limit+1-len(data)))
                if not chunk:break
                data.extend(chunk)
                if len(data)>limit:
                    truncated=True;break
        if truncated:
            p.terminate()
        try:rc=p.wait(timeout=max(0.1,deadline-time.monotonic()))
        except subprocess.TimeoutExpired:
            raise TimeoutError("Git inspection timed out.")
        return bytes(data[:limit]),rc,truncated
    finally:
        if p.poll() is None:
            p.kill();p.wait()
        p.stdout.close()

def git_status(workspace):
    root=Path(workspace).resolve()
    output,rc,_=_git(root,["rev-parse","--show-toplevel"],limit=8192)
    if rc:
        return None,"Not a Git repository",[],False
    repo=Path(os.fsdecode(output.rstrip(b"\n"))).resolve()
    scope=root.relative_to(repo)
    data,rc,limited=_git(repo,["status","--porcelain=v1","-z","--branch","--untracked-files=all","--",str(scope)],MAX_STATUS)
    if rc and not limited:
        raise RuntimeError(data.decode("utf-8",errors="replace"))
    if limited:data=data[:data.rfind(b"\0")+1] if b"\0" in data else b""
    branch,entries=parse_status(data)
    return repo,branch,entries,limited

def git_diff(repo,entry,staged=False):
    if entry.status=="??":
        if staged:return "Untracked file is not staged.",False
        contents,limited=preview_file(repo,Path(repo)/entry.path)
        if contents.startswith(("Binary file —","Cannot read file:","Symbolic link or outside","Not a regular file.")):
            return contents,limited
        path=display_path(entry.path)
        text="--- /dev/null\n+++ b/"+path+"\n@@ Untracked file @@\n"+"".join("+"+line+"\n" for line in contents.splitlines())
        return text,limited
    args=["diff","--no-ext-diff","--no-textconv","--no-color","--unified=3"]
    if staged:args.append("--cached")
    paths=[entry.path]
    if entry.old_path:paths.append(entry.old_path)
    data,rc,limited=_git(repo,[*args,"--",*paths])
    if rc and not limited:raise RuntimeError(data.decode("utf-8",errors="replace"))
    return data.decode("utf-8",errors="replace") or "No changes in this view.",limited
