"""Turn interaction payloads; bounded, local-only attachment references and validated questions."""
from dataclasses import dataclass
from integrations_model import skill_inputs,plain
import json
import os
from pathlib import Path
import stat

QUESTION_METHOD="item/tool/requestUserInput"
MAX_ATTACHMENTS=8
MAX_PROMPT_BYTES=256*1024
MAX_IMAGE_BYTES=15*1024*1024
MAX_TOTAL_IMAGES=30*1024*1024
IMAGE_EXT={".png",".jpg",".jpeg",".webp"}
MAX_QUESTIONS=12
MAX_OPTIONS=12
MAX_ANSWER=4000

@dataclass(frozen=True)
class Attachment:
    path: str
    kind: str
    size: int
    identity: tuple

    @property
    def name(self):return Path(self.path).name

def attachment(path):
    p=Path(path).expanduser().resolve(strict=True)
    info=p.stat()
    if not stat.S_ISREG(info.st_mode):raise ValueError("Choose a regular local file, not a directory or device.")
    kind="image" if p.suffix.lower() in IMAGE_EXT else "file"
    if kind=="image" and (not info.st_size or info.st_size>MAX_IMAGE_BYTES):
        raise ValueError("Images must be nonempty and at most 15 MiB each.")
    if not os.access(p,os.R_OK):raise ValueError("The selected file is not readable.")
    return Attachment(str(p),kind,info.st_size,(info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns))

def validate_attachments(attachments):
    if len(attachments)>MAX_ATTACHMENTS:raise ValueError("Attach up to 8 files per message.")
    fresh=[]
    for value in attachments:
        checked=attachment(value.path)
        if checked.path!=value.path or checked.kind!=value.kind or checked.identity[:2]!=value.identity[:2]:
            raise ValueError("An attachment path changed. Remove it and select the file again.")
        if checked.kind=="image" and checked.identity!=value.identity:
            raise ValueError("An image changed since selection. Remove it and select it again before sending.")
        if checked not in fresh and not any(a.path==checked.path for a in fresh):fresh.append(checked)
    if sum(a.size for a in fresh if a.kind=="image")>MAX_TOTAL_IMAGES:
        raise ValueError("Combined images must be at most 30 MiB.")
    return tuple(fresh)

def build_input(text,attachments,skills=()):
    """Images are native Codex attachments; other files are path references only."""
    attachments=validate_attachments(attachments)
    text=text.strip()
    if len(text.encode("utf-8"))>MAX_PROMPT_BYTES:raise ValueError("Message exceeds 256 KiB; attach a file reference instead.")
    selected=skill_inputs(skills)
    if not text and not attachments and not selected:raise ValueError("Enter a message, attach a file or select a skill.")
    if not text:text="Use the selected skill(s)." if selected and not attachments else "Review the attached material."
    refs=[a.path for a in attachments if a.kind=="file"]
    if refs:
        text+="\n\nLocal file references (read only as needed, subject to the active permissions):"
        for path in refs:text+="\n- "+json.dumps(path,ensure_ascii=True)
    inputs=[{"type":"text","text":text,"text_elements":[]}]
    inputs.extend({"type":"localImage","path":a.path} for a in attachments if a.kind=="image")
    inputs.extend(selected)
    return inputs

def display_input(content):
    """Don't display data URLs, opaque remote file IDs or embedded image bytes."""
    parts=[]
    for value in content or []:
        if not isinstance(value,dict):continue
        if value.get("type")=="text" and isinstance(value.get("text"),str):parts.append(value["text"])
        elif value.get("type") in ("image","localImage"):parts.append("[Image attachment]")
        elif value.get("type") in ("audio","localAudio"):parts.append("[Audio attachment]")
        elif value.get("type")=="skill":parts.append("[Skill: "+plain(value.get("name"),256)+"]")
    return "\n".join(parts)

@dataclass(frozen=True)
class Question:
    ident: str
    header: str
    text: str
    options: tuple
    other: bool
    secret: bool

def _string(value,maximum,required=False):
    if not isinstance(value,str) or len(value)>maximum or (required and not value.strip()):
        raise ValueError("Unsupported question payload.")
    return value

def parse_questions(params):
    questions=params.get("questions")
    if not isinstance(questions,list) or not 1<=len(questions)<=MAX_QUESTIONS:
        raise ValueError("Unsupported question count.")
    output=[];seen=set()
    for q in questions:
        if not isinstance(q,dict):raise ValueError("Invalid question.")
        ident=_string(q.get("id"),256,True)
        if ident in seen:raise ValueError("Duplicate question id.")
        seen.add(ident)
        options=q.get("options")
        if options is None:options=[]
        if not isinstance(options,list) or len(options)>MAX_OPTIONS:raise ValueError("Unsupported options.")
        labels=set();choices=[]
        for opt in options:
            if not isinstance(opt,dict):raise ValueError("Invalid option.")
            title=_string(opt.get("label"),500,True)
            if title in labels:raise ValueError("Duplicate option label.")
            labels.add(title)
            choices.append((title,_string(opt.get("description",""),2000)))
        if type(q.get("isOther",False)) is not bool or type(q.get("isSecret",False)) is not bool:
            raise ValueError("Invalid question flags.")
        output.append(Question(ident,_string(q.get("header",""),256),
                        _string(q.get("question"),4000,True),tuple(choices),
                        q.get("isOther",False) or not choices,q.get("isSecret",False)))
    return tuple(output)

def question_response(questions,values):
    """Exactly one nonempty answer per question; no implicit/default choices."""
    if set(values)!={q.ident for q in questions}:raise ValueError("Answer each question or explicitly skip the request.")
    answers={}
    for q in questions:
        value=_string(values[q.ident],MAX_ANSWER,True)
        if not q.other and value not in {title for title,_ in q.options}:raise ValueError("Select a listed answer.")
        answers[q.ident]={"answers":[value]}
    return {"answers":answers}
