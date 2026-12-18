#!/bin/bash
# Test driver: runs agentdeck inside an outer tmux so the whole screen can be
# captured and keys injected without a real terminal.
#   drive.sh start [COLSxROWS] | keys <tmux keys...> | type <text> | cap | panes | stop
export PATH="$HOME/.local/bin:$(ls -d $HOME/.nvm/versions/node/*/bin 2>/dev/null | tail -1):$PATH"
export AGENTDECK_SOCKET=adtest
export AGENTDECK_STATE=/tmp/adtest-state.json      # never touch the real stars and names
OUT="tmux -L adouter"
DECK="$HOME/agentdeck/bin/agentdeck"
case "$1" in
  start)
    size=${2:-200x50}
    $OUT kill-server 2>/dev/null; tmux -L adtest kill-server 2>/dev/null
    $OUT -f /dev/null new-session -d -s o -x ${size%x*} -y ${size#*x} "$DECK; echo EXIT=\$?; sleep 600"
    $OUT set -g status off
    sleep 3 ;;
  keys) shift; $OUT send-keys -t o "$@"; sleep ${WAIT:-1} ;;
  type) shift; $OUT send-keys -t o -l "$1"; sleep ${WAIT:-1} ;;
  cap)  $OUT capture-pane -p -t o ;;
  panes) tmux -L adtest list-panes -s -t deck -F '#{pane_id} win=#{window_index} slot=#{@adeck_slot} key=#{@adeck_key} #{pane_width}x#{pane_height} #{pane_current_command}' ;;
  stop) tmux -L adtest kill-server 2>/dev/null; $OUT kill-server 2>/dev/null ;;
esac
