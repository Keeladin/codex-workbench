"""Explicit local sandbox policies and one-shot approval request review."""
from dataclasses import dataclass
from pathlib import Path
from rpc_protocol import ProtocolError, valid_id
from execution_evidence import complete_activity, valid_live_item
import hashlib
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
    # An in-flight observation must match a complete read, even after failure.
    must_match: bool = False


@dataclass(frozen=True)
class _Operation:
    """The operation bound to one item, independent of the rendered widget."""
    method: str
    command: str | None = None
    cwd: str | None = None

    @classmethod
    def from_item(cls,item):
        if item.get("type")=="fileChange":
            return cls(FILE_APPROVAL)
        if item.get("type")!="commandExecution":
            return None
        command,cwd=item.get("command"),item.get("cwd")
        if not all(isinstance(v,str) and v.strip() and len(v)<=80000 and "\0" not in v
                   for v in (command,cwd)) or not Path(cwd).is_absolute():
            return None
        return cls(COMMAND_APPROVAL,command,cwd)

    def matches(self,observed):
        return (observed is not None and self.method==observed.method
                and (self.command is None or self.command==observed.command)
                and (self.cwd is None or self.cwd==observed.cwd))


def _active_item(item):
    return item.get("completedAtMs") is None and item.get("status","inProgress")=="inProgress"


_EVIDENCE_LIMIT=512
# Match the activity summary horizon without retaining paths or patches.
_RETIRED_FILE_LIMIT=8192


