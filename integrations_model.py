"""Bounded, redacted projections of installed Codex integration APIs.

Configuration writes target the unambiguous base user layer, never inherited or
managed registrations. No raw config, credentials, command arguments, URLs with
query strings, or opaque MCP metadata are retained in the inspector model.
"""
from dataclasses import dataclass
from pathlib import Path
import ipaddress
import os
import re
import shlex
from urllib.parse import urlsplit

INTEGRATION_METHODS=frozenset(("config/read","config/value/write","config/batchWrite","config/mcpServer/reload",
    "mcpServerStatus/list","mcpServer/oauth/login","skills/list","skills/config/write"))
NAME=re.compile(r"[A-Za-z0-9_-]{1,64}\Z")
ENV=re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,127}\Z")
MAX_SERVERS=200
MAX_TOOLS=150
MAX_SKILLS=500
MAX_SELECTED_SKILLS=8

def plain(value,limit=2000):
    if not isinstance(value,str):return ""
    return "".join(c for c in value[:limit*2] if c in "\t\n" or (ord(c)>=32 and ord(c)!=127))[:limit]

def mapping(value):return value if isinstance(value,dict) else {}

def valid_name(name):return isinstance(name,str) and bool(NAME.fullmatch(name))

def endpoint_origin(value):
    """Only protocol, host and port; never userinfo, path, query or fragment."""
    try:
        p=urlsplit(value)
        if p.scheme not in ("http","https") or not p.hostname:return ""
        host=p.hostname
        if ":" in host:host="["+host+"]"
        return p.scheme+"://"+host+((":"+str(p.port)) if p.port is not None else "")
    except (TypeError,ValueError,AttributeError):return ""

def loopback(host):
    if host=="localhost":return True
    try:return ipaddress.ip_address(host).is_loopback
    except ValueError:return False

def validate_url(value,authorization=False):
    if not isinstance(value,str) or len(value)>4096 or any(c.isspace() or ord(c)<32 for c in value):
        raise ValueError("Enter a valid HTTPS URL or a loopback HTTP URL.")
    try:
        p=urlsplit(value);port=p.port
        if (p.scheme!="https" and not (p.scheme=="http" and p.hostname and loopback(p.hostname))) or not p.hostname:
            raise ValueError()
        if p.username is not None or p.password is not None or (not authorization and (p.query or p.fragment)):
            raise ValueError()
    except ValueError:raise ValueError("Use HTTPS (or loopback HTTP), without embedded credentials"+("" if authorization else ", query or fragment")+".") from None
    return value

def environment_names(value):
    if not value.strip():return []
    names=[part.strip() for part in value.split(",")]
    if len(names)>32 or any(not ENV.fullmatch(part) for part in names):raise ValueError("Use comma-separated environment variable names, not values.")
    return list(dict.fromkeys(names))

def command_args(text):
    if len(text)>8192:raise ValueError("Arguments are too long.")
    try:args=shlex.split(text)
    except ValueError:raise ValueError("Check argument quoting.") from None
    if len(args)>64 or any("\x00" in a for a in args):raise ValueError("Too many or invalid arguments.")
    return args

def command_value(value):
    value=value.strip()
    if not value or len(value)>4096 or any(ord(c)<32 for c in value):raise ValueError("Enter one executable name or absolute path, not a shell command.")
    if not os.path.isabs(value) and not re.fullmatch(r"[A-Za-z0-9_.+-]+",value):
        raise ValueError("Use an executable name or absolute path. Put arguments in the arguments field.")
    return value

@dataclass(frozen=True)
class Server:
    name:str
    kind:str
    enabled:bool
    editable:bool
    scope:str
    origin:str=""
    auth_hint:str=""
    environment:str|None=None
    plugin:str|None=None
    hidden_args:bool=False

@dataclass(frozen=True)
class ConfigView:
    servers:tuple
    reserved:frozenset
    file:str|None
    version:str|None
    limited:bool=False

