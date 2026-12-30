"""Session history readers for Claude Code, opencode, Copilot CLI, Cursor CLI and Codex CLI.

Each reader returns Session objects; delete() removes one; command() builds
the argv that starts a new session or resumes an existing one.
"""
import glob
import hashlib
import html
import json
import os
import re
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
    "codex":    {"name": "Codex CLI",   "tag": "X", "bins": ["codex"]},
    # Perplexity's coding agent (github.com/perplexityai/perplexity; not the pplx search tool). Its
    # sessions live on Perplexity's servers; listed are the ones this computer has a transcript of.
    "perplexity": {"name": "Perplexity", "tag": "L", "bins": ["perplexity"]},
    # copilot-tui (github.com/magiccpp/copilot365-tui): a chat with Microsoft 365 Copilot, not a
    # coding agent. It has no folder, and a session cannot be continued *in* it.
    "m365":     {"name": "Copilot 365", "tag": "M", "bins": ["copilot-tui"], "chat": True},
}
ORDER = ["claude", "opencode", "copilot", "cursor", "codex", "perplexity", "m365"]
CODING = [a for a in ORDER if not AGENTS[a].get("chat")]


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


def m365_dir():
    """Where copilot-tui keeps its state (its own rule: COPILOT_TUI_HOME, else XDG state)."""
    return os.environ.get("COPILOT_TUI_HOME") and os.path.expanduser(os.environ["COPILOT_TUI_HOME"]) \
        or os.path.join(_xdg("XDG_STATE_HOME", ".local/state"), "copilot-tui")


def perplexity_dir():
    """<home>/.perplexity/computer; PPLX_HOME stands in for the home folder, as in the CLI."""
    return os.path.join(os.environ.get("PPLX_HOME") or HOME, ".perplexity", "computer")


def cursor_dir():
    return os.environ.get("CURSOR_CONFIG_DIR") or os.path.join(HOME, ".cursor")


def codex_dirs():
    """Every Codex home there is: $CODEX_HOME, ~/.codex, and the snap package's own."""
    out = []
    for d in (os.environ.get("CODEX_HOME"), os.path.join(HOME, ".codex"),
              os.path.join(HOME, "snap", "codex", "current")):
        d = os.path.realpath(d) if d else ""
        if d and d not in out and os.path.isdir(d):
            out.append(d)
    return out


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


def _bins(agent):
    """Every installed executable of the agent, the one the shell would run first."""
    extra = [os.path.join(HOME, ".local/bin"), os.path.join(HOME, ".opencode/bin"),
             os.path.join(HOME, ".npm-global/bin"), os.path.join(HOME, ".cursor/bin"),
             os.path.join(HOME, ".local/node/bin"), "/usr/local/bin", "/snap/bin"]
    extra += sorted(glob.glob(os.path.join(HOME, ".nvm/versions/node/*/bin")), reverse=True)
    out = []
    for name in AGENTS[agent]["bins"]:
        for d in os.environ.get("PATH", "").split(os.pathsep) + extra:
            p = os.path.join(d, name)
            if d and p not in out and os.path.isfile(p) and os.access(p, os.X_OK):
                out.append(p)
    return out


def find_bin(agent):
    """Absolute path of the agent's CLI, or None if it is not installed."""
    exe, at = _bin_cache.get(agent, (None, 0.0))
    # look again now and then: an agent installed (or removed) while the deck runs is noticed
    if time.time() - at > (60 if exe else 5) or (exe and not os.path.isfile(exe)):
        exe = next(iter(_bins(agent)), None)
        _bin_cache[agent] = (exe, time.time())
    return exe


def _codex_bin(path):
    """The codex that owns a session file: the snap package keeps a history of its own,
    which another installation's `codex resume` does not find (and the other way round)."""
    snap_home = os.path.realpath(os.path.join(HOME, "snap", "codex")) + os.sep
    want = os.path.realpath(path).startswith(snap_home)
    for exe in _bins("codex"):
        if (exe.startswith("/snap/") or os.path.realpath(exe).endswith("/snap")) == want:
            return exe
    return find_bin("codex")


