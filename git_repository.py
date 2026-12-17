"""Repository lifecycle and explicit human-reviewed Git operations."""
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
from urllib.parse import urlsplit,urlunsplit
from git_actions import checked,paths_for,push_plan,push
from workspace_data import _git,git_status,display_path,MAX_DIFF

def output(repo,args,**kw):
    return checked(repo,args,**kw).decode("utf-8",errors="replace").strip()

def repo_root(path):
    data,rc,_=_git(path,["rev-parse","--show-toplevel"],8192)
    return Path(os.fsdecode(data.rstrip(b"\n"))).resolve() if not rc else None

def init_repo(path):
    path=Path(path).resolve()
    if not path.is_dir() or repo_root(path):raise ValueError("Choose a folder that is not already inside a Git repository.")
    bare,rc,_=_git(path,["rev-parse","--is-bare-repository"],8192)
    if not rc and bare.strip()==b"true":raise ValueError("Selected folder is already a bare Git repository.")
    checked(path,["init"])
    return path

def remote_url(value):
    """Reject embedded credentials, shell-based remote helpers and control characters."""
    value=value.strip()
    if not value or any(ord(c)<32 for c in value) or value.startswith("-") or "::" in value:
        raise ValueError("Enter a Git HTTPS, SSH or absolute local repository URL.")
    if value.startswith("/"):return value
    if "://" not in value and re.fullmatch(r"(?:[A-Za-z0-9_.-]+@)?[A-Za-z0-9.-]+:[^\s:]+",value):return value
    u=urlsplit(value)
    if u.scheme not in ("https","http","ssh","git","file") or not u.path:
        raise ValueError("Use an HTTPS, SSH, Git or absolute local repository URL.")
    if u.password is not None or (u.username and u.scheme in ("https","http")) or u.query or u.fragment:
        raise ValueError("Use a credential-free URL. Authenticate through Git or SSH instead.")
    if u.scheme!="file" and not u.hostname:raise ValueError("Remote host is missing.")
    if u.scheme=="file" and u.hostname not in (None,"localhost"):raise ValueError("Use a local file path.")
    return value

def safe_url(value):
    try:
        u=urlsplit(value)
        if u.scheme and u.netloc:
            host=u.netloc.rsplit("@",1)[-1]
            return urlunsplit((u.scheme,host,u.path,"",""))
    except ValueError:pass
    return display_path(value)

def name_ok(name):
    name=name.strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]*",name) or name.endswith("/") or ".." in name or "//" in name:
        raise ValueError("Enter a simple Git remote name, for example origin.")
    return name

def remotes(repo):
    result=[]
    for name in output(repo,["remote"]).splitlines():
        name_ok(name)
        urls=output(repo,["remote","get-url","--all",name]).splitlines()
        pushes=output(repo,["remote","get-url","--push","--all",name]).splitlines()
        fingerprint=hashlib.sha256(("\0".join(urls)+"\0push\0"+"\0".join(pushes)).encode()).hexdigest()
        supported=True
        try:
            for url in urls+pushes:remote_url(url)
        except ValueError:supported=False
        result.append({"name":name,"fetch":", ".join(map(safe_url,urls)),"push":", ".join(map(safe_url,pushes)),
                       "supported":supported,
                       "fingerprint":fingerprint,"multiple":len(urls)!=1 or len(pushes)!=1,
                       "separate_push":urls!=pushes})
    return result

def remote_state(repo,name,fingerprint=None):
    found=next((r for r in remotes(repo) if r["name"]==name),None)
    if not found or (fingerprint is not None and found["fingerprint"]!=fingerprint):
        raise RuntimeError("Remote configuration changed. Review it again.")
    return found

def add_remote(repo,name,url):
    name=name_ok(name);url=remote_url(url)
    if any(r["name"]==name for r in remotes(repo)):raise ValueError("Remote name already exists.")
    return checked(repo,["remote","add",name,url])

