"""Independent agent metadata and exact-thread / exact-turn lifecycle."""
import hashlib
import time
import json
from pathlib import Path
from workflow_model import WorkflowStore, record, STATES
from session_controller import TERMINAL,new_runtime_activity,disputed_outcomes
from agent_activity import TurnActivity
from permission_policy import FilePreviews
from execution_evidence import ExecutionEvidence,validated_page
from session_history import request_turn_page

ROLES=("Planner","Implementer","Reviewer","Tester","Custom")
ACTIVE={"creating","starting","running","interrupting","unverified"}
MAX_AGENTS=4
MAX_ROSTER=100
RECHECK_PAGE_SIZE=12
RECHECK_MAX_PAGES=20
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


class RecheckHistory:
    """Bounded, newest-first turn history for one reconciliation round."""
    def __init__(self,thread_id=None):
        self.thread_id=thread_id
        self.details_unavailable=False
        self.turns=[];self.ids=set();self.cursors=set();self.pages=0;self.cursor=None;self.first=None

    def page(self,result):
        return validated_page(result,self.thread_id,RECHECK_PAGE_SIZE)

    @staticmethod
    def signature(data,cursor):
        return (tuple((t["id"],t["status"]) for t in data),cursor)

    def append(self,result):
        data,cursor,ids=self.page(result)
        if self.pages>=RECHECK_MAX_PAGES or self.ids.intersection(ids) or (cursor is not None and cursor in self.cursors):
            raise ValueError("History changed, repeated a cursor or exceeded its inspection limit")
        if not self.pages:self.first=self.signature(data,cursor)
        self.pages+=1;self.ids.update(ids);self.turns.extend(data);self.cursor=cursor
        if cursor is not None:self.cursors.add(cursor)

    def verify_head(self,result):
        data,cursor,_=self.page(result)
        if self.signature(data,cursor)!=self.first:return False
        # Refresh detailed items for the newest turns, not historical payloads.
        self.turns[:len(data)]=data
        return True


def inspect_turn_history(thread_id,request_page,current,classify,commit,retry,failed,progress):
    """One bounded verification round, shared by both supervision paths."""
    history=RecheckHistory(thread_id)
    deadline=time.monotonic()+35
    def list_page(cursor=None,verify=False):
        if not current():return
        if time.monotonic()>deadline:failed("limit");return
        params={"threadId":thread_id,"limit":RECHECK_PAGE_SIZE,"sortDirection":"desc","itemsView":"notLoaded" if cursor else "full"}
        if cursor:params["cursor"]=cursor
        def listed(result):
            if not current():return
            if time.monotonic()>deadline:failed("limit");return
            try:
                if verify:
                    if not history.verify_head(result):retry();return
                else:history.append(result)
            except ValueError:
                failed("history");return
            state,turn=classify(history)
            if state=="retry" or (verify and state=="scan"):retry()
            elif state=="scan":
                if history.pages>=RECHECK_MAX_PAGES or not history.cursor:
                    failed("limit");return
                progress(f"Recheck · inspecting history page {history.pages+1}/{RECHECK_MAX_PAGES}")
                list_page(history.cursor)
            elif history.pages>1 and not verify:
                list_page(verify=True)
            else:commit(state,turn,history)
        request_page(params,listed,failed)
    list_page()


def inspect_execution_history(thread_id,request,current,classify,commit,retry,failed,progress,
                              *,limits=None,details=True,retry_on_change=None,capture_scope=None):
    """Verify the same execution even when saved activity cannot be read.

    Only an item read can trigger a second, independently bounded round.
    A failed header, foreign/malformed page, or stale callback never suffices.
    The metadata round starts again at the head with no partial item data.
    """
    head=None
    def metadata_page(params,listed,error):
        def received(result):
            if not current():return
            try:rows,cursor,_=validated_page(result,thread_id,params["limit"])
            except ValueError:error("history");return
            if any(t.get("itemsView") not in (None,"full","notLoaded") or
                   (t.get("itemsView")=="notLoaded" and t.get("items")) for t in rows):
                error("history");return
            if not params.get("cursor") and RecheckHistory.signature(rows,cursor)!=head:
                # Never combine a stale runtime status with a changed head.
                retry();return
            listed({**result,"data":[dict(t,itemsView="notLoaded",items=[]) for t in rows]})
        request("thread/turns/list",dict(params,itemsView="notLoaded"),received,error)

    def classify_metadata(history):
        history.details_unavailable=True
        return classify(history)

    def request_page(params,listed,error):
        if not details or params.get("cursor"):
            request("thread/turns/list",dict(params,itemsView="notLoaded"),listed,error)
            return
        reading_items=False
        def fetch(method,query,received,rejected):
            nonlocal reading_items
            reading_items=method=="thread/items/list"
            if reading_items:
                request(method,query,received,rejected)
                return
            def headers(result):
                nonlocal head
                if not current():return
                try:rows,cursor,_=validated_page(result,thread_id,params["limit"])
                except ValueError:error("history");return
                head=RecheckHistory.signature(rows,cursor) if rows else None
                received(result)
            request(method,query,headers,rejected)
        def detail_failed(kind):
            if not current():return
            if kind=="history" and retry_on_change and retry_on_change():
                retry();return
            # Eligibility depends on the failed read, never on task linkage.
            if (not reading_items or not head
                    or kind not in ("rpc","timeout","oversized","limit","delivery")):
                error(kind);return
            inspect_turn_history(thread_id,metadata_page,current,classify_metadata,commit,retry,failed,progress)
        request_turn_page(fetch,params,current,listed,detail_failed,limits=limits,capture_scope=capture_scope)

    inspect_turn_history(thread_id,request_page,current,classify,commit,retry,failed,progress)


