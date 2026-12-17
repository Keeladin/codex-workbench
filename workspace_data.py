"""Bounded, read-only workspace inspection without executing Git diff drivers."""
from dataclasses import dataclass
import os
from pathlib import Path
import selectors
import signal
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

def open_beneath(root,path,flags):
    """Open a path via directory descriptors; reject every symlink component."""
    root=Path(os.path.abspath(root));path=Path(path)
    if not path.is_absolute():path=root/path
    relative=path.relative_to(root)
    if ".." in relative.parts or ".." in root.parts:raise ValueError("Unsafe workspace path")
    directory=os.open("/",os.O_RDONLY|os.O_DIRECTORY|os.O_CLOEXEC)
    try:
        for part in (*root.parts[1:],*relative.parts[:-1]):
            child=os.open(part,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC,dir_fd=directory)
            os.close(directory);directory=child
        if not relative.parts:
            if not flags&os.O_DIRECTORY:raise ValueError("Expected a file beneath the workspace")
            return os.dup(directory)
        return os.open(relative.parts[-1],flags|os.O_NOFOLLOW|os.O_CLOEXEC,dir_fd=directory)
    finally:os.close(directory)

def directory_entries(root,directory,show_hidden=False):
    directory=Path(directory)
    entries=[];truncated=False
    try:fd=open_beneath(root,directory,os.O_RDONLY|os.O_DIRECTORY)
    except (OSError,ValueError):raise ValueError("Directory is outside the workspace or is a symlink") from None
    try:
        with os.scandir(fd) as it:
            for entry in it:
                if entry.name==".git" or (not show_hidden and entry.name.startswith(".")):continue
                if len(entries)>=MAX_DIRECTORY_ITEMS:
                    truncated=True;break
                try:
                    kind="link" if entry.is_symlink() else "directory" if entry.is_dir(follow_symlinks=False) else "file" if entry.is_file(follow_symlinks=False) else "special"
                    entries.append(FileEntry(directory/entry.name,kind))
                except OSError:continue
    finally:os.close(fd)
    entries.sort(key=lambda x:(x.kind!="directory",x.path.name.casefold()))
    return entries,truncated

def preview_file(root,path,limit=MAX_PREVIEW):
    try:
        fd=open_beneath(root,path,os.O_RDONLY|os.O_NONBLOCK)
        with os.fdopen(fd,"rb") as f:
            if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):return "Not a regular file.",False
            data=f.read(limit+1)
    except (OSError,ValueError):
        return "Symbolic link or outside workspace; not followed. File may also be unavailable.",False
    if b"\0" in data:return "Binary file — text preview unavailable.",False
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

GIT_SCOPE_ENV={"GIT_DIR","GIT_WORK_TREE","GIT_COMMON_DIR","GIT_INDEX_FILE","GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES","GIT_PREFIX","GIT_CEILING_DIRECTORIES","GIT_DISCOVERY_ACROSS_FILESYSTEM",
    "GIT_CONFIG","GIT_CONFIG_COUNT","GIT_CONFIG_PARAMETERS","GIT_CONFIG_GLOBAL","GIT_CONFIG_SYSTEM",
    "GIT_CONFIG_NOSYSTEM","GIT_NAMESPACE","GIT_SHALLOW_FILE","GIT_REPLACE_REF_BASE","GIT_GRAFT_FILE",
    "GIT_QUARANTINE_PATH","GIT_EXEC_PATH","GIT_EXTERNAL_DIFF","GIT_DIFF_OPTS","GIT_PROTOCOL_FROM_USER"}

def git_environment():
    env={k:v for k,v in os.environ.items() if k not in GIT_SCOPE_ENV and not k.startswith(("GIT_CONFIG_KEY_","GIT_CONFIG_VALUE_","GIT_TRACE"))}
    env.update(GIT_OPTIONAL_LOCKS="0",GIT_TERMINAL_PROMPT="0",GIT_LITERAL_PATHSPECS="1",
               GIT_ALLOW_PROTOCOL="file:git:ssh:http:https")
    return env

def _git(cwd,args,limit=MAX_DIFF,timeout=12,_filter_check=True):
    # Repository-local executable clean/process filters can run even during git status.
    # Keep installed user/system filters and reviewed Git hooks compatible, but never
    # silently run a repository-configured filter in the GUI.
    if _filter_check and args and args[0] in ("status","diff","add","switch","checkout","restore","merge","pull","worktree","commit","reset"):
        keys,rc,cut=_git(cwd,["config","--local","--includes","--name-only","--get-regexp",r"^filter\..*\.(clean|smudge|process)$"],limit=16384,timeout=min(4,timeout),_filter_check=False)
        if cut or rc==0:
            raise RuntimeError("Repository-local executable Git filters are blocked in Workbench. Review the repository configuration in the terminal.")
        if rc not in (1,):
            # Non-repository commands may legitimately have no local configuration.
            exists,found,_=_git(cwd,["rev-parse","--git-dir"],limit=8192,timeout=min(4,timeout),_filter_check=False)
            if found==0:raise RuntimeError("Could not verify local Git filter configuration.")
    cmd=["git","--no-pager","--no-optional-locks","-c","core.fsmonitor=false",
         "-c","core.untrackedCache=false","-C",str(cwd),*args]
    p=subprocess.Popen(cmd,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,env=git_environment(),start_new_session=True)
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
        if truncated and p.poll() is None:
            try:os.killpg(p.pid,signal.SIGTERM)
            except ProcessLookupError:pass
        try:rc=p.wait(timeout=max(0.1,deadline-time.monotonic()))
        except subprocess.TimeoutExpired:
            raise TimeoutError("Git inspection timed out.")
        return bytes(data[:limit]),rc,truncated
    finally:
        if p.poll() is None:
            try:os.killpg(p.pid,signal.SIGKILL)
            except ProcessLookupError:pass
            p.wait()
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
