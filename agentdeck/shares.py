"""Sessions shared by a link, which is for that one session: to watch it, or to type in it as well.

Kept in ~/.config/agentdeck/web-shares.json as a list of {key: the session, token: what is in the
link, label, write: may type}. A session has at most one link of each kind. The left panel writes it, the web server looks there whenever it is asked, so a link
stops working the moment it is taken back.
"""
import fcntl
import hashlib
import hmac
import json
import os
import secrets

from . import sources as src

_seen = (None, [])


def _path():
    return os.path.join(src.config_dir(), "web-shares.json")


def load():
    global _seen
    try:
        st = os.stat(_path())
        stamp = (st.st_ino, st.st_mtime_ns, st.st_size)
        if _seen[0] != stamp:
            with open(_path(), encoding="utf-8") as f:
                _seen = (stamp, [s for s in json.load(f) if s["key"] and len(s["token"]) >= 16])
        return _seen[1]
    except (OSError, ValueError, KeyError, TypeError):
        return []                           # unreadable: nothing is shared


def _change(fn):
    """Put fn(the list) in its place; two decks may do so at once."""
    with open(_path() + ".lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        out = fn([dict(s) for s in load()])
        tmp = _path() + ".new"
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
            json.dump(out, f, indent=1)
        os.replace(tmp, _path())


def token(key, write=False):
    """What the link of this session has in it, '' if there is none of that kind."""
    return next((s["token"] for s in load() if s["key"] == key and bool(s.get("write")) == write), "")


def add(key, label, write=False):
    """Share a session; a link that is there already stays. Returns the token."""
    if not token(key, write):
        _change(lambda old: old + [{"key": key, "token": secrets.token_urlsafe(16), "label": label, "write": write}])
    return token(key, write)


def remove(key=None, write=None):
    """Take links back: those of a session, or all; of one kind, or both. Returns how many there were."""
    keep = lambda s: key not in (None, s["key"]) or write not in (None, bool(s.get("write")))
    n = sum(not keep(s) for s in load())
    if n:
        _change(lambda old: [s for s in old if keep(s)])
    return n


def rename(old, new):
    """A new session has got its own key."""
    if any(s["key"] == old for s in load()):
        _change(lambda every: [dict(s, key=new) if s["key"] == old else s for s in every])


def find(tok):
    """The shared session this token is for, or None."""
    return next((s for s in load() if hmac.compare_digest(s["token"].encode(), tok.encode())), None)


def ident(tok):
    """A name for the link that does not give it away."""
    return hashlib.sha256(tok.encode()).hexdigest()[:12]