def command(agent, sid=None, prompt=None, path=""):
    """argv that starts (sid=None) or resumes a session. None if not installed.

    A new session can be given its first prompt; path is the resumed session's file."""
    exe = _codex_bin(path) if agent == "codex" and sid and path else find_bin(agent)
    if not exe:
        return None
    if sid is None and prompt:
        return [exe] + {"opencode": ["--prompt"], "copilot": ["-i"], "perplexity": ["-p"]}.get(agent, []) + [prompt]
    if sid is None:
        return [exe]
    if agent == "opencode":
        return [exe, "--session", sid]
    if agent == "copilot":
        return [exe, "--resume=" + sid]    # the separate-argument form is not accepted
    if agent == "codex":
        return [exe, "resume", sid]
    if agent == "m365":
        return [exe, "run", "--resume", sid]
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


def _cached(name, paths, parse):
    """[(path, stat, parsed dict)] for the files; only files that changed since the last call are parsed."""
    cache_file = os.path.join(data_dir(), name)
    try:
        cache = json.load(open(cache_file))
    except Exception:
        cache = {}
    out, fresh, dirty = [], {}, False
    for path in paths:
        try:
            st = os.stat(path)
        except OSError:
            continue
        sig = [st.st_mtime, st.st_size]
        ent = cache.get(path)
        if not ent or ent.get("sig") != sig:
            try:
                ent = parse(path)
            except Exception:
                continue
            ent["sig"] = sig
            dirty = True
        fresh[path] = ent
        out.append((path, st, ent))
    if dirty or len(fresh) != len(cache):
        try:                                # the web server reads and writes the same file: never half of it
            tmp = "%s.%d" % (cache_file, os.getpid())
            with open(tmp, "w") as f:
                json.dump(fresh, f)
            os.replace(tmp, cache_file)
        except OSError:
            pass
    return out


# ---------------------------------------------------------------- Claude Code

_PROJECT_MSG = re.compile(r'<(message|cited)\b[^>]*\b(?:from="human"|author="user")[^>]*>(.*?)</\1>', re.S)


def _claude_user_text(c):
    """What the user wrote in a user turn; "" for slash-command and reminder wrappers.

    A session driven from a claude.ai project gets the user's messages wrapped in
    <wake> / <relay> tags: the text inside is still the user's."""
    s = c.lstrip()
    if not s.startswith("<"):
        return c
    if s.startswith(("<wake", "<relay", "<project_claude_message")):
        return "\n".join(html.unescape(m[1].strip()) for m in _PROJECT_MSG.findall(s))
    return ""


def _claude_parse(path):
    """Title, cwd and creation time from one transcript."""
    title = prompt = cwd = ""
    created = 0.0
    with open(path, errors="replace") as f:
        for n, line in enumerate(f):
            head = (n < 400 or (n < 5000 and '"type":"user"' in line)) and not (prompt and cwd)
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
                    if isinstance(c, str):
                        prompt = _claude_user_text(c).strip()
    return {"title": _one_line(title.lstrip("\0") or prompt), "cwd": cwd, "created": created,
            "empty": not prompt and not title}


def load_claude():
    out = []
    for path, st, ent in _cached("claude-cache-2.json",
                                 glob.glob(os.path.join(claude_dir(), "projects", "*", "*.jsonl")), _claude_parse):
        if ent["empty"]:
            continue
        sid = os.path.basename(path)[:-6]
        out.append(Session("claude", sid, ent["title"] or "(untitled)", ent["cwd"],
                           st.st_mtime, ent["created"] or st.st_mtime, path))
    return out


# ---------------------------------------------------------------- opencode

def _tables(con):
    return {r[0] for r in con.execute("select name from sqlite_master where type='table'")}


