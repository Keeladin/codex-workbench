"""Independent agent metadata and exact-thread / exact-turn lifecycle."""
import hashlib
import json
from pathlib import Path
from workflow_model import WorkflowStore, record, STATES
from reconciliation import (new_runtime_activity, RECHECK_PAGE_SIZE, RECHECK_MAX_PAGES,
                            RecheckHistory, inspect_turn_history,
                            terminal_conflict, classify_history as reconcile_agent)
from session_history import inspect_execution_history
from agent_activity import TurnActivity
from permission_policy import FilePreviews
from supervision import ExecutionState
from execution_evidence import ExecutionEvidence, TERMINAL

ROLES=("Planner","Implementer","Reviewer","Tester","Custom")
ACTIVE={"creating","starting","running","interrupting","unverified"}
MAX_AGENTS=4
MAX_ROSTER=100
RUNTIME_STATES={"unknown","active","idle","systemError"}


class AgentStore(WorkflowStore):
    collections=("agents",)
    def __init__(self,directory):
        super().__init__(directory,Path(directory).parent)
        self.path=self.directory/"registry.json"

    def load(self):
        data=self.read()
        if data is None:
            self.revision=None
            return dict(version=1,workspace=self.workspace,agents=[])
        board=json.loads(data)
        if not isinstance(board,dict) or board.get("version")!=1 or board.get("workspace")!=self.workspace:
            raise ValueError("Invalid or unsupported agent registry.")
        values=board.get("agents")
        if not isinstance(values,list) or len(values)>MAX_ROSTER:
            raise ValueError("Invalid agent registry.")
        fields=("id","created","name","role","origin","cwd","thread","turn","status","sandbox","approval","task","task_title","branch","head")
        seen=set();threads=set()
        for item in values:
            if not isinstance(item,dict) or any(not isinstance(item.get(f),str) for f in fields):
                raise ValueError("Invalid agent record.")
            if item["id"] in seen or (item["thread"] and item["thread"] in threads) or item["status"] not in ACTIVE|TERMINAL|{"not-started","idle-unconfirmed"}:
                raise ValueError("Invalid agent identity or status.")
            if item["sandbox"] not in ("read-only","workspace-write") or item["approval"] not in ("never","on-request","untrusted") or item["role"] not in ROLES:
                raise ValueError("Invalid agent permissions or role.")
            if not Path(item["cwd"]).is_absolute() or not Path(item["origin"]).is_absolute():
                raise ValueError("Invalid agent workspace.")
            if item.get("submission","unknown") not in ("unknown","not-sent","attempted","rejected"):
                raise ValueError("Invalid agent submission state.")
            if not isinstance(item.get("untracked_turn",False),bool):raise ValueError("Invalid turn provenance.")
            if any(not isinstance(item.get(k,False),bool) for k in ("archived","outcome_conflict","activity_incomplete","checkpoint_superseded")):
                raise ValueError("Invalid agent recovery flags.")
            evidence=item.get("observed_terminal")
            if evidence is not None and (not isinstance(evidence,dict) or set(evidence)!={"id","status"}
                    or not isinstance(evidence["id"],str) or not 0<len(evidence["id"])<=256
                    or not isinstance(evidence["status"],str) or evidence["status"] not in TERMINAL):
                raise ValueError("Invalid terminal evidence.")
            assignment=item.get("assignment_turn","")
            if not isinstance(assignment,str) or len(assignment)>256:raise ValueError("Invalid assignment turn identity.")
            pending=item.get("pending_turns",[])
            if (not isinstance(pending,list) or len(pending)>32 or any(not isinstance(t,str) or not t or len(t)>256 for t in pending)
                    or len(set(pending))!=len(pending) or not isinstance(item.get("pending_overflow",False),bool)):
                raise ValueError("Invalid unreconciled turn evidence.")
            if (not isinstance(item.get("runtime_status","unknown"),str) or item.get("runtime_status","unknown") not in RUNTIME_STATES
                    or not isinstance(item.get("unbound_activity",False),bool)):
                raise ValueError("Invalid runtime activity evidence.")
            before=item.get("task_before")
            if before is not None and (not isinstance(before,dict) or before.get("status") not in STATES or ("agent" in before and not isinstance(before["agent"],str))):
                raise ValueError("Invalid prior task assignment.")
            seen.add(item["id"])
            if item["thread"]:threads.add(item["thread"])
        self.revision=hashlib.sha256(data).digest()
        return board


def new_agent(name,role,origin,tree,sandbox,approval,task=None):
    return record(name=name,role=role,origin=str(origin),cwd=tree.path,thread="",turn="",status="creating",
                  sandbox=sandbox,approval=approval,task=task["id"] if task else "",
                  task_title=task["title"] if task else "",branch=tree.branch,head=tree.head,
                  submission="not-sent",assignment_turn="",runtime_status="unknown",unbound_activity=False,task_before={k:task[k] for k in ("status","agent") if k in task} if task else None)


