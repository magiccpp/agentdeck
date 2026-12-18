"""Session history readers for Claude Code, opencode, Copilot CLI and Cursor CLI.

Each reader returns Session objects; delete() removes one; command() builds
the argv that starts a new session or resumes an existing one.
"""
import glob
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import time
from dataclasses import dataclass
from datetime import datetime

HOME = os.path.expanduser("~")

# tag = one-letter badge in the list, bins = executable names to look for
AGENTS = {
    "claude":   {"name": "Claude Code", "tag": "C", "bins": ["claude"]},
    "opencode": {"name": "opencode",    "tag": "O", "bins": ["opencode"]},
    "copilot":  {"name": "Copilot CLI", "tag": "P", "bins": ["copilot"]},
    "cursor":   {"name": "Cursor CLI",  "tag": "U", "bins": ["cursor-agent", "agent"]},
}
ORDER = ["claude", "opencode", "copilot", "cursor"]


@dataclass
class Session:
    agent: str
    id: str
    title: str
    cwd: str
    updated: float
    created: float
    path: str = ""          # file or directory backing the session, if any

    @property
    def key(self):
        return "%s:%s" % (self.agent, self.id)


# ---------------------------------------------------------------- locations

def _xdg(var, default):
    return os.environ.get(var) or os.path.join(HOME, default)


def claude_dir():
    return os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(HOME, ".claude")


def opencode_dir():
    return os.path.join(_xdg("XDG_DATA_HOME", ".local/share"), "opencode")


def copilot_dir():
    return os.environ.get("COPILOT_HOME") or os.path.join(HOME, ".copilot")


def cursor_dir():
    return os.environ.get("CURSOR_CONFIG_DIR") or os.path.join(HOME, ".cursor")


def data_dir():
    d = os.path.join(_xdg("XDG_DATA_HOME", ".local/share"), "agentdeck")
    os.makedirs(d, exist_ok=True)
    return d


def config_dir():
    d = os.path.join(_xdg("XDG_CONFIG_HOME", ".config"), "agentdeck")
    os.makedirs(d, exist_ok=True)
    return d


# ---------------------------------------------------------------- binaries

_bin_cache = {}


def find_bin(agent):
    """Absolute path of the agent's CLI, or None if it is not installed."""
    if agent in _bin_cache:
        return _bin_cache[agent]
    found = None
    extra = [os.path.join(HOME, ".local/bin"), os.path.join(HOME, ".opencode/bin"),
             os.path.join(HOME, ".npm-global/bin"), os.path.join(HOME, ".cursor/bin"),
             "/usr/local/bin"]
    extra += sorted(glob.glob(os.path.join(HOME, ".nvm/versions/node/*/bin")), reverse=True)
    for name in AGENTS[agent]["bins"]:
        found = shutil.which(name)
        if not found:
            for d in extra:
                p = os.path.join(d, name)
                if os.path.isfile(p) and os.access(p, os.X_OK):
                    found = p
                    break
        if found:
            break
    _bin_cache[agent] = found
    return found


def command(agent, sid=None):
    """argv that starts (sid=None) or resumes a session. None if not installed."""
    exe = find_bin(agent)
    if not exe:
        return None
    if sid is None:
        return [exe]
    if agent == "opencode":
        return [exe, "--session", sid]
    if agent == "copilot":
        return [exe, "--resume=" + sid]    # the separate-argument form is not accepted
    return [exe, "--resume", sid]      # claude, cursor


# ---------------------------------------------------------------- helpers

def _iso(ts, default=0.0):
    try:
        return datetime.fromisoformat(str(ts).replace("Z", "+00:00")).timestamp()
    except Exception:
        return default


def _one_line(text, limit=200):
    return " ".join(str(text).split())[:limit]


def _ro(path):
    return sqlite3.connect("file:%s?mode=ro" % path, uri=True, timeout=2)


# ---------------------------------------------------------------- Claude Code

