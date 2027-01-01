"""Launcher: create the deck's tmux server if needed, then attach to it."""
import argparse
import os
import re
import shutil
import subprocess
import sys

from . import __version__
from . import tmuxctl as t

KEYS = " Alt-n next | Alt-0 sessions | Alt-1..9 window | Alt-h hide | Alt-\\ panel | Alt-s split | Alt-z zoom | Alt-q detach "


def read_dotenv(path=".env"):
    """KEY=VALUE lines of a .env file as a dict ({} if there is none).

    Handles comments, `export KEY=...`, quotes, and \\n \\t escapes in double quotes; no $VAR expansion."""
    out = {}
    try:
        lines = open(path, encoding="utf-8").read().splitlines()
    except OSError:
        return out
    for line in lines:
        line = line.strip()
        if line.startswith("export "):
            line = line[7:].lstrip()
        key, eq, val = line.partition("=")
        key = key.strip()
        if not eq or line.startswith("#") or not re.match(r"[A-Za-z_][A-Za-z0-9_]*$", key):
            continue
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
            quote, val = val[0], val[1:-1]
            if quote == '"':
                val = re.sub(r"\\(.)", lambda m: {"n": "\n", "t": "\t"}.get(m.group(1), m.group(1)), val)
        else:
            val = re.split(r"\s+#", val, 1)[0]           # trailing comment
        out[key] = val
    return out


def create(cols, rows):
    sidebar_cmd = ("while true; do %s && exit; echo; echo '[agentdeck] sidebar stopped - "
                   "press Enter to restart it'; read _; done" % t.pycmd("agentdeck.sidebar"))
    env = dict(os.environ, AGENTDECK_SOCKET=t.SOCK)
    env.pop("TMUX", None)
    subprocess.run(["tmux", "-L", t.SOCK, "-f", "/dev/null", "new-session", "-d", "-s", t.SESSION,
                    "-n", "deck", "-x", str(cols), "-y", str(rows), sidebar_cmd], check=True, env=env)
    first = t.tmux("list-panes", "-t", t.SESSION, "-F", "#{pane_id}")
    t.tmux("set-option", "-p", "-t", first, "@adeck_role", "sidebar")
    t.tmux("set-option", "-as", "terminal-features", ",*:RGB:extkeys")
    configure()


# belong to one terminal or one shell, not to the deck
NOT_SHARED = {"TMUX", "TMUX_PANE", "TERM", "TERM_PROGRAM", "TERM_PROGRAM_VERSION", "COLORTERM", "SHLVL",
              "PWD", "OLDPWD", "_", "COLUMNS", "LINES", "WINDOWID", "AGENTDECK_SOCKET", "PYTHONPATH"}


def sync_env():
    """Give a deck that already runs the environment of the shell that attaches to it.

    tmux starts every window with the environment its server was started with, so a variable
    exported since (EDITOR in ~/.bashrc, a key in .env) would never reach a new agent. What
    differs is set on the server; windows opened from now on have it, running programs keep theirs."""
    have = {}
    for line in t.tmux("show-environment", "-g").split("\n"):
        k, eq, v = line.partition("=")
        if eq:
            have[k] = v
    for k, v in os.environ.items():
        if k not in NOT_SHARED and have.get(k) != v and "\n" not in v:
            t.tmux("set-environment", "-g", k, v)


