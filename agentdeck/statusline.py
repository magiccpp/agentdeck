"""Status line hook for the Claude Code sessions the deck starts.

Claude Code hands its status line command a JSON document that carries the account's usage
(`rate_limits`: the 5-hour and the 7-day window). This keeps it for the left panel and prints
nothing, so the session itself looks as before.
"""
import json
import os
import sys
import time


def main():
    try:
        d = json.load(sys.stdin)
        limits = d.get("rate_limits")
        if isinstance(limits, dict) and limits:
            from . import sources as src
            path = os.path.join(src.data_dir(), "usage-claude.json")
            tmp = "%s.%d" % (path, os.getpid())
            json.dump({"at": time.time(), "rate_limits": limits}, open(tmp, "w"))
            os.replace(tmp, path)
    except Exception:
        pass                                # never get in the session's way


if __name__ == "__main__":
    main()
