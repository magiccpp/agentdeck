"""The deck in a browser: a small web server, made for a phone.

It runs in a tmux session of its own ("web") on the deck's server, so it lives as long as the
deck does, and it is no tmux client: it reads single panes (capture-pane) and types into them
(send-keys). Nothing on the deck's own screen changes its size, layout or focus because a browser
looks at it - except a window that is asked to take the browser's size, see tmuxctl.fit_slot.

Whoever gets in can run commands as you, so everything but the empty page wants the key, the token of
~/.config/agentdeck/web-token, and only private addresses are answered at all. The link of a shared
session (shares.py) lets its reader watch that session, or type in it too, and do nothing else. Other devices get
https (webtls.py makes the certificate); plain http on the same port only sends them there. From
this computer itself plain http is served too: for a browser here, ssh and `tailscale serve`.
"""
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import signal
import socket
import ssl
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from . import shares
from . import sources as src
from . import tmuxctl as t
from . import watch
from . import webtls
from .sidebar import clip, code_stamp, new_code, short_path, width

PORT = 8765
SESSION = "web"
UI = os.path.join(os.path.dirname(os.path.abspath(__file__)), "webui")
FILES = {"/": ("index.html", "text/html; charset=utf-8"),
         "/app.js": ("app.js", "text/javascript; charset=utf-8"),
         "/style.css": ("style.css", "text/css; charset=utf-8"),
         "/icon.svg": ("icon.svg", "image/svg+xml"),
         "/cert": ("cert.html", "text/html; charset=utf-8"),
         "/manifest.json": ("manifest.json", "application/manifest+json")}
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; "
       "manifest-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
HISTORY = 1000          # lines of scrollback a browser gets when it opens a window
LAPSE = 20              # seconds without a viewer after which a fitted window goes back to the deck
MAX_BODY = 1 << 20
MAX_STREAMS = 32        # for those with the key, and as many again for those with a link


# ---------------------------------------------------------------- start, stop, address

def token(make=True):
    path = os.path.join(src.config_dir(), "web-token")
    try:
        with open(path) as f:
            tok = f.read().strip()
        if len(tok) >= 16:
            return tok
    except OSError:
        pass
    return new_token() if make else ""


def new_token():
    """A new key: the old one and every browser signed in with it are out at once."""
    path = os.path.join(src.config_dir(), "web-token")
    tok = secrets.token_urlsafe(16)
    tmp = "%s.%d" % (path, os.getpid())
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        f.write(tok + "\n")
    os.replace(tmp, path)
    return tok


def running():
    """'host:port' the server listens on, or ''."""
    if t.tmux("list-panes", "-t", "=%s:" % SESSION, "-F", "#{pane_id}"):
        return t.tmux("show-option", "-gqv", "@adeck_web")
    return ""


def start(spec=""):
    """Start the server ([host:]port; default: every interface, port 8765). Returns an error or ''."""
    m = re.match(r"(?:([^\s:]+):)?(\d{1,5})?$", spec.strip())
    if not m or int(m.group(2) or PORT) > 65535:
        return "not a [host:]port: " + spec
    now = running()
    if now and not spec.strip():
        return ""
    addr = "%s:%d" % (m.group(1) or "0.0.0.0", int(m.group(2) or PORT))
    if now == addr:
        return ""
    stop()
    token()
    t.tmux("set-option", "-gu", "@adeck_web_error")
    t.tmux("new-session", "-d", "-s", SESSION, "-c", src.HOME, t.pycmd("agentdeck.web", *addr.rsplit(":", 1)))
    for _ in range(100):
        time.sleep(0.05)
        if running():
            return ""
        err = t.tmux("show-option", "-gqv", "@adeck_web_error")
        if err:
            return "web server: " + err
    return "the web server did not start"


def stop():
    for p in t.panes():
        if p.remote:
            t.unfit_slot(p.id)
        if p.shared:
            t.tmux("set-option", "-p", "-u", "-t", p.id, "@adeck_shared")
    t.tmux("kill-session", "-t", "=" + SESSION)
    t.tmux("set-option", "-gu", "@adeck_web")


def local(host):
    return host == "localhost" or host.startswith("127.")


def fingerprint():
    """Of the certificate a phone may install; '' if there is none to install: the server is for this
    computer only, or has the user's own certificate."""
    try:
        return "" if local(running()) or webtls.own() else webtls.fingerprint()
    except (OSError, ValueError):
        return ""


def addresses():
    """This computer's IPv4 addresses, the one that leads out of it first."""
    out = []
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))              # sends nothing: only asks for the route
            out.append(s.getsockname()[0])
    except OSError:
        pass
    try:
        more = subprocess.run(["hostname", "-I"], capture_output=True, text=True, timeout=2).stdout.split()
    except (OSError, subprocess.SubprocessError):
        more = []
    out += [a for a in more if a not in out and ":" not in a and not a.startswith("172.17.")]
    return out or ["127.0.0.1"]


