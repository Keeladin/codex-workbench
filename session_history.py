"""Conversation history paging, independent of agent lifecycle and GTK."""
from dataclasses import dataclass
import json
import time
from execution_evidence import validated_page
from interaction import display_input
from rpc_protocol import valid_id

PAGE_SIZE = 12
ITEM_PAGE_SIZE = 24
MAX_ITEM_PAGES = 256
MAX_RETAINED_BYTES = 24 * 1024 * 1024
MESSAGE_TYPES = {"userMessage","agentMessage","enteredReviewMode","exitedReviewMode"}


def request_turn_page(request,params,current,done,failed,*,transcript=False):
    """Load a logical turn page without one unbounded reply of saved tool output.

    For supervision, only the head and any running turn need item details.
    Use the server's scoped item cursors and verify the head again before
    handing the assembled page to the execution controller.
    """
    if not current():return
    if params.get("itemsView")!="full":
        request("thread/turns/list",params,done,failed)
        return
    thread=params["threadId"]
    headers={**params,"itemsView":"notLoaded"}
    deadline=time.monotonic()+35
    def valid():
        if not current():return False
        if time.monotonic()>deadline:
            failed("limit");return False
        return True

    def read_headers(result):
        if not valid():return
        try:turns,cursor,_=validated_page(result,thread,params["limit"])
        except ValueError:failed("history");return
        if any(t.get("itemsView") not in (None,"full","notLoaded") or
               (t.get("itemsView")=="notLoaded" and t.get("items")) for t in turns):
            failed("history");return
        # Inline items from servers that already supplied them need no fetch.
        page=[dict(t) for t in turns]
        targets=[t for i,t in enumerate(page) if t.get("itemsView")=="notLoaded"
                 and (transcript or i==0 or t["status"]=="inProgress")]
        if not targets:
            done(result);return
        pages=retained=0

        def finish(latest):
            if not valid():return
            try:check,next_cursor,_=validated_page(latest,thread,params["limit"])
            except ValueError:failed("history");return
            if ([(t["id"],t["status"]) for t in check]!=[(t["id"],t["status"]) for t in turns]
                    or cursor!=next_cursor or latest.get("itemsRevision")!=result.get("itemsRevision")):
                failed("history");return
            done({**result,"data":page})

        def read_turn(index):
            if not valid():return
            if index==len(targets):
                if transcript:done({**result,"data":page})
                else:request("thread/turns/list",headers,finish,failed)
                return
            turn=targets[index]
            messages_only=transcript and turn is not page[0] and turn["status"]!="inProgress"
            query={"threadId":thread,"turnId":turn["id"],"limit":ITEM_PAGE_SIZE,
                   "sortDirection":"asc","deferImages":True}
            if messages_only:query["deferOutput"]={"commandExecution":True,"mcpToolCall":True}
            seen=set();cursors=set();items=[]

            def next_items(after=None):
                nonlocal pages
                if pages>=MAX_ITEM_PAGES:
                    failed("limit");return
                pages+=1
                request("thread/items/list",dict(query,cursor=after) if after else query,receive,failed)

            def receive(batch):
                nonlocal retained
                if not valid():return
                if (not isinstance(batch,dict) or batch.get("threadId",thread)!=thread
                        or batch.get("turnId",turn["id"])!=turn["id"]):
                    failed("history");return
                entries=batch.get("data");after=batch.get("nextCursor")
                if (not isinstance(entries,list) or len(entries)>ITEM_PAGE_SIZE
                        or (after is not None and (not isinstance(after,str) or not after
                            or len(after)>4096 or after in cursors or not entries))):
                    failed("history");return
                for row in entries:
                    if (not isinstance(row,dict) or row.get("turnId")!=turn["id"]
                            or row.get("threadId",thread)!=thread):
                        failed("history");return
                    item=row.get("item")
                    if (not isinstance(item,dict) or not isinstance(item.get("type"),str)
                            or not isinstance(item.get("id"),str) or not valid_id(item["id"])
                            or item["id"] in seen or item.get("turnId",turn["id"])!=turn["id"]
                            or item.get("threadId",thread)!=thread):
                        failed("history");return
                    seen.add(item["id"])
                    if messages_only and item["type"] not in MESSAGE_TYPES:continue
                    retained+=len(json.dumps(item,ensure_ascii=False).encode("utf-8"))
                    if retained>MAX_RETAINED_BYTES:
                        failed("limit");return
                    items.append(item)
                if after:
                    cursors.add(after);next_items(after);return
                turn.update(items=items,itemsView="summary" if messages_only else "full")
                read_turn(index+1)
            next_items()
        read_turn(0)
    request("thread/turns/list",headers,read_headers,failed)


@dataclass(frozen=True)
class PageRequest:
    epoch: int
    context: tuple
    cursor: str | None
    mode: str
    serial: int

class HistoryPager:
    def __init__(self):
        self.epoch=0;self.serial=0
        self.reset()

    def reset(self):
        self.epoch+=1
        self.context=None;self.cursor=None;self.pending=None
        self.available=False;self.first=False;self.mode="initial"
        self.loaded=set();self.cursors=set();self.error=None

    def prepare(self,context,cursor=None,catchup=False):
        # New snapshot after resume; a different context must not reuse old cursors.
        known=self.loaded.copy() if catchup and self.context==context else set()
        self.reset()
        self.context=context
        self.cursor=cursor if isinstance(cursor,str) and cursor else None
        self.mode="catchup" if catchup else "initial"
        self.available=True;self.first=True;self.loaded=known

    def cancel(self):
        """Invalidate an in-flight page without throwing away the visible cursor."""
        self.epoch+=1;self.pending=None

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
        self.loaded.update(t["id"] for t in turns)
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
