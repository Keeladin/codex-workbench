"""Bounded, turn-scoped agent telemetry. No execution, network or GTK dependencies."""
from dataclasses import dataclass, field
from pathlib import Path
import os
import re
import shlex
from execution_evidence import validate_activity,validate_item
import time

MAX_ITEMS = 200
# Remember evicted IDs across all operation types. Only commands and files
# contribute totals and bounded paths. Never retain output or diffs here.
MAX_SUMMARY_IDS = 8192
MAX_SUMMARY_PATHS = 2048
MAX_SUMMARY_CHARS = 256 * 1024
MAX_OUTPUT = 24_000
MAX_PATCH = 80_000
MAX_DIFF = 300_000
MAX_PLAN = 100
TERMINAL = {"completed", "failed", "interrupted", "declined"}
KINDS = {
    "commandExecution":"Command", "fileChange":"File change", "mcpToolCall":"MCP tool",
    "dynamicToolCall":"Tool", "collabAgentToolCall":"Agent tool", "webSearch":"Web search",
    "imageView":"Image inspection", "imageGeneration":"Image generation", "contextCompaction":"Context compaction",
    "plan":"Plan", "agentMessage":"Response", "sleep":"Wait", "functionCallOutput":"Tool output",
}

def clean(value,limit=4000):
    """Display plain text, never markup or terminal control sequences."""
    if value is None:return ""
    text=value if isinstance(value,str) else str(value)
    text=text[:max(0,limit)*2+1024]
    text=re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", text)
    return "".join(ch for ch in text if ch in "\n\t" or (ord(ch)>=32 and ord(ch)!=127))[:limit]

def bounded(value,limit,tail=False):
    raw=value if isinstance(value,str) else str(value or "")
    if limit<=0:return "",bool(raw)
    cut=len(raw)>limit*2+1024
    if tail:raw=raw[-(limit*2+1024):]
    else:raw=raw[:limit*2+1024]
    text=clean(raw,len(raw))
    if len(text)>limit:return (text[-limit:] if tail else text[:limit]),True
    return text,cut

def abbreviated(text,limit):
    return text if len(text)<=limit else text[:limit-1]+"…"

def display_text(value,limit):
    text,cut=bounded(value,limit)
    return text[:-1]+"…" if cut else text

def relative_path(workspace,path):
    """Compare path spellings only; never open a protocol-supplied path."""
    if not isinstance(path,str) or not path or "\0" in path:return None
    p=Path(path)
    if not p.is_absolute():p=Path(workspace)/p
    return os.path.normpath(str(p))

def diff_summary(diff):
    """Count unified-diff hunks, excluding headers; file names are best-effort."""
    added=removed=0;files=[];in_hunk=False
    for line in diff.splitlines():
        if line.startswith("diff --git "):
            in_hunk=False
            try:
                names=shlex.split(line[len("diff --git "):])
                if len(names)>=2:
                    path=names[-1][2:] if names[-1].startswith("b/") else names[-1]
                    if path not in files:files.append(path)
            except ValueError:pass
        elif line.startswith("@@"):
            in_hunk=True
        elif in_hunk:
            if line.startswith("+"):added+=1
            elif line.startswith("-"):removed+=1
            elif not line.startswith((" ","\\","\t")):in_hunk=False
        elif line.startswith("+++ ") and not files:
            name=line[4:].split("\t",1)[0]
            if name!="/dev/null":files.append(name[2:] if name.startswith("b/") else name)
    return files,added,removed

@dataclass
class Patch:
    path: str
    kind: str
    diff: str
    move_path: str = ""
    truncated: bool = False

@dataclass
class Operation:
    ident: str
    kind: str
    status: str = "inProgress"
    command: str = ""
    cwd: str = ""
    name: str = ""
    output: str = ""
    output_truncated: bool = False
    exit_code: int | None = None
    duration_ms: int | None = None
    started_ms: int | None = None
    completed_ms: int | None = None
    received: float = field(default_factory=time.monotonic)
    patches: list = field(default_factory=list)
    patches_truncated: bool = False
    progress: str = ""
    live: bool = False
    details_truncated: bool = False

    @property
    def failed(self):
        return self.status in ("failed","declined") or (self.kind=="commandExecution" and self.exit_code not in (None,0))

    @property
    def title(self):
        if self.kind=="commandExecution":return self.command or "Shell command"
        if self.kind=="fileChange":
            if not self.patches:return "File change"
            first=self.patches[0].path
            return first+(f" +{len(self.patches)-1} more" if len(self.patches)>1 else "")
        return self.name or KINDS.get(self.kind,self.kind)

    def duration(self):
        if self.duration_ms is not None:return max(0,self.duration_ms)/1000
        if self.started_ms is not None and self.completed_ms is not None:return max(0,self.completed_ms-self.started_ms)/1000
        if self.status=="inProgress" and self.live:return max(0,time.monotonic()-self.received)
        return None

