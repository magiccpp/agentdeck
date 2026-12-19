"""What the agents say about their own usage: limits, spending, credits.

usage(agent) -> {"bars": [(label, percent used, resets at)], "text": str, "at": time} or None.
Everything is read from what the agents keep on this computer, except Perplexity, whose CLI
is asked (in the background, rarely). Nothing here logs in anywhere or reads a credential.
"""
import glob
import json
import os
import sqlite3
import subprocess
import threading
import time

from . import sources as src

_slow = {}          # agent -> (time asked, result) for answers that cost a process or the network
_lock = threading.Lock()


def _window(minutes):
    return "5h" if minutes == 300 else "7d" if minutes == 10080 else \
        "%dd" % round(minutes / 1440) if minutes >= 1440 else "%dh" % round(minutes / 60)


def claude():
    """Written by agentdeck.statusline while a Claude Code session of the deck runs."""
    try:
        d = json.load(open(os.path.join(src.data_dir(), "usage-claude.json")))
    except Exception:
        return {"bars": [], "text": "usage shows once a session started here answers", "at": 0}
    bars = []
    for key, label in (("five_hour", "5h"), ("seven_day", "7d")):
        w = d["rate_limits"].get(key)
        if isinstance(w, dict) and w.get("used_percentage") is not None:
            reset = w.get("resets_at") or 0
            reset = src._iso(reset) if isinstance(reset, str) else float(reset)
            used = 0.0 if reset and reset < time.time() else float(w["used_percentage"])   # window is over
            bars.append((label, used, reset))
    spend = d["rate_limits"].get("spend_limit")
    text = ""
    if isinstance(spend, dict) and spend.get("limit_usd"):
        text = "$%.0f / $%.0f" % (spend.get("used_usd") or 0, spend["limit_usd"])
    return {"bars": bars, "text": text, "at": d.get("at", 0)}


def codex():
    """The newest rate_limits record of the most recent sessions (Codex writes one per turn)."""
    files = []
    for home in src.codex_dirs():
        files += glob.glob(os.path.join(home, "sessions", "*", "*", "*", "rollout-*.jsonl"))
    files.sort(key=lambda p: -os.path.getmtime(p))
    for path in files[:6]:
        try:
            with open(path, "rb") as f:
                f.seek(max(0, os.path.getsize(path) - 400_000))
                lines = f.read().decode("utf-8", "replace").split("\n")
        except OSError:
            continue
        for line in reversed(lines):
            if '"rate_limits"' not in line:
                continue
            try:
                d = json.loads(line)
                lim = (d.get("payload") or d).get("rate_limits") or {}
                at = src._iso(d.get("timestamp"), os.path.getmtime(path))
            except Exception:
                continue
            bars = []
            for key in ("primary", "secondary"):
                w = lim.get(key)
                if isinstance(w, dict) and w.get("used_percent") is not None:
                    reset = float(w.get("resets_at") or 0)
                    used = 0.0 if reset and reset < time.time() else float(w["used_percent"])
                    bars.append((_window(w.get("window_minutes") or 0), used, reset))
            cr = lim.get("credits") or {}
            text = "credits %s" % cr["balance"] if cr.get("has_credits") and not cr.get("unlimited") else ""
            if bars or text:
                return {"bars": bars, "text": text, "at": at}
    return None


def _ask_opencode():
    """The limits opencode's own Usage dialog shows (OpenCode Go: 5-hour, weekly, monthly), from
    its running service: {"data": {"go": {"rolling": {"percent", "resetsAt"}, "weekly", "monthly"}}}"""
    out = None
    try:
        exe = src.find_bin("opencode")
        r = subprocess.run([exe, "api", "GET", "/api/experimental/usage/limits"], capture_output=True,
                           text=True, timeout=30, stdin=subprocess.DEVNULL, cwd=src.HOME,
                           env=dict(os.environ, PATH=os.path.dirname(exe) + os.pathsep + os.environ.get("PATH", "")))
        go = (json.loads(r.stdout).get("data") or {}).get("go") or {}
        bars = []
        for key, label in (("rolling", "5h"), ("weekly", "7d"), ("monthly", "mo")):
            w = go.get(key)
            if isinstance(w, dict) and w.get("percent") is not None:
                bars.append((label, float(w["percent"]), float(w.get("resetsAt") or 0) / 1000.0))
        if bars:
            out = {"bars": bars, "text": "", "at": time.time(),
                   "warn": any((go.get(k) or {}).get("limited") for k in ("rolling", "weekly", "monthly"))}
    except Exception:
        pass
    with _lock:
        _slow["opencode"] = (time.time(), out)


