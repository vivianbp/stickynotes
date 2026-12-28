# Claude in tmux

One tmux session (`claude`), one window per project folder, each running Claude Code. The stickynotes board can hand work to the right window: the ▶ button on a column and "Work on now" in a ticket's menu type the work prompt into the Claude that owns that project.

This folder (`tmux/`) holds all of it: the zsh functions, the tmux config, the board-to-tmux router, systemd/NixOS units, an installer and tests.

| File | What it is |
|---|---|
| `claude-tmux.zsh` | The shell functions: `cc`, `ccd`, `ccdd`, `ccr`, `ccall`, `ccls`, `ccfix`, `cc-snapshot`, `tm`, `tl`, `tk`, `cchelp` |
| `claude-route` | Python script that maps board projects to folders and types prompts into the right window (`map`, `whoami`, `sync`, `ensure`, `send`, `dispatch`, `resume`, `watch`) |
| `tmux.conf` | tmux settings the setup assumes (mouse, 1-based windows, no auto-rename, status bar) |
| `claude-map.example.json` | Example of the map from board project name to folder |
| `units/*.service`, `units/*.timer` | systemd user unit templates for non-NixOS Linux |
| `nix/claude-tmux.nix`, `nix/claude-route-watch.nix` | NixOS modules (restore at boot, hourly snapshot, the watcher) |
| `install.sh` | Installer for non-NixOS Linux (zsh line, units, lingering) |
| `test.sh` | Tests against a throwaway tmux server |

Needs: tmux (3.2 or newer for the XDG config path), zsh, python3, coreutils, grep, awk, `ss` (iproute2, used by `ccfix`) and the `claude` CLI.

## The commands (zsh)

Source `claude-tmux.zsh` from your `~/.zshrc` (the installer does it), then `cchelp` prints this list.

| Command | Does |
|---|---|
| `cc [claude args]` | Run claude in a window of the `claude` session named after the current folder. If the folder already has a window, jump to it. The folder is registered. |
| `ccr` | `cc --resume` (the conversation picker) |
| `ccd <dir> [args]` | `cc` in another folder |
| `ccdd <dir> [args]` | Start a window for `<dir>` in the background (no attach). `claude-route` uses this. |
| `ccall [-d]` | Restore every registered folder as a window, each running `claude --continue` (falls back to a fresh `claude`). Skips folders that have a window or no longer exist. `-d` = don't attach. |
| `ccls` | List registered folders, live or stopped |
| `ccfix [-f] [-n]` | Recover from a hung tmux: snapshot, kill the server and a stale socket, rebuild every window with `ccall`. Run it outside tmux. |
| `cc-snapshot` | Save the live window list now |
| `tm [name]`, `tl`, `tk [name]` | Attach or create, list, kill a plain tmux session |