def config_view(result):
    effective=mapping(mapping(result.get("config")).get("mcp_servers"))
    layers=result.get("layers")
    layers=layers if isinstance(layers,list) else []
    bases=[l for l in layers if isinstance(l,dict) and mapping(l.get("name")).get("type")=="user"
           and mapping(l.get("name")).get("profile") is None and not l.get("disabledReason")]
    base=bases[0] if len(bases)==1 else None
    path=mapping(base.get("name")).get("file") if base else None
    version=base.get("version") if base else None
    if not isinstance(path,str) or not Path(path).is_absolute() or Path(path).name!="config.toml" or not isinstance(version,str) or not version:
        path=version=None;base=None
    user=mapping(mapping(base.get("config")).get("mcp_servers")) if base else {}
    reserved=set(effective)
    ownership={}
    for layer in layers:
        if not isinstance(layer,dict):continue
        values=mapping(mapping(layer.get("config")).get("mcp_servers"))
        reserved.update(values)
        for name in values:ownership.setdefault(name,[]).append(layer)
    out=[]
    for name,raw in sorted(effective.items(),key=lambda k:str(k[0]).lower())[:MAX_SERVERS]:
        if not isinstance(name,str) or not isinstance(raw,dict):continue
        owners=ownership.get(name,[])
        scope="User" if len(owners)==1 and owners[0] is base else (
            "Layered" if len(owners)>1 else plain(mapping(owners[0].get("name")).get("type"),40).capitalize() if owners else "Effective")
        prefix="mcp_servers."+name
        # Even a hidden/non-user origin makes the whole record read-only.
        origins=[mapping(v).get("name") for k,v in mapping(result.get("origins")).items() if k==prefix or k.startswith(prefix+".")]
        safe_origins=all(mapping(o).get("type")=="user" and mapping(o).get("file")==path and mapping(o).get("profile") is None for o in origins)
        editable=bool(base and valid_name(name) and name in user and owners==[base] and safe_origins)
        kind="HTTP" if isinstance(raw.get("url"),str) else "stdio" if isinstance(raw.get("command"),str) else "Unknown"
        sensitive=any(raw.get(k) for k in ("env","env_vars","http_headers","env_http_headers","oauth_client_secret","oauth_client_secret_env_var","oauth_client_id"))
        try:
            url=urlsplit(raw.get("url") or "")
            sensitive=sensitive or bool(url.username is not None or url.password is not None or url.query or url.fragment)
        except ValueError:sensitive=True
        hint="Bearer environment variable" if raw.get("bearer_token_env_var") else "Credential or environment settings present" if sensitive else ""
        out.append(Server(plain(name,128),kind,raw.get("enabled",True) is not False,editable,scope,
                           endpoint_origin(raw.get("url")),hint,
                           plain(raw.get("environment_id"),128) or None,hidden_args=bool(raw.get("args"))))
    return ConfigView(tuple(out),frozenset(reserved),path,version,len(effective)>MAX_SERVERS)

def write_params(view,name,fields=None,remove=False,add=False):
    """Return method/params; never replace a whole existing record on edit."""
    if not view or not view.file or not view.version or not valid_name(name):raise ValueError("Refresh the editable user configuration first.")
    item=next((s for s in view.servers if s.name==name),None)
    base={"filePath":view.file,"expectedVersion":view.version}
    key="mcp_servers."+name
    if add:
        if name in view.reserved:raise ValueError("That server name already exists in a configuration layer.")
        if not fields or fields.get("enabled") is not False:raise ValueError("New servers must be disabled initially.")
        return "config/value/write",dict(base,keyPath=key,value=fields,mergeStrategy="replace")
    if not item or not item.editable:raise ValueError("This server is inherited, managed, layered or otherwise read-only.")
    if remove:return "config/value/write",dict(base,keyPath=key,value=None,mergeStrategy="replace")
    allowed={"enabled","command","args","env_vars","url","bearer_token_env_var"}
    if not fields or not set(fields)<=allowed:raise ValueError("No supported fields to update.")
    if "command" in fields or "args" in fields or "env_vars" in fields:
        if item.kind!="stdio":raise ValueError("Transport cannot be changed in place.")
    if "url" in fields or "bearer_token_env_var" in fields:
        if item.kind!="HTTP":raise ValueError("Transport cannot be changed in place.")
    # Never silently send preserved hidden secrets/arguments to a replacement
    # executable or a different HTTP origin. Create a fresh disabled entry and
    # deliberately configure its credentials instead.
    if item.kind=="stdio" and ("command" in fields or "args" in fields) and item.auth_hint:
        raise ValueError("This server has hidden credential/environment settings. Review it in the CLI or add a fresh disabled entry before changing its executable or arguments.")
    if item.kind=="stdio" and "command" in fields and item.hidden_args and "args" not in fields:
        raise ValueError("Explicitly replace the existing hidden arguments when changing the executable.")
    if item.kind=="HTTP" and "url" in fields and item.auth_hint and endpoint_origin(fields["url"])!=item.origin:
        raise ValueError("Do not transfer stored credentials to a different origin. Add a fresh disabled server and configure its credentials explicitly.")
    edits=[{"keyPath":key+"."+k,"value":v,"mergeStrategy":"replace"} for k,v in fields.items()]
    return "config/batchWrite",dict(base,edits=edits,reloadUserConfig=False)

