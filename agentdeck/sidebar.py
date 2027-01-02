"""The left panel: browse, star, delete, resume and start agent sessions."""
import curses
import itertools
import json
import os
import re
import shlex
import shutil
import sys
import textwrap
import time
import unicodedata

from . import shares
from . import sources as src
from . import tmuxctl as t
from . import watch

os.environ.setdefault("ESCDELAY", "25")

HELP = [
    "j k  ^F ^B ^D ^U  H M L    move",
    "gg  G  5G  :5              go to row",
    "Enter      resume session",
    "a          new session (a s = shell,",
    "           a m = Copilot 365 chat: only",
    "           chats kept on this computer",
    "           are listed)",
    ":term [dir]  :sh           new shell",
    "dd  3dd  dj  dG  dgg       delete",
    "V … d      visual select, delete",
    "ggVG d  or  :%d            delete all shown",
    ":d 10  :3,9d  :g/text/d    delete (ex)",
    "u          undo delete (not opencode)",
    "r          rename",
    "m          star (keep on top)",
    "t          move to a folder: pick it in",
    "           the box (n = new, no folder)",
    "Enter      open / close a folder",
    "-  Esc     close the folder you are in",
    "m          on a folder: star it",
    ":mv name  :mkdir name  :rmdir name",
    "c          continue the session in another",
    "  agent: asks which one, Esc cancels",
    "/ ?  n N   search, next, previous",
    "Esc  :noh  clear search",
    "fc fo fp fu fx fl fm  only that agent,",
    "           fa all (l = perpLexity)",
    "Space      select single rows",
    "yy         yank resume command",
    "^L  :e     reload history",
    "^W w  2^W w  ^W c  ^W o    windows",
    ":only  :vs  :layout 4  :close 2",
    ":hide 2  or Alt-h in the window:",
    "  off the screen, it keeps running;",
    "  Alt-2, or Enter on its session, shows it",
    ":new claude ~/dir          new session",
    ":autoclose 60  :autoclose off",
    "  close agent windows idle that many",
    "  minutes (nothing on screen moved,",
    "  no command running in them)",
    ":q  ZZ     detach    :qa!  stop all",
    "gt         Sessions <-> Files tab",
    "gf         browse the session's folder",
    "Files: Enter/l open in vim, h/- up,",
    "  ~ home, gh dot files, a new session,",
    "  m favourite (stays on top)  :fav",
    ":e file  :Ex dir  :cd dir",
    "",
    ":web  :web 9000  :web off  control the",
    "  deck from a phone's browser",
    ":web newkey  a new key, all others out",
    "S          share the session by a link:",
    "           w = watch only, t = may type",
    ":share [2]  :share write [2]  the same,",
    "  for a window",
    ":unshare [2]  :unshare all   take it back",
    "",
    "Anywhere: Alt-n next window, Alt-0..9,",
    "Alt-h hide, Alt-s layout, Alt-z zoom,",
    "Alt-\\ this panel away / back (Alt-0 too),",
    "Alt-q detach",
]

# these used to hand the session over at once, which was too easy to do by mistake:
# c now asks for the agent first, the others only say so
SWITCH_OLD = ("o", "p", "U", "x")


def width(s):
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else (0 if unicodedata.combining(c) else 1)
               for c in s)


def clip(s, w):
    """Truncate to w terminal cells, with an ellipsis."""
    if w <= 0:
        return ""
    if width(s) <= w:
        return s
    out, used = [], 0
    for c in s:
        cw = width(c)
        if used + cw > w - 1:
            break
        out.append(c)
        used += cw
    return "".join(out) + "…"


def cells(s, off, w):
    """The part of s that starts off terminal cells in and is at most w cells wide."""
    out, pos, used = [], 0, 0
    for c in s:
        cw = width(c)
        if pos >= off:
            if used + cw > w:
                break
            out.append(c)
            used += cw
        pos += cw
    return "".join(out)


SLIDE_WAIT, SLIDE_STEP, SLIDE_END = 1.2, 0.25, 2.0      # seconds: before it moves, per cell, at the end


