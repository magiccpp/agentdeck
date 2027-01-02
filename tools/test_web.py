#!/usr/bin/env python3
"""Tests of the web server against a deck of its own (own tmux socket, own home folder).

    tools/test_web.py            run the tests
    tools/test_web.py --serve    leave the deck running and print its address (for test_web_phone.js)
"""
import http.client
import json
import os
import re
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOME = tempfile.mkdtemp(prefix="adeck-web-")
SOCK, PORT = "adweb%d" % os.getpid(), 20000 + os.getpid() % 20000
for k in [k for k in os.environ if k.startswith(("XDG_", "AGENTDECK", "CLAUDE", "CODEX", "TMUX"))]:
    del os.environ[k]
os.environ.update(HOME=HOME, AGENTDECK_SOCKET=SOCK, SHELL="/bin/bash", LANG="C.UTF-8", PATH=HOME + "/bin:" + os.environ["PATH"])
sys.path.insert(0, ROOT)
from agentdeck import tmuxctl as t      # noqa: E402  (after the environment is set)
from agentdeck import web               # noqa: E402
from agentdeck.sidebar import Sidebar   # noqa: E402

failed = 0


def check(what, ok, more=""):
    global failed
    failed += not ok
    print("%s %s%s" % ("ok  " if ok else "FAIL", what, "" if ok else "   " + str(more)))


def until(fn, secs=8):
    end = time.time() + secs
    while time.time() < end:
        got = fn()
        if got:
            return got
        time.sleep(0.1)
    return fn()


def http_(method, path, body=None, cookie="", kind="application/json"):
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=10)
    c.request(method, path, None if body is None else json.dumps(body), dict(
        {"Cookie": cookie} if cookie else {}, **({"Content-Type": kind} if body is not None else {})))
    r = c.getresponse()
    data = r.read()
    c.close()
    return r.status, (json.loads(data) if "json" in (r.getheader("Content-Type") or "") else data), r


class Stream:
    """Reads a window as the page does, and applies the changes it is sent."""

    def __init__(self, pane, cookie, share=""):
        self.c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=10)
        self.c.request("GET", "/api/stream?" + ("share=" + share if share else "pane=" + pane.replace("%", "%25")), headers={"Cookie": cookie})
        self.r, self.rows, self.meta, self.last = self.c.getresponse(), [], {}, ""

    def next(self):
        kind = self.r.readline().decode().strip()[7:]
        data = json.loads(self.r.readline()[6:])
        self.r.readline()
        self.last = kind
        if kind == "message":
            self.meta = data["meta"]
            if "add" in data:
                if data.get("reset"):
                    self.rows = []
                self.rows[data["at"]:data["at"] + data["cut"]] = data["add"]
        return kind

    def text(self):
        return "\n".join("".join(r[0] for r in row) for row in self.rows)

    def until(self, fn, secs=8):
        end = time.time() + secs
        while time.time() < end and not fn(self):
            self.next()
        return fn(self)

    def close(self):
        self.r.close()
        self.c.close()


def fixtures():
    """Two sessions, and a claude that is a shell script."""
    proj = os.path.join(HOME, "proj")
    os.makedirs(HOME + "/bin")
    os.makedirs(proj)
    with open(HOME + "/bin/claude", "w") as f:
        f.write("#!/bin/bash\necho \"fake claude $*\" | cut -c1-60\nexec cat\n")
    os.chmod(HOME + "/bin/claude", 0o755)
    d = HOME + "/.claude/projects/-proj"
    os.makedirs(d)
    for i, title in enumerate(("Fix the login bug", "Database migration"), 1):
        with open("%s/00000000-0000-4000-8000-00000000000%d.jsonl" % (d, i), "w") as f:
            f.write(json.dumps({"type": "user", "cwd": proj, "timestamp": "2026-12-18T08:00:00Z",
                                "message": {"role": "user", "content": title}}) + "\n")


def agentdeck(*args):
    return subprocess.run([sys.executable, ROOT + "/bin/agentdeck"] + list(args), capture_output=True, text=True)