def opencode(every=120):
    """Its plan's limits, asked from its service in the background every two minutes. Where there
    are none (an older opencode, no OpenCode Go plan): what the local database says was spent."""
    if src.find_bin("opencode"):
        with _lock:
            asked, out = _slow.get("opencode", (0, None))
            due = time.time() - asked > every
            if due:
                _slow["opencode"] = (time.time(), out)
        if due:
            threading.Thread(target=_ask_opencode, daemon=True).start()
        if out:
            return out
        if not asked:
            return None                     # first time: wait for the answer before falling back
    return _opencode_spent()


def _opencode_spent():
    """opencode knows what it spent, not what is left: the last 24 hours."""
    db = os.path.join(src.opencode_dir(), "opencode.db")
    if not os.path.exists(db):
        return None
    con = sqlite3.connect("file:%s?mode=ro" % db, uri=True, timeout=2)
    try:
        tb = "session_v2" if con.execute("select 1 from sqlite_master where name='session_v2'").fetchone() \
            else "session"
        cols = {r[1] for r in con.execute("pragma table_info(%s)" % tb)}
        if "cost" not in cols:
            return None
        cost, tok = con.execute(
            "select coalesce(sum(cost),0), coalesce(sum(tokens_input+tokens_output),0) from %s "
            "where time_updated > ?" % tb, ((time.time() - 86400) * 1000,)).fetchone()
    finally:
        con.close()
    tok = "%.1fM" % (tok / 1e6) if tok >= 1e6 else "%dk" % (tok / 1000)
    return {"bars": [], "text": "$%.2f · %s tokens in 24h" % (cost, tok), "at": time.time()}


def _ask_perplexity():
    """Plan and credit balance. The allowance of "Perplexity for Engineering" and its weekly limit
    are shown on perplexity.ai/account/usage only: the CLI has no command that returns them, and
    its `out_of_credits` is about bought credits, not about that allowance."""
    exe = src.find_bin("perplexity")
    out = None
    try:
        run = lambda *a: json.loads(subprocess.run([exe] + list(a) + ["--json"], capture_output=True, text=True,
                                                   timeout=30, stdin=subprocess.DEVNULL).stdout)
        plan = ((run("account", "status").get("capabilities") or {}).get("plan") or {}).get("tier") or "?"
        credits = (run("computer", "usage").get("balance") or {}).get("credits") or 0
        text = "%s · %s" % (plan, "%g credits" % credits if credits else "limits: only on the website")
        out = {"bars": [], "text": text, "at": time.time()}
    except Exception:
        pass
    with _lock:
        _slow["perplexity"] = (time.time(), out or (_slow.get("perplexity") or (0, None))[1])


def perplexity(every=600):
    """Asked from its CLI, which goes to Perplexity: in the background, every ten minutes."""
    if not src.find_bin("perplexity"):
        return None
    with _lock:
        asked, out = _slow.get("perplexity", (0, None))
        due = time.time() - asked > every
        if due:
            _slow["perplexity"] = (time.time(), out)
    if due:
        threading.Thread(target=_ask_perplexity, daemon=True).start()
    return out or {"bars": [], "text": "asking…", "at": 0}


def _ask_cursor():
    """`cursor-agent usage --json`: {"plan": "Free", "usedPercent": 2.0, "resetsAt": "...Z", ...}"""
    out = None
    try:
        r = subprocess.run([src.find_bin("cursor"), "usage", "--json"], capture_output=True, text=True,
                           timeout=40, stdin=subprocess.DEVNULL)
        d = json.loads(r.stdout)
        if d.get("usedPercent") is not None:
            out = {"bars": [("plan", float(d["usedPercent"]), src._iso(d.get("resetsAt")))],
                   "text": "", "plan": d.get("plan") or "", "at": time.time()}
        elif d.get("plan"):
            out = {"bars": [], "text": str(d["plan"]), "at": time.time()}
    except Exception:
        pass
    with _lock:
        _slow["cursor"] = (time.time(), out or (_slow.get("cursor") or (0, None))[1])


def cursor(every=300):
    """Asked from its CLI (which asks its service): in the background, every five minutes."""
    if not src.find_bin("cursor"):
        return None
    with _lock:
        asked, out = _slow.get("cursor", (0, None))
        due = time.time() - asked > every
        if due:
            _slow["cursor"] = (time.time(), out)
    if due:
        threading.Thread(target=_ask_cursor, daemon=True).start()
    return out          # nothing until it has answered: not signed in, or an older CLI without `usage`


READERS = {"claude": claude, "codex": codex, "opencode": opencode, "perplexity": perplexity, "cursor": cursor}


def usage(agent):
    fn = READERS.get(agent)
    try:
        return fn() if fn else None
    except Exception:
        return None