def verify_thread(result,job,known=()):
    thread=result.get("thread") or {}
    ident=thread.get("id")
    cwd=thread.get("cwd") or result.get("cwd")
    policy=result.get("sandbox") or {}
    expected="readOnly" if job["sandbox"]=="read-only" else "workspaceWrite"
    if (not isinstance(ident,str) or not ident or ident in known or not cwd
            or str(Path(cwd).resolve())!=job["cwd"] or not isinstance(policy,dict)
            or policy.get("type")!=expected or policy.get("networkAccess") is not False
            or result.get("approvalPolicy")!=job["approval"] or result.get("approvalsReviewer")!="user"
            or (thread.get("status") or {}).get("type")!="idle"):
        raise ValueError("Fresh agent thread or its permissions could not be verified. No prompt sent.")
    if expected=="workspaceWrite":
        roots=policy.get("writableRoots")
        if not isinstance(roots,list) or any(not isinstance(r,str) or not Path(r).is_absolute() or not Path(r).resolve().is_relative_to(Path(job["cwd"])) for r in roots):
            raise ValueError("Thread reports unexpected writable roots. No prompt sent.")
    return ident


def restore_failed_delegation(board,entry):
    """Restore only the exact assignment still owned by a demonstrably unsent/rejected launch."""
    if (entry.get("submission") not in ("not-sent","rejected") or entry.get("turn")
            or entry.get("pending_turns") or entry.get("pending_overflow") or entry.get("unbound_activity")):
        return False
    before=entry.get("task_before")
    if not before:return False
    task=next((t for t in board["tasks"] if t["id"]==entry["task"]),None)
    if not task or task.get("agent")!=entry["id"] or task["status"]!="In progress" or task["thread"]:
        return False
    task["status"]=before["status"]
    if "agent" in before:task["agent"]=before["agent"]
    else:task.pop("agent",None)
    return True


def disconnected_status(entry,active_hint=False):
    if entry.get("archived") or entry.get("outcome_conflict"):return "unverified"
    if entry.get("pending_turns") or entry.get("pending_overflow") or entry.get("unbound_activity"):return "unverified"
    if not entry["thread"]:return "not-started"
    if not entry["turn"] and not active_hint:
        if entry.get("submission")=="not-sent":return "not-started"
        if entry.get("submission")=="rejected":return "failed"
    return "unverified"