class TurnActivity:
    def __init__(self,context,objective="",observed=False):
        self.context=context
        self.turn_id=None
        self.objective=display_text(objective,1500)
        self.phase="preparing" if observed else "unknown"
        self.received=time.monotonic()
        self.started_at=None
        self.duration_ms=None
        self.completed_at=None
        self.operations={}
        self.omitted=0
        self._retired=set()
        self._unlisted=set()
        self._tracking_full=False
        self._retired_counts=(0,0,0)
        self._retired_paths={}
        self._path_chars=0
        self.summary_partial=False
        self.plan=[]
        self.plan_explanation=""
        self.plan_text=""
        self.plan_truncated=False
        self.diff=None
        self.diff_truncated=False
        self.baseline=None
        self.current=None
        self.snapshot_busy=False
        self.snapshot_again=False
        self.final_snapshot_pending=False
        self.final_snapshot_done=False
        self.final_checkpoint=None
        self.checkpoint_details_pending=False
        self.last_snapshot_request=0
        self.observed=observed
        self.revision=0
        self.notice=""

    def changed(self):
        self.revision+=1

    def bind(self,turn,phase=None):
        ident=turn.get("id")
        if not ident or self.turn_id not in (None,ident):return False
        self.turn_id=ident
        if isinstance(turn.get("startedAt"),(int,float)):
            self.started_at=turn["startedAt"]
        if phase:self.phase=phase
        elif turn.get("status") in TERMINAL:self.phase=turn["status"]
        elif self.phase not in TERMINAL:self.phase="running"
        if isinstance(turn.get("durationMs"),int):self.duration_ms=turn["durationMs"]
        if isinstance(turn.get("completedAt"),(int,float)):self.completed_at=turn["completedAt"]
        if self.phase in TERMINAL:
            for op in self.operations.values():
                if op.status=="inProgress":op.status="uncertain"
        self.changed()
        return True

    def elapsed(self):
        if self.duration_ms is not None:return max(0,self.duration_ms)/1000
        if self.completed_at is not None and self.started_at is not None:return max(0,self.completed_at-self.started_at)
        if self.phase in TERMINAL or self.phase=="unknown":return None
        if self.started_at is not None:
            return max(0,time.time()-self.started_at)
        return max(0,time.monotonic()-self.received)

    @staticmethod
    def _counts(op):
        passed=op.status=="completed" and op.exit_code==0
        failed=op.status in ("failed","declined") or (op.exit_code is not None and op.exit_code!=0)
        return 1,int(passed),int(failed)

    def _paths(self,op):
        for patch in op.patches:
            for path in (patch.path,patch.move_path):
                normalized=relative_path(self.context[0],path)
                if normalized:yield normalized

    def _retire(self,op):
        """Fold a terminal row into the turn summary exactly once."""
        self._unlisted.discard(op.ident)
        if op.ident in self._retired:return
        if len(self._retired)>=MAX_SUMMARY_IDS or len(op.ident)>512:
            self._tracking_full=True
            self.summary_partial=True
            return
        self._retired.add(op.ident)
        if op.kind not in ("commandExecution","fileChange"):return
        if op.kind=="commandExecution":
            self._retired_counts=tuple(a+b for a,b in zip(self._retired_counts,self._counts(op)))
            return
        for path in self._paths(op):
            if path not in self._retired_paths:
                if (len(self._retired_paths)>=MAX_SUMMARY_PATHS or
                        self._path_chars+len(path)>MAX_SUMMARY_CHARS):
                    self.summary_partial=True
                    continue
                self._path_chars+=len(path)
            self._retired_paths[path]=self._retired_paths.get(path,False) or op.status=="completed"

    def _operation(self,ident,kind):
        if not isinstance(ident,str) or not ident or kind not in KINDS or ident in self._retired:return None
        op=self.operations.get(ident)
        if op:return op if op.kind==kind else None
        if ident in self._unlisted:return None
        if len(self.operations)>=MAX_ITEMS:
            # Never evict a running row to replay a saved operation.
            old=next((k for k,v in self.operations.items() if v.status in TERMINAL
                      or (v.status=="uncertain" and self.phase in TERMINAL)),None)
            if old is None:
                # Repeated progress, patch and output deltas count as one omission.
                if len(self._unlisted)<MAX_ITEMS and len(ident)<=512:self._unlisted.add(ident)
                else:self.summary_partial=True
                self.omitted+=1;self.changed();return None
            self._retire(self.operations.pop(old));self.omitted+=1
        op=Operation(ident,kind)
        self.operations[ident]=op
        return op

    def _patches(self,changes):
        result=[];budget=MAX_PATCH;cut=False
        if not isinstance(changes,list):return result,False
        for entry in changes:
            if not isinstance(entry,dict) or not isinstance(entry.get("path"),str):continue
            if len(result)>=80:
                self.summary_partial=True
                cut=True;break
            kind=entry.get("kind")
            kind=kind if isinstance(kind,dict) else {"type":str(kind or "update")}
            raw=entry.get("diff") or ""
            diff,limited=bounded(raw,max(0,budget))
            budget=max(0,budget-len(diff))
            path,path_cut=bounded(entry["path"],4096)
            moved,move_cut=bounded(kind.get("move_path"),4096)
            if path_cut or move_cut:
                self.summary_partial=True
                cut=True
                continue  # A truncated path could falsely identify another file.
            result.append(Patch(path,display_text(kind.get("type"),40),diff,moved,limited))
            cut=cut or limited
        return result,cut

    def item(self,item,completed=False,live=True,stamp=None):
        if not isinstance(item,dict):return
        kind=item.get("type")
        if kind=="userMessage":
            if not self.objective:
                text=" ".join(v.get("text","") for v in item.get("content") or []
                              if isinstance(v,dict) and isinstance(v.get("text"),str))
                self.objective=display_text(text,1500);self.changed()
            return
        # Do not store private reasoning content or raw tool arguments/results.
        if kind not in KINDS:return
        ident=item.get("id")
        if not isinstance(ident,str) or not ident or ident in self._retired:return
        old=self.operations.get(ident)
        # An unidentified historical row after the tracking cap could be a
        # replay. Keep live rows and mark summary coverage as partial.
        if not live and self._tracking_full and not old and ident not in self._unlisted:return
        op=self._operation(ident,kind)
        if op is None:
            if old:return
            # All visible rows may still be running. Count completion once
            # even if the item never had space for a visible row.
            if not completed and item.get("status") not in TERMINAL:
                if kind in ("commandExecution","fileChange"):self.summary_partial=True
                return
            op=Operation(ident,kind)
        if not live and old and old.live and not (completed and old.status not in TERMINAL):return # only terminal evidence may supplement an unfinished live item
        if old and old.status in TERMINAL and not completed:return
        op.live=op.live or live
        status=item.get("status")
        if status in TERMINAL:op.status=status
        elif completed:op.status="completed" if status in (None,"inProgress") else clean(status,40)
        elif status=="inProgress":op.status=status
        for key,field_name in (("startedAtMs","started_ms"),("completedAtMs","completed_ms"),("durationMs","duration_ms"),("exitCode","exit_code")):
            if isinstance(item.get(key),int) and not isinstance(item[key],bool):setattr(op,field_name,item[key])
        if isinstance(stamp,int):
            if completed and op.completed_ms is None:op.completed_ms=stamp
            elif not completed and op.started_ms is None:op.started_ms=stamp
        def detail(value,limit):
            text,cut=bounded(value,limit)
            op.details_truncated|=cut
            return text
        if kind=="commandExecution":
            if isinstance(item.get("command"),str):op.command=detail(item["command"],16000)
            if isinstance(item.get("cwd"),str):op.cwd=detail(item["cwd"],4096)
            if isinstance(item.get("aggregatedOutput"),str):
                op.output,op.output_truncated=bounded(item["aggregatedOutput"],MAX_OUTPUT,True)
        elif kind=="fileChange" and isinstance(item.get("changes"),list):
            op.patches,op.patches_truncated=self._patches(item["changes"])
        elif kind in ("mcpToolCall","dynamicToolCall","collabAgentToolCall"):
            name=" / ".join(detail(item.get(k),120) for k in ("server","namespace","tool") if item.get(k))
            if name:op.name=name
        elif kind=="webSearch":
            op.name=detail(item.get("query"),300) or "Web search"
        elif kind=="imageView":op.name=detail(item.get("path"),400) or "Image inspection"
        elif kind=="plan" and isinstance(item.get("text"),str):
            self.plan_text,self.plan_truncated=bounded(item["text"],MAX_PATCH)
        if ident not in self.operations:self._retire(op)
        self.changed()

    def event(self,method,params):
        if params.get("threadId")!=self.context[1] or params.get("turnId")!=self.turn_id or not self.turn_id:return False
        if method in ("item/started","item/completed"):
            try:validate_item(params.get("item"),self.context[1],self.turn_id,set())
            except ValueError:
                self.checkpoint_details_pending=True
                return False
            self.item(params["item"],method=="item/completed",True,
                      params.get("completedAtMs") if method=="item/completed" else params.get("startedAtMs"))
        elif method=="item/commandExecution/outputDelta":
            op=self._operation(params.get("itemId"),"commandExecution")
            if op and op.status=="inProgress":
                text,cut=bounded(op.output+(params.get("delta") if isinstance(params.get("delta"),str) else ""),MAX_OUTPUT,True)
                op.output=text;op.output_truncated=op.output_truncated or cut;op.live=True;self.changed()
        elif method=="item/fileChange/patchUpdated":
            op=self._operation(params.get("itemId"),"fileChange")
            if op and op.status not in TERMINAL:
                op.patches,op.patches_truncated=self._patches(params.get("changes"));op.live=True;self.changed()
        elif method=="item/mcpToolCall/progress":
            op=self._operation(params.get("itemId"),"mcpToolCall")
            if op and op.status not in TERMINAL:
                op.progress,cut=bounded(params.get("message"),2000)
                op.details_truncated|=cut;op.live=True;self.changed()
        elif method=="turn/plan/updated":
            plan=params.get("plan")
            if isinstance(plan,list):
                self.plan=[(display_text(s.get("step"),1000),s.get("status") if s.get("status") in ("pending","inProgress","completed") else "unknown")
                           for s in plan[:MAX_PLAN] if isinstance(s,dict) and isinstance(s.get("step"),str)]
                self.plan_explanation=display_text(params.get("explanation"),3000)
                self.plan_truncated=(len(plan)>MAX_PLAN or len(str(params.get("explanation") or ""))>3000
                                     or any(isinstance(step,dict) and isinstance(step.get("step"),str)
                                            and len(step["step"])>1000 for step in plan[:MAX_PLAN]))
                self.changed()
        elif method=="item/plan/delta":
            delta=params.get("delta")
            if isinstance(delta,str):
                self.plan_text,cut=bounded(self.plan_text+delta,MAX_PATCH);self.plan_truncated=self.plan_truncated or cut;self.changed()
        elif method=="turn/diff/updated":
            if isinstance(params.get("diff"),str):
                self.diff,self.diff_truncated=bounded(params["diff"],MAX_DIFF);self.changed()
        else:return False
        return True

    def hydrate_items(self,turn):
        """Use persisted operations only as supplemental evidence for this turn."""
        if not self.turn_id or turn.get("id")!=self.turn_id:return
        try:validate_activity(turn,self.context[1])
        except ValueError:
            self.checkpoint_details_pending=True
            return
        finished=turn.get("status") in TERMINAL
        for item in turn.get("items") or []:
            if isinstance(item,dict):
                complete=item.get("completedAtMs") is not None or item.get("status") in TERMINAL
                if finished and item.get("type") in ("agentMessage","plan") and not item.get("status"):complete=True
                self.item(item,complete,False)
                op=self.operations.get(item.get("id"))
                if finished and op and op.status=="inProgress":op.status="uncertain";self.changed()

    def reported_paths(self,completed_only=False):
        paths={path for path,completed in self._retired_paths.items() if completed or not completed_only}
        for op in self.operations.values():
            if op.kind!="fileChange" or (completed_only and op.status!="completed"):continue
            paths.update(self._paths(op))
        return paths

    def preview_operations(self,limit=100):
        """Show failures first, then other operations, newest first in each group."""
        newest=reversed(self.operations.values())
        return sorted(newest,key=lambda op:not op.failed)[:limit]

    def activity_summary(self):
        commands,success,failed=self.command_counts()
        parts=[]
        if self.summary_partial:parts.append("Partial activity")
        if self.omitted:parts.append(f"{self.omitted} omitted")
        parts.extend((f"{commands} commands",f"{success} exit 0",f"{failed} failed/declined",
                      f"{len(self.reported_paths())} reported paths"))
        return " · ".join(parts)

    def command_counts(self):
        counts=list(self._retired_counts)
        for op in self.operations.values():
            if op.kind=="commandExecution":
                for i,n in enumerate(self._counts(op)):counts[i]+=n
        return tuple(counts)