def units():
    rows, st = web.parse_line("a\x1b[1;38;5;208mb\x1b[0m\x1b[48;2;1;2;3mc\x1b[39;49m漢──\x0eqx\x0f", web.PLAIN)
    check("colours, wide characters, line drawing", rows == [
        ["a"], ["b", 0, 208, None, 1], ["c", 0, None, "#010203"], ["漢", 2], ["──", 2], ["─", 1], ["│", 1]], rows)
    check("a style carries over to the next line", web.parse_line("x", web.parse_line("\x1b[31m", web.PLAIN)[1])[0]
          == [["x", 0, 1]])
    check("links and their addresses are left out",
          web.parse_line("\x1b]8;;http://a\x1b\\hi\x1b]8;;\x1b\\", web.PLAIN)[0] == [["hi"]])
    check("private addresses only", [web.allowed(a) for a in (
        "127.0.0.1", "192.168.1.5", "10.0.0.2", "100.101.102.103", "8.8.8.8", "x")] == [True] * 4 + [False] * 2)
    check("QR code size", [len(web.qr_matrix(b"x" * n) or "") for n in (17, 53, 106, 107)] == [21, 29, 37, 0])
    with open(HOME + "/bin/tailscale", "w") as f:
        f.write("""#!/bin/sh\necho '{"Web":{"pc.tail1.ts.net:443":{"Handlers":{"/":{"Proxy":"http://127.0.0.1:8765"}}}}}'\n""")
    os.chmod(HOME + "/bin/tailscale", 0o755)
    check("tailscale serve is noticed", [web.tailscale_url(p) for p in ("8765", "9000")] == ["https://pc.tail1.ts.net", ""])
    os.remove(HOME + "/bin/tailscale")
    check("bad addresses are refused", all(web.start(a) for a in ("99999", "a b", "x:y")))


def https(addr, path="/", trust=True, **more):
    """GET over https, trusting the deck's own authority only: (status, headers, body)."""
    ctx = ssl.create_default_context(cafile=HOME + "/.config/agentdeck/web-tls/ca.crt")
    if not trust:
        ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
    c = http.client.HTTPSConnection(addr, PORT, timeout=10, context=ctx)
    c.request("GET", path, **more)
    r = c.getresponse()
    data = r.read()
    c.close()
    return r.status, r, data