def edit_remote(repo,name,url,fingerprint,push_url=None):
    state=remote_state(repo,name,fingerprint);url=remote_url(url)
    if state["multiple"]:raise ValueError("Multiple remote URLs must be edited in the terminal.")
    if push_url is not None:push_url=remote_url(push_url)
    checked(repo,["remote","set-url",name,url])
    if push_url is not None:checked(repo,["remote","set-url","--push",name,push_url])
    return b"Remote updated"

def remove_remote(repo,name,fingerprint):
    remote_state(repo,name,fingerprint)
    return checked(repo,["remote","remove",name])

def clone_repo(parent,name,url):
    parent=Path(parent).resolve();name=name.strip();url=remote_url(url)
    if not parent.is_dir() or not name or Path(name).name!=name or name in (".","..") or name.startswith("."):
        raise ValueError("Choose a parent folder and a new directory name.")
    dest=parent/name
    if dest.exists() or dest.is_symlink():raise ValueError("Destination already exists; choose a new folder name.")
    effective=output(parent,["ls-remote","--get-url","--",url],limit=8192)
    if effective!=url:raise ValueError("Git rewrote the clone URL. Review and enter the effective credential-free destination explicitly.")
    checked(parent,["clone","--no-recurse-submodules","--",url,str(dest)],timeout=180)
    return dest

def local_branch(name,repo):
    name=name.strip()
    if not name or name.startswith("-") or "@{" in name or output(repo,["check-ref-format","--branch",name])!=name:
        raise ValueError("Invalid branch name.")
    return name

def branch_tip(repo,name):
    return output(repo,["rev-parse","--verify","refs/heads/"+local_branch(name,repo)])

def current_tip(repo):
    branch=output(repo,["symbolic-ref","--short","HEAD"])
    head=output(repo,["rev-parse","--verify","HEAD"])
    return branch,head

def branch_plan(repo):
    branch,head=current_tip(repo)
    rows=output(repo,["for-each-ref","--format=%(refname:short)%00%(objectname)","refs/heads"]).splitlines()
    return branch,head,[tuple(r.split("\0",1)) for r in rows if "\0" in r]

def require_clean(repo):
    _root,_branch,entries,limited=git_status(repo)
    if entries or limited:raise ValueError("Commit or stash all repository changes before switching, merging or pulling.")
    if merge_in_progress(repo):raise ValueError("Finish or abort the current merge first.")

def verify_tip(repo,branch,head):
    if current_tip(repo)!=(branch,head):raise RuntimeError("Current branch or commit changed; review again.")

def create_branch(repo,name,branch,head,switch=False):
    verify_tip(repo,branch,head);name=local_branch(name,repo)
    if switch:
        require_clean(repo)
        return checked(repo,["switch","-c",name])
    return checked(repo,["branch",name,head])

def switch_branch(repo,target,tip,branch,head):
    verify_tip(repo,branch,head);require_clean(repo)
    if branch_tip(repo,target)!=tip:raise RuntimeError("Target branch changed; review again.")
    return checked(repo,["switch","--",target])

def merge_branch(repo,target,tip,branch,head):
    verify_tip(repo,branch,head);require_clean(repo)
    if branch_tip(repo,target)!=tip:raise RuntimeError("Target branch changed; review again.")
    return checked(repo,["merge","--no-edit","--",target],timeout=90)

def merge_in_progress(repo):
    _,rc,_=_git(repo,["rev-parse","--verify","MERGE_HEAD"],8192)
    return not rc

def abort_merge(repo):
    if not merge_in_progress(repo):raise ValueError("No merge is in progress.")
    return checked(repo,["merge","--abort"])

def sync_plan(repo):
    branch,head,names=push_plan(repo)
    targets=remotes(repo)
    upstream=output(repo,["for-each-ref","--format=%(upstream:remotename)%00%(upstream:remoteref)","refs/heads/"+branch])
    remote,_,ref=upstream.partition("\0")
    return branch,head,targets,remote,ref.removeprefix("refs/heads/")

