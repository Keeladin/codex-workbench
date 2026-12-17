"""Bounded JSON-lines app-server envelopes. No payloads are logged on failure."""
import json
import math
import re

MAX_FRAME=8*1024*1024
MAX_NODES=200000
MAX_DEPTH=64

class HistoryOverflow(dict):
    """Local error for a discarded item page. Never created by JSON decoding."""
    def __init__(self):
        super().__init__(code=-32001,message="Saved item page exceeds 8 MiB.")


class ProtocolError(RuntimeError):
    pass

def valid_id(value):
    return (type(value) is int and -(2**63)<=value<2**63) or (isinstance(value,str) and 0<len(value)<=512 and not any(ord(c)<32 or 0xD800<=ord(c)<=0xDFFF for c in value))

def _pairs(pairs):
    value={}
    for key,item in pairs:
        if key in value:raise ProtocolError("Duplicate JSON field")
        value[key]=item
    return value

def _invalid_constant(_):
    raise ProtocolError("Invalid JSON number")

def validate_tree(value):
    stack=[(value,0)];nodes=0
    while stack:
        node,depth=stack.pop();nodes+=1
        if nodes>MAX_NODES or depth>MAX_DEPTH:raise ProtocolError("JSON complexity limit")
        if isinstance(node,dict):
            for key,item in node.items():
                if not isinstance(key,str) or "\0" in key or re.search(r"[\ud800-\udfff]",key):raise ProtocolError("Invalid JSON field")
                stack.append((item,depth+1))
        elif isinstance(node,list):stack.extend((item,depth+1) for item in node)
        elif isinstance(node,str):
            if re.search(r"[\ud800-\udfff]",node):raise ProtocolError("Invalid Unicode text")
        elif isinstance(node,float) and not math.isfinite(node):raise ProtocolError("Invalid JSON number")

def validate_envelope(msg):
    if not isinstance(msg,dict):raise ProtocolError("Message is not an object")
    has_id="id" in msg;has_method="method" in msg
    if has_id and not valid_id(msg["id"]):raise ProtocolError("Invalid message identity")
    if has_method:
        method=msg["method"]
        if not isinstance(method,str) or not method or len(method)>200 or any(ord(c)<32 for c in method) or "result" in msg or "error" in msg:
            raise ProtocolError("Invalid method envelope")
        params=msg.get("params")
        if params is not None and not isinstance(params,dict):raise ProtocolError("Invalid parameters")
        for key in ("threadId","turnId","itemId"):
            if params and params.get(key) is not None and (not isinstance(params[key],str) or not valid_id(params[key])):
                raise ProtocolError("Invalid event scope")
        if params and params.get("requestId") is not None and not valid_id(params["requestId"]):raise ProtocolError("Invalid request identity")
    elif not has_id or ("result" in msg)==("error" in msg):
        raise ProtocolError("Invalid reply envelope")
    elif "error" in msg and not isinstance(msg["error"],dict):raise ProtocolError("Invalid error object")
    return msg

def parse_frame(raw):
    if len(raw)>MAX_FRAME or not raw.endswith(b"\n"):raise ProtocolError("Message frame exceeded limit or was incomplete")
    try:
        msg=json.loads(raw.decode("utf-8"),object_pairs_hook=_pairs,parse_constant=_invalid_constant)
        validate_tree(msg)
        return validate_envelope(msg)
    except ProtocolError:raise
    except (ValueError,UnicodeError,RecursionError,OverflowError) as e:raise ProtocolError("Malformed JSON frame") from None

def encode_frame(message):
    try:raw=(json.dumps(message,ensure_ascii=True,allow_nan=False,separators=(",",":"))+"\n").encode("utf-8")
    except (ValueError,TypeError,RecursionError):raise ProtocolError("Cannot encode request") from None
    if len(raw)>MAX_FRAME:raise ProtocolError("Request exceeds transport limit")
    return raw
