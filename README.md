# AgentDeck

A terminal UI for running several AI coding agents side by side on Linux.

```
── Sessions ───────────────┬── 1 claude: Fix login bug ────┬── 2 opencode: new in ~/api ───
 Windows          1 [2] 4  │                               │
 1 ● claude: Fix login bug │   (real terminal running      │   (real terminal running
 2 ● opencode: new in ~/a… │    claude --resume …)         │    opencode)
                           │                               │
  Sessions   Files      gt │                               │
 All C27 O43 P2 U0 X5      │                               │
★ C Fix login bug       ▣1 │                               │
★ C Database migration  3d │                               │
  O Refactor the parser 14h│                               │
  …                        │                               │
 ~/git/webapp              │                               │
 Claude Code · 2026-12-18… │                               │
 :h help  / search  a new  │                               │
 AgentDeck  Tab next | Alt-0 sessions | Alt-1..9 window | Alt-h hide | Alt-s split | Alt-z zoom
```

- **Left panel** – vim keys throughout. A Files tab (`gt`) browses folders and
  opens files in vim. The Sessions tab is one history list for Claude Code, opencode, GitHub Copilot CLI,
  Cursor CLI and Codex CLI. Star a session to pin it to the top, delete it, resume it, or
  start a new one. Text too long for its place slides slowly to the left: the
  title of the selected row, and the hints, prompts and messages on the bottom
  line. The selected session's full title is also shown under the list, wrapped
  over up to three lines.
- **Right panel** – 1, 2 or 4 windows. Each is a real terminal running one agent.

## Requirements

Linux, `tmux` ≥ 3.2, Python ≥ 3.8 (standard library only), and whichever agent
CLIs you use (`claude`, `opencode`, `copilot`, `cursor-agent`, `codex`).

## Run

```
bin/agentdeck            # or symlink it into ~/.local/bin
agentdeck --kill         # stop the deck and every agent in it
```

Running `agentdeck` again re-attaches to the deck if it is still alive.

To update, run `git pull` in the checkout: the launcher runs straight from it, so
there is nothing to reinstall. A deck that is running picks the new code up by
itself within a few seconds (the left panel restarts in place once it is idle;
agents keep running), and it sets the tmux key bindings again when it does.

If the folder you start `agentdeck` in has a `.env` file, its `KEY=VALUE` lines
become environment variables of the deck and of every agent, shell and editor it
starts (API keys for opencode, for example). Comments, `export KEY=...` and quoted
values are understood; `$VAR` is not expanded. A variable already set in your shell
wins over the file. Re-attaching from a folder with a `.env` applies it to windows
opened from then on; programs that already run keep their environment.

## Keys

The left panel follows vim. Counts work everywhere they do in vim (`5j`, `3dd`,
`12G`, `2 Ctrl-W w`), and the pending count / operator is shown bottom right.

Moving

| Key | Action |
| --- | --- |
| `j` `k` arrows, `Ctrl-F` `Ctrl-B`, `Ctrl-D` `Ctrl-U`, `H` `M` `L` | move |
| `gg` `G` `5G` `:5` | first / last / row 5 |
| `/text` or `?text` | search title and folder; the list shrinks to the matches |
| `n` `N` | next / previous match |
| `Esc` or `:noh` | clear the search |
| `fc` `fo` `fp` `fu` `fx` `fa` | show only Claude / opencode / coPilot / cUrsor / codeX / all |

Sessions

