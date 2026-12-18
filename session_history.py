"""Conversation history paging, independent of agent lifecycle and GTK."""
from dataclasses import dataclass
from functools import partial
from reconciliation import inspect_execution_history as inspect_history
import hashlib
import json
from private_state import read_json, write_json
import time
from execution_evidence import validated_page, validate_item
from interaction import display_input

PAGE_SIZE = 12
ITEM_PAGE_SIZE = 8
TARGET_BYTES = 2 * 1024 * 1024
MAX_ITEM_PAGES = 256
MAX_RETAINED_BYTES = 24 * 1024 * 1024
MESSAGE_TYPES = {"userMessage","agentMessage","enteredReviewMode","exitedReviewMode"}


class HistoryLimits:
    """Bounded recovery hints only. No paths, text, cursors or raw identities."""
    def __init__(self,path=None):
        self.path=path
        self.values={}
        if path is not None:
            try:
                data=read_json(path,{})
                self.values={k:v for k,v in list(data.items())[-128:] if len(k)==64
                             and all(c in "0123456789abcdef" for c in k)
                             and type(v) is int and 0<=v<=ITEM_PAGE_SIZE}
            except (OSError,ValueError,RecursionError):self.path=None

    def key(self,thread,turn):
        return hashlib.sha256((thread+"\0"+turn).encode()).hexdigest()

    def limit(self,thread,turn):
        return self.values.get(self.key(thread,turn),ITEM_PAGE_SIZE)

    def remember(self,thread,turn,size):
        key=self.key(thread,turn)
        if self.values.get(key,ITEM_PAGE_SIZE)==size:return
        self.values.pop(key,None)
        if size<ITEM_PAGE_SIZE:self.values[key]=size
        if len(self.values)>128:self.values.pop(next(iter(self.values)))
        if self.path is not None:
            try:write_json(self.path,self.values)
            except (OSError,ValueError):self.path=None