How it works: each window carries a tmux window option `@ccdir` (the folder's absolute path). The **registry** `~/.local/state/claude-tmux/dirs` lists every folder with a live Claude; the window command removes its line when Claude exits normally. The **snapshot** `~/.local/state/claude-tmux/last` is the live `@ccdir` list, rewritten hourly and at shutdown, never overwritten with an empty list. After a reboot, `ccall -d` reopens everything in the registry and snapshot.

tmux keys (prefix `Ctrl-b`): `c` new window, `n`/`p` next/previous, `1`-`9` jump, `|` split right, `-` split down, `d` detach, `r` reload config, `[` scroll, `w` window tree, `,` rename.

## The board integration

`claude-route` reads a map from board project name to the folder whose Claude owns it (default `~/.config/stickynotes/claude-map.json`; copy `claude-map.example.json`). Folders listed under `also` resolve to the same project, so `claude-route whoami` works from them.

| Command | Does |
|---|---|
| `claude-route map` | Projects, their folders, and whether each has a live window |
| `claude-route whoami [dir]` | The board project a folder belongs to |
| `claude-route sync` | Add board projects that are missing from the map, and fill in the folder of an entry that had none once `~/projects/<name>` exists (the watcher does this every minute) |
| `claude-route ensure [project ...]` | Start a window for mapped projects that have none |
| `claude-route send <ticket-id> [text]` | Tell that ticket's project Claude to work on it |
| `claude-route dispatch` | One message per project that has selected tickets |
| `claude-route resume` | Type "continue" into windows still stopped at a usage limit 5 minutes after it reset (the watcher does this every minute; `--no-resume` turns it off) |
| `claude-route watch` | Run on the host: serve the board's ▶ buttons and "Work on now", and start windows for projects new on the board |

`send` and `dispatch` refuse a window whose Claude looks busy (it shows "esc to interrupt") unless you pass `--force`; `--dry-run` shows what would be typed, `--start` starts a missing window first.

The server runs in Docker, so it can't reach tmux. The ▶ button posts a request to the server, and `claude-route watch`, running on the host, polls for requests and types the prompt. `watch` re-executes itself when its own script changes (once the file has settled and still compiles; a broken edit is ignored with a warning), so updating the script never needs a restart.

`watch` options: `--create-dirs` also makes `~/projects/<slug>` (or `$CLAUDE_PROJECTS/<slug>`) for a project that is new on the board, so it gets a window straight away (without it a new project is added to the map with no folder until you set one); `--interval=N` polls every N seconds (default 3); `--once` does a single pass and exits (no self-restart); `--no-reload` turns the self-restart off; `--dry-run` shows what would be typed.

Safety: the watcher types only sanitized text. The fixed work prompt is built locally; anything that comes from the board (project name, ticket id or title) has control characters (ESC, newlines, tabs, Unicode control and format characters) stripped, whitespace collapsed and is capped at 80 characters, and the project is shown by its name in your map rather than the board's. A board project whose name has no ASCII letters or digits (so no safe folder name) is never added to the map automatically; add it by hand.

Environment: `STICKY_URL` (board server, default `http://127.0.0.1:8787`), `CLAUDE_ROUTE_MAP`, `CC_SESSION`, `CLAUDE_ROUTE_ZSH` (which `claude-tmux.zsh` defines `ccdd`; default the one next to the script, then `~/.config/zsh/claude-tmux.zsh`), `CLAUDE_PROJECTS` (where `--create-dirs` makes folders for new projects, default `~/projects`).

## Install

### Linux without NixOS (for example Fedora)

```sh
git clone <this repo> ~/stickynotes && cd ~/stickynotes
tmux/install.sh --url http://127.0.0.1:8787     # add --dry-run first to see what it would do
```

It checks for tmux, zsh, python3 and `claude`; adds one line to `~/.zshrc`; copies `tmux.conf` and an example map if you have none; renders the unit templates into `~/.config/systemd/user/` with the right paths and `PATH`; and enables lingering so the units run at boot. Units: `claude-tmux-restore` (restores windows at login and snapshots when it stops), `claude-tmux-snapshot.timer` (hourly), `claude-route-watch` (skip with `--no-watcher`). `tmux/install.sh --uninstall` removes the units and the zshrc line but keeps your map, registry and tmux config. Updating is `git pull`: the shell and `claude-route` take effect directly, and the watcher re-executes itself.

### NixOS

Import `nix/claude-tmux.nix` and `nix/claude-route-watch.nix` (from a clone, or as a flake input that points at this repo) and enable them per host:

```nix
services.claudeTmux.enable = true;        services.claudeTmux.user = "you";
services.claudeRouteWatch.enable = true;  services.claudeRouteWatch.user = "you";
```

`zshFile` (default `~/.config/zsh/claude-tmux.zsh`) and `script` (default `~/projects/stickynotes/tmux/claude-route`, i.e. it assumes a clone at `~/projects/stickynotes`) are options if your clone lives elsewhere. The non-NixOS installer has no such assumption: it uses wherever you cloned. The modules are deliberately thin: all logic is in `claude-tmux.zsh` and `claude-route`, which take effect without a rebuild. Only changes to the module wiring (units, options) need `nix flake update` and a rebuild.

## Starting a window by hand

Prefer `ccdd <dir>`: it registers the folder and sets `@ccdir`. With raw tmux the window works but is not registered (no `@ccdir`, no registry line), so `ccall` won't restore it:

```sh
tmux new-window -d -t claude: -n NAME -c DIR     # keep a shell: a bare claude command window vanishes if claude exits
tmux send-keys -t claude:NAME "claude" Enter
```

To make a hand-made window restorable: `tmux set-option -w -t claude:NAME @ccdir DIR; echo DIR >> ~/.local/state/claude-tmux/dirs`.

## Tests

`tmux/test.sh` starts a throwaway tmux server in a scratch `HOME` (it unsets `$TMUX`, because inside tmux that variable overrides `TMUX_TMPDIR`), a fake `claude`, and a scratch board server on a free port. It checks `whoami`, `map`, `ensure`, `send` (dry run, typing, busy refusal, `--force`), the snapshot and `ccall` restore after the server dies, the watcher's self-restart and its refusal of a broken edit, that control characters in a board project name never reach a window, that unsafe project names are not auto-mapped, whoami through a symlinked folder, and that no private names or addresses are shipped in `tmux/` (generic address patterns, plus your own from the git-ignored `tmux/.leak-patterns` or `$CLAUDE_TMUX_LEAK_EXTRA`, one extended regex per line). It never touches your real session, registry, map or board.

## After a usage limit

Claude Code (2.1.234+) has "Continue automatically at usage limit" (`/config`, on by default), but it doesn't always carry a session
on. `resume` is the backstop. It reads each window's transcript (found through `~/.claude/sessions/`), and acts only when the last reply
is still the limit error and the reset was between 5 minutes and 24 hours ago. It skips a window that is busy or has something typed
in its prompt box. It needs no model of its own and only covers Claudes running in the tmux session.