def _claude_parse(path):
    """Title, cwd and creation time from one transcript."""
    title = prompt = cwd = ""
    created = 0.0
    with open(path, errors="replace") as f:
        for n, line in enumerate(f):
            head = n < 400 and not (prompt and cwd)
            if not head and "-title" not in line and '"summary"' not in line:
                continue
            try:
                d = json.loads(line)
            except Exception:
                continue
            t = d.get("type")
            if t == "custom-title":
                title = "\0" + (d.get("customTitle") or "")      # wins over ai-title
            elif t == "ai-title" and not title.startswith("\0"):
                title = d.get("aiTitle") or title
            elif t == "summary" and not title:
                title = d.get("summary") or ""
            elif t == "user":
                cwd = cwd or d.get("cwd") or ""
                created = created or _iso(d.get("timestamp"))
                if not prompt and not d.get("isMeta"):
                    c = (d.get("message") or {}).get("content")
                    if isinstance(c, list):
                        c = " ".join(x.get("text", "") for x in c
                                     if isinstance(x, dict) and x.get("type") == "text")
                    if isinstance(c, str) and c.strip() and not c.lstrip().startswith("<"):
                        prompt = c
    return {"title": _one_line(title.lstrip("\0") or prompt), "cwd": cwd, "created": created,
            "empty": not prompt and not title}


def load_claude():
    cache_file = os.path.join(data_dir(), "claude-cache.json")
    try:
        cache = json.load(open(cache_file))
    except Exception:
        cache = {}
    out, fresh, dirty = [], {}, False
    for path in glob.glob(os.path.join(claude_dir(), "projects", "*", "*.jsonl")):
        try:
            st = os.stat(path)
        except OSError:
            continue
        sig = [st.st_mtime, st.st_size]
        ent = cache.get(path)
        if not ent or ent.get("sig") != sig:
            try:
                ent = _claude_parse(path)
            except Exception:
                continue
            ent["sig"] = sig
            dirty = True
        fresh[path] = ent
        if ent["empty"]:
            continue
        sid = os.path.basename(path)[:-6]
        out.append(Session("claude", sid, ent["title"] or "(untitled)", ent["cwd"],
                           st.st_mtime, ent["created"] or st.st_mtime, path))
    if dirty or len(fresh) != len(cache):
        try:
            json.dump(fresh, open(cache_file, "w"))
        except OSError:
            pass
    return out


# ---------------------------------------------------------------- opencode

def load_opencode():
    out = []
    db = os.path.join(opencode_dir(), "opencode.db")
    if os.path.exists(db):
        con = _ro(db)
        try:
            cols = {r[1] for r in con.execute("pragma table_info(session)")}
            where = []
            if "parent_id" in cols:
                where.append("parent_id is null")       # skip sub-agent sessions
            if "time_archived" in cols:
                where.append("time_archived is null")
            q = "select id,title,directory,time_created,time_updated from session"
            if where:
                q += " where " + " and ".join(where)
            for sid, title, d, tc, tu in con.execute(q):
                out.append(Session("opencode", sid, _one_line(title) or "(untitled)", d or "",
                                   (tu or tc or 0) / 1000.0, (tc or 0) / 1000.0, db))
        finally:
            con.close()
        return out
    # opencode < 1.0 kept one JSON file per session
    for path in glob.glob(os.path.join(opencode_dir(), "storage", "session", "*", "*.json")):
        try:
            d = json.load(open(path))
        except Exception:
            continue
        if d.get("parentID"):
            continue
        t = d.get("time") or {}
        out.append(Session("opencode", d.get("id", ""), _one_line(d.get("title", "")) or "(untitled)",
                           d.get("directory", ""), t.get("updated", 0) / 1000.0,
                           t.get("created", 0) / 1000.0, path))
    return out


# ---------------------------------------------------------------- Copilot CLI

def _yaml_flat(path):
    d = {}
    try:
        for line in open(path, errors="replace"):
            if ":" in line and not line.startswith((" ", "#", "-")):
                k, v = line.split(":", 1)
                d[k.strip()] = v.strip().strip("'\"")
    except OSError:
        pass
    return d


