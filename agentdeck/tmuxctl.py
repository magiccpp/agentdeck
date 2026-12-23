"""tmux plumbing: the deck is one tmux window on a private server.

Pane 0 is the sidebar (history browser). The agent windows are panes tagged
with the pane option @adeck_slot (1, 2, ...). At most four are shown. A slot whose
agent is still running when the layout shrinks, or that the user hid (@adeck_hidden),
is parked in a hidden tmux window, not killed.
"""
import fcntl
import json
import os
import shlex
import subprocess
import sys
from collections import namedtuple

SOCK = os.environ.get("AGENTDECK_SOCKET") or "agentdeck"
SESSION = "deck"
PKG_PARENT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SIDEBAR_WIDTH = int(os.environ.get("AGENTDECK_SIDEBAR", "40"))
LAYOUTS = (1, 2, 3, 4)

Pane = namedtuple("Pane", "id window role slot key label active index main_window layout cwd hidden")


def tmux(*args):
    """Run a tmux command on the deck's server; returns stdout ('' on failure)."""
    r = subprocess.run(["tmux", "-L", SOCK] + list(args), capture_output=True, text=True)
    return r.stdout.rstrip("\n") if r.returncode == 0 else ""


def tmux_seq(cmds):
    """Run several tmux commands as one: the server applies them in one go, so a pane that is
    moved or resized more than once on the way is told its final size only. True if all ran."""
    if not cmds:
        return True
    args = []
    for c in cmds:
        args += list(c) + [";"]
    return subprocess.run(["tmux", "-L", SOCK] + args[:-1], capture_output=True, text=True).returncode == 0


def pycmd(module, *args):
    """Shell command that runs one of agentdeck's modules against this server."""
    return "env PYTHONPATH=%s AGENTDECK_SOCKET=%s %s -m %s %s" % (
        shlex.quote(PKG_PARENT), shlex.quote(SOCK), shlex.quote(sys.executable), module,
        " ".join(shlex.quote(str(a)) for a in args))


def idle_cmd():
    return pycmd("agentdeck.idle")


_FMT = "\t".join("#{%s}" % f for f in (
    "pane_id", "window_id", "@adeck_role", "@adeck_slot", "@adeck_key", "@adeck_label",
    "pane_active", "pane_index", "@adeck_layout", "@adeck_cwd", "@adeck_hidden"))


def panes():
    """Every pane of the deck (visible and parked)."""
    rows = [l.split("\t") for l in tmux("list-panes", "-s", "-t", SESSION, "-F", _FMT).split("\n") if l]
    main = next((r[1] for r in rows if r[2] == "sidebar"), "")
    out = []
    for r in rows:
        if len(r) < 11:
            continue
        out.append(Pane(r[0], r[1], r[2], int(r[3]) if r[3].isdigit() else 0, r[4], r[5],
                        r[6] == "1", int(r[7] or 0), main, int(r[8]) if r[8].isdigit() else 2, r[9],
                        r[10] == "1" and bool(r[4])))
    return out


def slots(ps=None):
    """{slot number: Pane}"""
    return {p.slot: p for p in (ps if ps is not None else panes()) if p.slot}


def sidebar(ps=None):
    return next((p for p in (ps if ps is not None else panes()) if p.role == "sidebar"), None)


# ---------------------------------------------------------------- layout

def _csum(s):
    c = 0
    for ch in s:
        c = ((c >> 1) + ((c & 1) << 15) + ord(ch)) & 0xFFFF
    return c


def _stacked(width, n=2):
    """Two or three windows go side by side only when each gets a usable width."""
    return width < (150 if n == 2 else 135)


