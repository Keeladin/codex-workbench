"""Private, bounded, atomic local UI-state persistence (Linux)."""
import json
import os
from pathlib import Path
import secrets
import stat

LIMIT=256*1024

def private_directory(path):
    path=Path(path)
    path.mkdir(mode=0o700,parents=True,exist_ok=True)
    fd=os.open(path,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC)
    try:
        info=os.fstat(fd)
        if info.st_uid!=os.getuid():raise ValueError("Application data directory has the wrong owner")
        # Only this application-owned state directory, never its ancestors.
        if info.st_mode&0o077:os.fchmod(fd,0o700)
        return fd
    except Exception:
        os.close(fd);raise

def read_json(path,default):
    path=Path(path)
    directory=private_directory(path.parent)
    try:
        try:fd=os.open(path.name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC,dir_fd=directory)
        except FileNotFoundError:return default
        with os.fdopen(fd,"rb") as stream:
            info=os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid() or info.st_size>LIMIT:
                raise ValueError("Unsafe or oversized local state")
            data=stream.read(LIMIT+1)
        if len(data)>LIMIT:raise ValueError("Oversized local state")
        value=json.loads(data)
        if not isinstance(value,dict):raise ValueError("Invalid local state")
        return value
    finally:os.close(directory)

def write_json(path,value):
    path=Path(path)
    data=(json.dumps(value,indent=2,ensure_ascii=True)+"\n").encode()
    if len(data)>LIMIT:raise ValueError("Local state exceeds limit")
    directory=private_directory(path.parent)
    temp="."+path.name+"-"+secrets.token_hex(12)
    try:
        try:
            info=os.stat(path.name,dir_fd=directory,follow_symlinks=False)
            if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid():raise ValueError("Unsafe local state destination")
        except FileNotFoundError:pass
        fd=os.open(temp,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_CLOEXEC,0o600,dir_fd=directory)
        try:
            with os.fdopen(fd,"wb") as stream:
                stream.write(data);stream.flush();os.fsync(stream.fileno())
            os.replace(temp,path.name,src_dir_fd=directory,dst_dir_fd=directory)
        finally:
            try:os.unlink(temp,dir_fd=directory)
            except FileNotFoundError:pass
    finally:os.close(directory)