def tls(ck):
    d = HOME + "/.config/agentdeck/web-tls/"
    check("https, trusted once the certificate is", https("127.0.0.1")[0] == 200 and https("localhost")[0] == 200)
    check("signed in over https too", https("127.0.0.1", "/api/state", headers={"Cookie": ck})[0] == 200
          and https("127.0.0.1", "/api/state")[0] == 401)
    check("the private keys are private", [os.stat(d + n).st_mode & 0o77 for n in ("", "ca.key", "server.key")] == [0] * 3)
    crt = lambda: open(d + "server.crt").read()
    one = crt()
    web.webtls.ensure(web.addresses())
    check("the certificate is kept", crt() == one)
    web.webtls.ensure(["10.1.2.3", "8.8.8.8"])
    names = subprocess.run(["openssl", "x509", "-in", d + "server.crt", "-noout", "-text"], capture_output=True, text=True).stdout
    check("and made anew for another address, never a public one", "10.1.2.3" in names and "8.8.8.8" not in names, names)
    # the authority is of no use for other sites
    with open(d + "x.cnf", "w") as f:
        f.write("[e]\nsubjectAltName=DNS:example.com\n")
    run = lambda *a: subprocess.run(["openssl"] + list(a), capture_output=True, text=True, cwd=d)
    run("req", "-new", "-key", "server.key", "-subj", "/CN=example.com", "-out", "x.csr")
    run("x509", "-req", "-in", "x.csr", "-CA", "ca.crt", "-CAkey", "ca.key", "-set_serial", "7", "-extfile", "x.cnf",
        "-extensions", "e", "-out", "x.crt")
    got = run("verify", "-CAfile", "ca.crt", "x.crt")
    check("the authority cannot vouch for a public site", got.returncode != 0 and "permitted subtree" in got.stdout + got.stderr, got)
    check("while its own server passes", run("verify", "-CAfile", "ca.crt", "server.crt").returncode == 0)
    run("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-subj", "/CN=x", "-addext", "subjectAltName=DNS:deck.example.com",
        "-keyout", "own.key", "-out", "own.crt")
    check("the user's own certificate is used, under its name",
          web.webtls.ensure([]) == (d + "own.crt", d + "own.key") and web.webtls.own_name() == "deck.example.com")
    class srv:
        tls = None
    web.renew(srv, "0.0.0.0")
    was = srv.tls
    def fails():
        try:
            web.renew(srv, "0.0.0.0")
        except OSError as e:
            return str(e)
        return "no error"
    run("genpkey", "-algorithm", "EC", "-pkeyopt", "ec_paramgen_curve:P-256", "-out", "other.key")
    run("rsa", "-aes256", "-passout", "pass:secret", "-in", "own.key", "-out", "locked.key")
    os.rename(d + "own.key", d + "k")
    why = [fails()]
    for bad in ("other.key", "locked.key"):
        shutil.copy(d + bad, d + "own.key")
        why.append(fails())
    check("a key that is missing, another's or locked is told, and the old pair stays", was and srv.tls is was and [
        w in y for w, y in zip(("there is no " + d + "own.key", "does not belong", "passphrase"), why)] == [True] * 3, why)
    run("req", "-x509", "-key", "k", "-subj", "/CN=x", "-addext", "subjectAltName=DNS:*.example.com", "-out", "own.crt")
    check("a wildcard: this computer's name in it", web.webtls.own_name() == web.webtls.host_name() + ".example.com", web.webtls.own_name())
    until(lambda: http_("GET", "/cert")[0] == 404)
    check("nothing to install then", [http_("GET", p)[0] for p in ("/cert", "/ca.crt")] == [404, 404])
    os.remove(d + "own.crt"), os.remove(d + "own.key")

    # another device: this computer seen through its network address
    addr = next((a for a in web.addresses() if not web.local(a)), "")
    if not addr:
        return print("     no network address here: plain http from another device not tested")
    def plain(method, path, **more):
        c = http.client.HTTPConnection(addr, PORT, timeout=10)
        c.request(method, path, **more)
        r = c.getresponse()
        r.read()
        c.close()
        return r
    r = plain("GET", "/")
    check("plain http from elsewhere is sent to https", (r.status, r.getheader("Location")) == (302, "https://%s:%d/" % (addr, PORT)), r.status)
    r = [plain("GET", "/api/state", headers={"Cookie": ck}).status, plain("GET", "/app.js").status,
         plain("POST", "/api/login", body="{}", headers={"Content-Type": "application/json"}).status]
    check("and gets nothing else there", r == [302, 302, 403], r)
    check("but the certificate", [plain("GET", p).status for p in ("/cert", "/ca.crt")] == [200, 200])
    check("https at that address", https(addr, trust=False)[0] == 200)
    s = socket.create_connection((addr, PORT))          # a connection that says nothing holds nobody up
    check("a silent connection does no harm", https(addr, trust=False)[0] == 200)
    s.close()


