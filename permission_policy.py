"""Explicit local sandbox policies and one-shot approval request review."""
from dataclasses import dataclass
from pathlib import Path
from rpc_protocol import ProtocolError, valid_id
from execution_evidence import complete_activity, valid_live_item
import json

SANDBOX_MODES = ("read-only", "workspace-write")
APPROVAL_POLICIES = ("never", "on-request", "untrusted")
COMMAND_APPROVAL = "item/commandExecution/requestApproval"
FILE_APPROVAL = "item/fileChange/requestApproval"
PERMISSION_APPROVAL = "item/permissions/requestApproval"
REVIEWABLE = {COMMAND_APPROVAL, FILE_APPROVAL}

def _patch_text(changes):
    """One bounded immutable snapshot. Missing or oversized data cannot be approved."""
    if (not isinstance(changes,list) or not 0<len(changes)<=100
            or not all(isinstance(c,dict) and isinstance(c.get("path"),str) and c["path"].strip()
                       and "\0" not in c["path"] and isinstance(c.get("diff"),str)
                       and c["diff"] and "\0" not in c["diff"] for c in changes)
            or sum(len(c["path"])+len(c["diff"]) for c in changes)>120000):
        return None
    text=json.dumps(changes,sort_keys=True,ensure_ascii=True)
    return text if len(text)<=160000 else None


@dataclass(frozen=True)
class _FileRevision:
    text: str | None
    updated: bool
    verified: bool
    closed: bool = False


class FilePreviews:
    """Scoped patch evidence shared by foreground and background approvals.

    Explicit revisions survive failed checks on this connection. History
    cannot roll one back. A missing, ambiguous or conflicting item leaves
    approval disabled until a complete matching revision is available.
    """
    def __init__(self):
        self.files={}
        self.conflicts=set()

    def clear(self):
        self.files.clear()
        self.conflicts.clear()

    def invalidate(self,params):
        """Retain only the outer scope and IDs, never the disputed contents."""
        scope=params.get("threadId"),params.get("turnId")
        if not all(isinstance(v,str) and valid_id(v) for v in scope):return set()
        item=params.get("item")
        ids=(params.get("itemId"),item.get("id") if isinstance(item,dict) else None)
        keys={(*scope,i) for i in ids if isinstance(i,str) and valid_id(i)}
        self.conflicts.update(keys)
        if len(self.conflicts)>512:raise ProtocolError("Too many conflicting item identities")
        return keys

    def needs_capture(self,thread,turn):
        # Conflicts can predate launch acknowledgement and model creation.
        scope=thread,turn["id"]
        return any(key[:2]==scope for key in self.conflicts) and not complete_activity(turn,thread)

    def blocked(self,params):
        key=self.key(params)
        return all(isinstance(k,str) for k in key) and key in self.conflicts

    def review(self,method,params,command=None):
        if self.blocked(params):
            return ("Unverified operation","Item identity conflict.",False,
                    "Recheck the turn to verify the operation or decline this request.")
        return approval_preview(method,params,self.item(params) if method==FILE_APPROVAL else command)

    @staticmethod
    def key(params):
        return params.get("threadId"),params.get("turnId"),params.get("itemId")

    def available(self,params):
        key=self.key(params)
        if not all(isinstance(k,str) for k in key):return False
        entry=self.files.get(key)
        return bool(key not in self.conflicts and entry and entry.verified and entry.text and not entry.closed)

    def item(self,params):
        if not self.available(params):return None
        return {"changes":json.loads(self.files[self.key(params)].text)}

    def observe(self,method,params,*,checking=False):
        if not valid_live_item(method,params):
            self.invalidate(params)
            return None
        updated=method=="item/fileChange/patchUpdated"
        if updated:
            item_id=params.get("itemId")
            changes=params.get("changes")
        elif method in ("item/started","item/completed"):
            item=params.get("item") or {}
            if not isinstance(item,dict) or item.get("type")!="fileChange":return None
            item_id=item.get("id")
            changes=item.get("changes")
        else:return None
        key=params.get("threadId"),params.get("turnId"),item_id
        if not all(isinstance(k,str) and valid_id(k) for k in key):return None
        prior=self.files.get(key)
        if prior is None and len(self.files)>=512:return None
        if method=="item/completed":
            self.files[key]=_FileRevision(None,False,False,True)
        elif prior and (prior.closed or (not updated and prior.updated)):
            # Late starts do not undo patch updates or reopen finished items.
            return None
        else:
            text=_patch_text(changes)
            if prior and not updated and prior.text!=text:
                text=None
            self.files[key]=_FileRevision(text,updated,bool(text and not checking))
        return key

    def reconcile(self,thread,turn):
        scope=(thread,turn["id"])
        current={}
        # Missing or foreign items cannot clear an identity conflict.
        items=turn.get("items") if complete_activity(turn,thread) else None
        if items is not None:
            for item in items:
                if not isinstance(item,dict) or not isinstance(item.get("id"),str) or not valid_id(item["id"]):continue
                key=(*scope,item["id"])
                if key in current:
                    current[key]=None
                elif item.get("type")=="fileChange" and item.get("status","inProgress")=="inProgress":
                    current[key]=_patch_text(item.get("changes"))
                else:current[key]=None
        # Matching IDs and lifecycle status do not establish patch freshness.
        for key,entry in list(self.files.items()):
            if key[:2]!=scope or entry.closed:continue
            text=current.pop(key,None)
            if entry.updated and entry.text!=text:
                self.files[key]=_FileRevision(entry.text,True,False)
            else:
                self.files[key]=_FileRevision(text,entry.updated,bool(text))
        for key,text in current.items():
            if text and key not in self.files and len(self.files)<512:
                self.files[key]=_FileRevision(text,False,True)
        restored={}
        for item in items or ():
            key=(*scope,item["id"])
            if key not in self.conflicts or item.get("status","inProgress")!="inProgress":continue
            if item["type"]=="fileChange":
                entry=self.files.get(key)
                if not entry or not entry.verified or entry.closed:continue
            elif item["type"]=="commandExecution":
                if not all(isinstance(item.get(k),str) and item[k].strip() and len(item[k])<=80000
                           for k in ("command","cwd")):continue
                restored[key]=item
            else:continue
            self.conflicts.remove(key)
        return restored