def load_copilot():
    base = copilot_dir()
    titles = {}
    db = os.path.join(base, "session-store.db")
    if os.path.exists(db):
        try:
            con = _ro(db)
            for sid, summary in con.execute("select id, summary from sessions"):
                if summary:
                    titles[sid] = summary
            for sid, msg in con.execute(
                    "select session_id, user_message from turns where turn_index = "
                    "(select min(turn_index) from turns t2 where t2.session_id = turns.session_id)"):
                if msg:
                    titles.setdefault(sid, msg)
            con.close()
        except sqlite3.Error:
            pass
    out = []
    for d in glob.glob(os.path.join(base, "session-state", "*")):
        if not os.path.isfile(os.path.join(d, "events.jsonl")):
            continue                    # never got a message: copilot cannot resume it
        y = _yaml_flat(os.path.join(d, "workspace.yaml"))
        sid = y.get("id") or os.path.basename(d)
        mtime = os.path.getmtime(d)
        title = y.get("name") or y.get("summary") or titles.get(sid) or "(no messages)"
        out.append(Session("copilot", sid, _one_line(title), y.get("cwd", ""),
                           _iso(y.get("updated_at"), mtime), _iso(y.get("created_at"), mtime), d))
    return out


# ---------------------------------------------------------------- Cursor CLI

def load_cursor(known_cwds=()):
    """~/.cursor/chats/<md5 of workspace path>/<chat id>/store.db

    The workspace path itself is not stored, so it is recovered by hashing the
    working directories seen in the other agents' histories.
    """
    by_hash = {hashlib.md5(c.encode()).hexdigest(): c for c in set(known_cwds) | {HOME} if c}
    out = []
    for db in glob.glob(os.path.join(cursor_dir(), "chats", "*", "*", "store.db")):
        chat_dir = os.path.dirname(db)
        sid = os.path.basename(chat_dir)
        meta = {}
        try:
            con = _ro(db)
            for _k, v in con.execute("select key, value from meta"):
                try:
                    raw = bytes.fromhex(v).decode() if isinstance(v, str) else bytes(v).decode()
                    j = json.loads(raw)
                    if isinstance(j, dict):
                        meta.update(j)
                except Exception:
                    continue
            con.close()
        except sqlite3.Error:
            pass
        mtime = os.path.getmtime(db)
        created = meta.get("createdAt") or 0
        created = created / 1000.0 if created > 1e11 else (created or mtime)
        out.append(Session("cursor", sid, _one_line(meta.get("name") or "(untitled)"),
                           by_hash.get(os.path.basename(os.path.dirname(chat_dir)), ""),
                           mtime, created, chat_dir))
    return out


# ---------------------------------------------------------------- all / delete

def load_all():
    """All sessions plus a dict of per-agent error strings."""
    sessions, errors = [], {}
    for agent, fn in (("claude", load_claude), ("opencode", load_opencode), ("copilot", load_copilot)):
        try:
            sessions += fn()
        except Exception as e:           # one broken store must not hide the others
            errors[agent] = "%s: %s" % (type(e).__name__, e)
    try:
        sessions += load_cursor([s.cwd for s in sessions])
    except Exception as e:
        errors["cursor"] = "%s: %s" % (type(e).__name__, e)
    return sessions, errors


def _trash(path, agent):
    dst_dir = os.path.join(data_dir(), "trash", agent)
    os.makedirs(dst_dir, exist_ok=True)
    dst = os.path.join(dst_dir, "%s-%s" % (time.strftime("%Y%m%d-%H%M%S"), os.path.basename(path)))
    shutil.move(path, dst)
    return dst