| Key | Action |
| --- | --- |
| `Enter` | resume the session in a free window (jumps to it if already open) |
| `a` or `:new [agent] [folder]` | add a new session: pick the agent, then the folder (`Tab` completes) |
| `:term [folder]` (`:sh`), or `a` then `s` | plain command line in a free window, in the given folder or the selected session's |
| `a` then `m`, or `:new m365` | Microsoft 365 Copilot chat ([copilot-tui](https://github.com/magiccpp/copilot365-tui)) in a free window, if `copilot-tui` is installed. It is a chat, not a coding agent: it has no entry in the session list and is never closed for being idle |
| `r` | rename (`Ctrl-U` clears, `Ctrl-W` deletes a word; empty name restores the title) |
| `m` | star / unstar – starred sessions stay on top |
| `c` then `c` `o` `p` `u` `x`, or `:switch agent` | continue the selected session in Claude Code, opencode, Copilot, Cursor or Codex. `c` only asks which agent; nothing starts until the second key, and `Esc` or any other key cancels – see below |
| `yy` | yank the shell command that resumes the session (tmux buffer + clipboard) |

Deleting – never asks; sessions open in a window are skipped

| Key | Action |
| --- | --- |
| `dd` `3dd` `dj` `dk` `dG` `dgg` | delete rows, as in vim |
| `V` … `d` | visual selection, then delete (`m` stars the selection instead) |
| `ggVG` `d` or `:%d` | delete everything shown, e.g. all search results |
| `:d 10` `:3,9d` `:.,$d` `:.,+4d` | ex delete with count or range |
| `:g/text/d` | delete every shown session whose title or folder contains text |
| `Space` | tick single rows; `d` then deletes the ticked ones |
| `u` | undo the last delete (Claude Code, Copilot, Cursor, Codex – not opencode) |

Windows and leaving

| Key | Action |
| --- | --- |
| `Ctrl-W w` / `2 Ctrl-W w` | go to the next window / window 2 |
| `Ctrl-W o` or `:only`, `Ctrl-W v` or `:vs`, `:layout 1..4` | force 1 to 4 windows (`:layout auto` goes back to one per running program) |
| `:hide 2` (`:hide` asks which) | take a window off the screen; what runs in it carries on – see `Alt-h` below |
| `Ctrl-W c` or `:close 2` | close a window (stops what runs in it) |
| `:autoclose 60`, `:autoclose off` | close agent windows that have been idle that many minutes (default 60) – see below |
| `:q` or `ZZ` | detach; agents keep running |
| `:qa!` | stop every agent and quit (`:qa` refuses while agents run) |
| `Ctrl-L` or `:e` | reload |
| `:h` or `F1` | help |

Files tab

| Key | Action |
| --- | --- |
| `gt` | switch between the Sessions and Files tabs |
| `gf` or `:Ex [folder]` | browse the selected session's folder |
| `Enter` / `l` | enter a folder, or open the file in vim in a free window |
| `h` / `-`, or `Enter` on `..` | parent folder (`..` is the first row of every folder) |
| `m` | favourite: the file or folder is listed with ★ at the top of every folder; `m` again removes it |
| `:fav [path]` | favourite the folder shown (or any path) |
| `~`, `gh` | home folder, show or hide dot files |
| `/text` | filter the folder |
| `a` | new agent session in this folder |
| `:e path` | open any file in vim (relative to the folder shown, or to the session's folder) |

The file browser is read-only: it never deletes or renames files. A file that is
already open is not opened twice – its window gets the focus.

Anywhere (handled by tmux, so they work while an agent or vim has focus):

| Key | Action |
| --- | --- |
| `Tab` | next terminal: left panel → window 1 → 2 … → left panel (a shell or vim keeps `Tab` for itself; leave with `Alt-0..4`) |
| `Alt-i` | send a real Tab to the program in the window |
| `Alt-0` | focus the left panel |
| `Alt-1` … `Alt-9` | focus a window; a hidden one comes back on the screen |
| `Alt-h` | hide the focused window: the agent keeps running, the other windows take the room. It stays in the Windows list as `(hidden)`; `Alt-N` with its number there, or `Enter` on its session, shows it again |
| `Alt-s` | cycle 1 → 2 → 3 → 4 windows by hand (the next window opened or closed returns to the automatic split) |
| `Alt-z` | zoom the focused window to full screen and back |
| `Alt-q` | detach |

The mouse works too: click a window to focus it, click or scroll the list,
double-click to open. Hold `Shift` to select text with the terminal.

Where it differs from vim, on purpose: `/` filters the list instead of jumping,
`r` renames, `c` and an agent letter hand the session to another agent, `a` adds a new session (not `o` or `O`:
they are too easy to mix up with `o` for opencode), `m` takes no mark letter,
`f` takes an agent letter, and plain `Tab` changes window (`Ctrl-W w` also works
in the left panel).

## Behaviour worth knowing

- Shrinking the layout never kills a working agent. Its window is parked and shown
  as `(hidden)` in the Windows list; `Alt-N` or a larger layout brings it back.
- A window hidden with `Alt-h` or `:hide` stays hidden while other windows open and
  close. Hidden windows do not count towards the four on the screen, so more than
  four programs can run; showing a hidden one when four are on the screen hides the
  last of those instead.
- The right side is split only as far as needed: one window per running agent,
  shell or editor. One is full size, two and three sit side by side, four make a
  2 × 2 grid; opening a fifth asks which window to replace. With nothing running
  there is a single empty window.
- When a window's program ends the split shrinks again and the remaining windows
  are renumbered 1..n.
- Two or three windows stack on top of each other when the terminal is too narrow
  to put them side by side.
- An agent window that has been idle for an hour is closed, to give its memory
  back; the session stays in the list and `Enter` resumes it. Idle means that for
  the whole hour, looked at once a minute, the terminal showed the same, the agent
  ran no command of its own (no process started later than a minute after the
  agent), and its processes used next to no CPU. Hidden windows count too. Shells
  and vim are never closed. `:autoclose 90` changes the time, `:autoclose off`
  turns it off (kept in `state.json`); `AGENTDECK_AUTOCLOSE` overrides both.
- `Enter` in the empty window opens a plain shell.
- opencode 2 has a tab bar of its own for several sessions. In a deck window it is switched
  off (`tabs.mode` through `OPENCODE_CLI_CONFIG_CONTENT`, for that window only): a window holds
  one session and the left panel is the list. opencode started outside agentdeck is not changed.
- Switching agents (`c` `o`, `:switch cursor` …) does not convert one tool's history
  into another's format. The conversation so far is written as markdown to
  `.agentdeck/handoff-<agent>-<id>.md` in the session's folder (the folder ignores
  itself in git), and the other agent is started there with a first prompt that
  tells it to read that file, summarise where things stand and wait. Tool calls are
  kept as one line each without their output; histories over 200 000 characters
  keep the beginning and the end. The original session is left as it is, and the
  new one gets its name.
- Deleting moves Claude Code, Copilot, Cursor and Codex sessions to
  `~/.local/share/agentdeck/trash/`; `u` moves the last batch back. opencode sessions are deleted from
  its database in a single transaction (any number takes a fraction of a second)
  and cannot be restored.
- With two Codex installations (the snap package keeps its own history under
  `~/snap/codex`), a session is resumed with the `codex` that recorded it; new
  sessions use the first `codex` on `PATH`.
- Files open in `vim` (`nvim` or `vi` if that is missing), in the same windows the
  agents use.
- Renaming is AgentDeck's own label: the agent's history is not modified, so the
  agent's own session picker still shows the original title.
- Stars, names, favourite paths and the layout are stored in `~/.config/agentdeck/state.json`.

## Design

AgentDeck does not emulate terminals. It runs a private tmux server
(`tmux -L agentdeck`, your own tmux config and sessions are untouched) with one
window: pane 0 is the curses history browser, the others are the agent windows.

| File | Role |
| --- | --- |
| `agentdeck/__main__.py` | launcher: creates the tmux server, options, key bindings, attaches |
| `agentdeck/sidebar.py` | the left panel (curses) |
| `agentdeck/tmuxctl.py` | layout strings, window slots, parking, running agents in a slot |
| `agentdeck/sources.py` | history readers, delete, resume/new commands for the five agents |
| `agentdeck/idle.py` | placeholder shown in an empty window |
| `agentdeck/watch.py` | is a window idle: what its terminal shows, what its processes do |
| `agentdeck/ctl.py` | called by tmux key bindings and resize hooks |

Where the history comes from:

| Agent | Store | Resume |
| --- | --- | --- |
| Claude Code | `~/.claude/projects/*/*.jsonl` | `claude --resume ID` in the session's folder |
| opencode | `~/.local/share/opencode/opencode.db` (sub-agent and archived sessions skipped) | `opencode --session ID` |
| Copilot CLI | `~/.copilot/session-state/*/` (sessions without messages skipped) | `copilot --resume=ID` |
| Cursor CLI | `~/.cursor/chats/<md5 of folder>/<id>/store.db` | `cursor-agent --resume ID` |
| Codex CLI | `sessions/YYYY/MM/DD/rollout-*.jsonl` under `$CODEX_HOME`, `~/.codex` and `~/snap/codex/current` (the snap package keeps its own); sessions without a prompt and sub-agent sessions skipped | `codex resume ID` |

`AGENTDECK_TAB=sidebar` (set when the deck is first started) gives Tab back to the
agents: it then only moves from the session list into window 1, and you return
with `Alt-0`. `AGENTDECK_TAB=off` disables the Tab binding entirely.

`AGENTDECK_SOCKET` selects another tmux socket name (a second, independent deck)
and `AGENTDECK_SIDEBAR` the left panel's width in columns (default 40).

## Tests

`tools/drive.sh` runs the deck inside an outer tmux so the screen can be captured
and keys injected without a terminal. `tools/test_stores.sh` checks opencode
delete against a copy of the database, the Cursor and Codex parsers against
synthetic stores, and the generated layout strings against tmux. `tools/test_batch.sh` compares
the batch delete with `opencode session delete` on two copies of the database.

## License

MIT – see [LICENSE](LICENSE).
