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
 AgentDeck  Alt-n next | Alt-0 sessions | Alt-1..9 window | Alt-h hide | Alt-s split | Alt-z zoom
```

- **Left panel** – vim keys throughout. A Files tab (`gt`) browses folders and
  opens files in vim. The Sessions tab is one history list for Claude Code, opencode, GitHub Copilot CLI,
  Cursor CLI and Codex CLI. Star a session to pin it to the top, delete it, resume it, or
  start a new one. Text too long for its place slides slowly to the left: the
  title of the selected row, and the hints, prompts and messages on the bottom
  line.
- **Right panel** – 1, 2 or 4 windows. Each is a real terminal running one agent.

## Requirements

Linux, `tmux` ≥ 3.2, Python ≥ 3.8 (standard library only), `openssl` for `--web`, and whichever agent
CLIs you use (`claude`, `opencode`, `copilot`, `cursor-agent`, `codex`, `perplexity`).

## Run

```
bin/agentdeck            # or symlink it into ~/.local/bin
agentdeck --web          # the same, and control it from a phone's browser too (see below)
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
wins over the file.

A deck keeps running when you leave it (`:q`, `Alt-q`), and so does its environment.
Running `agentdeck` again hands the deck the environment of the shell you run it from –
a variable you have exported since, such as `EDITOR` in `~/.bashrc`, or a changed `.env`.
Windows opened from then on have it; programs that already run keep the environment they
were started with, so restart an agent (close its window, `Enter` on the session) to give
it the new value.

## From a phone

```
agentdeck --web              # port 8765 on every network interface
agentdeck --web 9000         # another port;  --web 127.0.0.1:8765  this computer only
agentdeck --web off          # stop it; the deck goes on
```

The deck starts (or is attached) as always, and the left panel shows a QR code: scan it and
the deck opens in the phone's browser, signed in. `:web`, `:web 9000` and `:web off` do the
same in a deck that is already open. While the server runs, the status line says so on the
right. It stops with the deck, and keeps running when you detach.

The page lists the windows (working or quiet, for how long) and all sessions. Tap a session
to resume it, **+ New** to start one, a window to see and use it:

- Sessions that have a window are listed first, in green, with what they do: **working** (its screen
  moves), **open**, or **quiet** and for how long. **Active** shows only those.
- The field at the bottom sends a message and Enter. **Live** sends every key as it is typed
  instead (vim, menus, the left panel). The buttons above it are the keys a phone does not have;
  **Shift** and **Ctrl** go with the next key. **⇧Tab** is Shift-Tab in one tap: it goes to the
  agent's next mode (manual, accept edits, plan, auto in Claude Code).
- The microphone writes what you say into the field; read it, then **Send**. The button beside it
  chooses the language: 中 (Chinese), SV (Swedish), EN (English), also while you speak. It uses the
  browser's own speech recognition (Safari, Chrome), which may send the sound to Apple or Google.
  iPhones do not offer it to a page opened from the Home Screen: there, and wherever it fails, the
  microphone of the phone's keyboard does the same.
- A window is shown as it is on the desk, so a wide one is small on a phone. **Fit** gives it the
  size of the phone's screen. For that time it is off the deck's screen, listed as `(remote)`;
  `Alt-N` or **Fit** again brings it back to its place, and so does leaving the page for 20 seconds.
- Swipe to scroll; programs that fill the screen (opencode, vim) get the mouse wheel and taps.
- **Left panel** is the deck's own list with all its keys: delete, star, rename, folders, files.

The terminal keeps working all the while: the browser is not a second terminal attached to the
deck, so it changes neither its size nor its focus. Both can type into the same window.
A session opened from the phone gets a window on the deck, or runs hidden if four are open.