def age(ts):
    d = max(0, time.time() - ts)
    for unit, sec in (("y", 31536000), ("mo", 2592000), ("d", 86400), ("h", 3600), ("m", 60)):
        if d >= sec:
            return "%d%s" % (d // sec, unit)
    return "now"


def short_path(p):
    return "~" + p[len(src.HOME):] if p == src.HOME or p.startswith(src.HOME + "/") else p


class Sidebar:
    def __init__(self, scr):
        self.scr = scr
        self.state_file = os.environ.get("AGENTDECK_STATE") or os.path.join(src.config_dir(), "state.json")
        try:
            self.state = json.load(open(self.state_file))
        except Exception:
            self.state = {}
        self.starred = set(self.state.get("starred", []))
        self.marked = set()                 # keys selected with Space
        self.titles = self.state.get("titles", {})      # our own names, by session key
        self.folders = self.state.get("folders", {})    # our own folders: name -> session keys
        self.open_folders = set(self.state.get("folders_open", []))     # shown with their sessions
        self.usage = []                     # (agent, usage) of the agents that have a window
        self.usage_at = 0
        self.pop, self.pop_sel = [], 0      # the "move to folder" box: (folder name | "" | None, label)
        self.sessions, self.errors = [], {}
        self.view = []
        self.sel = self.top = 0
        self.agent_filter = None            # None = all agents
        self.query = ""
        self.mode = "list"                  # list search cmd rename new_agent switch_agent new_dir pick close help web share share_how
        self.msg = ""
        self.msg_until = 0
        self.pending = None                 # what to launch once a window is picked
        self.new_agent = None
        self.text = ""
        self.panes = []
        self.last_load = 0
        self.typing = False
        self.tab = "sessions"               # or "files"
        self.fdir = src.HOME                # folder shown in the Files tab
        self.files = []                     # (label, is_dir, full path, is a favourite row)
        self.favs = set(self.state.get("fav_paths", []))    # starred files and folders
        self.fsel = self.ftop = 0
        self.fhidden = False
        self.fquery = ""
        self.count = ""                     # digits typed before a command, as in vim
        self.op = ""                        # pending operator / prefix: d g c y Z f ^W
        self.opcount = None
        self.visual = None                  # key of the row where V was pressed
        self.undo = []                      # batches of trashed sessions, newest last
        self.handoff = {}                   # placeholder key -> title to give the session once it exists
        self.drop_typed = False             # keys typed during a delete are thrown away
        self.launched = {}                  # placeholder key -> (agent, cwd, time) of new sessions
        self.watched = 0                    # when the windows were last checked for being idle
        self.slides = {}                    # place -> (text, time it started to slide)
        self.sliding = False                # something on screen is sliding: redraw often

    # ------------------------------------------------------------ state

    def save(self):
        self.state["starred"] = sorted(self.starred)
        self.state["titles"] = self.titles
        self.state["folders"] = self.folders
        self.state["folders_open"] = sorted(self.open_folders & set(self.folders))
        self.state["fav_paths"] = sorted(self.favs)
        try:
            json.dump(self.state, open(self.state_file, "w"), indent=1)
        except OSError:
            pass

    def note(self, text, secs=4):
        over = width(text) - (self.scr.getmaxyx()[1] - 2)
        if over > 0:                        # too long for the line: stay until it has slid past once
            secs = max(secs, SLIDE_WAIT + over * SLIDE_STEP + SLIDE_END)
        self.msg, self.msg_until = text, time.time() + secs

    def slide(self, slot, text, w):
        """Text for a space of w cells. Text that does not fit slides slowly to the left,
        stops at its end, and starts again. `slot` names the place, so that each restarts
        when its text changes."""
        if w <= 0 or width(text) <= w:
            self.slides.pop(slot, None)
            return clip(text, w)
        return cells(text, self.slide_off(slot, text, w), w)

    def slide_off(self, slot, text, w):
        """How many cells a text that is too long for w cells has moved to the left by now."""
        now = time.time()
        if self.slides.get(slot, ("",))[0] != text:
            self.slides[slot] = (text, now)
        over = width(text) - w
        t = now - self.slides[slot][1]
        if t > SLIDE_WAIT + over * SLIDE_STEP + SLIDE_END:
            self.slides[slot] = (text, now)
            t = 0
        self.sliding = True
        return max(0, min(over, int((t - SLIDE_WAIT) / SLIDE_STEP)))

    def reload(self):
        self.sessions, self.errors = src.load_all()
        for s in self.sessions:
            if s.key in self.titles:
                s.title = self.titles[s.key]
        self.last_load = time.time()
        self.adopt_new()
        self.refilter()

    def refilter(self):
        keep = self.current().key if self.current() else None
        q = self.query.lower()
        v = [s for s in self.sessions
             if (not self.agent_filter or s.agent == self.agent_filter)
             and (not q or q in s.title.lower() or q in s.cwd.lower())]
        v.sort(key=lambda s: (s.key not in self.starred, -s.updated))
        home = self.folder_of()
        if not q:                           # the folders (starred first), an open one followed by its
            inside = {}                     # sessions, then what is in no folder. A search is flat.
            for s in v:
                if s.key in home:
                    inside.setdefault(home[s.key], []).append(s)
            rows = []
            for name in self.folder_names():
                rows.append(src.Session("folder", name, name, "", 0, 0, ""))
                if name in self.open_folders:
                    rows += inside.get(name, [])
            v = rows + [s for s in v if s.key not in home]
        self.view = v
        self.marked &= {s.key for s in v if s.agent != "folder"}   # never rows that are not shown
        self.sel = next((i for i, s in enumerate(v) if s.key == keep), min(self.sel, max(0, len(v) - 1)))

    def current(self):
        return self.view[self.sel] if 0 <= self.sel < len(self.view) else None

    # ------------------------------------------------------------ folders
    # Our own grouping, kept in state.json; the agents know nothing of it. A folder is a row of the
    # top level (agent "folder"): Enter goes in, - comes back. A session is in one folder or in none.

    def folder_of(self):
        """{session key: folder name}"""
        return {k: name for name, keys in self.folders.items() for k in keys}

    def folder_names(self):
        """Starred folders first, then by name."""
        return sorted(self.folders, key=lambda n: ("folder:" + n not in self.starred, n.lower()))

    def toggle_folder(self, name, show=None):
        """Open a folder (its sessions are listed under it) or collapse it; the cursor goes to its row."""
        if show is None:
            show = name not in self.open_folders
        (self.open_folders.add if show else self.open_folders.discard)(name)
        self.visual = None
        self.save()
        self.refilter()
        self.sel = next((i for i, s in enumerate(self.view) if s.key == "folder:" + name), self.sel)

    def ask_folder(self):
        """The box that t opens: where should the session(s) go?"""
        rows = self.targets()
        home = self.folder_of()
        here = home.get(rows[0].key, "") if rows else ""
        self.pop = [("", "(no folder)")] + [(n, n) for n in self.folder_names()] + [(None, "+ new folder…")]
        self.pop_sel = next((i for i, (name, _l) in enumerate(self.pop) if name == here), 0)
        self.mode = "pick_folder"

    def targets(self, lo=None, hi=None):
        """The sessions a command is about: a range, the visual or marked rows, else the current one."""
        vr = (lo, hi) if lo is not None else self.vis_range()
        if vr:
            rows = self.view[max(0, vr[0]):vr[1] + 1]
        elif self.marked:
            rows = [s for s in self.view if s.key in self.marked]
        else:
            rows = [self.current()] if self.current() else []
        return [s for s in rows if s.agent != "folder"]

    def move_to(self, name, rows):
        """Put sessions into a folder (made if it is new); an empty name takes them out of theirs."""
        name = " ".join(name.split())
        if not rows:
            return self.note("no session to move")
        keys = {s.key for s in rows}
        for members in self.folders.values():
            members[:] = [k for k in members if k not in keys]
        if name:
            self.folders.setdefault(name, []).extend(s.key for s in rows)
            self.open_folders.add(name)     # show where they went
        self.save()
        self.marked.clear()
        self.visual = None
        self.refilter()
        n = "%d session%s" % (len(rows), "" if len(rows) == 1 else "s")
        self.note("%s moved to %s" % (n, name) if name else "%s moved out to the top level" % n, 5)

    def make_folder(self, name):
        name = " ".join(name.split())
        if not name:
            return self.note("a folder needs a name")
        if name in self.folders:
            return self.note("folder exists: " + name)
        self.folders[name] = []
        self.save()
        self.refilter()
        self.sel = next((i for i, s in enumerate(self.view) if s.key == "folder:" + name), self.sel)

    def remove_folder(self, name):
        """The folder goes; the sessions in it are back at the top level. Nothing is deleted."""
        if name not in self.folders:
            return self.note("no such folder: " + name)
        n = len([s for s in self.sessions if self.folder_of().get(s.key) == name])
        del self.folders[name]
        self.open_folders.discard(name)
        self.starred.discard("folder:" + name)
        self.save()
        self.refilter()
        self.note("folder %s removed%s" % (name, ", %d session%s back at the top level" % (
            n, "" if n == 1 else "s") if n else ""), 6)

    def complete_folder(self):
        """Tab in the move prompt: the folder that starts with what was typed; again for the next one."""
        typed, shown = getattr(self, "comp", ("", ""))
        if self.text != shown:              # something was typed since: start over from it
            typed = self.text
        names = sorted((f for f in self.folders if f.lower().startswith(typed.lower())), key=str.lower)
        if names:
            self.text = names[(names.index(self.text) + 1) % len(names)] if self.text in names else names[0]
        self.comp = (typed, self.text)

    def poll(self):
        self.panes = t.panes()
        sb = t.sidebar(self.panes)
        if sb and self.state.get("layout") != sb.layout:
            self.state["layout"] = sb.layout
            self.save()
        if sb and sb.show_web:
            t.tmux("set-option", "-gu", "@adeck_web_show")      # first: a sign-in meanwhile sets it again
            # "1": started with --web, show where to go; "0": somebody
            if sb.show_web == "1" and self.mode == "list":      # signed in, so take the address away
                self.show_web()
            elif sb.show_web == "0" and self.mode == "web":
                self.mode = "list"
        want = t.slot_order(sb.layout) if sb else []
        if sb and sorted(want) != sorted(k for k, p in t.slots(self.panes).items()
                                          if k in want and p.window == sb.window):
            t.apply_layout()                # a window vanished: put it back
            self.panes = t.panes()

    def show_web(self):
        """The web server's address, as text and as a QR code for a phone's camera."""
        from . import web
        urls = web.urls()
        code = web.qr_text(urls[0]) if urls else []
        self.web = (code, urls, web.fingerprint())
        self.mode = "web"

    def share(self, arg="", write=False):
        """A link for others to watch a session, or to type in it too: the selected one, or that of
        window arg. A session without a window gets one: there would be nothing to see."""
        from . import web
        s = self.current()
        p = t.slots(self.panes).get(int(arg)) if arg.isdigit() else None
        if arg and not (p and p.key):
            return self.note("no window %s" % arg)
        if not arg and (not s or s.agent == "folder" or self.files_tab):
            return self.note("select a session, or :share 2 for window 2", 5)
        key, label = (p.key, p.label) if p else (s.key, "%s: %s" % (s.agent, clip(s.title, 60)))
        err = "" if web.running() else web.start()
        if err:
            return self.note(err, 8)
        self.panes = t.panes()
        if not any(q.key == key for q in self.panes):
            how = self.how_to_open(s)
            if not how:
                return
            t.open_quietly(*how)
            self.panes = t.panes()
        try:
            urls = web.urls(shares.add(key, label, write))
        except OSError as e:
            return self.note("cannot share it: %s" % e, 8)
        t.tmux("set-buffer", "-w", "--", urls[0])
        self.web = (web.qr_text(urls[0]), urls, "")
        self.shared = (key, label, write)
        self.mode = "share"

    def unshare(self, arg=""):
        """:unshare [window | all]"""
        s = self.current()
        p = t.slots(self.panes).get(int(arg)) if arg.isdigit() else None
        if arg and arg != "all" and not (p and p.key):
            return self.note("no window %s" % arg)
        key = None if arg == "all" else p.key if p else s.key if s else "-"
        n = shares.remove(key)
        self.note("%d link%s taken back" % (n, "" if n == 1 else "s") if n else "not shared")

    def web_command(self, arg):
        """:web [[host:]port | off | newkey]"""
        from . import web
        if arg == "newkey":
            web.new_token()
            if not web.running():
                return self.note("new key made; :web starts the server", 5)
            return self.show_web()
        if arg == "off":
            web.stop()
            return self.note("web server stopped")
        err = web.start(arg)
        self.note(err, 8) if err else self.show_web()

    def autoclose(self):
        """Minutes an agent window may sit idle before it is closed; 0 = never."""
        try:
            return max(0.0, float(os.environ.get("AGENTDECK_AUTOCLOSE") or self.state.get("autoclose", 60)))
        except ValueError:
            return 60.0

    def watch_idle(self):
        """Close agent windows in which nothing has happened for a long time, to free their memory.

        Idle means, between two looks a minute apart: the terminal shows the same, the agent
        runs no command of its own, and its processes used next to no CPU. The session stays
        in the list and can be resumed. Shells and editors are never closed: they hold what
        is not saved anywhere. Nor are shared sessions: others may look at them. What was seen is kept on the pane, so a restart of this panel
        does not start the clock again."""
        now, limit = time.time(), self.autoclose() * 60
        if not limit or now - self.watched < 60:
            return
        self.watched = now
        closed, shared = [], {s["key"] for s in shares.load()}
        for p in self.panes:
            if p.key.split(":")[0] not in src.CODING or p.key in shared:    # shells, vim and chats are left alone
                continue
            try:
                pid = int(t.tmux("display-message", "-p", "-t", p.id, "#{pane_pid}"))
            except ValueError:
                continue
            shot = watch.screen(p.id)
            cpu, late = watch.tree(pid)
            old = t.tmux("display-message", "-p", "-t", p.id, "#{@adeck_quiet}").split()
            since = now
            if len(old) == 4 and old[1] == shot and not late:
                looked = float(old[3])
                if abs(cpu - int(old[2])) <= watch.BUSY_CPU * watch.TICK * (now - looked) and now - looked < 600:
                    since = float(old[0])       # (a gap in the looks proves nothing about the time between)
            if now - since >= limit:
                closed.append(p.label or p.key)
                t.close_slot(p.id)
            else:
                t.tmux("set-option", "-p", "-t", p.id, "@adeck_quiet", "%d %s %d %d" % (since, shot, cpu, now))
        if closed:
            self.panes = t.panes()
            self.note("closed after %d min idle: %s" % (limit / 60, "; ".join(closed)), 600)

    def adopt_new(self):
        """Tie a window started with `a` to its history entry once the agent has written one."""
        taken = {p.key for p in self.panes}
        for k in list(self.launched):       # its window was closed before the agent wrote anything
            if k not in taken and not (self.pending and self.pending[2] == k) \
                    and time.time() - self.launched[k][2] > 5:
                del self.launched[k]        # (a leftover would also keep the panel from picking up new code)
                self.handoff.pop(k, None)
        for p in self.panes:
            if not p.key.startswith("new:"):
                continue
            if p.key not in self.launched:  # started before this panel was: the window itself says
                bits = p.key.split(":")     # which agent, where and when ("new:agent:ms")
                if len(bits) != 3 or bits[1] not in src.AGENTS or not bits[2].isdigit():
                    continue
                self.launched[p.key] = (bits[1], p.cwd, int(bits[2]) / 1000.0)
            agent, cwd, since = self.launched[p.key]
            cand = [s for s in self.sessions if s.agent == agent and s.key not in taken
                    and s.created >= since - 2 and (not s.cwd or s.cwd == cwd)]
            if cand:
                s = min(cand, key=lambda s: s.created)
                t.tmux("set-option", "-p", "-t", p.id, "@adeck_key", s.key)
                shares.rename(p.key, s.key)
                taken.add(s.key)
                del self.launched[p.key]
                if p.key in self.handoff:
                    s.title = self.titles[s.key] = self.handoff.pop(p.key)
                    self.save()

    def fresh(self):
        """A session was started in the last ten minutes and is not in the history yet."""
        return any(time.time() - v[2] < 600 for v in self.launched.values())

    # ------------------------------------------------------------ actions

    def layout(self):
        sb = t.sidebar(self.panes)
        return sb.layout if sb else 1

    def free_slot(self):
        sb = t.sidebar(self.panes)
        sl = t.slots(self.panes)
        for k in sorted(sl):
            if k <= self.layout() and not sl[k].key and sb and sl[k].window == sb.window:
                return sl[k]
        return None

    def launch(self, argv, cwd, key, label, slot=None):
        """Run argv in a free window, growing the layout or asking which one to replace."""
        if slot is None:
            target = self.free_slot()
            if not target:                  # every window is in use: split off one more (up to 4)
                t.apply_layout("auto", extra=1)
                self.panes = t.panes()
                target = self.free_slot()
            if not target:
                self.pending = (argv, cwd, key, label)
                self.mode = "pick"
                return
        else:
            target = t.slots(self.panes).get(slot)
            if not target:
                return
        t.run_in_slot(target.id, argv, cwd, key, label)
        self.panes = t.panes()

    def how_to_open(self, s):
        """(argv, cwd, key, label) to resume a session with; None, and a note why, if that cannot be."""
        argv = src.command(s.agent, s.id, path=s.path)
        if not argv:
            return self.note("%s is not installed here" % src.AGENTS[s.agent]["name"])
        cwd = s.cwd or src.HOME
        if not os.path.isdir(cwd):
            return self.note("folder is gone: %s" % short_path(cwd), 6)
        return argv, cwd, s.key, "%s: %s" % (s.agent, clip(s.title, 60))

    def open_session(self, s):
        if s.agent == "folder":
            return self.toggle_folder(s.id)
        for p in self.panes:
            if p.key == s.key:              # already running: just go there
                t.focus(p.slot)
                return
        how = self.how_to_open(s)
        if how:
            self.launch(*how)

    def start_new(self, agent, cwd):
        cwd = os.path.abspath(os.path.expanduser(cwd.strip() or "~"))
        if not os.path.isdir(cwd):
            return self.note("no such folder: %s" % short_path(cwd), 6)
        if agent == "shell":                # a plain command line, not an agent
            sh = os.environ.get("SHELL") or "/bin/bash"
            return self.launch([sh], cwd, "shell:%d" % (time.time() * 1000), "shell: " + short_path(cwd))
        argv = src.command(agent)
        if not argv:
            return self.note("%s is not installed here" % src.AGENTS[agent]["name"])
        key = "new:%s:%d" % (agent, time.time() * 1000)
        self.launched[key] = (agent, cwd, time.time())
        self.launch(argv, cwd, key, "%s: new chat" % agent if src.AGENTS[agent].get("chat")
                    else "%s: new in %s" % (agent, short_path(cwd)))

    def switch_session(self, s, agent):
        """Continue a session in another agent: it starts with the conversation so far as a file."""
        if not s or agent == s.agent:
            return                          # already that agent: nothing to do
        cwd = s.cwd or src.HOME
        if not os.path.isdir(cwd):
            return self.note("folder is gone: %s" % short_path(cwd), 6)
        if not src.find_bin(agent):
            return self.note("%s is not installed here" % src.AGENTS[agent]["name"])
        try:
            rel, turns = src.write_handoff(s, cwd)
        except Exception as e:
            return self.note("cannot read the session: %s" % e, 8)
        key = "new:%s:%d" % (agent, time.time() * 1000)
        self.launched[key] = (agent, cwd, time.time())
        self.handoff[key] = s.title         # the new session keeps the name
        self.launch(src.command(agent, prompt=src.handoff_prompt(s, rel)), cwd, key,
                    "%s: %s" % (agent, clip(s.title, 60)))
        self.note("%d turn%s handed to %s" % (turns, "" if turns == 1 else "s", src.AGENTS[agent]["name"]), 6)

    def toggle_star(self):
        s = self.current()
        if s:                               # a folder can be starred too: it is listed before the others
            self.starred.symmetric_difference_update({s.key})
            self.save()
            self.refilter()

    def rename_current(self, name):
        """Give the session our own name; an empty name restores the agent's title."""
        s = self.current()
        name = " ".join(name.split())
        if s.agent == "folder":             # a folder is renamed in place, its sessions stay in it
            if name and name != s.id and name not in self.folders:
                self.folders = {(name if k == s.id else k): v for k, v in self.folders.items()}
                if s.id in self.open_folders:
                    self.open_folders = self.open_folders - {s.id} | {name}
                if s.key in self.starred:
                    self.starred = self.starred - {s.key} | {"folder:" + name}
                self.save()
                self.refilter()
                self.sel = next((i for i, v in enumerate(self.view) if v.key == "folder:" + name), self.sel)
            elif name in self.folders and name != s.id:
                self.note("folder exists: " + name)
            return
        if name:
            self.titles[s.key] = name
        else:
            self.titles.pop(s.key, None)
        self.save()
        for p in self.panes:                         # keep the window's border title in step
            if p.key == s.key and name:
                t.tmux("set-option", "-p", "-t", p.id, "@adeck_label", "%s: %s" % (s.agent, clip(name, 60)))
        self.reload()
        self.sel = next((i for i, v in enumerate(self.view) if v.key == s.key), self.sel)

    def vis_range(self):
        """(first, last) row of the visual selection, or None."""
        if self.visual is None:
            return None
        a = next((i for i, s in enumerate(self.view) if s.key == self.visual), None)
        if a is None:
            self.visual = None
            return None
        return min(a, self.sel), max(a, self.sel)

    # The cursor of whichever tab is showing, so motions are written once.
    @property
    def files_tab(self):
        return self.tab == "files"

    @property
    def nrows(self):
        return len(self.files) if self.files_tab else len(self.view)

    @property
    def pos(self):
        return self.fsel if self.files_tab else self.sel

    @pos.setter
    def pos(self, i):
        if self.files_tab:
            self.fsel = i
        else:
            self.sel = i

    @property
    def first(self):
        return self.ftop if self.files_tab else self.top

    @property
    def active_query(self):
        return self.fquery if self.files_tab else self.query

    def move(self, i):
        self.pos = max(0, min(self.nrows - 1, i))

    # ------------------------------------------------------------ files

    def load_files(self, keep=None):
        try:
            names = os.listdir(self.fdir)
        except OSError as e:
            names = []
            self.note("%s" % (e.strerror or e), 6)
        q = self.fquery.lower()
        rows = [(nm, os.path.isdir(os.path.join(self.fdir, nm)), os.path.join(self.fdir, nm), False)
                for nm in names
                if (self.fhidden or not nm.startswith(".")) and (not q or q in nm.lower())]
        rows.sort(key=lambda r: (not r[1], r[0].lower()))          # folders first
        parent = os.path.dirname(self.fdir)
        up = [("..", True, parent, False)] if parent != self.fdir else []   # none at /
        # favourites stay on top in every folder, like starred sessions
        favs = [(short_path(p), os.path.isdir(p), p, True) for p in sorted(self.favs, key=str.lower)
                if not q or q in p.lower()]
        fresh = not self.files
        if keep is None and self.files and self.fsel < len(self.files):
            keep = self.files[self.fsel][2]
        self.files = favs + up + rows
        # a newly entered folder starts on its first entry, below the favourites and ".."
        start = (len(favs) + len(up) if rows else len(favs)) if fresh \
            else min(self.fsel, max(0, len(self.files) - 1))
        self.fsel = next((i for i, r in enumerate(self.files)
                          if r[2] == keep or (r[0] == keep and not r[3])), start)

    def toggle_fav(self, path):
        path = os.path.abspath(os.path.expanduser(path))
        self.favs.symmetric_difference_update({path})
        self.save()
        self.note(("★ " if path in self.favs else "removed ") + short_path(path), 3)
        if self.files_tab:
            self.load_files(keep=path)

    def chdir(self, path, keep=None):
        """Show a folder in the Files tab."""
        path = os.path.abspath(os.path.expanduser(path))
        if not os.path.isdir(path):
            return self.note("not a folder: %s" % short_path(path), 6)
        if path != self.fdir:
            self.fquery, self.files, self.fsel, self.ftop = "", [], 0, 0
        self.fdir, self.tab = path, "files"
        self.load_files(keep)

    def base_dir(self):
        """Folder that relative paths in :e and :Ex start from."""
        if self.files_tab:
            return self.fdir
        cur = self.current()
        return cur.cwd if cur and cur.cwd and os.path.isdir(cur.cwd) else src.HOME

    def edit_file(self, path):
        """Open a file in vim in an agent window (or jump to the window that has it)."""
        path = os.path.abspath(os.path.join(self.base_dir(), os.path.expanduser(path)))
        if os.path.isdir(path):
            return self.chdir(path)
        key = "edit:" + path
        for p in self.panes:
            if p.key == key:
                return t.focus(p.slot)
        editor = next((shutil.which(e) for e in ("vim", "nvim", "vi") if shutil.which(e)), None)
        if not editor:
            return self.note("vim is not installed", 6)
        self.launch([editor, path], os.path.dirname(path), key, "vim: " + os.path.basename(path))

    def on_files_key(self, ch):
        """Files tab, netrw style: Enter/l open, h/- up, ~ home, gh hidden files."""
        cur = self.files[self.fsel] if self.files and self.fsel < len(self.files) else None
        if ch in ("\n", "\r", "l", curses.KEY_ENTER, curses.KEY_RIGHT):
            if cur:
                if cur[0] == ".." and not cur[3]:
                    self.chdir(cur[2], keep=os.path.basename(self.fdir))
                else:
                    self.chdir(cur[2]) if cur[1] else self.edit_file(cur[2])
        elif ch in ("h", "-", curses.KEY_LEFT, curses.KEY_BACKSPACE, "\x7f", "\b"):
            self.chdir(os.path.dirname(self.fdir), keep=os.path.basename(self.fdir))
        elif ch == "~":
            self.chdir(src.HOME)
        elif ch == "m" and cur and cur[0] == ".." and not cur[3]:
            self.note("use :fav to star a folder from inside it", 4)
        elif ch == "m" and cur:                              # star, like a session
            self.toggle_fav(cur[2])
        elif ch == "a":                                      # new agent session in this folder
            self.mode = "new_agent"
        elif ch in ("o", "O"):
            self.note("a  starts a new session", 4)
        elif ch in ("/", "?"):
            self.mode = "search"
        elif ch == ":":
            self.mode, self.text = "cmd", ""
        elif ch == "\x1b" and self.fquery:
            self.fquery = ""
            self.load_files()
        elif ch == "\x0c":
            self.load_files()
        elif ch in ("g", "Z", "\x17"):
            self.op = ch
        elif ch in ("d", "x", "r", "c"):
            self.note("the file browser is read-only", 3)
        elif ch == curses.KEY_F1:
            self.mode = "help"
        elif ch == "q":
            self.note("Type  :q  to detach,  :qa!  to stop all", 6)

    def draw_files(self, y, rows, w):
        bold = curses.A_BOLD
        self.fsel = max(0, min(self.fsel, len(self.files) - 1))
        self.ftop = max(min(self.ftop, self.fsel), self.fsel - rows + 1, 0)
        open_in = {p.key: p.slot for p in self.panes if p.key.startswith("edit:")}
        if not any(r[0] != ".." or r[3] for r in self.files):
            self.put(y + len(self.files) + 1, 2, "no match" if self.fquery else "empty folder", curses.A_DIM)
        for i in range(rows):
            idx = self.ftop + i
            if idx >= len(self.files):
                break
            name, is_dir, full, fav = self.files[idx]
            selected = idx == self.fsel
            base = curses.A_REVERSE if selected else 0
            slot = open_in.get("edit:" + full)
            right = "▣%d" % slot if slot else ""
            gone = fav and not os.path.exists(full)
            self.put(y + i, 0, " " * (w - 1), base)
            if full in self.favs:
                self.put(y + i, 0, "★", base | (0 if selected else self.color["star"]))
            label = name + ("/" if is_dir else "")
            self.put(y + i, 2, self.slide("row", label, w - 4 - len(right)) if selected
                     else clip(label, w - 4 - len(right)),
                     base | (0 if selected else curses.A_DIM if gone
                             else self.color["cursor"] | bold if is_dir else 0))
            if right:
                self.put(y + i, w - 1 - len(right), right, base | (0 if selected else self.color["open"]))

    def delete_list(self, targets):
        """Delete sessions; ones open in a window are skipped. File-backed ones can be undone."""
        open_keys = {p.key for p in self.panes if p.key}
        self.drop_typed = True              # see the main loop
        if len(targets) == 1 and targets[0].agent == "folder":      # dd on a folder row
            name = targets[0].id
            if any(self.folder_of().get(s.key) == name for s in self.sessions):
                return self.note("%s is not empty: move its sessions out, or :rmdir %s" % (name, name), 8)
            return self.remove_folder(name)
        targets = [s for s in targets if s.agent != "folder"]       # a range never takes a folder along
        home = self.folder_of()
        done = failed = skipped = 0
        last_err = ""
        batch = []
        todo = [s for s in targets if s.key not in open_keys]
        skipped = len(targets) - len(todo)
        if len(todo) > 20:
            self.note("Deleting %d…" % len(todo), 60)
            self.draw()
        # opencode sessions go in a single database transaction; the rest are file moves
        oc_done, oc_err = src.delete_opencode_batch([s.id for s in todo if s.agent == "opencode"])
        for s in todo:
            moves = []
            if s.agent == "opencode":
                ok, msg = s.id in oc_done, oc_err or "delete failed"
            else:
                ok, msg = src.delete(s, moves)
            if ok:
                done += 1
                if moves:
                    batch.append((moves, s.key, s.key in self.starred, self.titles.get(s.key), home.get(s.key)))
                self.starred.discard(s.key)
                self.titles.pop(s.key, None)
                for members in self.folders.values():
                    if s.key in members:
                        members.remove(s.key)
            else:
                failed, last_err = failed + 1, msg
        if batch:
            self.undo.append(batch)
        self.save()
        self.marked.clear()
        self.visual = None
        text = "%d fewer session%s" % (done, "" if done == 1 else "s")
        if skipped:
            text += ", %d open skipped" % skipped
        if failed:
            text += ", %d failed: %s" % (failed, last_err)
        self.note(text, 8)
        self.reload()

    def delete_selection(self):
        vr = self.vis_range()
        rows = self.targets()
        if vr:
            self.sel = vr[0]
        self.delete_list(rows)

    def undo_delete(self):
        if not self.undo:
            return self.note("Already at oldest change")
        back = 0
        for moves, key, star, title, folder in self.undo.pop():
            try:
                for orig, dst in moves:
                    shutil.move(dst, orig)
            except OSError:
                continue
            back += 1
            if star:
                self.starred.add(key)
            if title:
                self.titles[key] = title
            if folder in self.folders:
                self.folders[folder].append(key)
        self.save()
        self.reload()
        self.note("%d more session%s" % (back, "" if back == 1 else "s"))

    def yank(self):
        s = self.current()
        argv = src.command(s.agent, s.id, path=s.path) or [src.AGENTS[s.agent]["bins"][0], "--resume", s.id]
        t.tmux("set-buffer", "-w", "--", "cd %s && %s" % (
            shlex.quote(s.cwd or src.HOME), " ".join(shlex.quote(a) for a in argv)))
        self.note("resume command yanked")

    def set_filter(self, agent):
        self.agent_filter = agent
        self.refilter()

    def addr(self, a):
        """One ex address: 5  .  $  '<  '>  with optional +N / -N."""
        m = re.match(r"(\d+|\.|\$|'<|'>)?((?:[+-]\d*)*)$", a.strip())
        if not m or not a.strip():
            raise ValueError(a)
        base, offs = m.groups()
        vr = self.vis_range() or (self.sel, self.sel)
        if base in (None, "."):
            i = self.sel
        elif base == "$":
            i = len(self.view) - 1
        elif base == "'<":
            i = vr[0]
        elif base == "'>":
            i = vr[1]
        else:
            i = int(base) - 1
        for sign, num in re.findall(r"([+-])(\d*)", offs):
            i += (1 if sign == "+" else -1) * int(num or 1)
        return i

    def run_command(self, text):
        """Ex commands: [range]d [count], g/text/d, N, q, qa, e, noh, new, only, vs, layout, close, h."""
        text = text.strip()
        n = len(self.view)
        bad = lambda: self.note("E492: Not an editor command: " + text, 6)
        one = r"(?:\d+|\.|\$|'<|'>)?(?:[+-]\d*)*"
        m = re.match(r"(%%|%s(?:,%s)?)\s*(.*)$" % (one, one), text)
        rng, rest = m.group(1), m.group(2)
        try:
            if rng == "%":
                lo, hi = 0, n - 1
            elif "," in rng:
                lo, hi = sorted(self.addr(x) for x in rng.split(","))
            elif rng:
                lo = hi = self.addr(rng)
            else:
                lo = hi = None
        except ValueError:
            return bad()
        self.visual = None
        if not rest:                                  # :N jumps to a row
            if hi is not None:
                self.move(hi)
            return
        g = re.match(r"g(?:lobal)?/(.+)/d(?:e(?:l(?:ete)?)?)?$", rest)
        if self.files_tab and (g or re.match(r"d(e(l(e(te?)?)?)?)?\s*\d*$", rest)):
            return self.note("the file browser is read-only", 3)
        if g:                                         # :g/text/d - every shown row that matches
            pat = g.group(1).lower()
            pool = self.view if lo is None else self.view[max(0, lo):hi + 1]
            return self.delete_list([s for s in pool if pat in s.title.lower() or pat in s.cwd.lower()])
        m = re.match(r"([a-zA-Z]+)(!?)\s*(.*)$", rest)
        if not m:
            return bad()
        cmd, bang, arg = m.groups()
        is_cmd = lambda short, full: cmd.startswith(short) and full.startswith(cmd)
        if is_cmd("d", "delete"):
            if arg and not arg.isdigit():
                return bad()
            if lo is None:
                lo = hi = self.sel
            if arg:                                   # count starts at the last row of the range
                lo, hi = hi, hi + int(arg) - 1
            lo = max(0, lo)
            self.sel = lo
            self.delete_list(self.view[lo:hi + 1])
        elif is_cmd("qa", "qall") or cmd in ("quita", "quitall"):
            running = sum(1 for p in self.panes if p.key)
            if running and not bang:
                self.note("E37: %d agent%s running (add ! to override)" % (running, "" if running == 1 else "s"), 6)
            else:
                t.tmux("kill-server")
        elif is_cmd("q", "quit") or cmd in ("x", "wq"):
            t.tmux("detach-client")
        elif is_cmd("clo", "close"):
            p = t.slots(self.panes).get(int(arg)) if arg.isdigit() else None
            if p and p.key:
                t.close_slot(p.id)
            elif not arg:
                self.mode = "close"
        elif is_cmd("hid", "hide"):                   # off the screen; the program carries on
            p = t.slots(self.panes).get(int(arg)) if arg.isdigit() else None
            if p and p.key:
                t.hide_slot(p.id)
            elif not arg:
                self.mode = "hide"
        elif cmd == "autoclose":                      # :autoclose [minutes | off]
            if arg in ("off", "0", "never"):
                self.state["autoclose"] = 0
            elif arg.replace(".", "", 1).isdigit():
                self.state["autoclose"] = float(arg)
            elif arg:
                return bad()
            self.save()
            n = self.autoclose()
            self.note("idle agent windows are closed after %g minutes" % n if n
                      else "idle agent windows are not closed", 6)
        elif cmd == "web":
            self.web_command(arg)
        elif cmd == "share":                          # :share [watch | write] [window]
            bits = arg.split()
            how = bits.pop(0) if bits and bits[0] in ("watch", "write") else "watch"
            if len(bits) > 1:
                return bad()
            self.share("".join(bits), how == "write")
        elif cmd == "unshare":
            self.unshare(arg)
        elif is_cmd("h", "help"):
            self.mode = "help"
        elif cmd in ("mv", "move") and not self.files_tab:       # :mv [folder]   no name: out of its folder
            self.move_to(arg, self.targets(lo, hi))
        elif cmd in ("mkdir", "folder") and not self.files_tab:
            self.make_folder(arg)
        elif cmd == "rmdir" and not self.files_tab:
            cur = self.current()
            self.remove_folder(" ".join(arg.split()) or (cur and (
                cur.id if cur.agent == "folder" else self.folder_of().get(cur.key))) or "")
        elif cmd in ("fav", "star"):                  # :fav [path] - default: the folder shown
            self.toggle_fav(os.path.join(self.base_dir(), os.path.expanduser(arg)) if arg else self.base_dir())
        elif cmd in ("E", "Ex", "Exp", "Explore", "cd"):
            self.chdir(os.path.join(self.base_dir(), os.path.expanduser(arg)) if arg else self.base_dir())
        elif is_cmd("tabn", "tabnext") or is_cmd("tabp", "tabprevious"):
            if self.files_tab:
                self.tab = "sessions"
            else:
                self.chdir(self.fdir)
        elif is_cmd("e", "edit") and arg:
            self.edit_file(arg)
        elif is_cmd("e", "edit"):
            self.load_files() if self.files_tab else self.reload()
            self.note("reloaded", 2)
        elif is_cmd("noh", "nohlsearch"):
            self.query = ""
            self.refilter()
        elif is_cmd("u", "undo"):
            self.undo_delete()
        elif is_cmd("on", "only"):
            t.apply_layout(1)
        elif is_cmd("sp", "split") or is_cmd("vs", "vsplit"):
            t.apply_layout(2)
        elif cmd in ("side", "sidebar"):              # the same as Alt-\
            t.toggle_side()
        elif cmd == "layout" and arg in ("1", "2", "3", "4"):
            t.apply_layout(int(arg))
        elif cmd == "layout" and arg in ("", "auto"):
            t.apply_layout("auto")
        elif is_cmd("te", "terminal") or is_cmd("sh", "shell"):
            self.start_new("shell", os.path.join(self.base_dir(), os.path.expanduser(arg)))
        elif is_cmd("sw", "switch"):
            agent = next((a for a in src.CODING if arg and (a == arg or a.startswith(arg))), None)
            if agent and self.current() and not self.files_tab:
                self.switch_session(self.current(), agent)
            else:
                bad()
        elif cmd == "new":
            parts = arg.split(None, 1)
            agent = next((a for a in src.ORDER + ["shell"]
                          if parts and (a == parts[0] or a.startswith(parts[0]))), None)
            if not parts:
                self.mode = "new_agent"
            elif not agent:
                bad()
            elif len(parts) > 1 or src.AGENTS.get(agent, {}).get("chat"):     # a chat has no folder
                self.start_new(agent, parts[1] if len(parts) > 1 else "~")
            else:
                s = self.current()
                self.new_agent, self.mode = agent, "new_dir"
                self.text = short_path(s.cwd if s and s.cwd and os.path.isdir(s.cwd) else src.HOME)
        else:
            bad()

    # ------------------------------------------------------------ drawing

    def put(self, y, x, text, attr=0):
        h, w = self.scr.getmaxyx()
        if 0 <= y < h and x < w:
            try:
                self.scr.addstr(y, x, clip(text, w - x), attr)
            except curses.error:
                pass                        # writing the bottom-right cell raises

    def draw(self):
        scr = self.scr
        scr.erase()
        h, w = scr.getmaxyx()
        dim, bold = curses.A_DIM, curses.A_BOLD
        y = 0
        self.sliding = False
        if w < 12:                          # put away with Alt-\: a strip, nothing to draw in
            scr.refresh()
            return

        # agent windows
        sb = t.sidebar(self.panes)
        sl = t.slots(self.panes)
        shared = {}                         # session -> mark: others can watch it, or type in it
        for s in shares.load():
            shared[s["key"]] = "✎ " if s.get("write") else shared.get(s["key"], "⇆ ")
        self.put(y, 0, " Windows", bold)
        self.put(y, w - 13, "".join("[%d]" % n if n == self.layout() else " %d " % n for n in t.LAYOUTS), dim)
        y += 1
        for k in sorted(sl):
            p = sl[k]
            hidden = bool(sb and p.window != sb.window)
            if not p.key and hidden:
                continue
            mark = "●" if p.key else "○"
            text = " %d %s %s%s" % (k, mark, shared.get(p.key, ""), p.label or "empty")
            if hidden:                      # a long name gives way, so that the word stays in sight
                text = clip(text, w - 11) + (" (remote)" if p.remote else " (hidden)")
            agent = p.key.split(":")[1] if p.key.startswith("new:") else p.key.split(":")[0]
            self.put(y, 0, text, (self.color.get(agent, 0) if p.key else dim) | (dim if hidden else 0))
            y += 1
        y += 1

        # tab bar
        self.put(y, 1, " Sessions ", dim if self.files_tab else curses.A_REVERSE)
        self.put(y, 12, " Files ", curses.A_REVERSE if self.files_tab else dim)
        self.put(y, w - 4, "gt", dim)
        y += 1
        if self.files_tab:
            path = short_path(self.fdir)
            self.put(y, 1, path if width(path) <= w - 3 else "…" + path[-(w - 4):], bold)
            y += 1
            if self.fquery or self.mode == "search":
                self.put(y, 1, "/" + self.fquery + ("_" if self.mode == "search" else ""), bold)
                y += 1

        # filter tabs
        x = 1
        counts = {a: 0 for a in src.ORDER}
        for s in self.sessions:
            counts[s.agent] += 1
        for a in ([] if self.files_tab else [None] + src.ORDER):
            lab = "All" if a is None else "%s%d" % (src.AGENTS[a]["tag"], counts[a])
            attr = curses.A_REVERSE if a == self.agent_filter else (self.color.get(a, 0) if a else 0)
            self.put(y, x, lab, attr)
            x += len(lab) + 1
        y += 0 if self.files_tab else 1
        if not self.files_tab and (self.query or self.mode == "search"):
            self.put(y, 1, "/" + self.query + ("_" if self.mode == "search" else ""), bold)
            y += 1

        # session list
        ul = 0 if self.files_tab or self.mode == "help" else min(len(self.usage), max(0, h - 20))
        foot = 4 + ul                  # one line per agent that is running: its usage
        rows = max(1, h - y - foot)
        self.list_y, self.list_rows = y, rows
        if self.mode == "help":
            self.htop = max(0, min(getattr(self, "htop", 0), len(HELP) - rows))
            for i, line in enumerate(HELP[self.htop:self.htop + rows]):
                self.put(y + i, 1, line)
            if len(HELP) > rows:            # does not fit: j / k scroll
                self.put(y + rows + 1, 1, "-- j/k scroll, other key closes --", curses.A_BOLD)
        elif self.mode in ("web", "share"):
            self.draw_web(w)
        elif self.files_tab:
            self.draw_files(y, rows, w)
        else:
            self.sel = max(0, min(self.sel, len(self.view) - 1))
            self.top = max(min(self.top, self.sel), self.sel - rows + 1, 0)
            open_in = {p.key: p.slot for p in self.panes if p.key}
            vr = self.vis_range()
            home = self.folder_of()
            if not self.view:
                self.put(y + 1, 2, "no sessions" + (" match" if self.query or self.agent_filter else ""), dim)
            for i in range(rows):
                idx = self.top + i
                if idx >= len(self.view):
                    break
                s = self.view[idx]
                selected = idx == self.sel
                base = curses.A_REVERSE if selected else 0
                if s.agent == "folder":
                    right = "%d" % sum(1 for x in self.sessions if home.get(x.key) == s.id)
                    self.put(y + i, 0, " " * (w - 1), base)
                    self.put(y + i, 0, "★" if s.key in self.starred else " ",
                             base | (0 if selected else self.color["star"]))
                    self.put(y + i, 2, "▾" if s.id in self.open_folders else "▸", base | bold)
                    self.put(y + i, 4, clip(s.title + "/", w - 6 - len(right) - 1), base | bold)
                    self.put(y + i, w - 1 - len(right), right, base | (0 if selected else dim))
                    continue
                right = "▣%d" % open_in[s.key] if s.key in open_in else age(s.updated)
                right = shared.get(s.key, "") + right
                ind = 2 if s.key in home and not self.query else 0      # under its folder
                self.put(y + i, 0, " " * (w - 1), base)
                self.put(y + i, ind, "★" if s.key in self.starred else " ",
                         base | (0 if selected else self.color["star"]))
                self.put(y + i, ind + 2, src.AGENTS[s.agent]["tag"],
                         base | (0 if selected else self.color[s.agent]) | bold)
                marked = s.key in self.marked or bool(vr and vr[0] <= idx <= vr[1])
                if marked:
                    self.put(y + i, ind + 1, "✓", base | (0 if selected else self.color["open"]) | bold)
                room = w - 6 - ind - len(right) - 1
                self.put(y + i, ind + 4, self.slide("row", s.title, room) if selected else clip(s.title, room),
                         base | (bold if marked else 0))
                self.put(y + i, w - 1 - len(right), right,
                         base | (0 if selected else (self.color["open"] if s.key in open_in else dim)))

        if self.mode in ("web", "share"):
            scr.refresh()
            return

        # details of the selected session
        s = self.current()
        fy = h - foot
        self.put(fy, 0, "─" * (w - 1), dim)
        if self.files_tab:
            if self.files and self.mode != "help":
                name, is_dir, full, _fav = self.files[self.fsel]
                self.put(fy + 1, 1, short_path(full) + ("/" if is_dir else ""), dim)
                try:
                    st = os.stat(full)
                    size = "folder" if is_dir else "%d B" % st.st_size if st.st_size < 1024 else \
                        "%.1f kB" % (st.st_size / 1024) if st.st_size < 1 << 20 else "%.1f MB" % (st.st_size / (1 << 20))
                    self.put(fy + 2, 1, "%s · %s" % (size, time.strftime("%Y-%m-%d %H:%M",
                                                                           time.localtime(st.st_mtime))), dim)
                except OSError:
                    pass
        elif s and s.agent == "folder" and self.mode != "help":
            n = sum(1 for x in self.sessions if self.folder_of().get(x.key) == s.id)
            self.put(fy + 1, 1, "folder · %d session%s" % (n, "" if n == 1 else "s"), dim)
            self.put(fy + 2, 1, "⏎ open/close  m star  r rename  :rmdir", dim)
        elif s and self.mode != "help":
            if self.query and s.key in self.folder_of():        # found by a search: say where it is
                self.put(fy, w - 3 - width(clip(self.folder_of()[s.key], 16)) - 2,
                         " ▸ %s " % clip(self.folder_of()[s.key], 16), dim)
            self.put(fy + 1, 1, short_path(s.cwd) or "(folder unknown)", dim)
            self.put(fy + 2, 1, "%s · %s · %s" % (src.AGENTS[s.agent]["name"],
                     time.strftime("%Y-%m-%d %H:%M", time.localtime(s.updated)), s.id[-8:]), dim)

        # prompt / message line
        line, attr = "", bold
        opt = lambda a: "%s=%s" % (src.AGENTS[a]["tag"].lower(), a)
        if self.mode == "switch_agent":
            cur = self.current()
            others = [a for a in src.CODING if not cur or a != cur.agent]
            missing = [opt(a) for a in others if not src.find_bin(a)]
            line = "Continue in: " + " ".join([opt(a) for a in others if src.find_bin(a)] + ["Esc"])
            if missing:
                line += "   (not installed: %s)" % " ".join(missing)
        elif self.mode == "share_how":
            line = "Share:  w=watch only  t=may type  Esc"
        elif self.mode == "new_agent":
            missing = [opt(a) for a in src.ORDER if not src.find_bin(a)]
            line = "New: " + " ".join([opt(a) for a in src.ORDER if src.find_bin(a)] + ["s=shell"])
            if missing:                     # their keys exist too; say why they do nothing here
                line += "   (not installed: %s)" % " ".join(missing)
        elif self.mode == "new_dir":
            line = "Folder: " + self.text[-(w - 11):] + "_"
        elif self.mode == "cmd":
            line = ":" + self.text + "_"
        elif self.mode == "rename":
            line = "Name: " + self.text[-(w - 9):] + "_"
        elif self.mode == "move":
            line = "New folder: " + self.text[-(w - 15):] + "_"
        elif self.mode == "pick_folder":
            line = "j k choose  ⏎ move  n new folder  Esc"
        elif self.mode == "pick":
            line = "All windows are busy. Replace which one? 1-4, Esc cancels"
        elif self.mode == "close":
            line = "Close which window? 1-4 Esc"
        elif self.mode == "hide":
            line = "Hide which window? 1-4 Esc"
        elif self.mode == "list" and self.vis_range():
            vr = self.vis_range()
            line = "-- VISUAL LINE --  %d" % (vr[1] - vr[0] + 1)
        elif self.msg and time.time() < self.msg_until:
            line = self.msg
        elif self.marked:
            line = "%d selected: d delete  Esc clear" % len(self.marked)
        elif self.errors:
            line, attr = "! " + "; ".join("%s %s" % kv for kv in self.errors.items()), dim
        else:
            line, attr = ("⏎ open  - up  m favourite  a new session  / filter  gt sessions  :h help"
                          if self.files_tab else
                          ":h help  / search  a new  dd delete  r rename  m star  "
                          "t move to a folder  c continue in another agent  gt files"), dim
        typed = self.mode in ("new_dir", "cmd", "rename", "move")       # these follow what is typed instead
        for i, (agent, u) in enumerate(self.usage[:ul]):
            self.draw_usage(h - 1 - ul + i, w, agent, u)
        self.put(h - 1, 0, " " + (line if typed else self.slide("foot", line, w - 2)), attr)
        showcmd = self.count + {"\x17": "^W", "dg": "dg"}.get(self.op, self.op)
        if showcmd and self.mode == "list":                 # pending count / operator, like vim's showcmd
            self.put(h - 1, max(0, w - 2 - len(showcmd)), showcmd, bold)
        if self.mode == "pick_folder":
            self.draw_popup(w)
        scr.refresh()

    def refresh_usage(self):
        """Usage of the agents that have a window (open or hidden), in the order of the filter bar."""
        from . import usage
        active = {(p.key.split(":")[1] if p.key.startswith("new:") else p.key.split(":")[0])
                  for p in self.panes if p.key}
        self.usage = [(a, u) for a in src.ORDER if a in active for u in [usage.usage(a)] if u]
        # an agent that is asked in the background has no answer the first time: look again soon
        waiting = any(a in usage.READERS and a not in dict(self.usage) for a in active)
        self.usage_at = time.time() - (24 if waiting and time.time() - getattr(self, "usage_new", 0) < 60 else 0)
        if active != getattr(self, "usage_for", None):
            self.usage_for, self.usage_new, self.usage_at = active, time.time(), time.time() - 24

    def draw_usage(self, y, w, agent, u):
        """One line: the agent's letter, then a bar per limit ("5h ███░░░░ 42%") and when it starts
        again, or what the agent says. A line that is too long for the panel rolls, like a title."""
        dim = curses.A_DIM
        self.put(y, 1, src.AGENTS[agent]["tag"], self.color.get(agent, 0) | curses.A_BOLD)
        bars = u.get("bars") or []
        room = max(1, w - 4)
        parts = []                          # (text, attribute)
        bw = 8
        for label, used, reset in bars:
            used = max(0.0, min(100.0, used))
            full = int(round(bw * used / 100.0))
            colour = self.color["open"] if used < 70 else self.color["star"] if used < 90 else self.color["hot"]
            parts += [(label + " ", dim), ("█" * full, colour), ("░" * (bw - full), dim),
                      (" %d%%" % round(used), colour if used >= 70 else 0)]
            if reset and reset > time.time():
                left = reset - time.time()
                parts.append((" ↻ %dd" % round(left / 86400) if left >= 2 * 86400 else
                              " ↻ %dh%02d" % (left // 3600, left % 3600 // 60) if left >= 3600 else
                              " ↻ %dm" % (left // 60), dim))
            parts.append(("  ", 0))
        text = u.get("text") or u.get("plan") or ("limit reached" if u.get("warn") and bars else "")
        if text:
            parts.append((text, self.color["hot"] if u.get("warn") else dim))
        line = [(ch, a) for t, a in parts for ch in t]
        while line and line[-1][0] == " ":
            line.pop()
        # the same pace and pauses as the titles
        plain = "".join(ch for ch, _ in line)
        if len(plain) > room:
            start = self.slide_off("usage:" + agent, re.sub(r"\d", "0", plain), room)   # a figure that
        else:                                                                           # changes does not restart it
            start = 0
            self.slides.pop("usage:" + agent, None)
        x = 3
        for k, grp in itertools.groupby(line[start:start + room], key=lambda c: c[1]):
            t = "".join(ch for ch, _ in grp)
            self.put(y, x, t, k)
            x += len(t)

    def draw_web(self, w):
        """The whole panel: the QR code (dark on light, or cameras do not read it) and the addresses."""
        self.scr.erase()
        h = self.scr.getmaxyx()[0]
        code, urls, seal = self.web
        share = self.mode == "share"
        if not share:
            self.put(0, 1, "Open on your phone", curses.A_BOLD)
        y = 2
        if share:
            self.put(0, 1, "Share, for typing" if self.shared[2] else "Share, to watch only", curses.A_BOLD)
            for y, line in enumerate(textwrap.wrap(self.shared[1], w - 3)[:2], 1):
                self.put(y, 1, line)
            y += 2
        if code and len(code[0]) < w and len(code) + 4 < h:
            for line in code:
                self.put(y, max(0, (w - 1 - len(line)) // 2), line, self.color["qr"])
                y += 1
            y += 1
        for u in urls:
            for i in range(0, len(u), w - 3):
                self.put(y, 1, u[i:i + w - 3])
                y += 1
            y += 1
        if seal:
            n = min(32, w - 3)
            for line in textwrap.wrap("The browser warns once: open it anyway, or add /cert to the address. SHA-256:", w - 2) \
                    + [seal[i:i + n] for i in range(0, len(seal), n)]:
                self.put(y, 1, line, curses.A_DIM)
                y += 1
            y += 1
        if not share and urls:
            for line in textwrap.wrap("Key: " + urls[0].split("#t=")[-1], w - 3, break_on_hyphens=False):
                self.put(y, 1, line, curses.A_BOLD)
                y += 1
            y += 1
        if not share:
            say = ["Only who has the key gets in, and can type in your windows: keep it to yourself. "
                   "S on a session makes a link for others.", ":web newkey  :web off  Any key closes."]
        elif self.shared[2]:
            say = ["The link is copied. Who has it can type in this session, and so run commands as you: "
                   "only for people you trust with that. They must be in your network (or Tailscale).",
                   "x  stops sharing.  Another key closes."]
        else:
            say = ["The link is copied. Who has it can watch this session, but not type, and sees nothing else of "
                   "the deck. They must be in your network (or Tailscale).", "x  stops sharing.  Another key closes."]
        for text in say:
            for line in textwrap.wrap(text, w - 2):
                self.put(y, 1, line, curses.A_DIM)
                y += 1
            y += 1

    def draw_popup(self, w):
        """A box over the list: the folders to move to. The window is one curses screen, so a
        "dialog" is simply drawn last, on top of what is there."""
        bw, x0 = w - 1, 0                   # as wide as the panel: nothing of the list shows beside it
        rows = max(1, min(len(self.pop), self.list_rows - 3))
        top = max(0, min(self.pop_sel - rows + 1, len(self.pop) - rows)) if self.pop_sel >= rows else 0
        y0 = self.list_y + 1
        n = len(self.targets())
        title = " Move %s to " % ("%d sessions" % n if n != 1 else "session")
        home = self.folder_of()
        bold = curses.A_BOLD
        self.put(y0, x0, "┌" + title + "─" * (bw - 2 - width(title)) + "┐", bold)
        for i in range(rows):
            name, label = self.pop[top + i]
            sel = top + i == self.pop_sel
            count = "%d" % sum(1 for x in self.sessions if home.get(x.key) == name) if name else ""
            star = "★" if name and "folder:" + name in self.starred else " "
            text = "%s %s" % (star, clip(label + ("/" if name else ""), bw - 6 - len(count)))
            text += " " * max(0, bw - 3 - width(text) - len(count)) + count
            self.put(y0 + 1 + i, x0, "│", bold)
            self.put(y0 + 1 + i, x0 + 1, clip(text, bw - 3) + " ", curses.A_REVERSE if sel else 0)
            self.put(y0 + 1 + i, x0 + bw - 1, "│", bold)
        more = " %d more " % (len(self.pop) - rows) if len(self.pop) > rows else ""
        self.put(y0 + 1 + rows, x0, "└" + "─" * (bw - 2 - len(more)) + more + "┘", bold)

    # ------------------------------------------------------------ input

    def on_key(self, ch):
        m = self.mode
        esc = ch == "\x1b"
        if m == "help":
            step = {"j": 1, "k": -1, curses.KEY_DOWN: 1, curses.KEY_UP: -1, " ": 10, "\x06": 10, "\x02": -10}.get(ch)
            if step:
                self.htop = getattr(self, "htop", 0) + step
            else:
                self.mode, self.htop = "list", 0
        elif m in ("web", "share"):
            self.mode = "list"
            if m == "share" and ch == "x" and shares.remove(self.shared[0], self.shared[2]):
                self.note("no longer shared: the link is dead", 5)
        elif m == "share_how":
            self.mode = "list"
            if ch in ("w", "t"):
                self.share(write=ch == "t")
        elif m == "search":
            which = "fquery" if self.files_tab else "query"
            q = getattr(self, which)
            if ch in ("\n", "\r") or esc:
                self.mode = "list"
                if esc:
                    q = ""
            elif ch in ("\x7f", "\b", curses.KEY_BACKSPACE):
                q = q[:-1]
            elif ch == "\x15":
                q = ""
            elif isinstance(ch, str) and ch.isprintable():
                q += ch
            setattr(self, which, q)
            self.load_files() if self.files_tab else self.refilter()
        elif m == "switch_agent":                # c was typed: this key names the agent
            self.mode = "list"
            pick = next((a for a in src.CODING if isinstance(ch, str)
                         and ch.lower() == src.AGENTS[a]["tag"].lower()), None)
            s = self.current()
            if pick and s and pick == s.agent:
                self.note("it already is a %s session" % src.AGENTS[pick]["name"])
            elif pick:
                self.switch_session(s, pick)
        elif m == "new_agent":
            self.mode = "list"
            pick = next((a for a in src.ORDER if isinstance(ch, str)
                         and ch.lower() == src.AGENTS[a]["tag"].lower()), None)
            if ch in ("s", "S"):
                pick = "shell"
            if pick and pick != "shell" and src.AGENTS[pick].get("chat") and src.find_bin(pick):
                self.start_new(pick, "~")            # no folder to ask for: it does not work on files
            elif pick == "shell" or pick and src.find_bin(pick):
                s = self.current()
                self.new_agent, self.mode = pick, "new_dir"
                self.text = short_path(self.base_dir())
            elif pick:
                self.note("%s is not installed here" % src.AGENTS[pick]["name"])
        elif m in ("new_dir", "cmd", "rename", "move"):
            enter = ch in ("\n", "\r")
            back = ch in ("\x7f", "\b", curses.KEY_BACKSPACE)
            if esc or (m == "cmd" and back and not self.text):
                self.mode = "list"
                self.visual = None
            elif enter:
                self.mode = "list"
                if m == "new_dir":
                    self.start_new(self.new_agent, self.text)
                elif m == "cmd":
                    self.run_command(self.text)
                elif m == "move":
                    self.move_to(self.text, self.targets()) if self.text.strip() else None
                else:
                    self.rename_current(self.text)
            elif back:
                self.text = self.text[:-1]
            elif ch == "\x15":                       # Ctrl-U clears the line
                self.text = ""
            elif ch == "\x17":                       # Ctrl-W deletes a word
                self.text = re.sub(r"\S*\s*$", "", self.text)
            elif ch == "\t" and m == "new_dir":
                self.complete_dir()
            elif ch == "\t" and m == "move":
                self.complete_folder()
            elif isinstance(ch, str) and ch.isprintable():
                self.text += ch
        elif m == "pick_folder":
            n = len(self.pop)
            if ch in ("j", curses.KEY_DOWN, "\x0e", "\t"):
                self.pop_sel = (self.pop_sel + 1) % n
            elif ch in ("k", curses.KEY_UP, "\x10", curses.KEY_BTAB):
                self.pop_sel = (self.pop_sel - 1) % n
            elif ch in ("g", curses.KEY_HOME):
                self.pop_sel = 0
            elif ch in ("G", curses.KEY_END):
                self.pop_sel = n - 1
            elif ch in ("\n", "\r", curses.KEY_ENTER, "l", "n", "+"):
                name = None if ch in ("n", "+") else self.pop[self.pop_sel][0]
                if name is None:            # a new one: ask for its name on the bottom line
                    self.mode, self.text = "move", ""
                else:
                    self.mode = "list"
                    self.move_to(name, self.targets())
            else:                           # Esc, q, t, anything else: leave things as they are
                self.mode = "list"
        elif m in ("pick", "close", "hide"):
            self.mode = "list"
            if isinstance(ch, str) and ch and ch in "123456789":
                k = int(ch)
                p = t.slots(self.panes).get(k)
                if m == "hide":
                    if p and p.key:
                        t.hide_slot(p.id)
                elif m == "close":
                    if p and p.key:
                        t.close_slot(p.id)
                elif p and self.pending:
                    t.focus(k)                       # un-park it first if it was hidden
                    self.panes = t.panes()
                    self.launch(*self.pending, slot=k)
            self.pending = None
        else:
            self.on_list_key(ch)

    def complete_dir(self):
        p = os.path.expanduser(self.text)
        head, tail = os.path.split(p)
        try:
            names = sorted(n for n in os.listdir(head or "/")
                           if n.startswith(tail) and os.path.isdir(os.path.join(head, n))
                           and (tail.startswith(".") or not n.startswith(".")))
        except OSError:
            return
        if names:
            common = os.path.commonprefix(names)
            full = os.path.join(head, common) + ("/" if len(names) == 1 else "")
            self.text = short_path(full)

    def on_list_key(self, ch):
        """Normal mode. Counts and operators work as in vim: 5j, 3dd, dG, 12G, 2^Ww."""
        n = self.nrows
        rows = max(2, getattr(self, "list_rows", 10))
        if ch == curses.KEY_MOUSE:
            return self.on_mouse()
        if isinstance(ch, str) and ch.isdigit() and (ch != "0" or self.count):
            self.count += ch
            return
        cnt = int(self.count) if self.count else None
        self.count = ""
        op, self.op = self.op, ""
        if op:
            return self.on_pending(op, ch, cnt)
        c1 = cnt or 1
        vr = self.vis_range()
        cur = self.current()

        if ch in ("j", curses.KEY_DOWN, "\x0e") or (ch == "n" and self.active_query):
            self.move(self.pos + c1)
        elif ch in ("k", curses.KEY_UP, "\x10") or (ch == "N" and self.active_query):
            self.move(self.pos - c1)
        elif ch in (curses.KEY_NPAGE, "\x06"):
            self.move(self.pos + c1 * (rows - 1))
        elif ch in (curses.KEY_PPAGE, "\x02"):
            self.move(self.pos - c1 * (rows - 1))
        elif ch == "\x04":
            self.move(self.pos + rows // 2)
        elif ch == "\x15":
            self.move(self.pos - rows // 2)
        elif ch in ("G", curses.KEY_END):
            self.move(cnt - 1 if cnt else n - 1)
        elif ch == curses.KEY_HOME:
            self.move(0)
        elif ch == "H":
            self.move(self.first + c1 - 1)
        elif ch == "M":
            self.move(self.first + min(rows, n - self.first) // 2)
        elif ch == "L":
            self.move(min(n - 1, self.first + rows - 1) - c1 + 1)
        elif self.files_tab:
            self.on_files_key(ch)
        elif ch in ("n", "N"):
            self.note("E35: No previous search pattern")
        elif ch == "d" and (vr or self.marked):              # a selection is deleted at once
            self.delete_selection()
        elif ch == "-" and cur and (cur.agent == "folder" or cur.key in self.folder_of()) and not self.query:
            self.toggle_folder(cur.id if cur.agent == "folder" else self.folder_of()[cur.key], False)
        elif ch == "t" and self.targets():                   # to a folder: a box with the folders opens
            self.ask_folder()
        elif cur and cur.agent == "folder" and not vr and ch in ("c", " ", "y", "t") + SWITCH_OLD:
            self.note("that is a folder: Enter opens or closes it", 3)
        elif ch == "c" and cur and not vr:                   # continue it elsewhere: ask where first
            self.mode = "switch_agent"
        elif ch in SWITCH_OLD and cur and not vr:
            self.note("c, then the agent: continue in another agent", 4)
        elif ch in ("g", "d", "y", "Z", "f", "\x17"):  # wait for the second key
            self.op, self.opcount = ch, cnt
        elif ch in ("\n", "\r", curses.KEY_ENTER):
            if cur:
                self.visual = None
                self.open_session(cur)
        elif ch == "a":
            self.mode = "new_agent"
        elif ch == "O":                                      # where it used to be: too close to o
            self.note("a  starts a new session", 4)
        elif ch == "m" and cur:
            if vr:                                           # star the whole selection
                self.starred |= {s.key for s in self.targets()}
                self.visual = None
                self.save()
                self.refilter()
            else:
                self.toggle_star()
        elif ch == "r" and cur:
            self.mode, self.text = "rename", cur.title
        elif ch == "S" and cur and not vr:                   # asks what the others may do
            self.mode = "share_how"
        elif ch in ("V", "v") and cur:
            self.visual = None if vr else cur.key
        elif ch == "u":
            self.undo_delete()
        elif ch in ("/", "?"):
            self.mode = "search"
        elif ch == ":":
            self.mode, self.text = "cmd", "'<,'>" if vr else ""
        elif ch == " " and cur:
            self.marked.symmetric_difference_update({cur.key})
            self.move(self.sel + 1)
        elif ch == "\x1b":
            if vr:
                self.visual = None
            elif self.marked:
                self.marked.clear()
            elif self.query:
                self.query = ""
                self.refilter()
            elif cur and cur.key in self.folder_of():        # in an open folder: close it
                self.toggle_folder(self.folder_of()[cur.key], False)
        elif ch == "\x0c":
            self.reload()
            self.note("%d sessions" % len(self.sessions), 2)
        elif ch == curses.KEY_F1:
            self.mode = "help"
        elif ch == "q":
            self.note("Type  :q  to detach,  :qa!  to stop all", 6)
        elif ch in ("\t", curses.KEY_BTAB):                  # next / previous agent filter
            opts = [None] + src.ORDER
            self.set_filter(opts[(opts.index(self.agent_filter) + (1 if ch == "\t" else -1)) % len(opts)])

    def on_pending(self, op, ch, cnt):
        """Second key of dd dj dk dG dgg, gg, cc, yy, ZZ, f{agent}, Ctrl-W {w c o s v}."""
        n = self.nrows
        given = cnt if self.opcount is None else self.opcount * (cnt or 1)
        total = given or 1
        sel = self.sel
        cur = self.current()
        if op == "g":
            if ch == "g":
                self.move(given - 1 if given else 0)
            elif ch in ("t", "T"):                           # next tab: Sessions <-> Files
                if self.files_tab:
                    self.tab = "sessions"
                else:
                    self.chdir(self.fdir)
            elif ch == "f" and not self.files_tab:           # go to the session's folder
                self.chdir(self.base_dir())
            elif ch == "h" and self.files_tab:               # netrw: toggle dot files
                self.fhidden = not self.fhidden
                self.load_files()
        elif op == "d":
            if ch == "d":
                rows = self.view[sel:sel + total]
            elif ch in ("j", curses.KEY_DOWN):
                rows = self.view[sel:sel + total + 1]
            elif ch in ("k", curses.KEY_UP):
                lo = max(0, sel - total)
                rows, self.sel = self.view[lo:sel + 1], lo
            elif ch == "G":
                lo, hi = sorted((sel, given - 1 if given else n - 1))
                rows, self.sel = self.view[lo:hi + 1], lo
            elif ch == "g":
                self.op = "dg"
                return
            else:
                return
            self.delete_list(rows)
        elif op == "dg":
            if ch == "g":
                self.sel = 0
                self.delete_list(self.view[:sel + 1])
        elif op == "y":
            if ch == "y" and cur:
                self.yank()
        elif op == "Z":
            if ch == "Z":
                t.tmux("detach-client")
        elif op == "f":
            agent = next((a for a in src.ORDER if isinstance(ch, str)
                          and ch.lower() == src.AGENTS[a]["tag"].lower()), None)
            if agent or ch == "a":
                self.set_filter(agent)
        elif op == "\x17":
            if ch in ("w", "l", "\x17", curses.KEY_RIGHT):
                t.focus(given or 1)
            elif ch == "c":
                p = t.slots(self.panes).get(given) if given else None
                if p and p.key:
                    t.close_slot(p.id)
                elif not given:
                    self.mode = "close"
            elif ch == "o":
                t.apply_layout(1)
            elif ch in ("s", "v"):
                t.apply_layout(2)

    def on_mouse(self):
        try:
            _, _x, y, _, b = curses.getmouse()
        except curses.error:
            return
        if b & getattr(curses, "BUTTON4_PRESSED", 0):
            self.pos = max(0, self.pos - 3)
        elif b & getattr(curses, "BUTTON5_PRESSED", 0x200000):
            self.pos = min(self.nrows - 1, self.pos + 3)
        elif self.list_y <= y < self.list_y + self.list_rows and self.first + y - self.list_y < self.nrows:
            self.pos = self.first + y - self.list_y
            if b & curses.BUTTON1_DOUBLE_CLICKED:
                if self.files_tab:
                    self.on_files_key("\n")
                elif self.current():
                    self.open_session(self.current())

    # ------------------------------------------------------------ main loop

    def run(self):
        curses.curs_set(0)
        curses.use_default_colors()
        many = curses.COLORS >= 256
        self.color = {}
        for i, (name, fg) in enumerate((("claude", 208 if many else curses.COLOR_YELLOW),
                                         ("opencode", curses.COLOR_CYAN),
                                         ("copilot", curses.COLOR_MAGENTA),
                                         ("cursor", 75 if many else curses.COLOR_BLUE),
                                         ("codex", 149 if many else curses.COLOR_GREEN),
                                         ("star", 220 if many else curses.COLOR_YELLOW),
                                         ("open", curses.COLOR_GREEN), ("shell", curses.COLOR_GREEN),
                                         ("m365", 39 if many else curses.COLOR_CYAN),
                                         ("perplexity", 37 if many else curses.COLOR_CYAN),
                                         ("edit", curses.COLOR_GREEN),
                                         ("hot", 196 if many else curses.COLOR_RED)), 1):
            curses.init_pair(i, fg, -1)
            self.color[name] = curses.color_pair(i)
        curses.init_pair(30, 16 if many else curses.COLOR_BLACK, 231 if many else curses.COLOR_WHITE)
        self.color["qr"] = curses.color_pair(30)
        curses.mousemask(curses.ALL_MOUSE_EVENTS)
        curses.mouseinterval(250)
        self.scr.timeout(1000)
        self.scr.keypad(True)

        from . import __main__ as launcher
        launcher.configure()                # key bindings of the code that runs now, not of the one that started the deck
        t.apply_layout("auto")
        self.poll()
        self.reload()
        stamp = code_stamp()
        polled = time.time()
        while True:
            self.draw()
            self.scr.timeout(int(SLIDE_STEP * 1000) if self.sliding else 1000)
            try:
                ch = self.scr.get_wch()
            except curses.error:
                ch = None                            # timeout: periodic refresh
            except KeyboardInterrupt:
                ch = "q"
            if ch == curses.KEY_RESIZE:
                continue
            if ch is None and time.time() - polled < 0.9:
                continue                             # only a step of sliding text
            polled = time.time()
            if ch is not None:
                self.on_key(ch)
            elif self.mode == "list" and not (self.op or self.fresh() or self.marked or self.visual):
                restart_if_updated(stamp)   # idle: pick up a `git pull` without restarting the deck
            typing = self.mode in ("new_dir", "move")    # tmux leaves Tab to us while a folder is typed
            if typing != self.typing:
                self.typing = typing
                t.tmux("set-option", "-p", "-t", os.environ.get("TMUX_PANE", ""), "@adeck_typing",
                       "1" if typing else "0")
            self.poll()
            self.watch_idle()
            if time.time() - self.usage_at > 30:
                self.refresh_usage()
            if time.time() - self.last_load > (3 if self.fresh() else 15):
                self.reload()
            if self.drop_typed:             # a held dd repeats faster than sessions are deleted: what
                self.drop_typed = False     # piled up meanwhile was typed at a list that has changed
                self.draw()                 # since, and would go on deleting after the key is let go
                curses.flushinp()


def code_stamp():
    """Changes when agentdeck's own source changes (git pull, an edited file)."""
    d = os.path.dirname(os.path.abspath(__file__))
    out = []
    for name in sorted(os.listdir(d)):
        if name.endswith(".py"):
            st = os.stat(os.path.join(d, name))
            out.append((name, st.st_mtime_ns, st.st_size))
    return out


def new_code(started_with):
    """The source has changed, and the files are complete and compile."""
    try:
        now = code_stamp()
        if now == started_with:
            return False
        d = os.path.dirname(os.path.abspath(__file__))
        for name, _m, _s in now:
            with open(os.path.join(d, name), encoding="utf-8") as f:
                compile(f.read(), name, "exec")
    except (OSError, SyntaxError, ValueError):
        return False                        # half-written or broken: keep running the old code
    return True


def restart_if_updated(started_with):
    """Re-exec the sidebar on new code."""
    if not new_code(started_with):
        return
    curses.endwin()
    os.execv(sys.executable, [sys.executable, "-m", "agentdeck.sidebar"])


def main():
    curses.wrapper(lambda scr: Sidebar(scr).run())


if __name__ == "__main__":
    main()