def tailscale_url(port):
    """The https address under which `tailscale serve` passes this port on, or ''. Only looked up,
    never set up: that is the user's own network."""
    try:
        r = subprocess.run(["tailscale", "serve", "status", "--json"], capture_output=True, text=True, timeout=3)
        for site, conf in (json.loads(r.stdout).get("Web") or {}).items():
            to = ((conf.get("Handlers") or {}).get("/") or {}).get("Proxy") or ""
            if re.match(r"https?://(127\.0\.0\.1|localhost):%s/?$" % port, to):
                return "https://" + re.sub(r":443$", "", site)
    except (OSError, ValueError, AttributeError, subprocess.SubprocessError):
        pass
    return ""


def urls(share=""):
    """Addresses to open, best first; the token is behind the #, which browsers never send or log.
    With the token of a shared session: the addresses to watch that one."""
    at = running()
    if not at:
        return []
    host, port = at.rsplit(":", 1)
    base = [os.environ["AGENTDECK_WEB_URL"].rstrip("/")] if os.environ.get("AGENTDECK_WEB_URL") else []
    base += [u for u in [tailscale_url(port)] if u and u not in base]
    name = "" if local(host) else webtls.own_name()     # an own certificate is good for its name only
    base += ["%s://%s:%s" % ("http" if local(a) else "https", a, port)
             for a in ([name] if name else addresses()[:3] if host == "0.0.0.0" else [host])]
    return ["%s/#%s" % (b, "s=" + share if share else "t=" + token()) for b in base]


# ---------------------------------------------------------------- QR code