def configure():
    """Options, key bindings and hooks of the deck's tmux server.

    The left panel runs this again whenever it starts, so that new code reaches a deck
    that is already running; everything here may be set any number of times."""

    for scope, opt, val in (
        ("-s", "escape-time", "10"),
        ("-s", "extended-keys", "on"),              # Shift+Enter etc. reach the agents
        ("-s", "focus-events", "on"),
        ("-g", "default-terminal", "tmux-256color"),
        ("-g", "mouse", "on"),
        ("-g", "history-limit", "20000"),
        ("-g", "set-clipboard", "on"),
        ("-g", "allow-passthrough", "on"),          # opencode copies with OSC 52 wrapped for tmux
        ("-g", "status", "on"),
        ("-g", "status-style", "bg=colour236,fg=colour248"),
        ("-g", "status-left", "#[fg=colour214,bold] AgentDeck #[default]" + KEYS),
        ("-g", "status-left-length", "200"),
        ("-g", "status-right", "#{?@adeck_web,#[fg=colour114]web #{@adeck_web} ,}"),     # set while the web server runs
        ("-g", "window-status-format", ""),
        ("-g", "window-status-current-format", ""),
        ("-g", "pane-border-status", "top"),
        ("-g", "pane-border-style", "fg=colour240"),
        ("-g", "pane-active-border-style", "fg=colour214"),
        ("-g", "pane-border-format",
         "#{?@adeck_role, Sessions ,#{?@adeck_slot, #{@adeck_slot} "
         "#{?@adeck_label,#{@adeck_label},empty} #{?@adeck_shared,#[fg=colour114][#{@adeck_shared}]#[default] ,},}}"),
    ):
        t.tmux("set-option", scope, opt, val)
    ctl = lambda *a: t.pycmd("agentdeck.ctl", *a)
    for n in range(10):
        t.tmux("bind-key", "-n", "M-%d" % n, "run-shell", "-b", ctl("focus", n))
    # Alt-h takes the focused window off the screen; what runs in it carries on. In the left panel it
    # is the window that had the focus before. M-H is the same key with Caps Lock on.
    for key in ("M-h", "M-H"):
        t.tmux("bind-key", "-n", key, "if-shell", "-F", "#{||:#{@adeck_key},#{@adeck_role}}",
               "run-shell -b '%s #{pane_id}'" % ctl("hide"), "send-keys " + key)
    # Alt-n walks sessions -> window 1 -> 2 ... Tab is never taken: the agents use it
    # themselves (Claude Code changes the effort with it, shells complete with it).
    t.tmux("bind-key", "-n", "M-n", "run-shell", "-b", ctl("next"))
    t.tmux("bind-key", "-n", "M-s", "run-shell", "-b", ctl("cycle"))
    t.tmux("bind-key", "-n", "M-\\", "run-shell", "-b", ctl("side"))     # left panel away / back
    t.tmux("bind-key", "-n", "M-z", "resize-pane", "-Z")
    t.tmux("bind-key", "-n", "M-q", "detach-client")
    for hook in ("client-resized", "client-attached"):
        t.tmux("set-hook", "-g", hook, "run-shell -b " + "'%s'" % ctl("relayout").replace("'", "'\\''"))


def main():
    ap = argparse.ArgumentParser(prog="agentdeck", description="Terminal manager for AI coding agents.")
    ap.add_argument("--kill", action="store_true", help="stop the deck and every agent running in it")
    ap.add_argument("--no-attach", action="store_true", help="create the deck but do not attach")
    ap.add_argument("--web", nargs="?", const="", metavar="[HOST:]PORT",
                    help="also serve the deck to a browser, e.g. on a phone (default port 8765); 'off' stops that")
    ap.add_argument("--size", default="", help="COLSxROWS for a deck created without a terminal")
    ap.add_argument("--version", action="version", version=__version__)
    a = ap.parse_args()

    if not shutil.which("tmux"):
        sys.exit("agentdeck needs tmux (sudo apt install tmux)")
    if a.kill:
        t.tmux("kill-server")
        return
    # .env of the folder agentdeck is started in: for the deck and every agent it starts.
    # As with other dotenv loaders, a variable already set in the calling shell wins.
    dotenv = {k: v for k, v in read_dotenv().items() if k not in os.environ}
    os.environ.update(dotenv)
    if subprocess.run(["tmux", "-L", t.SOCK, "has-session", "-t", t.SESSION],
                      capture_output=True).returncode != 0:
        if a.size:
            cols, rows = (int(x) for x in a.size.lower().split("x"))
        else:
            cols, rows = shutil.get_terminal_size((200, 50))
            rows -= 1                                    # status line
        create(cols, rows)
    else:
        sync_env()
    if a.web is not None:
        from . import web
        if a.web == "off":
            web.stop()
        else:
            err = web.start(a.web)
            if err:
                sys.exit("agentdeck: " + err)
            print("\n".join(web.qr_ansi(web.urls()[0]) + web.urls()))
            print("key: " + web.token())
            if web.fingerprint():
                print("certificate SHA-256: " + web.fingerprint())
            t.toggle_side(show=True)
            t.tmux("set-option", "-g", "@adeck_web_show", "1")      # the left panel shows the address too
    if a.no_attach:
        return
    os.environ.pop("TMUX", None)                         # allow running inside another tmux
    os.execvp("tmux", ["tmux", "-L", t.SOCK, "attach-session", "-t", t.SESSION])


if __name__ == "__main__":
    main()
