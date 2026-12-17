"""Independent agent metadata and exact-thread / exact-turn lifecycle."""
import hashlib
import json
from pathlib import Path
from workflow_model import WorkflowStore, record, STATES
from session_controller import TERMINAL
from agent_activity import TurnActivity

ROLES=("Planner","Implementer","Reviewer","Tester","Custom")
ACTIVE={"creating","starting","running","interrupting","unverified"}
MAX_AGENTS=4
MAX_ROSTER=100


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
                  submission="not-sent",task_before={k:task[k] for k in ("status","agent") if k in task} if task else None)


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
    if entry.get("submission") not in ("not-sent","rejected") or entry.get("turn"):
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
    if not entry["thread"]:return "not-started"
    if not entry["turn"] and not active_hint:
        if entry.get("submission")=="not-sent":return "not-started"
        if entry.get("submission")=="rejected":return "failed"
    return "unverified"


class AgentJob:
    def __init__(self,entry):
        self.data=entry
        self.activity=None
        self.output=""
        self.messages={}
        self.tokens=None
        self.requests={}
        self.items={}
        self.reviewed=set()
        self.steering=False
        self.reconciling=False
        self.buffer=[]
        self.live=False
        self.active_hint=False
        self.policy_verified=False
        self.steer_draft=""

    @property
    def active(self):return self.data["status"] in ACTIVE

    def started(self,turn):
        ident=turn.get("id")
        if not self.active or not ident or self.data["turn"] not in ("",ident) or turn.get("status") in TERMINAL:
            return False
        if not self.live and not self.reconciling and not self.data["turn"]:
            return False
        if self.data["status"]!="interrupting":self.data["status"]="running" if self.policy_verified else "unverified"
        self.data["turn"]=ident;self.data["submission"]="attempted"
        if self.activity is None:self.activity=TurnActivity((self.data["cwd"],self.data["thread"]),observed=False)
        self.activity.bind(turn,"running")
        self.activity.hydrate_items(turn)
        return True

    def completed(self,turn):
        ident=turn.get("id")
        if not self.active or not ident or self.data["turn"] not in ("",ident) or turn.get("status") not in TERMINAL:
            return False
        if not self.live and not self.reconciling and not self.data["turn"]:
            return False
        self.data.update(turn=ident,status=turn["status"],submission="attempted")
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
