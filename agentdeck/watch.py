"""Is a window idle? Looks at what its terminal shows and at the processes running in it."""
import hashlib
import os

from .tmuxctl import tmux

TICK = os.sysconf("SC_CLK_TCK")
SETTLE = 60          # seconds after its start in which an agent brings up its own helpers
BUSY_CPU = 0.03      # share of one core, over the time between two looks, that counts as working


def screen(pane_id):
    """Fingerprint of what the pane shows: it changes while an agent works or the user types."""
    return hashlib.md5(tmux("capture-pane", "-p", "-t", pane_id).encode()).hexdigest()[:12]


def _stat(pid):
    """(parent pid, cpu ticks used, start in ticks after boot) of a process, or None."""
    try:
        with open("/proc/%s/stat" % pid) as f:
            f = f.read().rsplit(")", 1)[1].split()      # the name before it may hold spaces
        return int(f[1]), int(f[11]) + int(f[12]), int(f[19])
    except (OSError, IndexError, ValueError):
        return None


def tree(root):
    """(cpu ticks of the process and all below it, number of them started later than
    SETTLE seconds after it). The late ones are what the agent runs for the user:
    commands, builds, servers left in the background."""
    procs = {}
    for name in os.listdir("/proc"):
        if name.isdigit():
            st = _stat(name)
            if st:
                procs[int(name)] = st
    if root not in procs:
        return 0, 0
    kids = {}
    for pid, (ppid, _cpu, _start) in procs.items():
        kids.setdefault(ppid, []).append(pid)
    cpu = late = 0
    todo, born = [root], procs[root][2]
    while todo:
        pid = todo.pop()
        cpu += procs[pid][1]
        late += procs[pid][2] > born + SETTLE * TICK
        todo += kids.get(pid, [])
    return cpu, late
