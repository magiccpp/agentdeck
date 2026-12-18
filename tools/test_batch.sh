#!/bin/bash
# Batch delete vs `opencode session delete`: same rows gone, database still sound. Uses copies only.
export PATH="$(ls -d $HOME/.nvm/versions/node/*/bin | tail -1):$PATH"
cd "$(dirname "$0")/.."; export PYTHONPATH=$PWD
A=$(mktemp -d); B=$(mktemp -d)
for T in $A $B; do mkdir -p $T/opencode; cp ~/.local/share/opencode/opencode.db* $T/opencode/; done
cat > $A/t.py <<'PY'
import sqlite3, os, sys, time, json
from agentdeck import sources as s
db = os.environ["XDG_DATA_HOME"] + "/opencode/opencode.db"
def counts():
    c = sqlite3.connect(db)
    tabs = [r[0] for r in c.execute("select name from sqlite_master where type='table' and name not like 'search%' and name not like 'sqlite%'")]
    out = {t: c.execute("select count(*) from `%s`" % t).fetchone()[0] for t in tabs}
    out["_integrity"] = c.execute("pragma integrity_check").fetchone()[0]
    out["_fk_violations"] = len(c.execute("pragma foreign_key_check").fetchall())
    c.close(); return out
ids = [x.id for x in sorted(s.load_opencode(), key=lambda x: x.id)][:int(sys.argv[2])]
t0 = time.time()
done, err = (s._opencode_cli_delete if sys.argv[1] == "cli" else s.delete_opencode_batch)(ids)
print(sys.argv[1], "deleted", len(done), "of", len(ids), "in %.2fs" % (time.time() - t0), err)
json.dump(counts(), open(sys.argv[3], "w"), sort_keys=True)
PY
N=${1:-20}
XDG_DATA_HOME=$A python3 $A/t.py cli $N $A/out.json
XDG_DATA_HOME=$B python3 $A/t.py sql $N $B/out.json
cat $B/out.json; echo
cmp $A/out.json $B/out.json && echo "IDENTICAL row counts in every table"
XDG_DATA_HOME=$B opencode session list 2>&1 | head -4
rm -rf $A $B