**https.** Other devices reach the page by https only. The certificate is made on this computer (with
`openssl`), so the browser warns the first time; you can go on anyway. Better, install the
certificate once: the page links to `/cert`, which has it and the steps for iPhone and Android.
Compare its SHA-256 fingerprint with the one `:web` shows. The warning is then gone and the browser
trusts the page with the microphone. The certificate authority is limited to private addresses and
this computer's name and lives in `~/.config/agentdeck/web-tls`; keep that folder to yourself. The
server's own certificate is renewed by itself, also when the computer's address changes.

**Your own certificate** (from a company authority, say): put it, followed by its intermediates, at
`~/.config/agentdeck/web-tls/own.crt` and its key at `own.key` next to it (a link will do). The
server uses these instead of its own, `:web` shows the certificate's host name in the address, and
there is nothing to install on the phone if it already trusts that authority. The key must not have a
passphrase. Renewed files are picked up by themselves, within half a minute.

**Who can get in.** Only who has the key; everybody else sees a page that asks for it. `:web` shows
it, by itself and inside the address and the QR code. Whoever has it can run commands as you, so keep
it to yourself. `:web newkey` makes a new one: every browser signed in with the old one is out at
once. It is kept in `~/.config/agentdeck/web-token`, readable by you only. Only private addresses are
answered.

**Share a session with your team.** `S` on a session in the left panel makes a link for that one
session, shows it (with a QR code) and copies it. A session that is not open gets a window for it. It asks which kind:

- `w` **watch only**: the others see the window as it is, live, with its scrollback, and cannot type.
- `t` **may type**: they can also type in that window. An agent or a shell runs what it is told, so
  this is as good as running commands as you; give it only to people you trust with that.

Neither link shows the list, another session or the left panel, and neither is the key. A shared session has a
`⇆` in the list (`✎`: others may type), and its title line says how many are watching. Whoever
opens the link opens the session, if it has no window. If you close it while they look at it, the
page says so and has a button to open it again. A shared session is not closed for being idle. The
link works until you take it back: `x` where it is shown, `:unshare`, or `:unshare all`; who is
watching is out at once. Sharing
starts the web server if it does not run. The others have to reach this computer: the same network,
VPN or Tailscale. Unless you use `tailscale serve` or a proxy of your own, their browser warns about
the certificate the first time (see above).