class AgentJob:
    def __init__(self,entry):
        self.data=entry
        self.evidence=ExecutionEvidence(entry.get("thread"))
        observed=entry.get("observed_terminal")
        if observed:self.evidence.remember(observed["id"],observed["status"])
        if entry.get("status") in TERMINAL:self.evidence.remember(entry.get("turn"),entry["status"])
        # Legacy records never persisted proof of the original launch. Their
        # current turn may have been adopted during Recheck, so retain it for
        # exact Stop but do not retroactively grant assignment permissions.
        entry.setdefault("assignment_turn","")
        self.launch_pending=False
        self.launch_runtime_seen=False
        self.runtime_epoch=0
        self.activity=None
        self.output=""
        self.messages={}
        self.tokens=None
        self.requests={}
        self.file_previews=FilePreviews()
        self.reviewed=set()
        self.steering=False
        self.reconciling=False
        self.checkpoint_read=None
        self.writer_blocked=False
        self.buffer=[]
        self.live=False
        self.active_hint=False
        self.policy_verified=False
        self.steer_draft=""

    @property
    def unresolved(self):return bool(self.data.get("pending_turns") or self.data.get("pending_overflow") or self.data.get("unbound_activity"))

    @property
    def authority(self):
        d=self.data
        # Terminal commit can run while the adapter is draining its buffer.
        # The pool keeps the UI lock until the entire check has returned.
        return ExecutionState(
            thread=d.get("thread"), turn=d.get("turn"), phase=d["status"], live=self.live,
            checking=self.reconciling and d["status"] not in TERMINAL,
            launching=self.launch_pending, unresolved=self.unresolved,
            policy_verified=self.policy_verified, activity_complete=not d.get("activity_incomplete"),
            assignment=d["assignment_turn"], disputed=bool(d.get("outcome_conflict")),
            superseded=bool(d.get("untracked_turn") or d.get("checkpoint_superseded")),
            linked_task=bool(d.get("task")),
        ).decide(self.evidence)

    @property
    def active(self):return self.authority.occupied

    @property
    def needs_recheck(self):return self.authority.needs_recheck

    @property
    def checkpoint_pending(self):return self.authority.checkpoint_pending

    @property
    def execution(self):return self.authority.execution

    @property
    def assignment_verified(self):return self.execution.can_interact

    @property
    def items(self):
        """Compatibility view for observers. Authority lives in the scoped ledger."""
        scope=self.data.get("thread"),self.data.get("turn")
        return {k[2]:v for k,v in self.file_previews.commands.items() if k[:2]==scope}

    def observe_runtime(self,status):
        """Keep an idle-to-active transition independent of any old turn ID."""
        if not isinstance(status,str) or status not in RUNTIME_STATES-{"unknown"}:return False
        previous=self.data.get("runtime_status","unknown")
        changed=previous!=status
        if status=="active":
            initial=self.launch_pending and not self.launch_runtime_seen
            if self.launch_pending:self.launch_runtime_seen=True
            if new_runtime_activity(previous,status,self.active,initial):
                self.data.update(unbound_activity=True,status="unverified",submission="attempted",untracked_turn=True)
                self.runtime_epoch+=1
                self.live=False;self.policy_verified=False;self.active_hint=True
                changed=True
        self.data["runtime_status"]=status
        return changed

    def confirm_runtime(self,status):
        self.data.update(runtime_status=status,unbound_activity=False)

    def acknowledge_launch(self,turn):
        """Only the response to our original turn/start can establish ownership."""
        ident=turn.get("id")
        if not self.launch_pending or not isinstance(ident,str) or not ident or len(ident)>256:
            return False
        self.launch_pending=False
        self.data["assignment_turn"]=ident
        return True

    def retire_evidence(self,ident):
        self.data["pending_turns"]=[t for t in self.data.get("pending_turns",[]) if t!=ident]

    def started(self,turn):
        ident=turn.get("id")
        if not self.active or not ident or self.data["turn"] not in ("",ident) or turn.get("status") in TERMINAL:
            return False
        if ident in self.evidence.outcomes or ident==(self.data.get("observed_terminal") or {}).get("id"):
            self.data.update(outcome_conflict=True,status="unverified")
            self.live=self.policy_verified=False
            return False
        if not self.live and not self.reconciling and not self.data["turn"]:
            return False
        self.retire_evidence(ident)
        if (not self.data["turn"] and not self.data.get("unbound_activity")
                and not (self.launch_runtime_seen and self.data.get("runtime_status") in ("idle","systemError"))):
            self.data["runtime_status"]="active"
        if self.data["status"]!="interrupting":
            self.data["status"]="running" if self.policy_verified and not self.unresolved else "unverified"
        self.data["turn"]=ident;self.data["submission"]="attempted"
        if self.activity is None:self.activity=TurnActivity((self.data["cwd"],self.data["thread"]),observed=False)
        self.activity.bind(turn,"running")
        self.activity.hydrate_items(turn)
        return True

    def completed(self,turn):
        if self.evidence.defer_completion(turn):
            pending=self.evidence.interrupt
            self.data["observed_terminal"]={"id":pending.turn_id,"status":pending.completion["status"]}
            if pending.conflict:self.data["outcome_conflict"]=True
            return False
        ident=turn.get("id")
        if not self.active or not ident or self.data["turn"] not in ("",ident) or turn.get("status") not in TERMINAL:
            return False
        if not self.live and not self.reconciling and not self.data["turn"]:
            return False
        self.retire_evidence(ident)
        # A completion received outside verified live supervision or a coherent
        # Recheck is only evidence about this identity, not thread quiescence.
        safe_terminal=(self.live or self.reconciling) and not self.unresolved
        self.data.update(turn=ident,status=turn["status"] if safe_terminal else "unverified",submission="attempted")
        if safe_terminal:
            self.data["runtime_status"]="idle"
            self.evidence.remember(ident,turn["status"])
        if self.activity is None:self.activity=TurnActivity((self.data["cwd"],self.data["thread"]),observed=False)
        self.activity.bind(turn,turn["status"]);self.activity.hydrate_items(turn)
        return True

    def event_scope(self,params):
        return bool(self.active and self.data["thread"] and self.data["turn"]
                    and params.get("threadId")==self.data["thread"] and params.get("turnId")==self.data["turn"])

    def append(self,text):
        if isinstance(text,str):
            self.output=(self.output+text)[-32000:]

    def message_text(self,ident,text,complete=False):
        if not isinstance(ident,str) or not ident or not isinstance(text,str):return
        if ident not in self.messages and len(self.messages)>=32:self.messages.pop(next(iter(self.messages)))
        prior=self.messages.get(ident,"")
        self.messages[ident]=(text if complete else prior+text)[-32000:]
        self.output="\n\n".join(self.messages.values())[-32000:]

    def usage(self,params):
        usage=params.get("tokenUsage")
        total=usage.get("total") if isinstance(usage,dict) else None
        if not isinstance(total,dict):return
        value=total.get("totalTokens")
        if isinstance(value,int) and value>=0:self.tokens=value
