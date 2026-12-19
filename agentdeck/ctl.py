"""Helper invoked by tmux key bindings and hooks: focus N | next | relayout | cycle | auto | side | hide PANE."""
import sys

from . import tmuxctl as t


def main(argv):
    cmd = argv[0] if argv else "relayout"
    if cmd == "focus":
        t.focus(int(argv[1]))
    elif cmd == "next":
        t.focus_next()
    elif cmd == "cycle":
        sb = t.sidebar()
        cur = sb.layout if sb else 2
        t.apply_layout(t.LAYOUTS[(t.LAYOUTS.index(cur) + 1) % len(t.LAYOUTS)] if cur in t.LAYOUTS else 2)
    elif cmd == "hide":
        t.hide_slot(argv[1])
    elif cmd == "side":
        t.toggle_side()
    elif cmd == "auto":
        t.apply_layout("auto")
    else:
        t.apply_layout()


if __name__ == "__main__":
    main(sys.argv[1:])