def fetch(repo,name,fingerprint):
    state=remote_state(repo,name,fingerprint)
    if state["multiple"] or not state["supported"]:raise ValueError("This remote has multiple or unsupported/credential-bearing URLs. Review its configuration first.")
    return checked(repo,["fetch","--no-recurse-submodules","--",name],timeout=90)

def pull(repo,name,remote_branch,branch,head,fingerprint):
    verify_tip(repo,branch,head);state=remote_state(repo,name,fingerprint);require_clean(repo)
    if state["multiple"] or not state["supported"]:raise ValueError("This remote has multiple or unsupported/credential-bearing URLs. Review its configuration first.")
    remote_branch=local_branch(remote_branch,repo)
    return checked(repo,["pull","--ff-only","--no-rebase","--no-recurse-submodules","--",name,remote_branch],timeout=90)

def set_upstream_if_missing(repo,name,branch):
    upstream=output(repo,["for-each-ref","--format=%(upstream)","refs/heads/"+branch])
    if not upstream:
        checked(repo,["branch","--set-upstream-to="+name+"/"+branch,branch])

def push_reviewed(repo,name,branch,head,fingerprint,track=False):
    state=remote_state(repo,name,fingerprint)
    if state["multiple"] or not state["supported"]:raise ValueError("This remote has multiple or unsupported/credential-bearing URLs. Review its configuration first.")
    result=push(repo,name,branch,head)
    if track:
        try:set_upstream_if_missing(repo,name,branch)
        except Exception as e:raise RuntimeError("Push succeeded but upstream could not be configured: "+str(e))
    return result

def history(repo,limit=100):
    raw=checked(repo,["log","-z","--max-count="+str(limit),"--date=short","--format=%H%x00%h%x00%ad%x00%s"],limit=MAX_DIFF)
    values=raw.split(b"\0")
    if values and values[-1]==b"":values.pop()
    return [tuple(v.decode("utf-8",errors="replace") for v in values[i:i+4]) for i in range(0,len(values)-3,4)]

def commit_detail(repo,sha):
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}",sha):raise ValueError("Invalid commit ID.")
    data,rc,limited=_git(repo,["show","--no-color","--no-ext-diff","--no-textconv","--format=fuller","--stat","--patch",sha,"--"])
    if rc and not limited:raise RuntimeError("Unable to inspect commit.")
    return data.decode("utf-8",errors="replace")+("\n[Preview truncated]" if limited else "")

def discard_plan(repo,entry):
    current=next((e for e in git_status(repo)[2] if e.path==entry.path),None)
    if current!=entry:raise RuntimeError("File status changed; refresh before discarding.")
    paths_for(entry)
    if entry.status=="??":
        path=Path(repo)/entry.path
        if not (path.is_file() or path.is_symlink()):raise ValueError("Only single untracked files can be discarded.")
        st=path.lstat();data=str((st.st_ino,st.st_size,st.st_mtime_ns,st.st_ctime_ns)).encode()
        if path.is_symlink():data+=os.fsencode(os.readlink(path))
        else:data+=checked(repo,["hash-object","--no-filters","--",entry.path])
    elif entry.status[1] in ("M","D","T") and entry.status not in ("UU","UD","DU","AA","DD","AU","UA"):
        data=checked(repo,["diff","--binary","--no-ext-diff","--no-textconv","--",entry.path],limit=MAX_DIFF)
        data+=checked(repo,["diff","--cached","--binary","--no-ext-diff","--no-textconv","--",entry.path],limit=MAX_DIFF)
    else:raise ValueError("No supported unstaged changes to discard. Staged changes are preserved.")
    return hashlib.sha256(entry.status.encode()+b"\0"+data).hexdigest()