def load_opencode():
    out = []
    db = os.path.join(opencode_dir(), "opencode.db")
    if os.path.exists(db):
        con = _ro(db)
        try:
            # opencode 2 moved everything to session_v2 and no longer touches the old table: a
            # session deleted since is still in there, and must not come back from it
            tb = "session_v2" if "session_v2" in _tables(con) else "session"
            cols = {r[1] for r in con.execute("pragma table_info(%s)" % tb)}
            where = []
            if "parent_id" in cols:
                where.append("parent_id is null")       # skip sub-agent sessions
            if "time_archived" in cols:
                where.append("time_archived is null")
            q = "select id,title,directory,time_created,time_updated from " + tb
            if where:
                q += " where " + " and ".join(where)
            for sid, title, d, tc, tu in con.execute(q):
                out.append(Session("opencode", sid, _one_line(title or "") or "(untitled)", d or "",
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


# ---------------------------------------------------------------- Codex CLI

def _codex_wrapper(text):
    """Context that Codex records as a user message: AGENTS.md, <environment_context> and the like."""
    return text.lstrip().startswith(("<", "# AGENTS.md instructions"))


def _codex_parse(path):
    """Id, folder, creation time and first prompt from the head of one rollout file."""
    sid = cwd = title = ""
    created, sub = 0.0, False
    with open(path, errors="replace") as f:
        for n, line in enumerate(f):
            if n >= 400:
                break
            try:
                d = json.loads(line)
            except Exception:
                continue
            p = d.get("payload") if isinstance(d.get("payload"), dict) else d
            if d.get("type") == "session_meta" or (n == 0 and "id" in d):   # the latter: before 0.30
                sid, cwd = p.get("id") or "", p.get("cwd") or ""
                created = _iso(p.get("timestamp") or d.get("timestamp"))
                sub = isinstance(p.get("source"), dict) or p.get("thread_source") == "subagent"   # not the user's
            elif d.get("type") == "event_msg" and p.get("type") == "user_message":
                title = p.get("message") or ""
            elif p.get("type") == "message" and p.get("role") == "user":
                text = _content_text(p.get("content"))
                title = "" if _codex_wrapper(text) else text
            if title.strip():
                break
    return {"id": sid, "title": _one_line(title), "cwd": cwd, "created": created,
            "empty": sub or not sid or not title.strip()}


def _codex_names(home):
    """{session id: name} that Codex itself shows for a session, where it keeps one."""
    names = {}
    dbs = sorted(glob.glob(os.path.join(home, "state_*.sqlite")),
                 key=lambda p: int("".join(c for c in os.path.basename(p) if c.isdigit()) or 0))
    if dbs:
        try:
            con = _ro(dbs[-1])
            try:
                cols = {r[1] for r in con.execute("pragma table_info(threads)")}
                q = "select id, %s from threads" % ("coalesce(nullif(name, ''), title)" if "name" in cols else "title")
                names.update((i, t) for i, t in con.execute(q) if t)
            finally:
                con.close()
        except sqlite3.Error:
            pass
    try:                                            # names given with /rename
        for line in open(os.path.join(home, "session_index.jsonl"), errors="replace"):
            d = json.loads(line)
            if d.get("id") and d.get("thread_name"):
                names[d["id"]] = d["thread_name"]
    except (OSError, ValueError, AttributeError):
        pass
    return names


def load_codex():
    """<home>/sessions/YYYY/MM/DD/rollout-<time>-<id>.jsonl; archived sessions live elsewhere."""
    out, seen = [], set()
    for home in codex_dirs():
        names = None
        for path, st, ent in _cached("codex-cache-%s.json" % hashlib.md5(home.encode()).hexdigest()[:8],
                                     glob.glob(os.path.join(home, "sessions", "*", "*", "*", "rollout-*.jsonl")),
                                     _codex_parse):
            if ent["empty"] or ent["id"] in seen:
                continue                # no prompt yet (nothing to resume), or a sub-agent's session
            seen.add(ent["id"])
            if names is None:
                names = _codex_names(home)
            out.append(Session("codex", ent["id"], _one_line(names.get(ent["id"]) or ent["title"]),
                               ent["cwd"], st.st_mtime, ent["created"] or st.st_mtime, path))
    return out


# ---------------------------------------------------------------- Perplexity
#
# runtime/<environment>/transcripts/<task id>.jsonl is the CLI's own copy of a session ("task"):
#   {"type": "session", "task": id, "folder": cwd, "ts": ...}
#   {"type": "item", "item": {"id": ..., "kind": "user_message", "text": ...}}
#   {"type": "item", "item": {"kind": "answer_markdown", "markdown": ...}}     (rewritten as it grows)
#   {"type": "item", "item": {"kind": "step", "title": ..., "tool_name": ...}, "detail": [...]}
# runtime/<environment>/sessions/<pid>.json of a running CLI has the title Perplexity gave it.

def _px_lines(path):
    with open(path, errors="replace") as f:
        for line in f:
            try:
                d = json.loads(line)
            except Exception:
                continue
            if isinstance(d, dict):
                yield d


def _px_parse(path):
    sid, cwd, prompt, created = os.path.basename(path)[:-6], "", "", 0.0
    for d in _px_lines(path):
        item = d.get("item") if isinstance(d.get("item"), dict) else {}
        if d.get("type") == "session":
            sid, cwd, created = d.get("task") or sid, d.get("folder") or "", _iso(re.sub(r"(\.\d{6})\d+", r"\1", str(d.get("ts") or "")))
        elif item.get("kind") == "user_message" and str(item.get("text") or "").strip():
            prompt = item["text"]
            break
    return {"id": sid, "cwd": cwd, "title": _one_line(prompt), "created": created, "empty": not prompt}


_px_asking = [0.0]


def _px_ask(path):
    """Keep the account's own session list. It is the only thing that tells a session from a side
    chat: a side chat has a transcript here like any session, but the account does not list it."""
    try:
        exe = find_bin("perplexity")
        r = subprocess.run([exe, "computer", "session", "list", "--all", "--include-incognito", "--limit", "50",
                            "--json"], capture_output=True, text=True, timeout=40, stdin=subprocess.DEVNULL, cwd=HOME)
        d = json.loads(r.stdout)
        tasks = [t for t in d.get("tasks") or [] if t.get("id")]
        ent = {"at": time.time(), "ids": {t["id"]: t.get("title") or "" for t in tasks},
               "complete": not d.get("next_cursor"),
               "oldest": min([_iso(t.get("updated_at")) or 0 for t in tasks] or [0])}
        tmp = "%s.%d" % (path, os.getpid())
        json.dump(ent, open(tmp, "w"))
        os.replace(tmp, path)
    except Exception:
        pass


def _px_listed(newest):
    """The account's session list as last asked; asked again in the background every five minutes,
    and sooner while there is a session it has not seen yet."""
    path = os.path.join(data_dir(), "perplexity-listed.json")
    try:
        ent = json.load(open(path))
    except Exception:
        ent = None
    age = time.time() - (ent["at"] if ent else 0)
    if (age > 300 or (ent and newest > ent["at"] and age > 20)) and time.time() - _px_asking[0] > 20 \
            and find_bin("perplexity"):
        import threading
        _px_asking[0] = time.time()
        threading.Thread(target=_px_ask, args=(path,), daemon=True).start()
    return ent


def load_perplexity():
    out, titles = [], {}
    run = os.path.join(perplexity_dir(), "runtime", "*")
    for path in glob.glob(os.path.join(run, "sessions", "*.json")):
        try:
            d = json.load(open(path))
            if d.get("sessionId") and d.get("title"):
                titles[d["sessionId"]] = d["title"]
        except Exception:
            pass
    found = [x for x in _cached("perplexity-cache-2.json", glob.glob(os.path.join(run, "transcripts", "*.jsonl")),
                                _px_parse) if not x[2]["empty"]]
    listed = _px_listed(max([x[2]["created"] or x[1].st_mtime for x in found] or [0]))
    for path, st, ent in found:
        if listed and ent["id"] not in listed["ids"]:
            born = ent["created"] or st.st_mtime
            # not on the account's list, which was asked after it began and reaches back that far
            if listed["at"] > born + 20 and (listed["complete"] or born > listed["oldest"]):
                continue                    # a side chat
        if listed and listed["ids"].get(ent["id"]):
            titles.setdefault(ent["id"], listed["ids"][ent["id"]])
        out.append(Session("perplexity", ent["id"], _one_line(titles.get(ent["id"]) or ent["title"]),
                           ent["cwd"], st.st_mtime, ent["created"] or st.st_mtime, path))
    return out


def _transcript_perplexity(s):
    order, items = [], {}                   # an item is written again whenever it changes: the last one counts
    for d in _px_lines(s.path):
        item = d.get("item") if isinstance(d.get("item"), dict) else None
        if d.get("type") == "item" and item and item.get("id"):
            if item["id"] not in items:
                order.append(item["id"])
            items[item["id"]] = (item, d.get("detail") or [])
    for iid in order:
        item, detail = items[iid]
        kind = item.get("kind")
        if kind == "user_message":
            yield "user", str(item.get("text") or "")
        elif kind == "answer_markdown":
            yield "assistant", str(item.get("markdown") or "")
        elif kind == "step":
            what = " ".join(str(x.get("text") or "") for x in detail if isinstance(x, dict))
            yield "assistant", "[tool %s: %s]" % (item.get("tool_name") or "?",
                                                  _short(what or item.get("title") or "", 300))


# ---------------------------------------------------------------- Copilot 365 (copilot-tui)
#
# Only chats held on this computer are listed: copilot-tui writes one file per chat to
# <state>/chats/<conversationId>.jsonl. The chats saved in the Microsoft account are not read.
#   {"type": "chat", "conversationId": "...", "title": "...", "created": "2026-12-19T10:00:00Z", ...}
#   {"type": "message", "role": "user" | "assistant", "text": "...", "time": "..."}
#   {"type": "title", "title": "..."}              (optional, the last one wins)

def _m365_lines(path):
    with open(path, errors="replace") as f:
        for line in f:
            try:
                d = json.loads(line)
            except Exception:
                continue
            if isinstance(d, dict):
                yield d


def _m365_parse(path):
    sid = os.path.basename(path)[:-6]
    title = first = ""
    created, turns = 0.0, 0
    for d in _m365_lines(path):
        t = d.get("type")
        if t == "chat":
            sid = str(d.get("conversationId") or sid)
            title = d.get("title") or title
            created = _iso(d.get("created"))
        elif t == "title":
            title = d.get("title") or title
        elif t == "message" and str(d.get("text") or "").strip():
            turns += 1
            if not first and d.get("role") == "user":
                first = d["text"]
    return {"id": sid, "title": _one_line(title or first), "created": created, "empty": not turns}


def load_m365():
    out = []
    for path, st, ent in _cached("m365-cache.json", glob.glob(os.path.join(m365_dir(), "chats", "*.jsonl")),
                                 _m365_parse):
        if not ent["empty"]:                # nothing was asked yet
            out.append(Session("m365", ent["id"], ent["title"] or "(untitled)", "", st.st_mtime,
                               ent["created"] or st.st_mtime, path))
    return out


def _transcript_m365(s):
    for d in _m365_lines(s.path):
        if d.get("type") == "message":
            yield ("user" if d.get("role") == "user" else "assistant"), str(d.get("text") or "")


# ---------------------------------------------------------------- transcript / handoff

def _short(x, limit):
    x = x if isinstance(x, str) else json.dumps(x, ensure_ascii=False)
    x = x.strip()
    return x if len(x) <= limit else x[:limit] + " …[cut]"


def _content_text(c):
    """Text of a message whose content is a string or a list of typed blocks."""
    if isinstance(c, str):
        return c
    out = []
    for x in c if isinstance(c, list) else []:
        if not isinstance(x, dict):
            continue
        t = x.get("type")
        if t in ("text", "input_text", "output_text"):
            out.append(x.get("text", ""))
        elif t in ("tool_use", "tool-call"):
            out.append("[tool %s: %s]" % (x.get("name") or x.get("toolName", "?"),
                                          _short(x.get("input") or x.get("args") or "", 300)))
        elif t in ("tool_result", "tool-result"):
            out.append("[result: %s]" % _short(_content_text(x.get("content") or x.get("result") or ""), 400))
    return "\n".join(o for o in out if o)


def _transcript_claude(s):
    for line in open(s.path, errors="replace"):
        try:
            d = json.loads(line)
        except Exception:
            continue
        if d.get("type") not in ("user", "assistant") or d.get("isMeta") or d.get("isSidechain"):
            continue
        text = _content_text((d.get("message") or {}).get("content"))
        if d["type"] == "user":
            text = _claude_user_text(text)  # drops slash-command and reminder wrappers
        yield d["type"], text


def _transcript_opencode(s):
    con = _ro(os.path.join(opencode_dir(), "opencode.db"))
    try:
        if "session_message" in _tables(con):       # opencode 2
            rows = con.execute("select id, type, data from session_message where session_id=? "
                               "order by seq", (s.id,)).fetchall()
            for mid, typ, data in rows:
                if typ not in ("user", "assistant"):
                    continue
                d = json.loads(data)
                out = [d.get("text") or ""] if typ == "user" else []
                for (pdata,) in con.execute("select data from session_part where message_id=? "
                                            "order by ordinal", (mid,)):
                    p = json.loads(pdata)
                    if p.get("type") == "text":
                        out.append(p.get("text", ""))
                    elif p.get("type") == "tool":
                        st = p.get("state") or {}
                        res = st.get("content") or st.get("output") or st.get("error") or ""
                        out.append("[tool %s: %s]\n[result: %s]" % (
                            p.get("name") or p.get("tool") or "?", _short(st.get("input") or "", 300),
                            _short(_content_text(res) if isinstance(res, list) else res, 400)))
                yield typ, "\n".join(o for o in out if o)
            if rows:
                return                              # older sessions are still in the old tables
        parts = {}
        for mid, data in con.execute("select message_id, data from part where session_id=? "
                                     "order by time_created, id", (s.id,)):
            parts.setdefault(mid, []).append(json.loads(data))
        for mid, data in con.execute("select id, data from message where session_id=? "
                                     "order by time_created, id", (s.id,)):
            out = []
            for p in parts.get(mid, []):
                if p.get("type") == "text" and not p.get("synthetic"):
                    out.append(p.get("text", ""))
                elif p.get("type") == "tool":
                    st = p.get("state") or {}
                    out.append("[tool %s: %s]\n[result: %s]" % (
                        p.get("tool", "?"), _short(st.get("input") or "", 300), _short(st.get("output") or "", 400)))
            yield json.loads(data).get("role", "assistant"), "\n".join(o for o in out if o)
    finally:
        con.close()


def _transcript_copilot(s):
    for line in open(os.path.join(s.path, "events.jsonl"), errors="replace"):
        try:
            d = json.loads(line)
        except Exception:
            continue
        t, data = str(d.get("type", "")), d.get("data") or {}
        role = "user" if t.startswith("user.message") else "assistant" if t.startswith("assistant.message") else ""
        if role and isinstance(data, dict):
            yield role, _content_text(data.get("content") or data.get("text") or "")


def _transcript_cursor(s):
    con = _ro(os.path.join(s.path, "store.db"))
    try:
        for (data,) in con.execute("select data from blobs order by rowid"):
            try:
                d = json.loads(bytes(data).decode() if not isinstance(data, str) else data)
            except Exception:
                continue                    # binary tree nodes
            if isinstance(d, dict) and d.get("role") in ("user", "assistant"):
                yield d["role"], _content_text(d.get("content"))
    finally:
        con.close()


def _transcript_codex(s):
    for line in open(s.path, errors="replace"):
        try:
            d = json.loads(line)
        except Exception:
            continue
        # one response item per line; before 0.30 without the {"type", "payload"} envelope
        p = d.get("payload") if d.get("type") == "response_item" else None if "payload" in d else d
        if not isinstance(p, dict):
            continue
        t = p.get("type")
        if t == "message" and p.get("role") in ("user", "assistant"):
            text = _content_text(p.get("content"))
            if p["role"] == "assistant" or not _codex_wrapper(text):
                yield p["role"], text
        elif t in ("function_call", "custom_tool_call", "local_shell_call"):
            yield "assistant", "[tool %s: %s]" % (
                p.get("name") or "shell", _short(p.get("arguments") or p.get("input") or p.get("action") or "", 300))
        elif t in ("function_call_output", "custom_tool_call_output"):
            out = p.get("output") or ""
            yield "assistant", "[result: %s]" % _short(_content_text(out) if isinstance(out, list) else out, 400)


def transcript(s):
    """[(role, text)] of a session: what was said, with tool calls reduced to one line each."""
    fn = {"claude": _transcript_claude, "opencode": _transcript_opencode,
          "copilot": _transcript_copilot, "cursor": _transcript_cursor,
          "codex": _transcript_codex, "m365": _transcript_m365,
          "perplexity": _transcript_perplexity}[s.agent]
    out = []
    for role, text in fn(s):
        text = text.strip()
        if not text:
            continue
        if out and out[-1][0] == role:
            out[-1] = (role, out[-1][1] + "\n" + text)
        else:
            out.append((role, text))
    return out


HANDOFF_MAX = 200_000        # characters; longer histories keep the beginning and the end


def write_handoff(s, cwd):
    """Save the session's conversation as markdown in <cwd>/.agentdeck/ for another agent to read.

    Returns (path relative to cwd, number of turns). The folder ignores itself in git."""
    turns = transcript(s)
    if not turns:
        raise ValueError("the session has no readable conversation")
    body = "".join("## %s\n\n%s\n\n" % ("User" if r == "user" else "Assistant", t) for r, t in turns)
    if len(body) > HANDOFF_MAX:
        head = HANDOFF_MAX // 10
        body = (body[:head] + "\n\n…[%d characters of the middle left out]…\n\n" % (len(body) - HANDOFF_MAX)
                + body[-(HANDOFF_MAX - head):])
    d = os.path.join(cwd, ".agentdeck")
    os.makedirs(d, exist_ok=True)
    ignore = os.path.join(d, ".gitignore")
    if not os.path.exists(ignore):
        with open(ignore, "w") as f:
            f.write("*\n")
    name = "handoff-%s-%s.md" % (s.agent, s.id[-8:])
    with open(os.path.join(d, name), "w", encoding="utf-8") as f:
        f.write("# %s\n\nConversation so far, from %s (session %s) in %s.\n"
                "Tool calls are shortened to one line; their full output is not included.\n\n%s"
                % (s.title, AGENTS[s.agent]["name"], s.id, cwd, body))
    return os.path.join(".agentdeck", name), len(turns)


def handoff_prompt(s, rel):
    return ("This session continues work that was started in %s. The conversation so far is saved in "
            "the file %s in the current folder. Read that file completely first. Then reply with a short "
            "summary of where the work stands and wait for my next instruction; do not change anything yet."
            % (AGENTS[s.agent]["name"], rel))


# ---------------------------------------------------------------- all / delete

def load_all():
    """All sessions plus a dict of per-agent error strings."""
    sessions, errors = [], {}
    for agent, fn in (("claude", load_claude), ("opencode", load_opencode), ("copilot", load_copilot),
                      ("codex", load_codex), ("perplexity", load_perplexity), ("m365", load_m365)):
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
            msg = _one_line(r.stderr or r.stdout or "delete failed", 120)
            # "Session not found": it is gone already, which is what was asked for
            return sid, "" if r.returncode == 0 or "not found" in msg.lower() else msg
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
        if "id" not in cols.get("session", ()) or "aggregate_id" not in cols.get("event_sequence", ()) \
                or "session_v2" in cols:              # opencode 2: its service owns the data, ask it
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
            return True, "already gone"         # removed by someone else since the list was read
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
