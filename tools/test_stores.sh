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
con = s._ro(victim.path); v2 = "session_v2" in s._tables(con); con.close()
if v2:      # opencode 2 deletes through its background service, which would act on the real data
    print("skipped: opencode 2 store, delete goes through the opencode CLI")
else:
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
echo "== codex synthetic store"
python3 - $T <<'EOF'
import json, os, sys
home = sys.argv[1] + "/codex"; d = home + "/sessions/2026/12/19"; os.makedirs(d)
os.environ["CODEX_HOME"] = home; os.environ["XDG_DATA_HOME"] = sys.argv[1] + "/data"
msg = lambda role, kind, text: {"type": "response_item", "payload": {"type": "message", "role": role, "content": [{"type": kind, "text": text}]}}
def rollout(sid, rows, source="cli"):
    rows = [{"type": "session_meta", "payload": {"id": sid, "timestamp": "2026-12-19T08:00:00.000Z", "cwd": "/tmp", "source": source}}] + rows
    open("%s/rollout-2026-12-19T08-00-00-%s.jsonl" % (d, sid), "w").write("".join(json.dumps(r) + "\n" for r in rows))
head = [msg("developer", "input_text", "<permissions instructions>"), msg("user", "input_text", "# AGENTS.md instructions for /tmp\n...")]
rollout("aaaaaaaa-0000-7000-8000-000000000001", head + [
    msg("user", "input_text", "Fix the parser"), {"type": "event_msg", "payload": {"type": "user_message", "message": "Fix the parser"}},
    {"type": "response_item", "payload": {"type": "reasoning", "summary": [], "encrypted_content": "x"}},
    {"type": "response_item", "payload": {"type": "function_call", "name": "shell", "arguments": "{\"command\":[\"ls\"]}", "call_id": "c1"}},
    {"type": "response_item", "payload": {"type": "function_call_output", "call_id": "c1", "output": "a.py\nb.py"}},
    msg("assistant", "output_text", "Done."), {"type": "event_msg", "payload": {"type": "agent_message", "message": "Done."}}])
rollout("aaaaaaaa-0000-7000-8000-000000000002", head)                                   # no prompt yet
rollout("aaaaaaaa-0000-7000-8000-000000000003", head + [msg("user", "input_text", "sub task")], {"subagent": "review"})
from agentdeck import sources as s
a = [x for x in s.load_codex() if x.path.startswith(home)]
print(len(a), "session (want 1):", [(x.id[-4:], x.title, x.cwd) for x in a])
print(s.transcript(a[0]))
print(s.command("codex", a[0].id))
print(s.delete(a[0]), "left:", len([x for x in s.load_codex() if x.path.startswith(home)]))
EOF
echo "== Copilot 365 synthetic store"
python3 - $T <<'EOF'
import json, os, sys
home = sys.argv[1] + "/m365"; os.makedirs(home + "/chats")
os.environ["COPILOT_TUI_HOME"] = home; os.environ["XDG_DATA_HOME"] = sys.argv[1] + "/data2"
def chat(cid, rows, **meta):
    rows = [dict({"type": "chat", "conversationId": cid, "created": "2026-12-19T08:00:00Z"}, **meta)] + rows
    open("%s/chats/%s.jsonl" % (home, cid), "w").write("".join(json.dumps(r) + "\n" for r in rows))
m = lambda role, text: {"type": "message", "role": role, "text": text, "time": "2026-12-19T08:00:05Z"}
chat("c-0001", [m("user", "When is the next\nboard meeting?"), m("assistant", "On **Tuesday**.")])
chat("c-0002", [m("user", "hello"), {"type": "title", "title": "Greeting"}], title="first title")
chat("c-0003", [])                                                                       # nothing asked yet
from agentdeck import sources as s
a = sorted(s.load_m365(), key=lambda x: x.id)
print(len(a), "chats (want 2):", [(x.id, x.title, x.cwd) for x in a])
print(s.transcript(a[0]))
print(s.command("m365", a[0].id) or "copilot-tui not installed")
print(s.delete(a[0]), "left:", len(s.load_m365()))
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