def terminal_conflict(turns,events,prior=None,*,fresh=True,withheld=False):
    retained={prior["id"]:prior["status"]} if prior else {}
    return bool(disputed_outcomes(turns,events,retained,fresh=fresh,
                                  withheld=retained.keys() if withheld else ()))


def reconcile_agent(status,turns,cursor,buffer,round_start,known,pending=(),retired=()):
    """Classify two runtime observations and intervening lifecycle evidence.

    Earlier rounds can be superseded by a later explicit turn state, but an
    unaccounted-for start is never discarded just because the history is paged.
    Return (state, exact turn or None); "scan" requests the next bounded page.
    """
    if status not in ("active","idle","systemError") or not isinstance(turns,list):
        return "retry",None
    by_id={}
    for turn in turns:
        if not isinstance(turn,dict) or not isinstance(turn.get("id"),str) or not turn["id"] or turn["id"] in by_id or turn.get("status") not in TERMINAL|{"inProgress"}:
            return "retry",None
        by_id[turn["id"]]=turn
    if terminal_conflict(turns,buffer):return "retry",None
    running=[t for t in turns if t["status"]=="inProgress"]
    if (not turns and cursor) or len(running)>1 or (status=="active")!=bool(running):
        return "retry",None
    latest={}
    requests=set()
    runtime_hint=None
    missing=False
    for index,event in enumerate(buffer):
        p=event.get("params") or {};method=event.get("method")
        if method in ("turn/started","turn/completed"):
            turn=p.get("turn") or {};ident=turn.get("id")
            if not isinstance(ident,str) or not ident:return "retry",None
            if method=="turn/started" and ident in retired:continue
            state="inProgress" if method=="turn/started" else turn.get("status")
            if state not in TERMINAL|{"inProgress"}:return "retry",None
            latest[ident]=(state,index,turn)
            # Terminal notifications retire only their exact execution ID;
            # they do not constitute an idle observation for the whole thread.
        elif method=="thread/status/changed" and index>=round_start:
            kind=(p.get("status") or {}).get("type")
            if kind in ("active","idle","systemError"):runtime_hint=kind
        elif "id" in event and method and p.get("turnId"):
            # A request is a reason to look up its ID, never a start event.
            # History can establish that it belongs to an already retired turn.
            if not isinstance(p["turnId"],str):return "retry",None
            if p["turnId"] not in retired:requests.add(p["turnId"])
    # A recent lifecycle notification must agree with the later observation.
    if runtime_hint is not None and (runtime_hint=="active")!=bool(running):
        return "retry",None
    for ident,(state,index,turn) in latest.items():
        observed=by_id.get(ident)
        if state=="inProgress":
            if not observed:
                if cursor and index<round_start:missing=True
                else:return "retry",None
            elif observed["status"]!="inProgress" and index>=round_start:return "retry",None
        elif (observed and observed["status"]=="inProgress") or (not observed and index>=round_start and running):
            return "retry",None
    for ident in requests.union(pending):
        if ident not in by_id and not (ident in latest and latest[ident][0] in TERMINAL):
            if cursor:missing=True
            else:return "retry",None
    if cursor and known and known not in by_id and not (known in latest and latest[known][0] in TERMINAL):
        missing=True
    if missing:return "scan",None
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
        self.items={}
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
    def active(self):return bool(self.evidence.interrupt or self.data["status"] in ACTIVE or self.unresolved)

    @property
    def needs_recheck(self):return self.unresolved or self.data["status"]=="unverified"

    @property
    def checkpoint_pending(self):
        d=self.data
        return bool(d.get("activity_incomplete") and d["task"] and d["status"] in TERMINAL
                    and d["turn"] and d["turn"]==d["assignment_turn"] and not self.active
                    and not d.get("checkpoint_superseded") and not d.get("untracked_turn") and not d.get("outcome_conflict"))

    @property
    def execution(self):
        d=self.data
        terminal=d["status"] in TERMINAL
        verified=not self.unresolved and (terminal or (self.live and not self.reconciling
                  and not self.launch_pending and d["status"] in ("running","unverified")))
        assigned=(d["turn"]==d["assignment_turn"] and not d.get("outcome_conflict")
                  and not d.get("activity_incomplete") and not d.get("checkpoint_superseded")
                  and not d.get("untracked_turn") and (terminal or (self.policy_verified and d["status"]=="running")))
        return self.evidence.record(d["turn"],d["status"] if terminal else "inProgress",
                                    verified=verified,assigned=assigned)

    @property
    def assignment_verified(self):return self.execution.can_interact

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