**From outside your home**, use [Tailscale](https://tailscale.com) on both devices. This computer's
`100.x` address works as it is. Or run `tailscale serve --bg 8765`: that has a certificate every
phone trusts already, nothing to install, and `:web` then shows its address. For another https proxy
or tunnel to `http://127.0.0.1:8765`, set `AGENTDECK_WEB_URL=https://…` to have the QR code show it.
Plain http is served to this computer itself only.

In WSL 2 the phone cannot reach the address of the Linux side unless WSL uses
`networkingMode=mirrored` (in `%UserProfile%\.wslconfig`, and Windows' firewall lets the port in)
or Tailscale runs inside WSL.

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
| `fc` `fo` `fp` `fu` `fx` `fm` `fa` | show only Claude / opencode / coPilot / cUrsor / codeX / Copilot 365 (M) / all |

Sessions

| Key | Action |
| --- | --- |
| `Enter` | resume the session in a free window (jumps to it if already open) |
| `a` or `:new [agent] [folder]` | add a new session: pick the agent, then the folder (`Tab` completes) |
| `:term [folder]` (`:sh`), or `a` then `s` | plain command line in a free window, in the given folder or the selected session's |
| `a` then `l`, or `:new perplexity [folder]` | [Perplexity's coding agent](https://github.com/perplexityai/perplexity) (`perplexity`, not the `pplx` search tool) in a free window. Other sessions can be continued in it (`c` `l`). Its sessions are listed with an `L`: the ones this computer has a transcript of |
| `a` then `m`, or `:new m365` | Microsoft 365 Copilot chat ([copilot-tui](https://github.com/magiccpp/copilot365-tui)) in a free window, if `copilot-tui` is installed. It is a chat, not a coding agent: no folder is asked for, no session can be continued *in* it (`c` on a chat hands it to a coding agent), and it is never closed for being idle. Its chats are listed with an `M` – only the ones kept on this computer, see [below](#copilot-365-chats) |
| `r` | rename (`Ctrl-U` clears, `Ctrl-W` deletes a word; empty name restores the title) |
| `m` | star / unstar – starred sessions stay on top |
| `t` | move the session – or the selected ones (`Space`, `V`) – to a folder of your own. A box opens with **(no folder)**, your folders and **+ new folder…**: `j` `k` choose, `Enter` moves, `n` asks for a new folder's name, `Esc` leaves things as they are. The box starts on where the session is now |
| `Enter` on a folder | open it (its sessions are listed under it, indented) or collapse it. `-` or `Esc` on a session collapses the folder it is in |
| `m` on a folder | star it: starred folders come first |
| `:mv [folder]`, `:mkdir name`, `:rmdir [name]`, `r` on a folder | the same from the command line (`:mv` without a name: out of its folder); make an empty folder; remove one (its sessions are back at the top level, nothing is deleted); rename it. `dd` removes a folder only when it is empty |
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
| `u` | undo the last delete (Claude Code, Copilot, Cursor, Codex, Copilot 365 – not opencode) |

Windows and leaving

| Key | Action |
| --- | --- |
| `Ctrl-W w` / `2 Ctrl-W w` | go to the next window / window 2 |
| `Ctrl-W o` or `:only`, `Ctrl-W v` or `:vs`, `:layout 1..4` | force 1 to 4 windows (`:layout auto` goes back to one per running program) |
| `:hide 2` (`:hide` asks which) | take a window off the screen; what runs in it carries on – see `Alt-h` below |
| `Ctrl-W c` or `:close 2` | close a window (stops what runs in it) |
| `:web [[host:]port]`, `:web off` | control the deck from a phone's browser – see [above](#from-a-phone) |
| `:web newkey` | a new key for the web page; every browser is signed out |
| `S`, or `:share [2]`, `:share write [2]` | a link for others to one session (or window 2): to watch it, or to type in it too – see [above](#from-a-phone) |
| `:unshare [2]`, `:unshare all` | take the links of a session, or all links, back |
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
| `Alt-n` | next terminal: left panel → window 1 → 2 … → left panel. `Tab` is never taken; it always goes to the program in the window |
| `Alt-0` | focus the left panel |
| `Alt-1` … `Alt-9` | focus a window; a hidden one comes back on the screen |
| `Alt-h` | hide the focused window (in the left panel: the window that had the focus before): the agent keeps running, the other windows take the room. It stays in the Windows list as `(hidden)`; `Alt-N` with its number there, or `Enter` on its session, shows it again |
| `Alt-s` | cycle 1 → 2 → 3 → 4 windows by hand (the next window opened or closed returns to the automatic split) |
| `Alt-\` | put the left panel away, so the agent windows get its width, and bring it back (`:side` does the same; `Alt-0` also brings it back) |
| `Alt-z` | zoom the focused window to full screen and back |
| `Alt-q` | detach |

The mouse works too: click a window to focus it, click or scroll the list,
double-click to open. Hold `Shift` to select text with the terminal.

Where it differs from vim, on purpose: `/` filters the list instead of jumping,
`r` renames, `c` and an agent letter hand the session to another agent, `a` adds a new session (not `o` or `O`:
they are too easy to mix up with `o` for opencode), `m` takes no mark letter,
`f` takes an agent letter, and `Alt-n` changes window (`Ctrl-W w` also works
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
- The bottom of the left panel shows the usage of the agents that have a window, one line
  each, refreshed every half minute: a bar per limit (`5h ████░░░░░ 41%`, green, yellow from
  70 %, red from 90 %) and when it starts again (`↻ 1h44`), or what the agent knows instead. A line that is
  too long for the panel rolls, like a long title, so every limit comes into view.
  - Claude Code: the 5-hour and 7-day limits of the account. Claude Code gives them to its
    status line command, so sessions started from the deck get one (`--settings`) that keeps
    the figures and prints nothing. They appear after such a session's first answer. If you
    have a status line of your own in `settings.json`, it is left alone and no figures show.
  - Codex: the limits Codex writes into its session files after every turn.
  - opencode: the 5-hour, weekly and monthly limits of the OpenCode Go plan, as in its own
    Usage dialog, asked from its running service every two minutes. Without them (an older
    opencode, no such plan): what it spent and the tokens it used in the last 24 hours.
  - Perplexity: the plan, and bought credits if there are any, asked from its CLI every ten
    minutes. The allowance of Perplexity for Engineering and its weekly limit are not shown:
    the CLI has no command for them, they are on perplexity.ai/account/usage only.
  - Cursor: how much of the plan's period is used and when it starts again, asked from
    `cursor-agent usage` every five minutes (needs a signed-in CLI).
  - Copilot and Copilot 365 keep nothing of the kind on this computer.
- Folders are agentdeck's own way to group sessions, kept in `state.json`; the agents know
  nothing of them and no file moves. They are rows at the top of the list, open or collapsed
  (remembered). A session is in one folder or in none. A search (`/`) looks through every
  folder and lists the hits flat; the line above the title says which folder a hit is in.
- Perplexity's side chats are not listed. Only the account's own session list tells them from
  sessions, so agentdeck asks for it (`perplexity computer session list`) in the background
  every five minutes; a new side chat can show for a few seconds until the next answer, and
  without a connection everything with a transcript is listed. Titles come from that list too.
- Deleting a Perplexity session moves this computer's transcript to the trash (`u` brings it
  back) and takes it off the list. The session itself stays on Perplexity's servers; remove it
  there with `perplexity computer session delete ID`.
- Switching agents (`c` `o`, `:switch cursor` …) does not convert one tool's history
  into another's format. The conversation so far is written as markdown to
  `.agentdeck/handoff-<agent>-<id>.md` in the session's folder (the folder ignores
  itself in git), and the other agent is started there with a first prompt that
  tells it to read that file, summarise where things stand and wait. Tool calls are
  kept as one line each without their output; histories over 200 000 characters
  keep the beginning and the end. The original session is left as it is, and the
  new one gets its name.
- Deleting moves Claude Code, Copilot, Cursor and Codex sessions to
  `~/.local/share/agentdeck/trash/`; `u` moves the last batch back. opencode sessions cannot
  be restored: opencode 2 deletes them itself (`opencode session delete`, one at a time),
  older versions lose them from the database in a single transaction. A session that turns
  out to be gone already – deleted in the agent itself since the list was read – just
  leaves the list.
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
| `agentdeck/usage.py`, `agentdeck/statusline.py` | usage and limits of the running agents; the status line hook that collects Claude Code's |
| `agentdeck/web.py`, `agentdeck/webtls.py`, `agentdeck/shares.py`, `agentdeck/webui/` | the web server (`--web`, `:web`), its certificate, the links to shared sessions, its page |
| `agentdeck/ctl.py` | called by tmux key bindings and resize hooks |

Where the history comes from:

| Agent | Store | Resume |
| --- | --- | --- |
| Claude Code | `~/.claude/projects/*/*.jsonl` | `claude --resume ID` in the session's folder |
| opencode | `~/.local/share/opencode/opencode.db`: `session_v2` of opencode 2, else the older `session` table (sub-agent and archived sessions skipped) | `opencode --session ID` |
| Copilot CLI | `~/.copilot/session-state/*/` (sessions without messages skipped) | `copilot --resume=ID` |
| Cursor CLI | `~/.cursor/chats/<md5 of folder>/<id>/store.db` | `cursor-agent --resume ID` |
| Codex CLI | `sessions/YYYY/MM/DD/rollout-*.jsonl` under `$CODEX_HOME`, `~/.codex` and `~/snap/codex/current` (the snap package keeps its own); sessions without a prompt and sub-agent sessions skipped | `codex resume ID` |
| Perplexity | `runtime/*/transcripts/<id>.jsonl` under `~/.perplexity/computer` (`$PPLX_HOME` in place of the home folder) | `perplexity --resume ID` |
| Copilot 365 | `chats/*.jsonl` under `$COPILOT_TUI_HOME` or `~/.local/state/copilot-tui` (chats without a message skipped) | `copilot-tui run --resume ID` |

`AGENTDECK_SOCKET` selects another tmux socket name (a second, independent deck)
and `AGENTDECK_SIDEBAR` the left panel's width in columns (default 40).

### Copilot 365 chats

Only chats held on this computer are listed. The chats saved in the Microsoft account
(`copilot-tui chats`) are never fetched: the left panel reads files and nothing else.
This is the contract between the two programs; copilot-tui writes, agentdeck reads.

**Where.** One file per chat: `<state>/chats/<conversationId>.jsonl`, where `<state>` is
copilot-tui's state folder (`$COPILOT_TUI_HOME`, else `$XDG_STATE_HOME/copilot-tui`, else
`~/.local/state/copilot-tui`). Folder mode `0700`, files `0600`, like `tokens.json`.

**What.** One JSON object per line, UTF-8, appended as the chat goes on:

```json
{"type": "chat", "conversationId": "…", "sessionId": "…", "tier": "work", "created": "2026-12-19T10:00:00Z"}
{"type": "message", "role": "user", "text": "When is the board meeting?", "time": "2026-12-19T10:00:05Z"}
{"type": "message", "role": "assistant", "text": "On **Tuesday**.", "time": "2026-12-19T10:00:09Z"}
{"type": "title", "title": "Board meeting date"}
```

- The `chat` line comes first and is written with the first prompt, not when the window
  opens: a chat in which nothing was asked leaves no file.
- A `message` line is written once per finished turn side: the prompt when it is sent, the
  reply when it is complete (the final text, as markdown; not the streamed pieces).
- `title` is optional, may also be a field of the `chat` line, and the last one wins.
  Without one agentdeck shows the first prompt.
- agentdeck needs `conversationId`, `created`, `role` and `text`. Anything else
  (`sessionId`, `tier`, further fields or line types) is for copilot-tui itself to
  continue the chat, and is ignored here. The file's modification time is the "last used" time.
- The file name is the conversation id. If Copilot answers with a different id for the
  conversation, keep the file name and the id of the `chat` line as they were first written.

**Reopening.** `copilot-tui run --resume <conversationId>` shows the saved messages and
continues that chat (same `conversationId` / `sessionId`, `isStartOfSession=false`). If
Copilot no longer knows the conversation, it should say so and go on as a new chat in the
same file, so that the window is not lost. An unknown id is an error with a non-zero exit.

**Deleting** in agentdeck moves the file to `~/.local/share/agentdeck/trash/m365/`; `u`
moves it back. copilot-tui needs nothing for that.

### Claude Code sessions from Windows

`tools/import_windows_claude.py` copies the sessions of Claude Code on Windows
(`/mnt/c/Users/*/.claude`) into WSL, so that they are listed here and `Enter` resumes them.
A session made in `C:\some\folder` is filed under `/mnt/c/some/folder`, with the folder
recorded in its lines changed to match – Claude Code only finds a session again from its
folder. Nothing on the Windows side is changed. Run it again to fetch what is new; sessions
continued in WSL since they were copied are left alone. `--dry-run` only reports.

## Tests

`tools/drive.sh` runs the deck inside an outer tmux so the screen can be captured
and keys injected without a terminal. `tools/test_stores.sh` checks opencode
delete against a copy of the database, the Cursor and Codex parsers against
synthetic stores, and the generated layout strings against tmux. `tools/test_batch.sh` compares
the batch delete with `opencode session delete` on two copies of the database.
`tools/test_web.py` tests the web server against a deck of its own, `tools/test_web_phone.js`
its page on emulated phones and in a desktop browser (needs Playwright).

## License

MIT – see [LICENSE](LICENSE).