def discard(repo,entry,fingerprint):
    if discard_plan(repo,entry)!=fingerprint:raise RuntimeError("File changed after review. Review again before discarding.")
    if entry.status=="??":return checked(repo,["clean","--force","--",entry.path])
    return checked(repo,["restore","--worktree","--",entry.path])

def github_cli():
    gh=shutil.which("gh")
    if not gh:raise ValueError("GitHub CLI (gh) is not installed. Install it before using GitHub actions.")
    return gh

def gh_command(repo,args,timeout=45):
    gh=github_cli()
    env={**os.environ,"GH_HOST":"github.com","GH_PROMPT_DISABLED":"1"}
    result=subprocess.run([gh,*args],cwd=repo,env=env,capture_output=True,text=True,timeout=timeout)
    if result.returncode:raise RuntimeError("GitHub CLI operation failed. Check sign-in, repository name, visibility and connectivity.")
    return result.stdout.strip()

def github_auth_status(repo=None):
    """Return (state, login); never return or display credential output."""
    gh=shutil.which("gh")
    if not gh:return "missing",None
    env={**os.environ,"GH_HOST":"github.com","GH_PROMPT_DISABLED":"1"}
    try:
        result=subprocess.run([gh,"api","user","--jq",".login"],cwd=repo or Path.home(),
                              env=env,capture_output=True,text=True,timeout=12)
    except (OSError,subprocess.TimeoutExpired):return "unverified",None
    login=result.stdout.strip()
    if result.returncode==0 and re.fullmatch(r"[A-Za-z0-9-]+",login):
        return "authenticated",login
    # gh reports missing/invalid credentials separately from transport failures.
    hint=result.stderr.lower()
    if result.returncode==4 or any(marker in hint for marker in (
            "gh auth login","not logged in","bad credentials","http 401","requires authentication")):
        return "signed_out",None
    return "unverified",None

def github_account(repo):
    try:account=gh_command(repo,["api","user","--jq",".login"])
    except Exception:raise RuntimeError("GitHub CLI is not authenticated or GitHub is unavailable. Use Repository → GitHub sign in.")
    if not re.fullmatch(r"[A-Za-z0-9-]+",account):raise ValueError("Could not verify GitHub account.")
    return account

def github_name(name):
    name=name.strip()
    if not re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9_.-]+",name):raise ValueError("Enter owner/repository-name.")
    return name

def github_create(repo,name,visibility):
    name=github_name(name)
    if visibility not in ("private","public"):raise ValueError("Select visibility.")
    gh_command(repo,["repo","create",name,"--"+visibility],timeout=90)
    return "https://github.com/"+name+".git"

def require_publish_root(repo,workspace):
    root=repo_root(workspace)
    if root is None or Path(repo).resolve()!=root or Path(workspace).resolve()!=root:
        raise ValueError("Publishing requires the repository root as the selected workspace. Select the root: "+str(root or repo))
    return root

def publication_plan(repo,workspace):
    root=require_publish_root(repo,workspace)
    branch,head=current_tip(root)
    names=checked(root,["ls-tree","-r","--name-only","-z",head])
    files=[display_path(os.fsdecode(n)) for n in names.split(b"\0") if n]
    return branch,head,files

def github_publish(repo,name,visibility,remote,branch,head,*,workspace):
    repo=require_publish_root(repo,workspace)
    verify_tip(repo,branch,head);remote=name_ok(remote)
    if any(r["name"]==remote for r in remotes(repo)):raise ValueError("Choose an unused remote name.")
    url=github_create(repo,name,visibility)
    try:add_remote(repo,remote,url)
    except Exception:raise RuntimeError("GitHub repository was created at "+url+" but remote setup failed. Add that URL manually.")
    try:
        target=remote_state(repo,remote)
        push_reviewed(repo,remote,branch,head,target["fingerprint"],track=True)
    except Exception as e:raise RuntimeError("GitHub repository created and remote configured at "+url+". Push or tracking setup did not complete: "+str(e))
    return url
