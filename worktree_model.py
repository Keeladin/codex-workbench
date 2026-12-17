"""Bounded, explicit Git worktree operations. Never force-remove or delete branches."""
from dataclasses import dataclass
import os
from pathlib import Path
import re

from git_actions import checked, redact_git_text
from git_repository import repo_root, local_branch, branch_tip, current_tip, require_clean, merge_branch
from workspace_data import _git,git_status,display_path

MAX_LIST = 1024 * 1024


@dataclass(frozen=True)
class Worktree:
    path: str
    head: str
    branch: str = ""
    detached: bool = False
    bare: bool = False
    locked: bool = False
    prunable: bool = False
    main: bool = False


def parse_worktrees(raw):
    result = []
    for chunk in raw.split(b"\0\0"):
        if not chunk:
            continue
        data = dict()
        for field in chunk.strip(b"\0").split(b"\0"):
            key, _, value = field.partition(b" ")
            data[key] = os.fsdecode(value)
        path = data.get(b"worktree")
        head = data.get(b"HEAD", "")
        if not path or not Path(path).is_absolute() or (head and not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", head)):
            raise ValueError("Invalid Git worktree inventory.")
        branch = data.get(b"branch", "")
        if branch and not branch.startswith("refs/heads/"):
            raise ValueError("Invalid worktree branch.")
        result.append(Worktree(path,head,branch.removeprefix("refs/heads/"),b"detached" in data,
                               b"bare" in data,b"locked" in data,b"prunable" in data,not result))
    if not result or len(result)>200 or len({t.path for t in result})!=len(result):
        raise ValueError("Worktree inventory is missing, ambiguous or exceeds 200 entries.")
    return result


def inventory(workspace):
    root = repo_root(workspace)
    if root != Path(workspace).resolve():
        raise ValueError("Select a Git worktree root, not a subfolder.")
    return parse_worktrees(checked(root,["worktree","list","--porcelain","-z"],limit=MAX_LIST))


def common_dir(root):
    return os.fsdecode(checked(root,["rev-parse","--path-format=absolute","--git-common-dir"],limit=8192).rstrip(b"\n"))


def validate_target(anchor, path, expected=None, writable=False):
    root = Path(anchor).resolve()
    target = Path(path)
    if target.resolve()!=target or not target.is_dir():
        raise ValueError("Worktree path no longer resolves to the reviewed directory.")
    trees=inventory(root)
    item=next((t for t in trees if t.path==str(target)),None)
    if not item or item.bare or item.prunable or not item.head or item.head==("0"*len(item.head)):
        raise ValueError("Choose an available, initialized registered worktree.")
    if expected is not None and item!=expected:
        raise ValueError("Worktree identity, branch or commit changed. Refresh and review again.")
    if repo_root(target)!=target or Path(common_dir(target)).resolve()!=Path(common_dir(root)).resolve():
        raise ValueError("Worktree no longer belongs to the selected repository.")
    if writable and (item.main or target==root or item.detached or item.locked or not item.branch):
        raise ValueError("Workspace-write agents require a separate, unlocked, branch-based linked worktree.")
    return item


def destination(trees, path):
    target=Path(path).expanduser()
    if not target.is_absolute() or not target.name or any(ord(c)<32 for c in str(target)):
        raise ValueError("Enter a new absolute directory path.")
    if target.resolve()!=target or not target.parent.is_dir() or target.exists() or target.is_symlink():
        raise ValueError("Choose a nonexistent directory under an existing resolved parent.")
    for t in trees:
        base=Path(t.path).resolve()
        if target.is_relative_to(base) or base.is_relative_to(target):
            raise ValueError("Worktrees must not be nested inside each other.")
    if repo_root(target.parent):
        raise ValueError("Destination parent is already inside a Git repository.")
    return target


def create_plan(anchor, path, name, existing=False):
    root=Path(anchor).resolve()
    trees=inventory(root)
    target=destination(trees,path)
    name=local_branch(name,root)
    if existing:
        tip=branch_tip(root,name)
        if any(t.branch==name for t in trees):
            raise ValueError("That branch is already checked out in another worktree.")
        base=""
    else:
        base,tip=current_tip(root)
        _,rc,_=_git(root,["show-ref","--verify","--quiet","refs/heads/"+name],1024)
        if rc==0:
            raise ValueError("Branch already exists. Choose an unused branch name.")
        if rc!=1:
            raise ValueError("Could not verify whether the branch exists.")
    return (str(target),name,existing,base,tip)


def create(anchor, plan):
    path,name,existing,base,tip=plan
    if create_plan(anchor,path,name,existing)!=plan:
        raise ValueError("Branch, commit or destination changed. Review again.")
    args=["worktree","add"]
    if not existing:
        args += ["-b",name]
    args += ["--",path,name if existing else tip]
    checked(anchor,args,timeout=90)
    item=validate_target(anchor,path)
    if item.branch!=name or item.head!=tip:
        raise RuntimeError("Git created a worktree but its branch/tip differs. Inspect manually; nothing removed.")
    return item


def ensure_pristine(path):
    data,rc,cut=_git(path,["status","--porcelain=v1","-z","--untracked-files=all","--ignored=matching"],limit=MAX_LIST)
    if rc or cut or data:
        raise ValueError("Worktree is not demonstrably pristine (tracked, untracked or ignored files). Nothing removed.")
    require_clean(path)


def remove(anchor, expected):
    item=validate_target(anchor,expected.path,expected)
    if item.main or item.locked or item.prunable or Path(item.path)==Path(anchor).resolve():
        raise ValueError("Cannot remove the primary, selected, locked or unavailable worktree.")
    ensure_pristine(item.path)
    checked(anchor,["worktree","remove","--",item.path],timeout=90)
    if any(t.path==item.path for t in inventory(anchor)):
        raise RuntimeError("Git still lists the worktree. Inspect manually.")


def compare(anchor, expected):
    item=validate_target(anchor,expected.path,expected)
    branch,head=current_tip(anchor)
    if not item.branch or item.branch==branch or item.detached:
        raise ValueError("Choose a different checked-out branch.")
    if branch_tip(anchor,item.branch)!=item.head:
        raise ValueError("Source branch changed. Refresh.")
    log=checked(anchor,["log","--no-decorate","--oneline","--max-count=100",head+".."+item.head],limit=65536)
    stat=checked(anchor,["diff","--no-ext-diff","--no-textconv","--stat",head+"..."+item.head],limit=65536)
    return (branch,head,item,redact_git_text(os.fsdecode(log)),redact_git_text(os.fsdecode(stat)))


def merge(anchor, plan):
    branch,head,item,_,_=plan
    validate_target(anchor,item.path,item)
    require_clean(item.path)
    return merge_branch(anchor,item.branch,item.head,branch,head)

def status_report(anchor,expected):
    item=validate_target(anchor,expected.path,expected)
    root,branch,entries,limited=git_status(item.path)
    if root!=Path(item.path):raise ValueError("Worktree scope changed.")
    lines=[item.path,branch,"HEAD "+item.head,"",f"{len(entries)} observed changed paths"+(" (partial)" if limited else ""),""]
    lines.extend(f"{e.status} {display_path(e.path)}" for e in entries[:200])
    if len(entries)>200:lines.append("… additional paths omitted")
    return "\n".join(lines)