def turn_permissions(mode, approval, cwd):
    if mode not in SANDBOX_MODES or approval not in APPROVAL_POLICIES:
        raise ValueError("Unsupported permission selection")
    if mode == "read-only":
        policy = {"type": "readOnly", "networkAccess": False}
    else:
        policy = {"type": "workspaceWrite", "writableRoots": [str(Path(cwd).resolve())],
                  "networkAccess": False, "excludeSlashTmp": False,
                  "excludeTmpdirEnvVar": False}
    return {"approvalPolicy": approval, "sandboxPolicy": policy}

def approval_preview(method, params, item):
    """Return complete review text, with no executable shell or markup interpretation.

    Only explicit one-off, fully described requests support an Accept decision.
    Persistent rules, root grants, opaque stdin and unknown scopes are not accepted.
    """
    item = item if isinstance(item,dict) else {}
    info = {"threadId": params.get("threadId"), "turnId": params.get("turnId"),
            "itemId": params.get("itemId"), "reason": params.get("reason")}
    accept = False
    scoped=all(isinstance(params.get(k),str) and valid_id(params[k]) for k in ("threadId","turnId","itemId"))
    warning = "Approval may allow an action outside the sandbox. Approve only after reviewing its exact scope."
    if method == COMMAND_APPROVAL:
        title = "Command approval"
        kind = params.get("kind") or "command"
        command = params.get("command") if "command" in params else item.get("command")
        cwd = params.get("cwd") if "cwd" in params else item.get("cwd")
        network = params.get("networkApprovalContext")
        info.update({"kind":kind, "command":command, "cwd":cwd,
                     "environmentId":params.get("environmentId"),
                     "networkApprovalContext":network,
                     "commandActions":params.get("commandActions")})
        if network is not None:
            title="Network access approval"
            accept=(isinstance(network,dict) and all(isinstance(network.get(k),str) and 0<len(network[k])<=1024 and network[k].isprintable() for k in ("host","protocol")))
        else:
            accept=(kind=="command" and isinstance(command,str) and bool(command.strip())
                    and isinstance(cwd,str) and bool(cwd.strip()) and Path(cwd).is_absolute() and "\0" not in command and "\0" not in cwd)
        if kind!="command":
            accept=False
        if item.get("command") and params.get("command") and item["command"]!=params["command"]:accept=False
        if item.get("cwd") and params.get("cwd") and item["cwd"]!=params["cwd"]:accept=False
        if params.get("additionalPermissions"):
            info["additionalPermissions"]=params["additionalPermissions"]
            accept=False
    elif method == FILE_APPROVAL:
        title = "File change approval"
        changes = item.get("changes")
        info.update({"changes":changes,"grantRoot":params.get("grantRoot")})
        accept=bool(_patch_text(changes) and not params.get("grantRoot"))
    else:
        title="Unsupported approval request"
        info["request"]=params
    if "availableDecisions" in params:
        available=params["availableDecisions"]
        info["availableDecisions"]=available
        if available is not None and (not isinstance(available,list) or "accept" not in available):
            accept=False
    # Show persistent-scope proposals for context, but never select those decisions.
    for k in ("approvalId","proposedExecpolicyAmendment","proposedNetworkPolicyAmendments"):
        if params.get(k) is not None:info[k]=params[k]
    accept=accept and scoped
    preview=json.dumps(info,indent=2,ensure_ascii=True)
    if len(preview)>160000:
        return title,preview[:160000]+"\n[Preview truncated]",False,"Request exceeds the complete-review limit. Decline or cancel."
    if method==FILE_APPROVAL and not changes:
        warning="Latest file changes unverified. Recheck the turn or decline this request."
    elif not accept:
        warning="One-time approval unavailable: the operation is incomplete, unsupported or requests a broader scope. Decline or cancel."
    return title,preview,accept,warning

def verified_resume_policy(result,cwd):
    """Only permit interactive continuation of a bounded, explicitly reported policy."""
    policy=result.get("sandbox")
    approval=result.get("approvalPolicy")
    if not isinstance(policy,dict) or policy.get("networkAccess") is not False or approval not in APPROVAL_POLICIES:return "unknown","never"
    if result.get("approvalsReviewer")!="user":return "unknown","never"
    kind=policy.get("type")
    if kind=="readOnly":return "read-only",approval
    if kind!="workspaceWrite":return "unknown","never"
    roots=policy.get("writableRoots")
    try:
        workspace=Path(cwd).resolve()
        if (not isinstance(roots,list) or not roots
                or any(not isinstance(r,str) or not Path(r).is_absolute() or Path(r).resolve()!=workspace for r in roots)
                or any(policy.get(flag,False) is not False for flag in ("excludeSlashTmp","excludeTmpdirEnvVar"))):
            return "unknown","never"
    except (OSError,ValueError):return "unknown","never"
    return "workspace-write",approval
