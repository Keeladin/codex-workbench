"""Non-secret application preferences. Safe defaults; no persistent permission grants."""
import copy
import fcntl
import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile

from supervision import DEFAULT_AGENT_LIMIT, agent_limit

THEMES=("system","light","dark")
MODEL_MODES=("recommended","inherit","specific")
EFFORT_MODES=("recommended","inherit","specific")
SCROLLBACK=(1000,5000,10000,20000,50000)
TEXT_SCALES=(100,115,130,150,175,200)
# Distinct alternatives intentionally avoid editing, sending, terminal copy/paste and
# system-wide shortcuts. New actions use the same registry as the UI/help.
SHORTCUTS={
    "toggle-workspaces":("Toggle workspaces",("<Control>b","<Control><Alt>b","<Control>F2")),
    "toggle-inspector":("Toggle inspector",("<Control><Shift>b","<Control><Alt>i","<Control>F3")),
    "toggle-terminal":("Toggle terminal",("<Control>grave","<Control><Alt>grave","<Control>F4")),
    "reference":("Search CLI reference",("<Control>k","<Control><Alt>k","<Control>F5")),
    "preferences":("Open settings",("<Control>comma","<Control><Alt>p","<Control>F6")),
    "diagnostics":("Open diagnostics",("<Control><Shift>d","<Control><Alt>d","<Control>F7")),
    "palette":("Quick actions",("<Control><Shift>p","<Control><Alt>q","<Control>F8")),
    "find-conversation":("Find in conversation",("<Control><Shift>f","<Control><Alt>f","<Control>F9")),
    "focus-composer":("Focus composer",("<Control><Shift>l","<Control><Alt>j","<Control>F10")),
    "latest":("Jump to latest message",("<Control><Shift>j","<Control><Alt>End","<Control><Alt>Home")),
}
MAX_BYTES=65536


def defaults():
    return dict(version=1,agent_limit=DEFAULT_AGENT_LIMIT,theme="system",auto_connect=True,scrollback=5000,
                model_mode="recommended",model_id="",effort_mode="recommended",effort_id="",
                text_scale=100,terminal_scale=100,reduce_motion=False,strong_focus=False,follow_responses=True,
                shortcuts={key:choices[0] for key,(_,choices) in SHORTCUTS.items()})


def validate(value):
    if not isinstance(value,dict) or value.get("version")!=1:
        raise ValueError("Invalid or unsupported preferences format.")
    result=defaults()
    result["agent_limit"]=agent_limit(value)
    for key,allowed in (("theme",THEMES),("model_mode",MODEL_MODES),("effort_mode",EFFORT_MODES),("scrollback",SCROLLBACK)):
        if key in value:
            if value[key] not in allowed or (key=="scrollback" and type(value[key]) is not int):
                raise ValueError("Invalid preference: "+key)
            result[key]=value[key]
    for key in ("auto_connect","reduce_motion","strong_focus","follow_responses"):
        if key in value:
            if type(value[key]) is not bool:raise ValueError("Invalid boolean preference: "+key)
            result[key]=value[key]
    for key in ("text_scale","terminal_scale"):
        if key in value:
            if type(value[key]) is not int or value[key] not in TEXT_SCALES:raise ValueError("Invalid text scale: "+key)
            result[key]=value[key]
    for key in ("model_id","effort_id"):
        if key in value:
            v=value[key]
            if not isinstance(v,str) or len(v)>200 or any(ord(c)<32 for c in v):
                raise ValueError("Invalid catalog identifier.")
            result[key]=v
    if result["model_mode"]=="specific" and not result["model_id"]:raise ValueError("Missing default model ID.")
    if result["effort_mode"]=="specific" and (not result["effort_id"] or result["model_mode"]!="specific"):
        raise ValueError("A specific reasoning effort requires a specific model.")
    shortcuts=value.get("shortcuts",{})
    if not isinstance(shortcuts,dict):raise ValueError("Invalid shortcut preferences.")
    for key,(_,choices) in SHORTCUTS.items():
        if key in shortcuts:
            if shortcuts[key] not in choices:raise ValueError("Unsupported shortcut assignment.")
            result["shortcuts"][key]=shortcuts[key]
    if len(set(result["shortcuts"].values()))!=len(SHORTCUTS):raise ValueError("Conflicting shortcuts.")
    return result


def resolve_model(prefs,models):
    """Return model ID, effort ID, optional fallback explanation. Never invent IDs."""
    mode=prefs["model_mode"]
    selected=None
    note=""
    if mode=="inherit":return None,None,note
    if mode=="specific":
        selected=next((m for m in models if m["id"]==prefs["model_id"]),None)
        if not selected:note="Saved model unavailable; using catalog recommendation."
    if selected is None:selected=next((m for m in models if m["default"]),None)
    if selected is None:return None,None,note
    effort=None
    if prefs["effort_mode"]=="specific" and mode=="specific" and selected["id"]==prefs["model_id"]:
        if prefs["effort_id"] in {e["id"] for e in selected["efforts"]}:effort=prefs["effort_id"]
        else:note="Saved reasoning effort unavailable; using model recommendation.";effort=selected["default_effort"]
    elif prefs["effort_mode"]!="inherit":effort=selected["default_effort"]
    return selected["id"],effort,note


class PreferencesStore:
    def __init__(self,path):
        self.path=Path(path)
        self.revision=None

    def read(self):
        try:fd=os.open(self.path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
        except FileNotFoundError:return None
        with os.fdopen(fd,"rb") as f:
            info=os.fstat(f.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid() or info.st_size>MAX_BYTES:
                raise ValueError("Unsafe or oversized preferences file.")
            data=f.read(MAX_BYTES+1)
        if len(data)>MAX_BYTES:raise ValueError("Oversized preferences file.")
        return data

    def load(self):
        data=self.read()
        self.revision=hashlib.sha256(data).digest() if data is not None else None
        return defaults() if data is None else validate(json.loads(data))

    def save(self,value):
        value=validate(value)
        data=(json.dumps(value,indent=2,ensure_ascii=False)+"\n").encode()
        self.path.parent.mkdir(parents=True,exist_ok=True)
        fd=os.open(self.path.with_name(".preferences.lock"),os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
        with os.fdopen(fd,"rb") as lock:
            if not stat.S_ISREG(os.fstat(lock.fileno()).st_mode) or os.fstat(lock.fileno()).st_uid!=os.getuid():
                raise ValueError("Unsafe preferences lock.")
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            before=self.read()
            if (hashlib.sha256(before).digest() if before is not None else None)!=self.revision:
                raise ValueError("Preferences changed externally. Reopen Workbench before saving.")
            with tempfile.NamedTemporaryFile(dir=self.path.parent,delete=False) as tmp:
                path=Path(tmp.name)
                try:
                    tmp.write(data);tmp.flush();os.fsync(tmp.fileno());os.replace(path,self.path)
                finally:path.unlink(missing_ok=True)
            self.revision=hashlib.sha256(data).digest()
        return value