class FilePreviews:
    """Scoped command and patch evidence shared by both approval surfaces.

    Explicit revisions survive failed checks on this connection. History
    cannot roll one back. A missing, ambiguous or conflicting item leaves
    approval disabled until a complete matching revision is available.
    """
    def __init__(self):
        self.files={}
        self.retired_files=set()
        self.retirement_full=False
        self.conflicts={}
        # A request can arrive on either side of its item. Keep the requested
        # operation separate from what the server most recently reported.
        self.expected={}
        self.observed={}
        # Keep only identities of dropped operations, never their payloads.
        # None means even this bounded record filled up. Until turn retirement
        # every newly admitted identity then needs a fresh verification.
        self.evicted=set()
        self.unverified=set()  # Subset of observed, never a second history.
        self._loss_epoch=object()
        self.truncated=False

    def clear(self):
        self.files.clear()
        self.retired_files.clear()
        self.retirement_full=False
        self.conflicts.clear()
        self.expected.clear()
        self.observed.clear()
        self.evicted=set()
        self.unverified.clear()
        self._loss_epoch=object()
        self.truncated=False

    @staticmethod
    def _file_id(key):
        # Length and character set are bounded by valid_id. JSON preserves
        # component boundaries, including punctuation inside opaque IDs.
        return hashlib.sha256(json.dumps(key).encode()).digest()

    def _retire_file(self,key):
        """Drop the payload but veto reuse of this identity until turn reset."""
        self.files.pop(key,None)
        # A final completion is stronger than a reversible dispute. Do not
        # accumulate conflicts when completion precedes request resolution.
        self.conflicts.pop(key,None)
        self.observed.pop(key,None)
        self.unverified.discard(key)
        marker=self._file_id(key)
        if marker in self.retired_files:return
        if len(self.retired_files)<_RETIRED_FILE_LIMIT:
            self.retired_files.add(marker)
        else:
            self.retirement_full=True

    def _retired(self,key):
        # After saturation a new identity is indistinguishable from an
        # omitted completion. Existing active reviews retain their evidence.
        if self.retirement_full and key not in self.files and key not in self.observed:
            return True
        return bool(self.retired_files and self._file_id(key) in self.retired_files)

    @property
    def review_limits(self):
        """Only transitions across these limits affect unrelated decisions."""
        return self.retirement_full,self.truncated,self.evicted is None

    def affected_reviews(self,before,touched):
        if before==self.review_limits:return touched
        # A request can be complete enough to display before its item arrives.
        # On evidence loss refresh those cards too, preserving pinned reviews.
        pending=(k for k in self.expected if k not in self.files and k not in self.observed)
        return tuple(dict.fromkeys((*touched,*pending)))

    def _admit_file(self,key):
        if key in self.files:return True
        if self._retired(key):return False
        if len(self.files)>=_EVIDENCE_LIMIT:
            # All slots still represent live work. Losing a possible newer
            # revision must never make an older history response sufficient.
            self._retire_file(key)
            return False
        return True

    def _forget(self,key):
        self.truncated=True
        self._loss_epoch=object()
        self.unverified.discard(key)
        if self.evicted is not None and key not in self.evicted:
            if len(self.evicted)<_EVIDENCE_LIMIT:
                self.evicted.add(key)
            else:
                self.evicted=None

    def _uncertain(self,key):
        if key in self.observed:return key in self.unverified
        return self.evicted is None or key in self.evicted

    def _record(self,key,operation,*,verified=False):
        if self._retired(key):return
        known=key in self.observed
        if not known:
            # Move an existing marker back into the live set before taking
            # another slot. Replaying the same 1,024 IDs must not overflow.
            lost=self._uncertain(key)
            if self.evicted is not None:self.evicted.discard(key)
            if len(self.observed)>=_EVIDENCE_LIMIT:
                # Never evict a pending decision, even if all slots are pinned.
                victim=next((k for k in self.observed if k not in self.expected),None)
                if victim is None:
                    self._forget(key)
                    return
                del self.observed[victim]
                self._forget(victim)
            if lost or self.evicted is None:self.unverified.add(key)
        previous=self.observed.get(key)
        self.observed[key]=operation
        expected=self.expected.get(key)
        if expected and not expected.matches(operation):
            self._block(key)
        elif verified:
            self.conflicts.pop(key,None)
            self.unverified.discard(key)
        elif operation and known and previous!=operation:
            # A completed or unrelated item is recorded as None. A late
            # start with the same identity cannot make it actionable again.
            self._block(key)

    def _block(self,key):
        # Each contradiction is a new observation, even on a disputed item.
        self.conflicts[key]=object()
        if len(self.conflicts)>512:raise ProtocolError("Too many conflicting item identities")

    def invalidate(self,params):
        """Retain only the outer scope and IDs, never the disputed contents."""
        scope=params.get("threadId"),params.get("turnId")
        if not all(isinstance(v,str) and valid_id(v) for v in scope):return set()
        item=params.get("item")
        ids=(params.get("itemId"),item.get("id") if isinstance(item,dict) else None)
        keys={(*scope,i) for i in ids if isinstance(i,str) and valid_id(i)}
        for key in keys:self._block(key)
        return keys

    def start_check(self):
        """A history request can settle only evidence known when it began."""
        # Immutable revisions are shared, never copied or compared by type alone.
        return self.conflicts.copy(),self.observed.copy(),self._loss_epoch,self.files.copy()

    def retire(self,params,remaining):
        """Release the binding after the last request for this item leaves."""
        key=self.key(params)
        if not all(isinstance(k,str) for k in key):return
        if not any(self.key(r.get("params",{}))==key for r in remaining):
            self.expected.pop(key,None)

    def needs_capture(self,thread,turn):
        # Conflicts can predate launch acknowledgement and model creation.
        scope=thread,turn["id"]
        pending=any(k[:2]==scope and self._uncertain(k) for k in self.expected)
        return (pending or any(k[:2]==scope for k in self.conflicts)) and not complete_activity(turn,thread)

    def blocked(self,params):
        key=self.key(params)
        return all(isinstance(k,str) for k in key) and (key in self.conflicts or self._uncertain(key))

    def review(self,method,params,command=None):
        key=self.key(params)
        if method not in REVIEWABLE or not all(isinstance(k,str) and valid_id(k) for k in key):
            return approval_preview(method,params,None)
        if self._retired(key):
            reason=("Review limit reached. This operation cannot be verified." if self.retirement_full
                    else "This operation ended or its review limit was reached.")
            return ("Unavailable operation",reason,False,
                    "Decline this request and use a new turn if the change is still needed.")
        observed=self.observed.get(key)
        if method==COMMAND_APPROVAL:
            # Only fill missing fields from a known command. Pin those values
            # too, so a later start cannot silently rewrite the request.
            values=[]
            for field in ("command","cwd"):
                value=params.get(field,(command or {}).get(field))
                values.append(value if isinstance(value,str) and len(value)<=80000 else None)
            requested=_Operation(method,*values)
        else:
            requested=_Operation(method)
        if key not in self.expected and len(self.expected)>=512:
            return ("Unverified operation","Review limit reached.",False,"Decline or cancel this request.")
        original=self.expected.setdefault(key,requested)
        if (not original.matches(requested) or
                (not self._uncertain(key) and (self.truncated or key in self.observed)
                 and not requested.matches(observed))):
            self._block(key)
        if self.blocked(params):
            reason="Operation details conflict." if key in self.conflicts else "Prior operation details are unavailable."
            return ("Unverified operation",reason,False,
                    "Recheck the turn to verify the operation or decline this request.")
        preview=approval_preview(method,params,self.item(params) if method==FILE_APPROVAL else command)
        if preview[2]:
            self.expected[key]=requested
        return preview

    def _command(self,key):
        operation=self.observed.get(key)
        if key in self.conflicts or key in self.unverified or operation is None or operation.method!=COMMAND_APPROVAL:
            return None
        return {"command":operation.command,"cwd":operation.cwd}

    def command(self,params):
        key=self.key(params)
        if all(isinstance(k,str) for k in key):
            return self._command(key)

    @property
    def commands(self):
        """A detached diagnostic view. Controllers never use it for approval."""
        return {key:value for key in self.observed if (value:=self._command(key)) is not None}

    def preview(self,method,params):
        return self.review(method,params,self.command(params))

    def can_accept(self,method,params,command,shown,token,current_token):
        """Validate the actual click against the same evidence as the card."""
        if token is None or token is not current_token or not shown[2]:return False
        if method==COMMAND_APPROVAL and command is not None:
            current=_Operation.from_item({"type":"commandExecution",**command})
            original=self.expected.get(self.key(params))
            if not original or not original.matches(current):return False
        return self.review(method,params,command)==shown

    @staticmethod
    def key(params):
        return params.get("threadId"),params.get("turnId"),params.get("itemId")

    def available(self,params):
        key=self.key(params)
        if not all(isinstance(k,str) for k in key):return False
        entry=self.files.get(key)
        return bool(not self.blocked(params) and entry and entry.verified and entry.text)

    def item(self,params):
        if not self.available(params):return None
        return {"changes":json.loads(self.files[self.key(params)].text)}

    def observe_turn(self,thread,turn,*,checking=False):
        """Record a validated snapshot and identify pending cards to refresh."""
        touched=[]
        for item in turn.get("items",()):
            key=(thread,turn["id"],item["id"])
            if key in self.expected:touched.append(key)
            if turn.get("itemsView","full")!="full" or not item.get("status"):
                # Unlike an item/started notice, a launch snapshot must
                # establish that the operation is still active.
                self._record(key,None)
                continue
            live=turn["status"]=="inProgress" and _active_item(item)
            self.observe("item/started" if live else "item/completed",
                         dict(threadId=thread,turnId=turn["id"],item=item),checking=checking)
        return tuple(touched)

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
            item_id=item["id"]
            changes=item.get("changes")
        else:return None
        key=params.get("threadId"),params.get("turnId"),item_id
        if not all(isinstance(k,str) and valid_id(k) for k in key):return None
        live=updated or (method=="item/started" and _active_item(item))
        if not updated and item["type"]!="fileChange":
            relevant=item["type"]=="commandExecution" or key in self.expected or key in self.observed
            self._record(key,_Operation.from_item(item) if live else None)
            return key if relevant else None
        if not live:
            self._retire_file(key)
            return key
        if not self._admit_file(key):return key
        self._record(key,_Operation(FILE_APPROVAL))
        prior=self.files.get(key)
        if prior and not updated and prior.updated:
            # A delayed start never supersedes an explicit patch update.
            return key if key in self.conflicts else None
        text=_patch_text(changes)
        repeated=prior is not None and not updated
        if repeated and prior.must_match and prior.text!=text:
            # Two incompatible starts during verification require another
            # read. Outside verification a replay cannot change the pin.
            self._block(key)
            if not checking:return key
        changed=repeated and (prior.text!=text or not prior.verified)
        verified=bool(text and not checking and not changed)
        pending=checking or (repeated and prior.must_match)
        self.files[key]=_FileRevision(text,updated,verified,pending)
        return key

    def _confirmed_file_end(self,key,item,disputes,revisions):
        """A stable, exact completion is final even while approval is withheld."""
        if (item.get("status") not in ("completed","failed","declined")
                and item.get("completedAtMs") is None):
            return False
        entry=self.files.get(key)
        if entry is not revisions.get(key) or self.conflicts.get(key) is not disputes.get(key):
            return False  # The reply predates a new revision or contradiction.
        # Preserve terminal-only history for an uncontested operation. A
        # pinned or disputed patch instead requires the exact revision, even
        # when it has never had a successful active read.
        if key not in self.conflicts and (entry is None or not entry.must_match):
            return True
        return bool(entry and entry.text and entry.text==_patch_text(item.get("changes")))

    def reconcile(self,thread,turn,*,started=None):
        disputes,observations,epoch,revisions=started if started is not None else self.start_check()
        # The read can settle earlier losses only. Loading the verified
        # history itself may rotate the cache, so take this snapshot first.
        lost_during_read=epoch is not self._loss_epoch
        scope=(thread,turn["id"])
        current={}
        # Missing or foreign items cannot clear an identity conflict.
        items=(turn.get("items") if turn.get("status","inProgress")=="inProgress"
               and complete_activity(turn,thread) else None)
        if items is not None:
            for item in items:
                if not isinstance(item,dict) or not isinstance(item.get("id"),str) or not valid_id(item["id"]):continue
                key=(*scope,item["id"])
                if item.get("type")!="fileChange":continue
                if item.get("status")=="inProgress" and _active_item(item):
                    current[key]=_patch_text(item.get("changes"))
                elif self._confirmed_file_end(key,item,disputes,revisions):
                    self._retire_file(key)
        for key,entry in list(self.files.items()):
            if key[:2]!=scope:continue
            text=current.pop(key,None)
            # This must run before replacing any live entry. A failed read,
            # an incomplete page or a second old reply cannot roll back B to A.
            require=entry.updated or entry.must_match or revisions.get(key) is not entry
            disputed=self.conflicts.get(key) is not disputes.get(key)
            if require and (entry.text!=text or disputed):
                self.files[key]=_FileRevision(entry.text,entry.updated,False,True)
            else:
                self.files[key]=_FileRevision(text,entry.updated,bool(text))
        for key,text in current.items():
            if text and self._admit_file(key):
                self.files[key]=_FileRevision(text,False,True)
        # A matching ID alone never resolves a conflict. Verify the active
        # operation and its exact command or current complete patch first.
        restored={}
        for item in items or ():
            key=(*scope,item["id"])
            if self._retired(key) or self.conflicts.get(key) is not disputes.get(key):
                continue
            # A pinned record with identical evidence can be verified while
            # unrelated operations keep rotating through the cache.
            if (lost_during_read and self._uncertain(key) and
                    (not observations.get(key) or self.observed.get(key) is not observations[key])):
                continue
            operation=_Operation.from_item(item)
            # The request itself may still be queued. Never replace live
            # details received during this read with contradictory history.
            if key in self.observed and (key not in observations or self.observed[key] is not observations[key]):
                if self.observed[key]!=operation:
                    self._block(key)
                    continue
            active=_active_item(item)
            if (key in self.conflicts or self._uncertain(key)) and item.get("status")!="inProgress":active=False
            if operation and operation.method==FILE_APPROVAL:
                entry=self.files.get(key)
                active=active and bool(entry and entry.verified)
            elif operation and active:
                restored[key]=item
            if not active or not operation:
                self._record(key,None)
                continue
            self._record(key,operation,verified=True)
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
        if kind!="command" or any(isinstance(v,str) and len(v)>80000 for v in (command,cwd)):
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