def qr_matrix(data):
    """Rows of 0/1 for up to 106 bytes (versions 1-5, error correction L), or None if too long."""
    n = len(data)
    v, nd, ne = next((c for c in ((1, 19, 7), (2, 34, 10), (3, 55, 15), (4, 80, 20), (5, 108, 26))
                      if n + 2 <= c[1]), (0, 0, 0))
    if not v:
        return None
    # byte mode (4 bits), length (8 bits), the data, end mark (4 bits); then padding
    num = int.from_bytes(bytes([n]) + data, "big") << 4 | 4 << (8 * n + 12)
    words = list(num.to_bytes(n + 2, "big"))
    words += [(0xEC, 0x11)[i % 2] for i in range(nd - len(words))]
    exp, x = [], 1
    for _ in range(255):
        exp.append(x)
        x = x << 1 ^ (0x11D if x & 0x80 else 0)
    log = {e: i for i, e in enumerate(exp)}
    mul = lambda a, b: exp[(log[a] + log[b]) % 255] if a and b else 0
    gen = [1]
    for i in range(ne):
        gen = [a ^ mul(b, exp[i]) for a, b in zip(gen + [0], [0] + gen)]
    rem = words + [0] * ne
    for i in range(nd):
        f = rem[i]
        for j, g in enumerate(gen):
            rem[i + j] ^= mul(g, f)
    bits = [w >> b & 1 for w in words + rem[nd:] for b in range(7, -1, -1)] + [0] * 7

    size = 17 + 4 * v
    base = [[None] * size for _ in range(size)]
    for r0, c0 in ((0, 0), (0, size - 7), (size - 7, 0)):               # the three corners
        for r in range(max(0, r0 - 1), min(size, r0 + 8)):
            for c in range(max(0, c0 - 1), min(size, c0 + 8)):
                d = max(abs(r - r0 - 3), abs(c - c0 - 3))
                base[r][c] = int(d in (0, 1, 3))
    for i in range(8, size - 8):
        base[6][i] = base[i][6] = 1 - i % 2
    if v > 1:
        for r in range(size - 9, size - 4):
            for c in range(size - 9, size - 4):
                base[r][c] = int(max(abs(r - size + 7), abs(c - size + 7)) != 1)
    spots = [(8, c) for c in (0, 1, 2, 3, 4, 5, 7, 8)] + [(r, 8) for r in (7, 5, 4, 3, 2, 1, 0)]
    other = [(size - 1 - i, 8) for i in range(7)] + [(8, size - 8 + i) for i in range(8)]
    for r, c in spots + other + [(size - 8, 8)]:
        base[r][c] = 1
    free, col, up = [], size - 1, True
    while col > 0:
        col -= col == 6
        for r in (range(size - 1, -1, -1) if up else range(size)):
            free += [(r, c) for c in (col, col - 1) if base[r][c] is None]
        col, up = col - 2, not up
    masks = (lambda r, c: (r + c) % 2, lambda r, c: r % 2, lambda r, c: c % 3, lambda r, c: (r + c) % 3,
             lambda r, c: (r // 2 + c // 3) % 2, lambda r, c: r * c % 2 + r * c % 3,
             lambda r, c: (r * c % 2 + r * c % 3) % 2, lambda r, c: ((r + c) % 2 + r * c % 3) % 2)
    best = None
    for k, mask in enumerate(masks):
        m = [row[:] for row in base]
        for (r, c), b in zip(free, bits):
            m[r][c] = b ^ (mask(r, c) == 0)
        fmt = f = 1 << 3 | k                                            # level L, mask k
        for _ in range(10):
            f = f << 1 ^ (0x537 if f & 0x200 else 0)
        fmt = (fmt << 10 | f) ^ 0x5412
        for i in range(15):
            for r, c in (spots[i], other[i]):
                m[r][c] = fmt >> (14 - i) & 1
        lines = ["".join(map(str, l)) for l in m + [list(l) for l in zip(*m)]]
        bad = sum(len(g.group()) - 2 for l in lines for g in re.finditer("0{5,}|1{5,}", l))
        bad += sum(40 for l in lines for _ in re.finditer("(?=10111010000|00001011101)", l))
        bad += sum(3 for r in range(size - 1) for c in range(size - 1)
                   if m[r][c] == m[r][c + 1] == m[r + 1][c] == m[r + 1][c + 1])
        if best is None or bad < best[0]:
            best = (bad, m)
    return best[1]


def qr_text(text):
    """The code in half blocks (two rows a line), to be drawn dark on light; [] if text is too long."""
    m = qr_matrix(text.encode())
    if not m:
        return []
    w = len(m) + 4
    m = [[0] * w] * 2 + [[0, 0] + row + [0, 0] for row in m] + [[0] * w] * 3
    return ["".join(" ▄▀█"[a * 2 + b] for a, b in zip(m[i], m[i + 1])) for i in range(0, w, 2)]


def qr_ansi(text):
    return ["\033[38;5;16;48;5;231m%s\033[0m" % l for l in qr_text(text)]


# ---------------------------------------------------------------- what a pane shows

_ESC = re.compile(r"\x1b\[([0-9;:]*)m|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b\[[0-9;:?]*[A-Za-z]|\x1b[()].|([\x0e\x0f])")
_ACS = dict(zip("`afgjklmnopqrstuvwxyz{|}~", "◆▒°±┘┐┌└┼⎺⎻─⎼⎽├┤┴┬│≤≥π≠£·"))
_FLAGS = {1: 1, 2: 2, 3: 4, 4: 8, 7: 16, 9: 32}                  # bold dim italic underline reverse strike
_UNSET = {22: 1 | 2, 23: 4, 24: 8, 27: 16, 29: 32}
PLAIN = (None, None, 0, False)


def _sgr(params, st):
    """The style (foreground, background, flags, line drawing) after one SGR sequence."""
    fg, bg, fl, acs = st
    ps = []
    for part in params.split(";"):                                   # 4:3 is one parameter with a detail
        sub = [int(x) if x else 0 for x in part.split(":")]
        ps += [0 if sub[0] == 4 and sub[1:2] == [0] else sub[0]] if sub[0] not in (38, 48, 58) else \
            sub if len(sub) != 6 else sub[:2] + sub[3:]              # 38:2:<colour space>:r:g:b
    i = 0
    while i < len(ps):
        p = ps[i]
        if p == 0:
            fg, bg, fl = None, None, 0
        elif p in _FLAGS:
            fl |= _FLAGS[p]
        elif p in _UNSET:
            fl &= ~_UNSET[p]
        elif p in (38, 48, 58):
            col = None
            if ps[i + 1:i + 2] == [5] and i + 2 < len(ps):
                col, i = ps[i + 2] & 255, i + 2
            elif ps[i + 1:i + 2] == [2] and i + 4 < len(ps):
                col, i = "#%02x%02x%02x" % tuple(x & 255 for x in ps[i + 2:i + 5]), i + 4
            if p == 38:
                fg = col
            elif p == 48:
                bg = col
        elif 30 <= p <= 37 or 90 <= p <= 97:
            fg = p - 30 if p < 90 else p - 82
        elif 40 <= p <= 47 or 100 <= p <= 107:
            bg = p - 40 if p < 100 else p - 92
        elif p == 39:
            fg = None
        elif p == 49:
            bg = None
        i += 1
    return fg, bg, fl, acs


def parse_line(line, st):
    """(runs, style at the end of the line). A run is [text, cells, foreground, background, flags],
    without the empty end; cells is 0 for plain ASCII. The others are kept apart because a
    browser's font may draw them wider or narrower than the terminal does."""
    runs, pos = [], 0

    def add(text):
        if st[3]:
            text = "".join(_ACS.get(c, c) for c in text)
        for part in re.findall(r"[\x20-\x7e]+|[^\x20-\x7e]+", text):
            # not ASCII: equal neighbours stay together, e.g. a border line
            groups = [part] if part[0] <= "\x7e" else [m.group() for m in re.finditer(r"(.)\1*", part, re.S)]
            for g in groups:
                run = [g, 0 if " " <= g[0] <= "\x7e" else width(g)] + list(st[:3])
                while run and run[-1] in (None, 0):
                    run.pop()
                runs.append(run)

    for m in _ESC.finditer(line):
        add(line[pos:m.start()])
        pos = m.end()
        if m.group(1) is not None:
            st = _sgr(m.group(1), st)
        elif m.group(2):
            st = st[:3] + (m.group(2) == "\x0e",)
    add(line[pos:])
    return runs, st


_META = ("pane_id", "history_size", "pane_width", "pane_height", "cursor_x", "cursor_y", "cursor_flag",
         "alternate_on", "mouse_any_flag", "mouse_sgr_flag", "@adeck_slot", "@adeck_hidden", "@adeck_remote",
         "@adeck_role", "@adeck_key", "@adeck_label")


def capture(pane_id, back):
    """(meta dict, lines) with `back` lines of scrollback before the screen; None if the pane is gone."""
    r = subprocess.run(["tmux", "-L", t.SOCK, "display-message", "-p", "-t", pane_id,
                        "\t".join("#{%s}" % m for m in _META), ";",
                        "capture-pane", "-e", "-p", "-S", "-%d" % back if back else "0", "-t", pane_id],
                       capture_output=True)
    lines = r.stdout.decode("utf-8", "replace").split("\n")
    meta = dict(zip(_META, lines[0].split("\t")))
    if r.returncode or meta.get("pane_id") != pane_id:
        return None
    return meta, lines[1:-1]


class View:
    """What one browser has of one pane, and what it needs to have to catch up. With a key: as long as
    the pane belongs to that session, for somebody who has its link."""

    def __init__(self, pane_id, key="", write=True):
        self.key, self.write = key, write
        self.pane, self.lines, self.start, self.meta, self.cache = pane_id, None, 0, None, {}

    def look(self):
        """The next message for the browser, None if nothing changed, False if the pane is gone."""
        back = 0 if self.lines is None else self.back
        for _ in range(3):
            got = capture(self.pane, back)
            if not got or self.key and got[0]["@adeck_key"] != self.key:
                return False
            hist = int(got[0]["history_size"])
            # scrollback only grows, until tmux drops the oldest or the program clears it
            if self.lines is None or hist < self.start or hist - self.start > 3 * HISTORY:
                self.start, self.lines = max(0, hist - HISTORY), None
            want = hist - self.start
            if back == want:
                break
            back = want
        self.back = back
        m, raw = got
        cur = [back + int(m["cursor_y"]), int(m["cursor_x"]), int(m["cursor_flag"])]
        while raw and len(raw) > cur[0] + 1 and not raw[-1].strip():
            raw.pop()
        lines, st, cache = [], PLAIN, {}
        for l in raw:
            hit = self.cache.get((l, st))
            if hit is None:
                hit = parse_line(l, st)
            cache[(l, st)] = hit
            lines.append(hit[0])
            st = hit[1]
        self.cache = cache
        meta = {"cols": int(m["pane_width"]), "rows": int(m["pane_height"]), "cur": cur, "cy": int(m["cursor_y"]),
                "alt": m["alternate_on"] == "1", "mouse": m["mouse_any_flag"] == "1",
                "slot": int(m["@adeck_slot"] or 0), "hidden": m["@adeck_hidden"] == "1",
                "fit": bool(m["@adeck_remote"]) and m["@adeck_hidden"] == "1",
                "label": m["@adeck_label"] or ("Left panel" if m["@adeck_role"] else "empty"),
                "panel": m["@adeck_role"] == "sidebar", "open": bool(m["@adeck_key"] or m["@adeck_role"])}
        if self.key:
            meta.update(slot=0, hidden=False, fit=False, mouse=meta["mouse"] and self.write)
        msg = {"meta": meta}
        old = self.lines
        if old is None:
            msg.update(reset=True, at=0, cut=0, add=lines)
        elif old != lines:
            a = 0
            while a < len(old) and a < len(lines) and old[a] == lines[a]:
                a += 1
            z = 0
            while z < min(len(old), len(lines)) - a and old[-1 - z] == lines[-1 - z]:
                z += 1
            msg.update(at=a, cut=len(old) - a - z, add=lines[a:len(lines) - z])
        elif meta == self.meta:
            return None
        self.lines, self.meta = lines, meta
        return msg


# ---------------------------------------------------------------- typing

_KEY = re.compile(r"(?:[CMS]-){0,2}(?:[a-z0-9]|Up|Down|Left|Right|Home|End|PPage|NPage|Enter|Escape|Tab|BTab"
                  r"|BSpace|DC|Space|F1[0-2]|F[1-9])$")
_type_lock = threading.Lock()


def type_into(pane_id, items, key=""):
    """Text, keys and mouse events, in order, as if they were typed in that window. With a key: only
    if the window still is that session's."""
    with _type_lock:
        if key and t.tmux("display-message", "-p", "-t", pane_id, "#{@adeck_key}") != key:
            raise Refused("that window is gone")
        scrolled, mouse, sgr = (t.tmux("display-message", "-p", "-t", pane_id, "#{pane_in_mode} #{mouse_any_flag} "
                                       "#{mouse_sgr_flag}").split() + ["0"] * 3)[:3]
        if scrolled == "1":                         # somebody at the desk looks at its scrollback
            t.tmux("send-keys", "-t", pane_id, "-X", "cancel")
        pasted = False
        for it in items:
            if isinstance(it.get("text"), str) and it["text"]:
                text = re.sub(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]", "", it["text"].replace("\r\n", "\n"))
                # through a buffer, so that no character of it means something to tmux. Several lines
                # are marked as a paste (if the program asked for that), or each would be an Enter.
                buf = "agentdeck-web-%d" % os.getpid()
                subprocess.run(["tmux", "-L", t.SOCK, "load-buffer", "-b", buf, "-"], input=text.encode())
                t.tmux("paste-buffer", "-d", *(["-p"] if "\n" in text else []) + ["-b", buf, "-t", pane_id])
                pasted = len(text) > 1
            elif isinstance(it.get("key"), str) and _KEY.match(it["key"]):
                if pasted:                          # agents take an Enter that comes in one go with the
                    time.sleep(0.15)                # text for a line break in it
                    pasted = False
                t.tmux("send-keys", "-t", pane_id, it["key"])
            elif isinstance(it.get("mouse"), int) and mouse == "1":      # 64 / 65: wheel up / down, 0: click
                x, y, b = (max(0, min(999, int(it.get(k) or 0))) for k in ("x", "y", "mouse"))
                n = max(1, min(20, int(it.get("n") or 1)))
                if sgr == "1":
                    seq = "\x1b[<%d;%d;%dM" % (b, x + 1, y + 1)
                    end = seq[:-1] + "m"
                else:                               # the old way, which the left panel (curses) asks for
                    at = chr(min(x, 222) + 33) + chr(min(y, 222) + 33)
                    seq, end = "\x1b[M" + chr(32 + min(b, 95)) + at, "\x1b[M#" + at
                seq = seq * n if b >= 64 else seq + end
                t.tmux("send-keys", "-t", pane_id, "-H", *["%02x" % ord(c) for c in seq])


# ---------------------------------------------------------------- the server's own state

class Deck:
    def __init__(self):
        self.cond = threading.Condition()
        self.poked = 0.0                    # when something was typed: look again at once
        self.viewers = {}                   # pane id -> number of open streams
        self.guests = {}                    # the same, of those who watch a shared session
        self.fits = {}                      # fitted pane id -> last time somebody looked at it
        self.lapsed = set()                 # fits that ended because nobody looked: the page asks again
        self.shots = {}                     # pane id -> (fingerprint of the screen, since when)
        self.load_lock = threading.Lock()
        self.loaded, self.sessions = 0.0, []
        self.open_lock = threading.Lock()

    def poke(self):
        with self.cond:
            self.poked = time.time()
            self.cond.notify_all()

    def wait(self, secs, seen):
        """Sleep, but not past the next poke."""
        with self.cond:
            if self.poked <= seen:
                self.cond.wait(secs)
            return self.poked

    def watch_shared(self, pane_id, step):
        with self.cond:
            if step > 0 and sum(self.guests.values()) >= MAX_STREAMS:
                return False
            self.guests[pane_id] = self.guests.get(pane_id, 0) + step
            if not self.guests[pane_id]:
                del self.guests[pane_id]
            return True

    def tend_shares(self):
        """Say on the title line of a window that it is shared, and how many look at it."""
        keys = {}
        for s in shares.load():
            keys[s["key"]] = keys.get(s["key"]) or bool(s.get("write"))
        for p in t.panes():
            n = self.guests.get(p.id, 0)
            want = ""
            if p.slot and p.key in keys:
                want = "shared" + " for typing" * keys[p.key] + (", %d watching" % n if n else "")
            if p.shared != want:
                t.tmux("set-option", "-p", *([] if want else ["-u"]) + ["-t", p.id, "@adeck_shared"]
                       + ([want] if want else []))

    def watch(self, pane_id, step):
        with self.cond:
            n = self.viewers.get(pane_id, 0) + step
            if step > 0 and sum(self.viewers.values()) >= MAX_STREAMS:
                return False
            self.viewers[pane_id] = n
            if not n:
                del self.viewers[pane_id]
            if pane_id in self.fits:
                self.fits[pane_id] = time.time()
            return True

    def fit(self, pane_id, cols, rows):
        with self.open_lock:
            self.lapsed.discard(pane_id)
            if t.fit_slot(pane_id, cols, rows):
                self.fits[pane_id] = time.time()
                return True
            return False

    def unfit(self, pane_id):
        with self.open_lock:
            self.fits.pop(pane_id, None)
            self.lapsed.discard(pane_id)
            t.unfit_slot(pane_id)

    def tend_fits(self):
        """Give windows back that nobody looks at; forget the ones the deck took back itself."""
        with self.open_lock:
            now = time.time()
            fitted = {p.id for p in t.panes() if p.remote}
            for pid in fitted:
                if self.viewers.get(pid):
                    self.fits[pid] = now
                elif now - self.fits.setdefault(pid, now) > LAPSE:
                    del self.fits[pid]
                    self.lapsed.add(pid)
                    t.unfit_slot(pid)
            for pid in set(self.fits) - fitted:
                del self.fits[pid]

    def state(self):
        now, out = time.time(), []
        ps = t.panes()
        for p in sorted(ps, key=lambda p: p.slot):
            if p.slot and p.key:
                shot = watch.screen(p.id)
                if self.shots.get(p.id, ("",))[0] != shot:
                    self.shots[p.id] = (shot, now if p.id in self.shots else 0)
                bits = p.key.split(":")
                out.append({"id": p.id, "slot": p.slot, "label": p.label, "agent": bits[bits[0] == "new"],
                            "key": p.key, "cwd": short_path(p.cwd), "where": "remote" if p.remote else "hidden"
                            if p.window != p.main_window else "", "shared": p.shared, "quiet": int(now - self.shots[p.id][1])
                            if self.shots[p.id][1] else -1})
        self.shots = {k: v for k, v in self.shots.items() if k in {p.id for p in ps}}
        sb = t.sidebar(ps)
        return {"windows": out, "panel": sb.id if sb and not t.side_hidden() else "", "ca": not webtls.own(),
                "agents": [{"id": a, "name": src.AGENTS[a]["name"], "chat": bool(src.AGENTS[a].get("chat"))}
                           for a in src.ORDER if src.find_bin(a)], "host": socket.gethostname()}

    def history(self):
        """Every session, with the names, stars and folders of the left panel (read, never written:
        the panel keeps them in memory and would write over it)."""
        with self.load_lock:
            if time.time() - self.loaded > 5:
                self.sessions = src.load_all()[0]
                try:
                    with open(os.environ.get("AGENTDECK_STATE")
                              or os.path.join(src.config_dir(), "state.json")) as f:
                        st = json.load(f)
                except Exception:
                    st = {}
                titles, stars = st.get("titles", {}), set(st.get("starred", []))
                self.folder = {k: n for n, ks in st.get("folders", {}).items() for k in ks}
                for s in self.sessions:
                    s.title = titles.get(s.key, s.title)
                self.stars = stars
                self.sessions.sort(key=lambda s: (s.key not in stars, -s.updated))
                self.loaded = time.time()
            return self.sessions

    def find(self, q="", agent="", most=200):
        """Sessions for the page, the ones that have a window first; agent "open": only those."""
        q = q.lower()
        every = self.history()
        running = {p.key for p in t.panes() if p.slot and p.key}
        hits = [s for s in every if (not agent or s.agent == agent or agent == "open" and s.key in running)
                and (not q or q in s.title.lower() or q in s.cwd.lower())]
        hits.sort(key=lambda s: s.key not in running)
        cwds = []
        for s in sorted(every, key=lambda s: -s.updated):
            if s.cwd and s.cwd not in cwds and len(cwds) < 30:
                cwds.append(s.cwd)
        return {"total": len(hits), "folders": [short_path(c) for c in cwds],
                "sessions": [{"key": s.key, "agent": s.agent, "title": s.title, "cwd": short_path(s.cwd),
                              "updated": s.updated, "star": s.key in self.stars,
                              "folder": self.folder.get(s.key, "")} for s in hits[:most]]}

    def resume(self, key):
        with self.open_lock:
            p = next((p for p in t.panes() if p.key == key), None)
            if p:
                return p.id
            s = next((s for s in self.history() if s.key == key), None)
            if not s:
                raise Refused("no such session")
            argv = src.command(s.agent, s.id, path=s.path)
            if not argv:
                raise Refused("%s is not installed there" % src.AGENTS[s.agent]["name"])
            cwd = s.cwd or src.HOME
            if not os.path.isdir(cwd):
                raise Refused("folder is gone: " + short_path(cwd))
            return t.open_quietly(argv, cwd, s.key, "%s: %s" % (s.agent, clip(s.title, 60)))

    def new(self, agent, cwd):
        cwd = os.path.abspath(os.path.expanduser(cwd.strip() or "~"))
        if not os.path.isdir(cwd):
            raise Refused("no such folder: " + short_path(cwd))
        ms = int(time.time() * 1000)
        with self.open_lock:
            if agent == "shell":
                return t.open_quietly([os.environ.get("SHELL") or "/bin/bash"], cwd, "shell:%d" % ms,
                                      "shell: " + short_path(cwd))
            argv = src.command(agent) if agent in src.AGENTS else None
            if not argv:
                raise Refused("that agent is not installed there")
            # the left panel sees such a key and ties the window to its session once there is one
            return t.open_quietly(argv, cwd, "new:%s:%d" % (agent, ms), "%s: new in %s" % (agent, short_path(cwd)))


class Refused(Exception):
    pass


# ---------------------------------------------------------------- HTTP

def allowed(addr):
    """Private networks, this computer, and 100.64/10 (Tailscale). The page opens a shell: it is not
    for the open internet, not even with a token (see the README for ways in from outside)."""
    try:
        ip = ipaddress.ip_address(addr)
    except ValueError:
        return False
    return ip.is_private or ip.is_loopback or ip in ipaddress.ip_network("100.64.0.0/10")


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 32
    tls = None                              # the SSLContext, unless the server is for this computer only

    def finish_request(self, request, client_address):
        """In the connection's own thread. Both protocols come in on one port: TLS starts with a 22."""
        request.settimeout(Handler.timeout)
        if self.tls and request.recv(1, socket.MSG_PEEK) == b"\x16":
            with self.tls.wrap_socket(request, server_side=True) as sock:
                self.RequestHandlerClass(sock, client_address, self)
        else:
            self.RequestHandlerClass(request, client_address, self)

    def verify_request(self, request, client_address):
        return allowed(client_address[0])

    def handle_error(self, request, client_address):
        pass                                # a phone that went away is nothing to report


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version, sys_version = "agentdeck", ""
    timeout = 30

    def log_message(self, *a):
        pass

    def answer(self, code, body=b"", kind="application/json", **headers):
        if not isinstance(body, bytes):
            body = json.dumps(body).encode()
        self.send_response(code)
        for k, v in dict({"Content-Type": kind, "Content-Length": str(len(body)), "Cache-Control": "no-store",
                          "Content-Security-Policy": CSP, "X-Content-Type-Options": "nosniff",
                          "Referrer-Policy": "no-referrer"}, **headers).items():
            self.send_header(k.replace("_", "-"), v)
        self.end_headers()
        self.wfile.write(body)

    def elsewhere(self):
        """Plain http from another device: it gets the certificate and the way to https, no more."""
        if isinstance(self.connection, ssl.SSLSocket) or ipaddress.ip_address(self.client_address[0]).is_loopback:
            return False
        host = self.headers.get("Host") or ""
        self.close_connection = True
        if not self.server.tls or self.command != "GET" or not re.match(r"[\w.-]+(:\d+)?$", host):
            self.answer(403, {"error": "https only"}, Connection="close")
        elif self.path in ("/cert", "/ca.crt", "/style.css"):
            return False
        else:
            self.answer(302, b"", "text/plain", Location="https://%s/" % host, Connection="close")
        return True

    def cookie(self, name):
        for part in (self.headers.get("Cookie") or "").split(";"):
            k, _eq, v = part.strip().partition("=")
            if k == name:
                return v
        return ""

    def set_cookie(self, name, value):
        return {"Set_Cookie": "%s=%s; Path=/; Max-Age=31536000; HttpOnly; SameSite=Strict%s" % (
            name, value, "; Secure" if isinstance(self.connection, ssl.SSLSocket) else "")}

    def signed_in(self):
        """With the key as it is now: the file is read every time."""
        key = token(make=False)
        return bool(key) and hmac.compare_digest(self.cookie("agentdeck").encode(), pass_for(key).encode())

    def shared(self, ident):
        """The shared session of that name, if this browser has come by its link and it still holds."""
        s = shares.find(self.cookie("agentdeck-" + ident)) if re.match(r"[0-9a-f]{12}$", ident) else None
        return s if s and shares.ident(s["token"]) == ident else None

    def do_GET(self):
        if self.elsewhere():
            return
        url = urlsplit(self.path)
        if url.path in ("/cert", "/ca.crt") and webtls.own():       # nothing of ours to install
            return self.answer(404, {"error": "not found"})
        if url.path == "/ca.crt" and self.server.tls:
            with open(webtls.ca_file(), "rb") as f:
                return self.answer(200, f.read(), "application/x-x509-ca-cert",
                                   Content_Disposition='attachment; filename="agentdeck-ca.crt"')
        if url.path in FILES:
            name, kind = FILES[url.path]
            with open(os.path.join(UI, name), "rb") as f:
                return self.answer(200, f.read(), kind)
        if not url.path.startswith("/api/"):
            return self.answer(404, {"error": "not found"})
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        deck = self.server.deck
        if "share" in q:                    # only these two: whoever has just a link gets no further
            s = self.shared(q["share"])
            if not s:
                return self.answer(401, {"error": "this link does not work any more"})
            p = next((p for p in t.panes() if p.slot and p.key == s["key"]), None)
            if url.path == "/api/shared":
                return self.answer(200, {"open": bool(p), "label": p.label if p else s["label"],
                                         "write": bool(s.get("write"))})
            if url.path == "/api/stream":
                return self.stream(p.id if p else "", s["token"])
            return self.answer(404, {"error": "not found"})
        if not self.signed_in():
            return self.answer(401, {"error": "sign in"})
        if url.path == "/api/state":
            return self.answer(200, deck.state())
        if url.path == "/api/sessions":
            return self.answer(200, deck.find(q.get("q", ""), q.get("agent", "")))
        if url.path == "/api/stream":
            return self.stream(q.get("pane", ""))
        self.answer(404, {"error": "not found"})

    def do_POST(self):
        if self.elsewhere():
            return
        # a page of another site cannot send this type without asking first, and is never told yes
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = -1
        url = urlsplit(self.path)
        login, q, s = url.path == "/api/login", parse_qs(url.query), None
        if "share" in q:                    # a link to type with is good for that, in its own window
            s = self.shared(q["share"][0])
            may = bool(s and s.get("write") and url.path == "/api/type")
        else:
            may = login or self.signed_in()
        if not may or not 0 <= n <= (1000 if login else MAX_BODY) or (self.headers.get("Content-Type") or "").split(
                ";")[0].strip() != "application/json":
            self.close_connection = True    # the body was not read: nothing after it can be understood
            return self.answer(400 if may else 401, {"error": "bad request" if may else "sign in"}, Connection="close")
        try:
            d = json.loads(self.rfile.read(n) or b"{}")
            if not isinstance(d, dict):
                raise ValueError
        except ValueError:
            return self.answer(400, {"error": "bad request"})
        if login and "share" in d:
            s = shares.find(str(d["share"]))
            if not s:                       # (slow for who guesses)
                time.sleep(1)
                return self.answer(401, {"error": "this link does not work any more"})
            ident, can = shares.ident(s["token"]), True
            try:                            # opening the page opens the session; that it still looks for
                self.server.deck.resume(s["key"])       # a window later does not: it may be closed for a reason
            except Refused:
                can = False                 # (why is not for a guest to know: it may name a folder)
            return self.answer(200, {"share": ident, "can": can}, **self.set_cookie("agentdeck-" + ident, s["token"]))
        if login:
            key = token(make=False)
            if not key or not hmac.compare_digest(str(d.get("token", "")).strip().encode(), key.encode()):
                time.sleep(1)
                return self.answer(401, {"error": "wrong key"})
            t.tmux("set-option", "-g", "@adeck_web_show", "0")
            return self.answer(200, {}, **self.set_cookie("agentdeck", pass_for(key)))
        try:
            if s:
                p = next((p for p in t.panes() if p.slot and p.key == s["key"]), None)
                if not p:
                    raise Refused("that window is gone")
                type_into(p.id, d["items"], s["key"])
                self.answer(200, {})
            else:
                self.answer(200, self.act(url.path, d) or {})
        except Refused as e:
            self.answer(409, {"error": str(e)})
        except (KeyError, TypeError, ValueError, AttributeError):
            self.answer(400, {"error": "bad request"})
        self.server.deck.poke()

    def act(self, path, d):
        deck = self.server.deck
        if path == "/api/open":
            return {"pane": deck.resume(str(d["key"]))}
        if path == "/api/new":
            return {"pane": deck.new(str(d["agent"]), str(d.get("cwd") or ""))}
        p = next((p for p in t.panes() if p.id == d.get("pane") and (p.slot or p.role)), None)
        if not p:
            raise Refused("that window is gone")
        if path == "/api/type":
            type_into(p.id, d["items"])
        elif p.role or not p.key:
            raise Refused("not possible with this window")
        elif path == "/api/fit":
            if d.get("on"):
                if not deck.fit(p.id, max(20, min(400, int(d["cols"]))), max(5, min(200, int(d["rows"])))):
                    raise Refused("the window cannot be fitted")
            else:
                deck.unfit(p.id)
        elif path == "/api/hide":
            deck.unfit(p.id)
            t.hide_slot(p.id)
        elif path == "/api/show":
            deck.unfit(p.id)
            t.show_slot(p.id)
        elif path == "/api/close":
            t.close_slot(p.id)
        else:
            raise Refused("not found")

    def stream(self, pane_id, share=""):
        """Server-sent events: what the pane shows, then what changes of it. With the token of a shared
        session: as long as it is shared, and the pane is its window."""
        deck = self.server.deck
        s = (shares.find(share) or {"key": "-"}) if share else {"key": "", "write": True}
        watch_ = deck.watch_shared if share else deck.watch
        if not re.match(r"%\d+$", pane_id) or not any(p.id == pane_id for p in t.panes()):
            return self.answer(404, {"error": "that window is gone"})
        if not watch_(pane_id, 1):
            return self.answer(503, {"error": "too many viewers"})
        self.close_connection = True
        try:
            if hasattr(socket, "TCP_USER_TIMEOUT"):     # a phone that is locked says no goodbye
                self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_USER_TIMEOUT, 20000)
            self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            self.send_response(200)
            for k, v in (("Content-Type", "text/event-stream"), ("Cache-Control", "no-store"),
                         ("X-Accel-Buffering", "no"), ("Connection", "close")):
                self.send_header(k, v)
            self.end_headers()
            view, moved, said, seen = View(pane_id, s["key"], bool(s.get("write"))), time.time(), 0.0, deck.poked
            while True:
                if not (shares.find(share) if share else self.signed_in()):
                    self.event({}, "out")       # the link was taken back, or there is a new key
                    return
                msg = view.look()
                now = time.time()
                if msg is False:
                    self.event({}, "gone")
                    return
                if msg:
                    if msg.get("reset"):
                        msg["lapsed"] = pane_id in deck.lapsed
                    self.event(msg)
                    moved = said = now
                elif now - said > 8:
                    self.event({}, "ping")
                    said = now
                # quick right after a key, steady while things move, slow when nothing does
                seen = deck.wait(0.04 if now - deck.poked < 1 else 0.15 if now - moved < 3 else 0.5, seen)
        except OSError:
            pass
        finally:
            watch_(pane_id, -1)

    def event(self, data, kind="message"):
        self.wfile.write(("event: %s\ndata: %s\n\n" % (kind, json.dumps(data, separators=(",", ":")))).encode())
        self.wfile.flush()