def _parts(total, n):
    """Sizes of n cells sharing total cells, with one separator cell between neighbours."""
    free = total - (n - 1)
    return [free // n + (1 if i >= n - free % n else 0) for i in range(n)]


def slot_order(n):
    """Slot numbers in tmux pane order for a layout of n windows (4 = two columns)."""
    return {1: [1], 2: [1, 2], 3: [1, 2, 3], 4: [1, 3, 2, 4]}[n]


def layout_string(W, H, n, side=SIDEBAR_WIDTH):
    """tmux custom layout: sidebar on the left, n agent windows on the right."""
    side = max(12, min(side, W // 3)) if side > 1 else 1      # 1: the left panel is put away (Alt-\\)
    x0, R = side + 1, W - side - 1
    leaf = lambda w, h, x, y: "%dx%d,%d,%d,0" % (w, h, x, y)

    def col(w, x, k=2):                     # k windows on top of each other
        cells, y = [], 0
        for h in _parts(H, k):
            cells.append(leaf(w, h, x, y))
            y += h + 1
        return "%dx%d,%d,0[%s]" % (w, H, x, ",".join(cells))

    if n == 1:
        right = leaf(R, H, x0, 0)
    elif n in (2, 3) and _stacked(R, n):
        right = col(R, x0, n)
    else:
        cells, x = [], x0
        for w in _parts(R, 2 if n == 4 else n):
            cells.append(col(w, x) if n == 4 else leaf(w, H, x, 0))
            x += w + 1
        right = ",".join(cells)
    body = "%dx%d,0,0{%s,%s}" % (W, H, leaf(side, H, 0, 0), right)
    return "%04x,%s" % (_csum(body), body)


def side_hidden():
    return tmux("show-option", "-gqv", "@adeck_side_hidden") == "1"


def toggle_side(show=None):
    """Alt-\\: put the left panel away (a strip one cell wide is what tmux leaves of it) or bring
    it back. Away, the agent windows have its width; the panel itself keeps running."""
    hide = side_hidden() if show is None else show
    hide = not hide
    if hide == side_hidden():
        return
    tmux("set-option", "-g", "@adeck_side_hidden", "1" if hide else "0")
    apply_layout()
    if not hide:
        sb = sidebar()
        if sb:
            tmux("select-pane", "-t", sb.id)


def apply_layout(n=None, extra=0):
    """Make the deck show n agent windows (default: keep the current count).

    n="auto": one window per running agent that is not hidden (plus `extra` empty ones),
    at least one. Running windows are renumbered 1..k first, so a closed window leaves
    no gap; hidden ones get the numbers after those on screen."""
    lock = open("/tmp/agentdeck-%s-%d.lock" % (SOCK, os.getuid()), "w")
    fcntl.flock(lock, fcntl.LOCK_EX)
    try:
        ps = panes()
        sb = sidebar(ps)
        if not sb:
            return
        if n == "auto":
            sl = slots(ps)
            busy = sorted(k for k, p in sl.items() if p.key and not p.hidden)
            hidden = sorted(k for k, p in sl.items() if p.hidden)
            empty = sorted(k for k, p in sl.items() if not p.key)
            for k in busy[4:]:                   # more than fit: the ones over go out of sight
                tmux("set-option", "-p", "-t", sl[k].id, "@adeck_hidden", "1")
            busy, hidden = busy[:4], sorted(hidden + busy[4:])
            n = max(1, min(4, len(busy) + extra))
            order = busy + empty
            order += [None] * (n - len(order)) + hidden      # hidden ones: numbers that are not shown
            for new, old in enumerate(order, 1):
                if old is not None and new != old:
                    tmux("set-option", "-p", "-t", sl[old].id, "@adeck_slot", str(new))
            ps = panes()
        if n not in LAYOUTS:
            n = sb.layout if sb.layout in LAYOUTS else 1
        tmux("set-option", "-g", "@adeck_layout", str(n))
        sl = slots(ps)
        active = next((p.id for p in ps if p.active and p.window == sb.window), sb.id)
        for k, p in sl.items():                  # a layout asked for by hand shows what it has room for
            if p.hidden and k <= n:
                tmux("set-option", "-p", "-u", "-t", p.id, "@adeck_hidden")

        size = tmux("display-message", "-p", "-t", sb.window, "#{window_width} #{window_height}").split()
        if len(size) != 2:
            return
        W, H = int(size[0]), int(size[1])
        away = side_hidden()

        # Every resize makes an agent draw its conversation again (opencode scrolls through all of
        # it), so the windows that stay are touched as little as possible: nothing leaves the
        # screen to be put back, and all the moves reach tmux as one command.
        want = slot_order(n)
        pid = {k: p.id for k, p in sl.items()}
        busy = {k for k, p in sl.items() if p.key}
        pos = [p.slot for p in sorted(ps, key=lambda p: p.index) if p.window == sb.window and p.slot]
        for k in want:                           # a missing window is made out of sight first
            if k not in pid:
                new = tmux("new-window", "-d", "-t", SESSION + ":", "-P", "-F", "#{pane_id}", idle_cmd())
                if new:
                    tmux("set-option", "-p", "-t", new, "@adeck_slot", str(k))
                    pid[k] = new
        want = [k for k in want if k in pid]
        cmds = [("kill-pane", "-t", pid[k]) for k in pid if k not in want and k not in busy and k not in pos]
        out = [k for k in pos if k not in want]
        inn = [k for k in want if k not in pos]
        for o, i in zip(out, inn):               # one in for one out: they trade places, nobody else moves
            cmds.append(("swap-pane", "-d", "-s", pid[i], "-t", pid[o]))
            pos[pos.index(o)] = i
            if o not in busy:
                cmds.append(("kill-pane", "-t", pid[o]))
        for o in out[len(inn):]:                 # empty: drop it; still working: park it out of sight
            cmds.append(("break-pane", "-d", "-s", pid[o]) if o in busy else ("kill-pane", "-t", pid[o]))
            pos.remove(o)
        for i in inn[len(out):]:
            cmds.append(("join-pane", "-d", "-h", "-s", pid[i], "-t", pid[pos[-1]] if pos else sb.id))
            pos.append(i)
        for at, k in enumerate(want):
            if pos[at] != k:
                j = pos.index(k)
                cmds.append(("swap-pane", "-d", "-s", pid[pos[at]], "-t", pid[k]))
                pos[at], pos[j] = pos[j], pos[at]
        layout = ("select-layout", "-t", sb.window, layout_string(W, H, n, 1 if away else SIDEBAR_WIDTH))
        if not tmux_seq(cmds + [layout]):
            tmux(*layout)                        # whatever went wrong, the next call starts from what is there
        if tmux("display-message", "-p", "-t", active, "#{window_id}") != sb.window:
            active = sb.id
        if away and active == sb.id:             # nothing to type at in a panel that is away
            first = [p.id for p in sorted(panes(), key=lambda p: p.slot or 99) if p.slot and p.window == sb.window]
            active = first[0] if first else sb.id
        tmux("select-pane", "-t", active)
    finally:
        fcntl.flock(lock, fcntl.LOCK_UN)
        lock.close()


# ---------------------------------------------------------------- slots

def agent_env(argv):
    """Variable assignments to start an agent with ("" or "NAME=value ").

    opencode 2 shows its own tab bar of sessions; a deck window holds one session and the
    left panel is the list, so it is switched off here and nowhere else."""
    if os.path.basename(argv[0]) != "opencode":
        return ""
    try:
        conf = json.loads(os.environ.get("OPENCODE_CLI_CONFIG_CONTENT") or "{}")
    except ValueError:
        conf = {}
    if not isinstance(conf, dict):
        conf = {}
    tabs = conf.get("tabs") if isinstance(conf.get("tabs"), dict) else {}
    conf["tabs"] = dict(tabs, mode="off")
    conf["tabs"].pop("enabled", None)
    return "OPENCODE_CLI_CONFIG_CONTENT=%s " % shlex.quote(json.dumps(conf))


def agent_args(argv):
    """Extra arguments for an agent the deck starts.

    Claude Code tells its status line command how much of the account's limits is used. Sessions
    started here get a status line that keeps that for the left panel and shows nothing. A status
    line of the user's own (settings.json) is left in place; the panel then has no figures."""
    if os.path.basename(argv[0]) != "claude":
        return []
    home = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude")
    try:
        if json.load(open(os.path.join(home, "settings.json"))).get("statusLine"):
            return []
    except Exception:
        pass
    return ["--settings", json.dumps({"statusLine": {"type": "command", "command": pycmd("agentdeck.statusline")}})]


def run_in_slot(pane_id, argv, cwd, key, label):
    """Replace whatever runs in a slot with an agent; it falls back to idle on exit."""
    exe_dir = os.path.dirname(argv[0])
    cmd = "PATH=%s:\"$PATH\" %s%s; exec %s" % (
        shlex.quote(exe_dir), agent_env(argv), " ".join(shlex.quote(a) for a in argv + agent_args(argv)),
        idle_cmd() + ' "$?"')
    tmux("respawn-pane", "-k", "-t", pane_id, "-c", cwd, cmd)
    tmux("clear-history", "-t", pane_id)        # the placeholder's redraws are not the agent's scrollback
    for opt, val in (("@adeck_key", key), ("@adeck_label", label), ("@adeck_cwd", cwd)):
        tmux("set-option", "-p", "-t", pane_id, opt, val)
    for opt in ("@adeck_hidden", "@adeck_quiet"):
        tmux("set-option", "-p", "-u", "-t", pane_id, opt)
    tmux("select-pane", "-t", pane_id)


def hide_slot(pane_id):
    """Take a window off the screen; what runs in it carries on. focus() shows it again."""
    p = next((p for p in panes() if p.id == pane_id and p.slot and p.key), None)
    if p:
        tmux("set-option", "-p", "-t", p.id, "@adeck_hidden", "1")
        apply_layout("auto")


def close_slot(pane_id):
    for opt in ("@adeck_key", "@adeck_label", "@adeck_cwd", "@adeck_hidden", "@adeck_quiet"):
        tmux("set-option", "-p", "-u", "-t", pane_id, opt)
    tmux("respawn-pane", "-k", "-t", pane_id, idle_cmd())
    apply_layout("auto")


def focus_next():
    """Alt-n: sidebar -> window 1 -> 2 ... -> sidebar (visible windows only)."""
    ps = panes()
    sb = sidebar(ps)
    if not sb:
        return
    ring = ([] if side_hidden() else [sb]) + [p for _k, p in sorted(slots(ps).items()) if p.window == sb.window]
    if not ring:
        return
    cur = next((i for i, p in enumerate(ring) if p.active), -1)
    tmux("select-pane", "-t", ring[(cur + 1) % len(ring)].id)


def focus(slot):
    """Focus the sidebar (0) or an agent window, un-parking it if needed."""
    ps = panes()
    if slot == 0:
        sb = sidebar(ps)
        if side_hidden():                            # Alt-0 on a panel that is away brings it back
            toggle_side(show=True)
        elif sb:
            tmux("select-pane", "-t", sb.id)
        return
    sb = sidebar(ps)
    p = slots(ps).get(slot)
    if p and sb and p.window != sb.window:           # hidden or parked: back on the screen
        tmux("set-option", "-p", "-u", "-t", p.id, "@adeck_hidden")
        shown = sorted(k for k, q in slots(ps).items() if q.key and not q.hidden and q.id != p.id)
        if len(shown) >= 4:                          # no room: the last window makes way
            tmux("set-option", "-p", "-t", slots(ps)[shown[-1]].id, "@adeck_hidden", "1")
        apply_layout("auto")                         # renumbers: from here on only the pane id is right
    if p:
        tmux("select-pane", "-t", p.id)