@dataclass(frozen=True)
class RuntimeServer:
    name:str
    environment:str|None
    plugin:str|None
    origin:str
    state:str
    auth:str
    tools:tuple
    resources:int
    templates:int
    failed:bool
    limited:bool

    @property
    def key(self):return (self.name,self.environment,self.plugin)

def runtime_servers(data):
    if not isinstance(data,list):raise ValueError("Unexpected MCP inventory.")
    result=[]
    for raw in data[:MAX_SERVERS]:
        if not isinstance(raw,dict) or not isinstance(raw.get("name"),str):continue
        tools=mapping(raw.get("tools"))
        entries=tuple((plain(name,180),plain(mapping(tool).get("description"),1000))
                      for name,tool in sorted(tools.items(),key=lambda t:str(t[0]).lower())[:MAX_TOOLS])
        result.append(RuntimeServer(plain(raw["name"],128),plain(raw.get("environmentId"),128) or None,
            plain(raw.get("pluginId"),128) or None,endpoint_origin(raw.get("httpOrigin") or raw.get("httpUrl")),
            plain(raw.get("runtimeStatus"),48) or "unknown",plain(raw.get("authStatus"),48) or "unknown",
            entries,len(raw.get("resources")) if isinstance(raw.get("resources"),list) else 0,
            len(raw.get("resourceTemplates")) if isinstance(raw.get("resourceTemplates"),list) else 0,
            bool(raw.get("toolsError")),len(tools)>MAX_TOOLS))
    return result

@dataclass(frozen=True)
class SkillRef:
    name:str
    path:str

@dataclass(frozen=True)
class Skill:
    ref:SkillRef
    title:str
    description:str
    scope:str
    enabled:bool
    plugin:str|None
    dependencies:tuple

def skills_view(result,workspace):
    results=result.get("data")
    if not isinstance(results,list):raise ValueError("Unexpected skills response.")
    source=next((x for x in results if isinstance(x,dict) and isinstance(x.get("cwd"),str) and
                 os.path.normpath(x["cwd"])==os.path.normpath(str(workspace))),None)
    if source is None:raise ValueError("No skill catalog for the selected workspace.")
    raw=source.get("skills")
    if not isinstance(raw,list):raise ValueError("Unexpected skill catalog.")
    skills=[];seen=set()
    for item in raw[:MAX_SKILLS]:
        if not isinstance(item,dict):continue
        name=item.get("name");path=item.get("path")
        if not isinstance(name,str) or not name or len(name)>256 or any(ord(c)<32 for c in name) or not isinstance(path,str) or not Path(path).is_absolute() or Path(path).name!="SKILL.md" or "\x00" in path or len(path)>8192:continue
        ref=SkillRef(name,path)
        if ref in seen:continue
        seen.add(ref)
        interface=mapping(item.get("interface"))
        deps=mapping(item.get("dependencies")).get("tools")
        dependencies=tuple(plain(mapping(d).get("value"),160) for d in deps[:40] if isinstance(d,dict)) if isinstance(deps,list) else ()
        skills.append(Skill(ref,plain(interface.get("displayName"),120) or plain(name,120),
                      plain(interface.get("shortDescription") or item.get("shortDescription") or item.get("description"),4000),
                      plain(item.get("scope"),32),item.get("enabled") is True,plain(item.get("pluginId"),160) or None,dependencies))
    errors=source.get("errors")
    return tuple(sorted(skills,key=lambda x:(x.title.casefold(),x.ref.path))),len(errors) if isinstance(errors,list) else 0,len(raw)>MAX_SKILLS

def skill_inputs(refs):
    if len(refs)>MAX_SELECTED_SKILLS:raise ValueError("Select up to 8 skills per message.")
    out=[];seen=set()
    for ref in refs:
        if not isinstance(ref,SkillRef) or not ref.name or len(ref.name)>256 or any(ord(c)<32 for c in ref.name) or "\x00" in ref.path or not Path(ref.path).is_absolute() or Path(ref.path).name!="SKILL.md":
            raise ValueError("Refresh the skill catalog and select a valid skill.")
        if ref not in seen:
            seen.add(ref);out.append({"type":"skill","name":ref.name,"path":ref.path})
    return out
