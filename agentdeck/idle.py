"""Placeholder shown in an agent window that has nothing running."""
import os
import select
import shutil
import subprocess
import sys
import termios
import time
import tty

from .tmuxctl import pycmd, tmux

PANE = os.environ.get("TMUX_PANE", "")


def set_opts(key="", label=""):
    """Tag this window as an empty one, or as a shell.

    Only while it is ours, which tmux looks at in the same go: an agent may take the window while
    this program is still starting, and the agent's tags must not be wiped by a late command."""
    ours = "#{||:#{==:#{pane_pid},%d},#{==:#{pane_pid},%d}}" % (os.getpid(), os.getppid())
    cmds = []
    for opt, val in (("@adeck_key", key), ("@adeck_label", label), ("@adeck_cwd", ""), ("@adeck_hidden", "")):
        cmds.append("set-option -p%s -t %s %s %s" % ("" if val else " -u", PANE, opt, val))
    tmux("if-shell", "-F", "-t", PANE, ours, " ; ".join(cmds))


def shrink():
    """This window stopped being used: let the deck drop the split it no longer needs.

    Run by the tmux server, not here: the relayout may remove this very pane."""
    tmux("run-shell", "-b", pycmd("agentdeck.ctl", "auto"))


def draw(note):
    cols, rows = shutil.get_terminal_size()
    slot = tmux("display-message", "-p", "-t", PANE, "#{@adeck_slot}") or "?"
    lines = ["Window %s is empty" % slot, "",
             "Pick a session on the left and press Enter,",
             "or press a there to start a new one.", "",
             "Enter here opens a shell."]
    if note:
        lines += ["", note]
    out = ["\033[2J\033[H\033[?25l"]          # on the alternate screen: nothing goes into the scrollback
    top = max(0, (rows - len(lines)) // 2)
    for i, l in enumerate(lines):
        style = "\033[1m" if i == 0 else "\033[2m"
        out.append("\033[%d;%dH%s%s\033[0m" % (top + i + 1, max(1, (cols - len(l)) // 2 + 1), style, l[:cols]))
    sys.stdout.write("".join(out))
    sys.stdout.flush()


def main():
    code = sys.argv[1] if len(sys.argv) > 1 else ""
    note = "(previous agent exited with status %s)" % code if code not in ("", "0") else ""
    set_opts()
    if code:                                # started because an agent exited (not a fresh window)
        shrink()
    fd = sys.stdin.fileno()
    saved = termios.tcgetattr(fd)
    while True:
        sys.stdout.write("\033[?1049h")
        tty.setcbreak(fd)
        try:
            draw(note)
            r, _, _ = select.select([fd], [], [], 2.0)      # redraw also picks up resizes
            ch = os.read(fd, 64) if r else b""
        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, saved)
        if ch in (b"\r", b"\n"):
            sys.stdout.write("\033[?1049l\033[2J\033[H\033[?25h")
            sys.stdout.flush()
            set_opts("shell:%d" % (time.time() * 1000), "shell")
            subprocess.call([os.environ.get("SHELL", "/bin/bash")])
            set_opts()
            shrink()
            note = ""


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