def sharing(ck, key, pane, home, screen):
    """A link made in the left panel: what it shows, and that it opens nothing else."""
    keys = lambda *a: t.tmux("send-keys", "-t", home, *a)
    cmd = lambda text: (keys(":"), keys("-l", text), keys("Enter"))
    link = lambda: (re.search(r"#s=([\w-]{22})$", t.tmux("show-buffer")) or [0, ""])[1]
    border = lambda: t.tmux("display-message", "-p", "-t", pane, "#{@adeck_shared}")
    keys("/"), keys("-l", "login"), keys("Enter"), keys("S")
    check("S asks what others may do", until(lambda: "w=watch" in screen()), screen())
    keys("w")
    check("w: a link to watch", until(lambda: "Share, to watch only" in screen() and link()), screen())
    tok = link()
    check("the link is shown, not the key", web.token() not in screen() and "Fix the login bug" in " ".join(screen().split()), screen())
    f = HOME + "/.config/agentdeck/web-shares.json"
    check("the file of links is private", os.stat(f).st_mode & 0o777 == 0o600)
    keys("q")
    check("the panel marks it", until(lambda: "⇆" in screen()), screen())
    check("so does the window's title line", until(lambda: border() == "shared"), border())

    check("a wrong link is refused", http_("POST", "/api/login", {"share": "x" * 22})[0] == 401)
    st, d, r = http_("POST", "/api/login", {"share": tok})
    gc, sid = (r.getheader("Set-Cookie") or "").split(";")[0], d.get("share", "")
    check("the link lets a guest in", st == 200 and sid and tok not in sid and "HttpOnly" in r.getheader("Set-Cookie"), d)
    got = http_("GET", "/api/shared?share=" + sid, cookie=gc)[1]
    check("who is told the title and no more", got == {"open": True, "label": "claude: Fix the login bug", "write": False, "ca": True}, got)
    s = Stream("", gc, sid)
    check("and sees the window", s.until(lambda s: "fake claude --resume" in s.text()), s.text())
    check("the desk sees that somebody watches", until(lambda: border() == "shared, 1 watching"), border())
    other = next(p.id for p in t.panes() if p.id != pane)
    gets = ["state", "sessions", "stream?pane=" + pane.replace("%", "%25"), "stream?pane=" + home.replace("%", "%25"),
            "state?share=" + sid, "sessions?share=" + sid]
    got = [http_("GET", "/api/" + g, cookie=gc)[0] for g in gets]
    check("a guest gets no list and no other window", got == [401] * 4 + [404] * 2, got)
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=10)     # the share's stream ignores a pane
    c.request("GET", "/api/stream?share=%s&pane=%s" % (sid, other.replace("%", "%25")), headers={"Cookie": gc})
    c.sock.settimeout(5)
    r = c.getresponse()
    first = r.fp.read1(65536)
    check("not by asking for it beside the link either", b"fake claude" in first, first[:200])
    c.close()
    body = {"pane": pane, "share": sid, "items": [{"text": "intruder"}], "key": key, "agent": "shell", "cwd": "~", "on": True,
            "cols": 40, "rows": 40}
    n = len(t.panes())
    got = [http_("POST", "/api/" + p + q, body, gc)[0] for p in ("type", "open", "new", "fit", "hide", "show", "close")
           for q in ("", "?share=" + sid)]
    check("a guest cannot type, open, start, size, hide or close", got == [401] * 14 and len(t.panes()) == n
          and "intruder" not in s.text(), got)
    forged = [http_("GET", "/api/shared?share=" + i, cookie=c)[0] for i, c in (
        (sid, ""), (sid, "agentdeck-%s=%s" % (sid, "x" * 22)), ("0" * 12, gc), ("", gc), (sid, "agentdeck=" + tok))]
    check("nor in without the link", forged == [401] * 5, forged)
    check("nor is the link the key", http_("POST", "/api/login", {"token": tok})[0] == 401
          and http_("GET", "/api/state", cookie="agentdeck=" + tok)[0] == 401)
    check("the key's own browsers go on", http_("GET", "/api/state", cookie=ck)[0] == 200)

    # another session in the same window: the guest must not see it, nor what was there before it
    d = http_("GET", "/api/sessions?q=migration", cookie=ck)[1]["sessions"][0]
    t.run_in_slot(pane, [HOME + "/bin/claude", "SECOND"], HOME + "/proj", d["key"], "claude: " + d["title"], focus=False)
    check("another session takes the window: the guest is out", s.until(lambda s: s.last == "gone") and "SECOND" not in s.text(), s.text())
    got = http_("GET", "/api/shared?share=" + sid, cookie=gc)[1]
    check("and told that his is not open", got == {"open": False, "label": "claude: Fix the login bug", "write": False, "ca": True}, got)
    check("there is nothing to stream", http_("GET", "/api/stream?share=" + sid, cookie=gc)[0] == 404)
    s.close()
    t.run_in_slot(pane, [HOME + "/bin/claude", "--resume", key.split(":")[1]], HOME + "/proj", key, "claude: Fix the login bug", focus=False)
    s = Stream("", gc, sid)
    check("it is back: the same link works, without the other's text", s.until(lambda s: "--resume" in s.text()) and "SECOND" not in s.text(), s.text())

    until(lambda: "login_" not in screen())
    cmd("share")
    check("shared twice, one link", until(lambda: "Share, to watch only" in screen()) and link() == tok)
    keys("x")
    check("x takes it back: the guest is out at once", s.until(lambda s: s.last == "out", 4), s.last)
    check("for good", http_("GET", "/api/shared?share=" + sid, cookie=gc)[0] == 401
          and http_("POST", "/api/login", {"share": tok})[0] == 401)
    check("the marks are gone", until(lambda: "⇆" not in screen() and border() == ""), screen())
    s.close()
    cmd("share %d" % next(p.slot for p in t.panes() if p.id == pane))
    check("shared anew, by window: a new link", until(lambda: "Share, to watch only" in screen()) and link() not in ("", tok), link())
    keys("q")
    watch_only = link()
    until(lambda: "Share, to" not in screen())

    # the other kind: who has that link may type, in this window
    cmd("share write %d" % next(p.slot for p in t.panes() if p.id == pane))
    check("a link to type with is another one", until(lambda: "Share, for typing" in screen() and link() != watch_only), screen())
    st, d, r = http_("POST", "/api/login", {"share": link()})
    wc, wid = (r.getheader("Set-Cookie") or "").split(";")[0], d["share"]
    check("its guest is told", http_("GET", "/api/shared?share=" + wid, cookie=wc)[1]["write"] is True)
    keys("q")
    s = Stream("", wc, wid)
    typed = lambda text, q="?share=" + wid, c=wc, **more: http_("POST", "/api/type" + q, dict(
        {"items": [{"text": text}, {"key": "Enter"}]}, **more), c)[0]
    check("and can type", typed("from a friend") == 200 and s.until(lambda s: s.text().count("from a friend") == 2), s.text())
    check("the desk sees that", until(lambda: border() == "shared for typing, 1 watching" and "✎" in screen()), border())
    check("naming another window types in the shared one all the same", typed("elsewhere", pane=home) == 200
          and s.until(lambda s: "elsewhere" in s.text()) and "elsewhere" not in screen())
    body.update(share=wid)
    got = [http_("POST", "/api/" + p + q, body, wc)[0] for p in ("open", "new", "fit", "hide", "show", "close")
           for q in ("", "?share=" + wid)] + [http_("GET", "/api/" + g, cookie=wc)[0] for g in gets[:4]] + [typed("x", "")]
    check("but nothing else", got == [401] * 17 and len(t.panes()) == n, got)
    st, d, r = http_("POST", "/api/login", {"share": watch_only})
    oc = (r.getheader("Set-Cookie") or "").split(";")[0]
    check("the link to watch still only watches", typed("intruder", "?share=" + d["share"], oc) == 401 and typed("intruder", c=oc) == 401)
    t.run_in_slot(pane, [HOME + "/bin/claude", "SECOND"], HOME + "/proj", "claude:other", "claude: other", focus=False)
    check("no typing into the session that takes the window", typed("intruder") == 409
          and "intruder" not in t.tmux("capture-pane", "-p", "-t", pane))
    try:
        web.type_into(pane, [{"text": "intruder"}], key)
        late = "typed"
    except web.Refused:
        late = ""
    check("not even in the same moment", not late)
    t.run_in_slot(pane, [HOME + "/bin/claude", "--resume", key.split(":")[1]], HOME + "/proj", key, "claude: Fix the login bug", focus=False)
    s.close()
    check("two links", len(web.shares.load()) == 2)
    web.shares.remove(key, True)
    check("taken back one by one", typed("intruder") == 401 and [x["token"] for x in web.shares.load()] == [watch_only])
    cmd("unshare all")
    check(":unshare all", until(lambda: "taken back" in screen()) and web.shares.load() == [], screen())
    # a session without a window gets one, and is not closed for being idle
    migr = http_("GET", "/api/sessions?q=migration", cookie=ck)[1]["sessions"][0]["key"]
    window = lambda: next((p for p in t.panes() if p.key == migr), None)
    was = next(p for p in t.panes() if p.active and p.window == p.main_window).id
    keys("/"), keys("C-u"), keys("-l", "migration"), keys("Enter"), keys("S"), keys("w")
    check("sharing a session that is not open opens it", until(lambda: "Share, to watch only" in screen() and window()), screen())
    check("and the focus stays", next(p for p in t.panes() if p.active and p.window == p.main_window).id == was)
    keys("q")
    bar = Sidebar.__new__(Sidebar)
    bar.state, bar.note = {"autoclose": 0.0001}, lambda *a: None
    def idle():
        for _ in range(3):
            bar.watched, bar.panes = 0, [p for p in [window()] if p]
            bar.watch_idle()
            time.sleep(0.1)
        return not window()
    check("a shared one is not closed for being idle", not idle())
    st, d, r = http_("POST", "/api/login", {"share": web.shares.token(migr)})
    gc, sid = (r.getheader("Set-Cookie") or "").split(";")[0], d["share"]
    t.close_slot(window().id)
    got = [http_("GET", "/api/shared?share=" + sid, cookie=gc)[1]["open"] for _ in range(3)]
    check("closed at the desk, it stays closed while a page waits", got == [False] * 3 and not window(), got)
    got = [http_("POST", "/api/login", {"share": "x" * 22})[0], http_("GET", "/api/stream?share=" + sid, cookie=gc)[0]]
    check("nor does a wrong link open it", got == [401, 404] and not window(), got)
    st, d = http_("POST", "/api/login", {"share": web.shares.token(migr)})[:2]
    check("opening the link opens it", d == {"share": sid, "can": True} and window(), d)
    check("the desk's focus stays", next(p for p in t.panes() if p.active and p.window == p.main_window).id == was)
    http_("POST", "/api/login", {"share": web.shares.token(migr)})
    check("once", sum(p.key == migr for p in t.panes()) == 1)
    d = http_("POST", "/api/login", {"share": web.shares.add("shell:1", "shell")})[1]
    check("a shell that is gone cannot be opened again", d["can"] is False, d)
    web.shares.remove()
    check("another is", idle())
    keys("/"), keys("C-u"), keys("-l", "login"), keys("Enter")
    web.shares.add("new:claude:1", "x")
    web.shares.rename("new:claude:1", "claude:abc")
    check("a new session keeps its link when it gets its name", web.shares.token("claude:abc") and not web.shares.token("new:claude:1"))
    web.shares.remove()
    keys("Escape")

    # a new key
    s = Stream(pane, ck)
    s.until(lambda s: s.text())
    old = web.token()
    cmd("web newkey")
    check("a new key puts every browser out, also one that watches", s.until(lambda s: s.last == "out", 4)
          and http_("GET", "/api/state", cookie=ck)[0] == 401 and http_("POST", "/api/login", {"token": old})[0] == 401)
    s.close()
    check("and is shown", until(lambda: web.token() != old and "Key:" + web.token() in "".join(screen().split())), screen())
    st, _d, r = http_("POST", "/api/login", {"token": web.token()})
    os.rename(HOME + "/.config/agentdeck/web-token", HOME + "/key")
    got = [http_("GET", "/api/state", cookie="agentdeck=" + web.pass_for(""))[0], http_("POST", "/api/login", {"token": ""})[0]]
    os.rename(HOME + "/key", HOME + "/.config/agentdeck/web-token")
    check("no key file: nobody gets in", got == [401, 401], got)
    return r.getheader("Set-Cookie").split(";")[0]


