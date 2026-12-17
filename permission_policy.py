"""Explicit local sandbox policies and one-shot approval request review."""
from pathlib import Path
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
    item = item or {}
    info = {"threadId": params.get("threadId"), "turnId": params.get("turnId"),
            "itemId": params.get("itemId"), "reason": params.get("reason")}
    accept = False
    warning = "Approval may allow an action outside the sandbox. Approve only after reviewing its exact scope."
    if method == COMMAND_APPROVAL:
        title = "Command approval"
        kind = params.get("kind") or "command"
        command = params.get("command") or item.get("command")
        cwd = params.get("cwd") or item.get("cwd")
        network = params.get("networkApprovalContext")
        info.update({"kind":kind, "command":command, "cwd":cwd,
                     "environmentId":params.get("environmentId"),
                     "networkApprovalContext":network,
                     "commandActions":params.get("commandActions")})
        if network:
            title="Network access approval"
            accept=(isinstance(network,dict) and isinstance(network.get("host"),str) and bool(network.get("host")) and isinstance(network.get("protocol"),str) and bool(network.get("protocol")))
        else:
            accept=(kind=="command" and isinstance(command,str) and bool(command.strip())
                    and isinstance(cwd,str) and bool(cwd.strip()))
        if kind!="command":
            accept=False
        if params.get("additionalPermissions"):
            info["additionalPermissions"]=params["additionalPermissions"]
            accept=False
    elif method == FILE_APPROVAL:
        title = "File change approval"
        changes = item.get("changes")
        info.update({"changes":changes,"grantRoot":params.get("grantRoot")})
        accept=(isinstance(changes,list) and bool(changes)
                and all(isinstance(c,dict) and isinstance(c.get("path"),str)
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
    if not accept:
        warning="One-time approval unavailable: the operation is incomplete, unsupported or requests a broader scope. Decline or cancel."
    return title,json.dumps(info,indent=2,ensure_ascii=True),accept,warning
