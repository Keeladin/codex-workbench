"""Read-only, bounded diagnostics. No environment/config/command-line or transcript capture."""
from dataclasses import dataclass
from datetime import datetime,timezone
import os
from pathlib import Path
import re
import shutil
import subprocess
import time

from workspace_data import git_status

VERSION_PATTERN=re.compile(r"\b\d{1,5}\.\d{1,5}(?:\.\d{1,5}){0,2}(?:[-+][A-Za-z0-9.-]{1,36})?\b")
MAX_TREE=128
MAX_TASKS=128
MAX_CHILD_BYTES=16384


def probe_version(executable):
    if not executable:return "Not installed"
    try:
        res=subprocess.run([str(executable),"--version"],stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
                           stderr=subprocess.DEVNULL,timeout=4,check=False)
        if res.returncode:return "Unverified"
        match=VERSION_PATTERN.search(res.stdout[:4096].decode("utf-8","replace"))
        return match.group() if match else "Unverified"
    except (OSError,subprocess.SubprocessError):return "Unverified"


def probe_auth(executable):
    """Only local login-status exit and a known signed-out marker; never return account output."""
    if not executable:return "Not installed"
    try:
        result=subprocess.run([str(executable),"login","status"],stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE,timeout=5,check=False)
        if result.returncode==0:return "Authenticated"
        raw=(result.stdout[:4096]+result.stderr[:4096]).lower()
        return "Not signed in" if b"not logged in" in raw or b"not signed in" in raw else "Unverified"
    except (OSError,subprocess.SubprocessError):return "Unverified"


def workspace_check(workspace):
    result=dict(selected=bool(workspace),available=False,readable=None,writable=None,git="Not selected",dirty=None,partial=False,branch=None)
    if not workspace:return result
    try:
        path=Path(workspace).resolve()
        if not path.is_dir():result["git"]="Unavailable";return result
        result.update(available=True,readable=os.access(path,os.R_OK|os.X_OK),writable=os.access(path,os.W_OK|os.X_OK))
        repo,branch,entries,partial=git_status(path)
        if repo:result.update(git="Repository root" if repo==path else "Repository subdirectory",dirty=len(entries),partial=partial,branch=str(branch)[:200])
        else:result["git"]="No repository"
    except Exception:result["git"]="Unverified"
    return result


@dataclass(frozen=True)
class Proc:
    pid:int
    start:int
    ticks:int
    rss:int


def parse_proc_stat(text,page_size):
    """Linux stat comm may contain whitespace and closing parentheses; never retain it."""
    end=text.rfind(")")
    if end<0:raise ValueError("Invalid proc stat")
    pid=int(text.split(" ",1)[0]);fields=text[end+2:].split()
    return Proc(pid,int(fields[19]),int(fields[11])+int(fields[12]),max(0,int(fields[21]))*page_size)


def proc_sample(pid,proc_root=Path("/proc"),page_size=None):
    if not isinstance(pid,int) or pid<=0:return None
    try:
        with (proc_root/str(pid)/"stat").open("r",encoding="utf-8",errors="replace") as f:
            return parse_proc_stat(f.read(8192),page_size or os.sysconf("SC_PAGE_SIZE"))
    except (OSError,ValueError,IndexError):return None


def tree_sample(pid,proc_root=Path("/proc"),seconds=.4):
    if not isinstance(pid,int) or pid<=0:return {},False
    deadline=time.monotonic()+seconds;queue=[pid];seen=set();procs={};partial=False
    while queue:
        if len(seen)>=MAX_TREE or time.monotonic()>deadline:partial=True;break
        current=queue.pop(0)
        if current in seen:continue
        seen.add(current)
        sample=proc_sample(current,proc_root)
        if not sample:partial=True;continue
        procs[current]=sample
        try:
            with os.scandir(proc_root/str(current)/"task") as tasks:
                for index,task in enumerate(tasks):
                    if index>=MAX_TASKS or time.monotonic()>deadline:partial=True;break
                    if not task.name.isdecimal():continue
                    try:
                        with (Path(task.path)/"children").open("r",encoding="ascii",errors="replace") as f:raw=f.read(MAX_CHILD_BYTES+1)
                        if len(raw)>MAX_CHILD_BYTES:partial=True;continue
                        for child in raw.split():
                            if child.isdecimal():
                                number=int(child)
                                if number not in seen and number not in queue:
                                    if len(queue)+len(seen)>=MAX_TREE:partial=True;break
                                    queue.append(number)
                    except OSError:partial=True
        except OSError:partial=True
    return procs,partial


def process_usage(previous,current,dt,clock_ticks=None):
    if not current:return dict(rss=None,cpu=None,count=0,partial=bool(previous))
    same=set(previous or {})&set(current)
    stable=[pid for pid in same if previous[pid].start==current[pid].start and current[pid].ticks>=previous[pid].ticks]
    cpu=None
    if dt>0 and stable:
        cpu=round(sum(current[p].ticks-previous[p].ticks for p in stable)/(clock_ticks or os.sysconf("SC_CLK_TCK"))/dt*100,1)
    return dict(rss=sum(p.rss for p in current.values()),cpu=cpu,count=len(current),
                partial=bool(previous) and (len(stable)!=len(current) or len(stable)!=len(previous)))