def tests():
    units()
    out = agentdeck("--web", str(PORT), "--no-attach", "--size", "200x50")
    check("agentdeck --web prints the address", "https://" in out.stdout and "#t=" in out.stdout
          and "SHA-256" in out.stdout, out)
    tok = re.search(r"#t=([\w-]+)", out.stdout).group(1)
    check("the token file is private", os.stat(HOME + "/.config/agentdeck/web-token").st_mode & 0o777 == 0o600)
    screen = lambda: t.tmux("capture-pane", "-p", "-t", t.sidebar().id)
    check("the left panel shows it too", until(lambda: "#t=" in screen() and (
        "█" in screen() or int(t.tmux("display-message", "-p", "-t", t.sidebar().id, "#{pane_width}")) < 38)), screen())
    check("the page itself is open", http_("GET", "/")[0] == 200)
    check("nothing else is", [http_("GET", "/api/" + p)[0] for p in ("state", "sessions", "stream?pane=%250")]
          + [http_("POST", "/api/type", {})[0]] == [401] * 4)
    check("no files beside the page's own", http_("GET", "/../web.py")[0] == 404)
    check("a wrong token is refused", http_("POST", "/api/login", {"token": "nö"})[0] == 401)
    check("a form of another site is refused", http_("POST", "/api/login", {"token": tok}, kind="text/plain")[0] == 400)
    st, _d, r = http_("POST", "/api/login", {"token": tok})
    ck = (r.getheader("Set-Cookie") or "").split(";")[0]
    check("the token signs in", st == 200 and tok not in ck and "HttpOnly" in r.getheader("Set-Cookie"))
    check("then the address is no longer shown", until(lambda: "Windows" in screen() and "#t=" not in screen()), screen())
    api = lambda path, body=None: http_("GET" if body is None else "POST", "/api/" + path, body, ck)

    tls(ck)

    d = api("sessions?q=login")[1]
    check("sessions, searched", d["total"] == 1 and d["sessions"][0]["title"] == "Fix the login bug", d)
    key = d["sessions"][0]["key"]
    home = t.sidebar().id
    t.tmux("select-pane", "-t", home)
    st, d = api("open", {"key": key})[:2]
    pane = d.get("pane", "")
    check("open a session", st == 200 and [p.key for p in t.panes() if p.id == pane] == [key], d)
    d = api("sessions")[1]["sessions"]
    check("a session with a window is listed first", [s["key"] == key for s in d] == [True, False], d)
    check("and alone among the active ones", [s["key"] for s in api("sessions?agent=open")[1]["sessions"]] == [key])
    check("the desk keeps its focus", next(p for p in t.panes() if p.active and p.window == p.main_window).id == home)
    check("open it again: the same window", api("open", {"key": key})[1]["pane"] == pane)
    check("an unknown session is refused", api("open", {"key": "claude:nope"})[0] == 409)

    ck = sharing(ck, key, pane, home, screen)

    s = Stream(pane, ck)
    check("its screen arrives", s.until(lambda s: "fake claude --resume" in s.text()), s.text())
    api("type", {"pane": pane, "items": [{"text": "héllo; $(x) \\; 'q' 漢"}, {"key": "Enter"}]})
    check("text arrives as typed", s.until(lambda s: s.text().count("héllo; $(x) \\; 'q' 漢") == 2), s.text())
    api("type", {"pane": pane, "items": [{"text": "one\ntwo"}, {"key": "Enter"}]})
    check("several lines", s.until(lambda s: s.text().count("one") == 2 and s.text().count("two") == 2), s.text())
    check("an odd key is refused", api("type", {"pane": pane, "items": [{"key": "Enter; kill-server"}]})[0] == 200
          and t.panes() != [])
    check("a window that is not there", api("type", {"pane": "%999", "items": []})[0] == 409)

    before = next(p for p in t.panes() if p.id == pane)
    size = lambda: t.tmux("display-message", "-p", "-t", pane, "#{pane_width}x#{pane_height}")
    on_deck = lambda: size() != "47x40" and not next(p for p in t.panes() if p.id == pane).hidden
    st, d = api("new", {"agent": "shell", "cwd": "~/proj"})[:2]
    sh = d["pane"]
    check("a shell", until(lambda: "shell:" in next(p.key for p in t.panes() if p.id == sh)))
    was = size()
    check("fit to a phone", api("fit", {"pane": pane, "on": True, "cols": 47, "rows": 40})[0] == 200 and size() == "47x40", size())
    check("the desk shows it as remote", until(lambda: "(remote)" in screen()), screen())
    check("the page is told", s.until(lambda s: s.meta["fit"] and s.meta["cols"] == 47))
    api("fit", {"pane": pane, "on": False})
    now = next(p for p in t.panes() if p.id == pane)
    check("and back: same place, same size", (now.slot, now.window, size()) == (before.slot, before.window, was), (now, size(), was))
    api("fit", {"pane": pane, "on": True, "cols": 47, "rows": 40})
    t.focus(next(p.slot for p in t.panes() if p.id == pane))
    check("Alt-N at the desk takes it back", s.until(lambda s: not s.meta["fit"]) and on_deck(), size())
    api("fit", {"pane": pane, "on": True, "cols": 47, "rows": 40})
    s.close()
    check("nobody looks: it goes back by itself", until(on_deck, web.LAPSE + 15), size())

    for _ in range(3):
        d = api("new", {"agent": "shell", "cwd": "~"})[1]
    w = api("state")[1]["windows"]
    check("a fifth window runs hidden", len(w) == 5 and [x["id"] for x in w if x["where"] == "hidden"] == [d["pane"]], w)
    s = Stream(sh, ck)
    api("type", {"pane": sh, "items": [{"text": "seq 1 3000"}, {"key": "Enter"}]})
    check("a lot of output", s.until(lambda s: re.search(r"\n2999\n3000\n", s.text() + "\n")), s.text()[-200:])
    api("close", {"pane": sh})
    check("closing a window is told", s.until(lambda s: s.last == "gone" or not s.meta["open"]))
    s.close()

    # Alt-h, as the key binding calls it
    ctl = lambda *a: subprocess.run([sys.executable, "-m", "agentdeck.ctl"] + list(a), env=dict(os.environ, PYTHONPATH=ROOT))
    t.tmux("select-pane", "-t", pane)
    t.tmux("select-pane", "-t", home)
    ctl("hide", home)
    check("Alt-h in the left panel hides the window that had the focus", next(p for p in t.panes() if p.id == pane).hidden)

    pid = t.tmux("list-panes", "-t", "=web:", "-F", "#{pane_pid}")
    check("a second start keeps the server", agentdeck("--web", "--no-attach").returncode == 0
          and pid == t.tmux("list-panes", "-t", "=web:", "-F", "#{pane_pid}"))
    agentdeck("--web", "off", "--no-attach")
    try:
        http_("GET", "/")
        gone = False
    except OSError:
        gone = True
    check("--web off, and the deck is still there", gone and web.running() == "" and len(t.panes()) > 3)


try:
    fixtures()
    if "--serve" in sys.argv:
        subprocess.run([sys.executable, ROOT + "/bin/agentdeck", "--web", str(PORT), "--no-attach"], stdout=subprocess.DEVNULL)
        print(json.dumps({"url": web.urls()[0], "ca": web.webtls.ca_file(), "socket": SOCK, "home": HOME}), flush=True)
        sys.stdin.read()                    # until whoever started this closes the pipe
    else:
        tests()
        print("%d failed" % failed)
finally:
    t.tmux("kill-server")
    shutil.rmtree(HOME, ignore_errors=True)
sys.exit(failed > 0)
