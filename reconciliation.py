"""Shared lifecycle classification and bounded history reads.

The caller supplies a transport and staleness guard. Reads never confer
interaction privileges or select a task. Only the caller commits an observation.
"""
import time
from execution_evidence import TERMINAL, validated_page

RECHECK_PAGE_SIZE=12
RECHECK_MAX_PAGES=20


def execution_identity(event):
    """Requests and starts both identify work. Telemetry and RPC replies do not."""
    params=event.get("params") or {}
    if event.get("method")=="turn/started":
        return (params.get("turn") or {}).get("id")
    if "id" in event and event.get("method"):
        return params.get("turnId")
    return None


def disputed_outcomes(turns,events=(),retained=None,*,fresh=True,withheld=()):
    """A withheld outcome stays terminal even after a later manual check.

    Once checkpoint attribution is excluded, inconsistent terminal labels
    need not strand another execution. The same ID can never resume running.
    An old launch acknowledgement, unlike fresh history, can lag completion.
    """
    retained=retained or {}
    outcomes={i:status for i,status in retained.items() if i not in withheld}
    disputed=set()
    for event in events:
        if event.get("method")!="turn/completed":continue
        turn=(event.get("params") or {}).get("turn") or {}
        ident,status=turn.get("id"),turn.get("status")
        if isinstance(ident,str) and status in TERMINAL and outcomes.setdefault(ident,status)!=status:
            disputed.add(ident)
    for turn in turns:
        ident,status=turn.get("id"),turn.get("status")
        if status in TERMINAL:
            if outcomes.setdefault(ident,status)!=status:disputed.add(ident)
        elif fresh and status=="inProgress" and (ident in outcomes or ident in retained):
            disputed.add(ident)
    return disputed


def new_runtime_activity(previous,status,already_active,initial=False):
    """An idle-to-active edge can precede the identity of the next turn."""
    return (status=="active" and not initial and
            (previous in ("idle","systemError") or (previous!="active" and not already_active)))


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
                              *,read_page,limits=None,details=True,retry_on_change=None,capture_scope=None):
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
        read_page(fetch,params,current,listed,detail_failed,limits=limits,capture_scope=capture_scope)

    inspect_turn_history(thread_id,request_page,current,classify,commit,retry,failed,progress)


def terminal_conflict(turns,events,prior=None,*,fresh=True,withheld=False):
    retained={prior["id"]:prior["status"]} if prior else {}
    return bool(disputed_outcomes(turns,events,retained,fresh=fresh,
                                  withheld=retained.keys() if withheld else ()))


def classify_history(status,turns,cursor,buffer,round_start,known,pending=(),retired=()):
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
