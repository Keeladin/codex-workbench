"""Explicit local sandbox policies and one-shot approval request review."""
from pathlib import Path
from rpc_protocol import valid_id
import json

SANDBOX_MODES = ("read-only", "workspace-write")
APPROVAL_POLICIES = ("never", "on-request", "untrusted")
COMMAND_APPROVAL = "item/commandExecution/requestApproval"
FILE_APPROVAL = "item/fileChange/requestApproval"
PERMISSION_APPROVAL = "item/permissions/requestApproval"
REVIEWABLE = {COMMAND_APPROVAL, FILE_APPROVAL}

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
        accept=(isinstance(changes,list) and 0<len(changes)<=100
                and all(isinstance(c,dict) and isinstance(c.get("path"),str) and bool(c["path"]) and "\0" not in c["path"]
                        and "diff" in c and isinstance(c["diff"],str) for c in changes)
                and not params.get("grantRoot"))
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
    if not accept:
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
        if not isinstance(roots,list) or not roots or any(not isinstance(r,str) or not Path(r).is_absolute() or not Path(r).resolve().is_relative_to(Path(cwd).resolve()) for r in roots):return "unknown","never"
    except (OSError,ValueError):return "unknown","never"
    return "workspace-write",approval
