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
            if not isinstance(item.get("untracked_turn",False),bool):raise ValueError("Invalid turn provenance.")
            assignment=item.get("assignment_turn","")
            if not isinstance(assignment,str) or len(assignment)>256:raise ValueError("Invalid assignment turn identity.")
            pending=item.get("pending_turns",[])
            if (not isinstance(pending,list) or len(pending)>32 or any(not isinstance(t,str) or not t or len(t)>256 for t in pending)
                    or len(set(pending))!=len(pending) or not isinstance(item.get("pending_overflow",False),bool)):
                raise ValueError("Invalid unreconciled turn evidence.")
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
                  submission="not-sent",assignment_turn="",task_before={k:task[k] for k in ("status","agent") if k in task} if task else None)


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
    if entry.get("pending_turns") or entry.get("pending_overflow"):return "unverified"
    if not entry["thread"]:return "not-started"
    if not entry["turn"] and not active_hint:
        if entry.get("submission")=="not-sent":return "not-started"
        if entry.get("submission")=="rejected":return "failed"
    return "unverified"


def reconcile_agent(status,turns,cursor,buffer,round_start,known,pending=()):
    """Classify two runtime observations and intervening lifecycle evidence.

    Earlier rounds can be superseded by a later explicit turn state, but an
    unaccounted-for start is never discarded just because the history is paged.
    Return (state, exact turn or None); conflicts remain locked for a new round.
    """
    if status not in ("active","idle","systemError") or not isinstance(turns,list):
        return "retry",None
    by_id={}
    for turn in turns:
        if not isinstance(turn,dict) or not isinstance(turn.get("id"),str) or not turn["id"] or turn["id"] in by_id or turn.get("status") not in TERMINAL|{"inProgress"}:
            return "retry",None
        by_id[turn["id"]]=turn
    running=[t for t in turns if t["status"]=="inProgress"]
    if (not turns and cursor) or len(running)>1 or (status=="active")!=bool(running):
        return "retry",None
    latest={}
    hint=None
    for index,event in enumerate(buffer):
        p=event.get("params") or {};method=event.get("method")
        if method in ("turn/started","turn/completed"):
            turn=p.get("turn") or {};ident=turn.get("id")
            if not isinstance(ident,str) or not ident:return "retry",None
            state="inProgress" if method=="turn/started" else turn.get("status")
            if state not in TERMINAL|{"inProgress"}:return "retry",None
            latest[ident]=(state,index,turn)
            if index>=round_start:
                hint="active" if state=="inProgress" else "idle"
        elif method=="thread/status/changed" and index>=round_start:
            kind=(p.get("status") or {}).get("type")
            if kind in ("active","idle","systemError"):hint=kind
        elif "id" in event and method and p.get("turnId"):
            # A pending request implies observed work even if turn/started has
            # not arrived yet. Only an explicit later terminal observation can
            # account for it; never unlock on an uncorrelated idle list.
            ident=p["turnId"]
            if not isinstance(ident,str):return "retry",None
            prior=latest.get(ident)
            if not prior or prior[0]=="inProgress":
                latest[ident]=("inProgress",index,{"id":ident,"status":"inProgress"})
                if index>=round_start:hint="active"
    # A recent lifecycle notification must agree with the later observation.
    if hint is not None and (hint=="active")!=bool(running):
        return "retry",None
    for ident,(state,index,turn) in latest.items():
        observed=by_id.get(ident)
        if state=="inProgress":
            if not observed or (observed["status"]!="inProgress" and index>=round_start):
                return "retry",None
        elif observed and observed["status"]=="inProgress":
            return "retry",None
    for ident in pending:
        if ident not in by_id and not (ident in latest and latest[ident][0] in TERMINAL):
            return "retry",None
    if running:return "active",running[0]
    if known and known in by_id and by_id[known]["status"] in TERMINAL:
        return "terminal",by_id[known]
    if known and known in latest and latest[known][0] in TERMINAL:
        return "terminal",latest[known][2]
    if not known and len(turns)==1 and not cursor and turns[0]["status"] in TERMINAL:
        return "terminal",turns[0]
    if not turns and not known and not cursor and not latest:
        return "empty",None
    return "idle",None


class AgentJob:
    def __init__(self,entry):
        self.data=entry
        # Legacy records never persisted proof of the original launch. Their
        # current turn may have been adopted during Recheck, so retain it for
        # exact Stop but do not retroactively grant assignment permissions.
        entry.setdefault("assignment_turn","")
        self.launch_pending=False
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
    def unresolved(self):return bool(self.data.get("pending_turns") or self.data.get("pending_overflow"))

    @property
    def active(self):return self.data["status"] in ACTIVE or self.unresolved

    @property
    def needs_recheck(self):return self.unresolved or self.data["status"]=="unverified"

    @property
    def assignment_verified(self):
        return bool(self.data["turn"] and self.data["turn"]==self.data["assignment_turn"]
                    and not self.unresolved and not self.data.get("untracked_turn")
                    and self.live and self.policy_verified and not self.reconciling and not self.launch_pending
                    and self.data["status"]=="running")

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
        if not self.live and not self.reconciling and not self.data["turn"]:
            return False
        self.retire_evidence(ident)
        if self.data["status"]!="interrupting":
            self.data["status"]="running" if self.policy_verified and not self.unresolved else "unverified"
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
        self.retire_evidence(ident)
        # A completion received outside verified live supervision or a coherent
        # Recheck is only evidence about this identity, not thread quiescence.
        safe_terminal=(self.live or self.reconciling) and not self.unresolved
        self.data.update(turn=ident,status=turn["status"] if safe_terminal else "unverified",submission="attempted")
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
