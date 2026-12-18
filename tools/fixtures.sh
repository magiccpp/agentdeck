#!/bin/bash
# fixtures.sh make N | clean : throwaway Claude Code sessions titled "ZZFIXTURE n" for delete tests.
P=~/.claude/projects/-tmp-adeck-test
case "$1" in
  make) mkdir -p $P /tmp/adeck-test
    for i in $(seq 1 ${2:-5}); do id=$(printf "00000000-0000-4000-8000-%012d" $i)
      printf '{"type":"user","cwd":"/tmp/adeck-test","timestamp":"2026-12-18T08:00:00.000Z","sessionId":"%s","message":{"role":"user","content":"ZZFIXTURE %s throwaway"}}\n' $id $i > $P/$id.jsonl
      touch -d "-$i min" $P/$id.jsonl; done ;;
  clean) rm -rf $P /tmp/adeck-test; rm -f ~/.local/share/agentdeck/trash/claude/*-00000000-0000-4000-8000-*.jsonl ;;
esac