def memory_info(proc_root=Path("/proc")):
    try:
        with (proc_root/"meminfo").open("r",encoding="ascii",errors="replace") as f:raw=f.read(16384)
        found={k:int(v)*1024 for k,v in re.findall(r"^(MemTotal|MemAvailable):\s+(\d+)\s+kB",raw,re.M)}
        total,available=found.get("MemTotal"),found.get("MemAvailable")
        if total and available is not None and 0<=available<=total:return total,available
    except (OSError,ValueError):pass
    return None,None


def disk_free(path):
    if not path:return None
    try:
        current=Path(path)
        while not current.exists() and current!=current.parent:current=current.parent
        if current.is_dir():return shutil.disk_usage(current).free
    except OSError:pass
    return None


def sample_resources(ui_pid,rpc_pid,workspace,data_dir):
    ui=proc_sample(ui_pid);tree,partial=tree_sample(rpc_pid)
    total,available=memory_info()
    return dict(stamp=time.monotonic(),ui={ui.pid:ui} if ui else {},rpc=tree,tree_partial=partial,
                total=total,available=available,workspace_free=disk_free(workspace),data_free=disk_free(data_dir))


def summarize_resources(previous,current):
    dt=current["stamp"]-previous["stamp"] if previous else 0
    ui=process_usage(previous["ui"] if previous else {},current["ui"],dt)
    rpc=process_usage(previous["rpc"] if previous else {},current["rpc"],dt)
    if current["tree_partial"]:rpc["partial"]=True
    return {**{key:current[key] for key in ("total","available","workspace_free","data_free")},"ui":ui,"rpc":rpc}


def token_usage(params):
    usage=params.get("tokenUsage")
    total=usage.get("total") if isinstance(usage,dict) else None
    if not isinstance(total,dict):return None
    result={}
    for key in ("totalTokens","inputTokens","outputTokens","cachedInputTokens"):
        value=total.get(key)
        if type(value) is int and 0<=value<=10**12:result[key]=value
    window=usage.get("modelContextWindow")
    if type(window) is int and 0<window<=10**12:result["contextWindow"]=window
    return result if "totalTokens" in result else None


def mib(value):
    return "Unavailable" if value is None else f"{value/1024**2:,.0f} MiB"


def gib(value):
    return "Unavailable" if value is None else f"{value/1024**3:,.1f} GiB"


def usage_text(value):
    if not value or value["rss"] is None:return "Unavailable"
    cpu="sampling…" if value["cpu"] is None else f"{value['cpu']:.1f}% CPU"
    return f"{cpu} · {mib(value['rss'])} RSS"+(" · partial/estimate" if value["partial"] else "")


def support_report(version,runtime,checks,workspace,connection,resources,usage):
    """Explicit field allowlist. Never serialize caller dictionaries wholesale."""
    def clean_version(value):
        if not isinstance(value,str):return "Unverified"
        if value in ("Not installed","Unverified","Not checked"):return value
        match=VERSION_PATTERN.fullmatch(value)
        return value if match else "Unverified"
    def count(value):
        return str(value) if type(value) is int and 0<=value<=10**12 else "Unavailable"
    def enum(value,allowed):return value if value in allowed else "Unverified"
    lines=["Codex Workbench diagnostics (sanitized)",
           "Captured: "+datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "Workbench: "+clean_version(version)]
    for key in ("Python","GTK","Libadwaita","VTE"):
        lines.append(key+": "+clean_version(runtime.get(key)))
    for key in ("Codex CLI","Git"):
        lines.append(key+": "+clean_version(checks.get(key)))
    lines += ["CLI login status: "+enum(checks.get("auth"),("Authenticated","Not signed in","Not installed","Not checked","Unverified")),
              "App-server: "+enum(connection.get("state"),("Connected","Connecting","Disconnected")),
              "Local thread phase: "+enum(connection.get("phase"),("idle","starting","running","interrupting","uncertain","failed")),
              "Active agents: "+count(connection.get("active_agents")),
              "Pending requests: "+count(connection.get("pending")),
              "Workspace: "+("Selected" if workspace.get("selected") is True else "Not selected"),
              "Git scope: "+enum(workspace.get("git"),("Repository root","Repository subdirectory","No repository","Not selected","Unavailable","Unverified")),
              "Observed changed paths: "+count(workspace.get("dirty"))+(" (partial)" if workspace.get("partial") is True else "")]
    stats=connection.get("stats") or {}
    for key in ("sent","ok","errors","delivery_errors","timeouts","late","last_latency_ms"):
        lines.append("Transport "+key+": "+count(stats.get(key)))
    if resources:
        for key in ("ui","rpc"):
            value=resources.get(key) or {}
            # Render only numeric measurements, never arbitrary strings.
            rss=value.get("rss");cpu=value.get("cpu")
            if type(rss) is int and rss>=0:
                text=mib(rss)
                if type(cpu) in (int,float) and 0<=cpu<=100000:text+=f", {cpu:.1f}% CPU"
                lines.append(key.upper()+" RSS/CPU: "+text)
        for key in ("total","available","workspace_free","data_free"):
            value=resources.get(key)
            if type(value) is int and value>=0:lines.append(key+": "+gib(value))
    if usage:lines.append("Last reported foreground thread total tokens: "+count(usage.get("totalTokens")))
    lines.append("No paths, branch names, account details, prompt text, raw logs, credentials or identifiers included.")
    return "\n".join(lines)
