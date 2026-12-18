#!/bin/bash
# Offline checks: opencode delete against a copy of the database, cursor parser
# against a synthetic store, and layout strings against tmux itself.
export PATH="$HOME/.local/bin:$(ls -d $HOME/.nvm/versions/node/*/bin 2>/dev/null | tail -1):$PATH"
cd "$(dirname "$0")/.."
T=$(mktemp -d)
echo "== opencode delete on a copy"
mkdir -p $T/data/opencode && cp ~/.local/share/opencode/opencode.db* $T/data/opencode/
XDG_DATA_HOME=$T/data python3 - <<'EOF'
from agentdeck import sources as s
a = s.load_opencode(); victim = min(a, key=lambda x: x.updated)
print("before", len(a), "deleting", victim.id, victim.title)
print(s.delete(victim))
b = s.load_opencode(); print("after", len(b), "still there:", any(x.id == victim.id for x in b))
EOF
echo "real db untouched: $(python3 -c "
from agentdeck import sources as s; print(len(s.load_opencode()))")"
echo "== cursor synthetic store"
python3 - $T <<'EOF'
import sqlite3, json, os, sys, hashlib
base = sys.argv[1] + "/cursor"; cwd = os.path.expanduser("~")
d = "%s/chats/%s/11111111-2222-3333-4444-555555555555" % (base, hashlib.md5(cwd.encode()).hexdigest())
os.makedirs(d); c = sqlite3.connect(d + "/store.db")
c.execute("create table meta(key text primary key, value text)"); c.execute("create table blobs(id text, data blob)")
c.execute("insert into meta values('0', ?)", (json.dumps({"agentId": "x", "name": "Fix the parser", "createdAt": 1797500000000}).encode().hex(),))
c.commit(); c.close()
os.environ["CURSOR_CONFIG_DIR"] = base
from agentdeck import sources as s
print(s.load_cursor())
EOF
echo "== layout strings accepted by tmux"
python3 - <<'EOF'
import subprocess
from agentdeck import tmuxctl as t
tm = lambda *a: subprocess.run(["tmux", "-L", "adlay"] + list(a), capture_output=True, text=True)
for W, H in ((200, 50), (140, 40), (80, 24), (301, 77)):
    for n in (1, 2, 3, 4):
        tm("-f", "/dev/null", "new-session", "-d", "-s", "w%dx%d" % (W, n), "-x", str(W), "-y", str(H), "sleep 99")
        for _ in range(n): tm("split-window", "-d", "sleep 99"); tm("select-layout", "tiled")
        tgt = "w%dx%d" % (W, n)
        r = tm("select-layout", "-t", tgt, t.layout_string(W, H, n))
        sizes = tm("list-panes", "-t", tgt, "-F", "#{pane_width}x#{pane_height}").stdout.split()
        print(W, H, n, "ok" if r.returncode == 0 else "FAIL " + r.stderr.strip(), sizes)
tm("kill-server")
EOF
rm -rf $T