def _opencode_cli_delete(ids):
    """Slow path: one `opencode session delete` process per session, four at a time."""
    from concurrent.futures import ThreadPoolExecutor
    exe = find_bin("opencode")
    if not exe:
        return set(), "opencode CLI not found"
    env = dict(os.environ, PATH=os.path.dirname(exe) + os.pathsep + os.environ.get("PATH", ""))

    def one(sid):
        try:
            r = subprocess.run([exe, "session", "delete", sid], capture_output=True, text=True,
                               timeout=60, env=env, stdin=subprocess.DEVNULL)
            return sid, "" if r.returncode == 0 else _one_line(r.stderr or r.stdout or "delete failed", 120)
        except Exception as e:
            return sid, str(e)

    with ThreadPoolExecutor(4) as pool:
        res = list(pool.map(one, ids))
    return {sid for sid, err in res if not err}, next((err for _sid, err in res if err), "")


def delete_opencode_batch(ids):
    """Delete opencode sessions in one database transaction. Returns (deleted ids, error).

    Removes what `opencode session delete` removes: the session, its sub-agent
    sessions, every row keyed by session_id, and the session's event log.
    Shared sessions, and databases that do not look as expected, go through the CLI.
    """
    ids = list(dict.fromkeys(ids))
    db = os.path.join(opencode_dir(), "opencode.db")
    if not ids:
        return set(), ""
    if not os.path.exists(db):
        return _opencode_cli_delete(ids)
    con = sqlite3.connect(db, timeout=20)
    try:
        tables = [r[0] for r in con.execute("select name from sqlite_master where type='table'")]
        cols = {tb: {r[1] for r in con.execute("pragma table_info(`%s`)" % tb)} for tb in tables}
        if "id" not in cols.get("session", ()) or "aggregate_id" not in cols.get("event_sequence", ()):
            con.close()
            return _opencode_cli_delete(ids)
        shared = set()
        if "session_share" in cols:
            shared = {r[0] for r in con.execute("select session_id from session_share")} & set(ids)
        direct = [i for i in ids if i not in shared]
        doomed, frontier = set(direct), list(direct)
        while frontier and "parent_id" in cols["session"]:           # sub-agent sessions go too
            marks = ",".join("?" * len(frontier[:500]))
            kids = [r[0] for r in con.execute("select id from session where parent_id in (%s)" % marks,
                                              frontier[:500])]
            frontier = frontier[500:] + [k for k in kids if k not in doomed]
            doomed.update(kids)
        doomed = list(doomed)
        con.execute("pragma foreign_keys=on")
        with con:                                                    # one transaction for everything
            for i in range(0, len(doomed), 500):
                chunk = doomed[i:i + 500]
                marks = ",".join("?" * len(chunk))
                for tb in tables:
                    if tb != "session" and "session_id" in cols[tb] and not tb.startswith("search"):
                        con.execute("delete from `%s` where session_id in (%s)" % (tb, marks), chunk)
                if "aggregate_id" in cols.get("event", ()):
                    con.execute("delete from event where aggregate_id in (%s)" % marks, chunk)
                con.execute("delete from event_sequence where aggregate_id in (%s)" % marks, chunk)
                con.execute("delete from session where id in (%s)" % marks, chunk)
    except sqlite3.Error as e:
        return set(), "opencode database: %s" % e
    finally:
        con.close()
    done, err = set(direct), ""
    if shared:                                    # the CLI also takes the public share link down
        ok, err = _opencode_cli_delete(sorted(shared))
        done |= ok
    return done, err


def delete(s, moves=None):
    """Delete a session. Returns (ok, message).

    File-backed sessions are moved to agentdeck's trash directory; opencode
    sessions are removed from its database and cannot be restored.
    Each (original path, trash path) pair is appended to `moves`, for undo.
    """
    try:
        if s.agent == "opencode":
            done, err = delete_opencode_batch([s.id])
            return (True, "deleted") if s.id in done else (False, err or "delete failed")
        if not s.path or not os.path.exists(s.path):
            return False, "session files not found"
        moved = [(s.path, _trash(s.path, s.agent))]
        if s.agent == "claude":             # per-session side directory (sub-agents, tool results)
            side = s.path[:-6]
            if os.path.isdir(side):
                moved.append((side, _trash(side, s.agent)))
        if moves is not None:
            moves.extend(moved)
        return True, "moved to trash"
    except Exception as e:
        return False, "%s: %s" % (type(e).__name__, e)