def request_turn_page(request,params,current,done,failed,*,transcript=False,limits=None,detail=None,checkpoint=None,
                      capture_scope=None):
    """Load a logical turn page without one unbounded reply of saved tool output.

    For supervision, only the head and any running turn need item details.
    Use the server's scoped item cursors and verify the head again before
    handing the assembled page to the execution controller.
    """
    if not current():return
    if capture_scope is not None and (checkpoint or transcript or detail):
        raise ValueError("Foreground capture must be separate from transcript and delegated reads")
    if checkpoint and (transcript or detail or params.get("cursor") or params.get("itemsView")!="full"):
        raise ValueError("A checkpoint requires an exact first-page read")
    if params.get("itemsView")!="full":
        request("thread/turns/list",params,done,failed)
        return
    thread=params["threadId"]
    if limits is None:limits=HistoryLimits()
    omitted=[]
    headers={**params,"itemsView":"notLoaded"}
    deadline=time.monotonic()+35
    def valid():
        if not current():return False
        if time.monotonic()>deadline:
            failed("limit");return False
        return True

    def checked_headers(result,limit):
        turns,cursor,_=validated_page(result,thread,limit)
        if any(t.get("itemsView") not in (None,"full","notLoaded") or
               (t.get("itemsView")=="notLoaded" and t.get("items")) for t in turns):
            raise ValueError("Invalid history headers")
        return turns,cursor

    def read_headers(result):
        if not valid():return
        try:turns,cursor=checked_headers(result,params["limit"])
        except ValueError:failed("history");return
        # A delegated assignment owns exactly one turn. Establish that
        # before requesting any details, including after a process restart.
        if checkpoint and (len(turns)!=1 or cursor or (turns[0]["id"],turns[0]["status"])!=checkpoint):
            failed("ownership" if len(turns)>1 or cursor else "history");return
        # Inline items from servers that already supplied them need no fetch.
        page=[dict(t) for t in turns]
        targets=[t for i,t in enumerate(page) if t.get("itemsView")=="notLoaded"
                 and (transcript or i==0 or t["status"]=="inProgress")]
        if capture_scope is not None:
            # A superseded capture still needs header reconciliation, including
            # older cursors and the final head check. Never request its successor.
            targets=[t for t in targets if t is page[0] and len(capture_scope)==1
                     and t["id"] in capture_scope and capture_scope[t["id"]] in (None,t["status"])
                     and not any(other["status"]=="inProgress" for other in page[1:])]
        if not targets:
            done(result);return
        pages=retained=0

        def finish(latest):
            if not valid():return
            try:check,next_cursor=checked_headers(latest,params["limit"])
            except ValueError:failed("history");return
            if checkpoint and (len(check)!=1 or next_cursor):
                failed("ownership");return
            if ([(t["id"],t["status"]) for t in check]!=[(t["id"],t["status"]) for t in turns]
                    or cursor!=next_cursor or latest.get("itemsRevision")!=result.get("itemsRevision")):
                failed("history");return
            done({**result,"data":page})

        def shrink_before(turn):
            # Only a transcript may shorten a page. Supervision requires
            # complete evidence and must never use a partially loaded turn.
            if not transcript:
                failed("limit");return
            complete=page.index(turn)
            size=params["limit"]
            while size>max(1,complete):
                size//=2
            prefix=page[:size]
            if not complete:
                # Even this turn alone exceeded the budget. Its header is
                # enough for a placeholder and an explicit exact-turn retry.
                prefix=[dict(turn,items=[],itemsView="notLoaded")]
                omitted.append(turn["id"])
            ids={t["id"] for t in prefix}
            def publish(source):
                done({**source,"data":prefix,"omitted":[i for i in omitted if i in ids]})
            if len(page)==size:
                publish(result);return

            # Cursors are opaque. Ask for the smaller prefix at the original
            # position and verify it before reusing already loaded items.
            # Neither the deadline nor the item-read budget is restarted.
            def narrowed(latest):
                if not valid():return
                try:check,after=checked_headers(latest,size)
                except ValueError:failed("history");return
                if (not after or after in (headers.get("cursor"),cursor)
                        or [(t["id"],t["status"]) for t in check]!=[(t["id"],t["status"]) for t in prefix]
                        or latest.get("itemsRevision")!=result.get("itemsRevision")):
                    failed("history");return
                publish(latest)
            request("thread/turns/list",dict(headers,limit=size),narrowed,failed)

        def read_turn(index):
            if not valid():return
            if index==len(targets):
                if transcript:done({**result,"data":page,"omitted":omitted})
                else:request("thread/turns/list",headers,finish,failed)
                return
            turn=targets[index]
            messages_only=transcript and turn is not page[0] and turn["status"]!="inProgress"
            query={"threadId":thread,"turnId":turn["id"],"sortDirection":"asc","deferImages":True,
                   "deferOutput":{"commandExecution":True,"mcpToolCall":True}}
            seen=set();cursors=set();items=[]
            ceiling=limits.limit(thread,turn["id"])
            count=max(1,ceiling)
            start_bytes=retained

            def omit():
                nonlocal retained
                if not transcript:
                    failed("oversized");return
                # Partial reads are never evidence for a checkpoint or approval.
                retained=start_bytes
                omitted.append(turn["id"])
                read_turn(index+1)
            if not ceiling and transcript and detail is None:
                omit();return

            def next_items(after=None):
                nonlocal pages
                if pages>=MAX_ITEM_PAGES:
                    shrink_before(turn);return
                pages+=1
                batch_params=dict(query,limit=count)
                if after:batch_params["cursor"]=after
                def rejected(kind):
                    nonlocal count,ceiling
                    if not valid():return
                    if kind!="oversized":
                        failed(kind);return
                    ceiling=count//2
                    limits.remember(thread,turn["id"],ceiling)
                    if not ceiling:
                        omit();return
                    count=ceiling
                    next_items(after)
                request("thread/items/list",batch_params,receive,rejected)

            def receive(batch):
                nonlocal retained,count
                if not valid():return
                if (not isinstance(batch,dict) or batch.get("threadId",thread)!=thread
                        or batch.get("turnId",turn["id"])!=turn["id"]):
                    failed("history");return
                entries=batch.get("data");after=batch.get("nextCursor")
                if (not isinstance(entries,list) or len(entries)>count
                        or (after is not None and (not isinstance(after,str) or not after
                            or len(after)>4096 or after in cursors or not entries))):
                    failed("history");return
                largest=1
                for row in entries:
                    if (not isinstance(row,dict) or row.get("turnId")!=turn["id"]
                            or row.get("threadId",thread)!=thread):
                        failed("history");return
                    item=row.get("item")
                    try:validate_item(item,thread,turn["id"],seen)
                    except ValueError:failed("history");return
                    size=len(json.dumps(item,ensure_ascii=False).encode("utf-8"))
                    largest=max(largest,size)
                    if messages_only and item["type"] not in MESSAGE_TYPES:continue
                    if retained+size>MAX_RETAINED_BYTES:
                        shrink_before(turn);return
                    retained+=size
                    items.append(item)
                if after:
                    # Target about 2 MiB even for a run of large messages.
                    # A sudden change in size is handled by rejected() above.
                    count=max(1,min(ceiling,count*2,TARGET_BYTES//largest))
                    cursors.add(after);next_items(after);return
                if not ceiling:limits.remember(thread,turn["id"],1)
                turn.update(items=items,itemsView="summary" if messages_only else "full")
                read_turn(index+1)
            next_items()
        read_turn(0)
    if detail is None:
        request("thread/turns/list",headers,read_headers,failed)
    else:
        # This validated header belongs to a visible omission. Read the
        # exact turn by ID even if fresh work has shifted every page.
        # This path is display-only and cannot verify execution state.
        if not transcript or "cursor" in params:
            raise ValueError("A detail retry is scoped to a displayed turn")
        ident,status=detail
        read_headers({"threadId":thread,"data":[{"id":ident,"status":status,"itemsView":"notLoaded"}]})


@dataclass(frozen=True)
class PageRequest:
    epoch: int
    context: tuple
    cursor: str | None
    mode: str
    serial: int
    detail: tuple | None = None

class HistoryPager:
    def __init__(self):
        self.epoch=0;self.serial=0
        self.reset()

    def reset(self):
        self.epoch+=1
        self.context=None;self.cursor=None;self.pending=None
        self.available=False;self.first=False;self.mode="initial"
        self.loaded=set();self.cursors=set();self.error=None;self.omitted={}

    def prepare(self,context,cursor=None,catchup=False):
        # New snapshot after resume; a different context must not reuse old cursors.
        preserve=catchup and self.context==context
        known=self.loaded if preserve else set()
        omitted=self.omitted if preserve else {}
        self.reset()
        self.omitted=omitted
        self.context=context
        self.cursor=cursor if isinstance(cursor,str) and cursor else None
        self.mode="catchup" if catchup else "initial"
        self.available=True;self.first=True;self.loaded=known

    def cancel(self):
        """Invalidate an in-flight page without throwing away the visible cursor."""
        self.epoch+=1;self.pending=None

    def retry_details(self,context):
        if self.context!=context or self.pending or not self.omitted:return None
        self.serial+=1
        token=PageRequest(self.epoch,context,None,"details",self.serial,next(iter(self.omitted.items())))
        self.pending=token;self.error=None
        return token

    def begin(self,context):
        if self.context!=context or not self.available or self.pending:return None
        self.serial+=1
        token=PageRequest(self.epoch,context,self.cursor,self.mode if self.first else "older",self.serial)
        self.pending=token;self.error=None
        return token

    def current(self,token,context):
        return self.pending==token and token.context==context and token.epoch==self.epoch

    def fail(self,token,context,message):
        if not self.current(token,context):return False
        if token.detail:
            ident,status=token.detail
            self.omitted.pop(ident,None)
            self.omitted[ident]=status  # Allow another omitted turn to be tried next.
        self.pending=None;self.error=message
        return True

    def accept(self,token,context,result):
        if not self.current(token,context):return False
        turns=result.get("data")
        cursor=result.get("nextCursor")
        if not isinstance(turns,list) or any(not isinstance(t,dict) or not t.get("id") for t in turns):
            raise ValueError("Invalid history page")
        if cursor is not None and (not isinstance(cursor,str) or not cursor):
            raise ValueError("Invalid history cursor")
        if token.detail and (len(turns)!=1 or turns[0]["id"]!=token.detail[0] or cursor is not None):
            raise ValueError("Unexpected history detail")
        skipped=set(result.get("omitted",()))
        for turn in turns:
            ident=turn["id"]
            self.omitted.pop(ident,None)
            if ident in skipped:self.omitted[ident]=turn["status"]
        self.loaded.update(t["id"] for t in turns)
        if token.mode=="details":
            self.pending=None;self.error=None
            return True
        self.cursors.add(token.cursor)
        self.pending=None;self.first=False
        if cursor is not None and cursor in self.cursors:
            self.cursor=None;self.available=False;self.error="Repeated history cursor; stopped safely."
        else:
            self.cursor=cursor;self.available=cursor is not None;self.error=None
        return True

def message_text(item):
    if item.get("type")=="userMessage":
        content=item.get("content") or []
        text=display_input(content)
        return "You",text
    if item.get("type")=="agentMessage":
        return "Codex",item.get("text") or ""
    if item.get("type")=="exitedReviewMode" and isinstance(item.get("review"),str):
        from workflow_model import report_text
        return "Codex review",report_text(item)
    return None

def page_messages(turns):
    """The server returns turns newest-first, but items within a turn oldest-first."""
    seen=set()
    for turn in reversed(turns):
        turn_id=turn.get("id")
        if not turn_id:continue
        for item in turn.get("items") or []:
            if not isinstance(item,dict):continue
            item_id=item.get("id")
            if not item_id:continue
            pair=message_text(item)
            if not pair or not pair[1]:continue
            # Active incomplete agent text will arrive via the live stream/completed event.
            if (turn.get("status")=="inProgress" and item.get("type")=="agentMessage"
                    and item.get("completedAtMs") is None):continue
            key=(turn_id,item_id)
            if key in seen:continue
            seen.add(key)
            yield key,pair[0],pair[1]


# Bind the item reader outside the execution model. Both adapters use
# this boundary, while pure state tests have no dependency on local storage.
inspect_execution_history = partial(inspect_history, read_page=request_turn_page)