def pass_for(key):
    """What the cookie holds instead of the key itself."""
    return hmac.new(key.encode(), b"agentdeck web cookie", hashlib.sha256).hexdigest()


def renew(srv, host):
    """A certificate for the addresses this computer has now; new connections use it at once."""
    srv.tls.load_cert_chain(*webtls.ensure(addresses() + ([host] if re.match(r"[\d.]+$", host) else [])))


def main(host, port):
    try:
        srv = Server((host, int(port)), Handler)
        if not local(host):
            srv.tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            srv.tls.minimum_version = ssl.TLSVersion.TLSv1_2
            renew(srv, host)
    except (OSError, subprocess.SubprocessError) as e:
        t.tmux("set-option", "-g", "@adeck_web_error", "%s:%s: %s" % (host, port, e.strerror or e
                                                                     if isinstance(e, OSError) else e))
        time.sleep(1)
        return
    stamp = code_stamp()
    srv.deck = Deck()
    token()
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    t.tmux("set-option", "-g", "@adeck_web", "%s:%s" % (host, port))
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    ticks = 0
    while True:
        time.sleep(2)
        ticks += 1
        srv.deck.tend_fits()
        srv.deck.tend_shares()
        if srv.tls and ticks % 15 == 0:     # another network, or the certificate is about to run out
            try:
                renew(srv, host)
            except (OSError, subprocess.SubprocessError):
                pass
        if not t.sidebar() and not t.tmux("list-panes", "-s", "-t", "=%s:" % t.SESSION):
            return                          # the deck is gone, and with it the reason to be here
        if ticks % 3 == 0 and new_code(stamp):      # a `git pull`: the same process, the new code
            os.execv(sys.executable, [sys.executable, "-m", "agentdeck.web", host, str(port)])


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
