#!/usr/bin/env python3
"""Copy the Claude Code sessions of Windows into WSL, so that they are listed and can be resumed here.

    tools/import_windows_claude.py [--from /mnt/c/Users/NAME/.claude] [--dry-run]

Claude Code keeps a session in ~/.claude/projects/<folder name with - for every other character>/<id>.jsonl
and only finds it again from that folder. A Windows session was made in C:\\some\\folder; here the same
folder is /mnt/c/some/folder. Each session is therefore copied into the project of the /mnt path, with the
folder recorded in its lines changed to match. Its side folder (sub-agents, tool results) comes along.

Nothing on the Windows side is changed. Running it again copies what is new there and refreshes sessions
that went on in Windows, except the ones that have been continued in WSL since: those are left alone.
"""
import argparse
import glob
import json
import os
import re
import shutil
import sys

HOME = os.path.expanduser("~")
DEST = os.path.join(os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(HOME, ".claude"), "projects")
MANIFEST = os.path.join(os.environ.get("XDG_DATA_HOME") or os.path.join(HOME, ".local/share"),
                        "agentdeck", "import-windows.json")
CWD = re.compile(r'"cwd":("(?:[^"\\]|\\.)*")')
DRIVE = re.compile(r"^([A-Za-z]):[\\/]")


def wsl_path(win):
    """C:\\claude\\x -> /mnt/c/claude/x; anything else is returned as it is."""
    m = DRIVE.match(win)
    if not m:
        return win
    return "/mnt/%s/%s" % (m.group(1).lower(), win[3:].replace("\\", "/").strip("/"))


def project_name(path):
    return re.sub(r"[^A-Za-z0-9]", "-", path)


def convert(src, dst):
    """Copy a transcript with its folder fields changed; keeps the file's times."""
    def fix(m):
        try:
            return '"cwd":' + json.dumps(wsl_path(json.loads(m.group(1))))
        except ValueError:
            return m.group(0)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    tmp = dst + ".importing"
    with open(src, encoding="utf-8", errors="surrogateescape", newline="") as fi, \
            open(tmp, "w", encoding="utf-8", errors="surrogateescape", newline="") as fo:
        for line in fi:
            fo.write(CWD.sub(fix, line) if '"cwd":"' in line else line)
    shutil.copystat(src, tmp)
    os.replace(tmp, dst)


def first_cwd(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        for n, line in enumerate(f):
            m = CWD.search(line)
            if m:
                try:
                    return json.loads(m.group(1))
                except ValueError:
                    pass
            if n > 2000:
                break
    return ""


def copy_side(src, dst):
    for root, _dirs, files in os.walk(src):
        out = os.path.join(dst, os.path.relpath(root, src))
        os.makedirs(out, exist_ok=True)
        for name in files:
            a, b = os.path.join(root, name), os.path.join(out, name)
            if name.endswith(".jsonl"):
                convert(a, b)
            else:
                shutil.copy2(a, b)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--from", dest="src", help="the Windows .claude folder (default: every /mnt/c/Users/*/.claude)")
    ap.add_argument("--dry-run", action="store_true", help="say what would be copied, copy nothing")
    args = ap.parse_args()
    homes = [args.src] if args.src else sorted(glob.glob("/mnt/[a-z]/Users/*/.claude"))
    homes = [h for h in homes if os.path.isdir(os.path.join(h, "projects"))]
    if not homes:
        sys.exit("no Windows .claude folder with sessions found; give one with --from")
    try:
        seen = json.load(open(MANIFEST))
    except Exception:
        seen = {}
    new = fresh = same = kept = failed = 0
    gone = set()
    for home in homes:
        for src in sorted(glob.glob(os.path.join(home, "projects", "*", "*.jsonl"))):
            sid = os.path.basename(src)[:-6]
            win = first_cwd(src)
            if not DRIVE.match(win):
                failed += 1
                print("skipped (no Windows folder recorded): %s" % src)
                continue
            cwd = wsl_path(win)
            dst = os.path.join(DEST, project_name(cwd), sid + ".jsonl")
            mtime = os.path.getmtime(src)
            if os.path.exists(dst):
                if abs(os.path.getmtime(dst) - mtime) < 1:
                    same += 1
                    continue
                if sid not in seen or abs(os.path.getmtime(dst) - seen[sid]) >= 1:
                    kept += 1               # not ours, or continued here since it was copied
                    print("left alone (changed in WSL): %s  %s" % (sid, cwd))
                    continue
                fresh += 1
            else:
                new += 1
            if not os.path.isdir(cwd):
                gone.add(cwd)
            if args.dry_run:
                continue
            try:
                convert(src, dst)
                if os.path.isdir(src[:-6]):
                    copy_side(src[:-6], dst[:-6])
                seen[sid] = os.path.getmtime(dst)
            except OSError as e:
                failed += 1
                print("failed: %s: %s" % (src, e))
    if not args.dry_run:
        os.makedirs(os.path.dirname(MANIFEST), exist_ok=True)
        json.dump(seen, open(MANIFEST, "w"))
    print("%s%d new, %d refreshed, %d already up to date, %d left alone, %d failed" % (
        "would copy: " if args.dry_run else "", new, fresh, same, kept, failed))
    if gone:
        print("%d folder%s of these sessions cannot be reached from WSL; the sessions are listed, "
              "but resuming needs the folder:" % (len(gone), "" if len(gone) == 1 else "s"))
        for g in sorted(gone):
            print("  " + g)


if __name__ == "__main__":
    main()
