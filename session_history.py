"""Conversation history paging, independent of agent lifecycle and GTK."""
from dataclasses import dataclass
from interaction import display_input

PAGE_SIZE = 12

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
