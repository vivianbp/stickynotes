# Sticky Notes

A planning board for any kind of work: **one column per project** (plus a permanent Catchall), each holding tickets with steps, due dates and artifacts. It is one HTML page plus a small Python server that stores the board, syncs open pages, and exposes it to Claude over MCP.

- `web/index.html` is the whole app: HTML, CSS and JS in one file, no build step, no dependencies. Open it directly (the board then lives in the browser only) or let the server serve it.
- `server/server.py` is the whole backend (Python standard library only): the board at `/api/board`, an MCP endpoint at `/mcp`, and an optional proxy to a local Ollama at `/ai/`.
- `Dockerfile` + `compose.yml` run it in Docker.

Inspired by [Nitepone/agent-stickynotes](https://github.com/Nitepone/agent-stickynotes); this is an independent implementation with no shared code.

## Run it

    python3 server/server.py          # http://127.0.0.1:8787/  (board in ~/.local/share/stickynotes/board.json)

or with Docker:

    cp .env.example .env              # then edit it (see below)
    mkdir -p ~/.local/share/stickynotes
    docker compose up -d --build

Then add it to Claude Code: `claude mcp add --transport http stickynotes http://127.0.0.1:8787/mcp`, and say "go over my tasks" or "work on selected (from kanban)".

### Settings (`.env`, see `.env.example`)

- `STICKY_PUBLISH`: where the host publishes the port. `127.0.0.1:8787` keeps it on this machine; `0.0.0.0:8787` opens it to your network.
- `STICKY_ALLOW_FROM`: client addresses that may connect. Keep `172.31.87.0/24` (the compose network) and add your LAN, e.g. `192.168.1.0/24`.
- `STICKY_ALLOW_HOST`: extra `Host` names to accept, e.g. `myserver,myserver.lan,192.168.1.10`.
- `STICKY_UID` / `STICKY_GID`: the user the container runs as; match `id -u` and `id -g`.
- `STICKY_AI_UPSTREAM`, `STICKY_AI_MODEL`, `STICKY_AI_THINK`, `STICKY_AI_UI`: optional local-AI planning chat through an Ollama server. The page only shows the local-AI option when `STICKY_AI_UPSTREAM` is set. For an Ollama on the same machine use `http://host.docker.internal:11434` (not `localhost`, which is the container itself) and start Ollama with `OLLAMA_HOST=0.0.0.0`; then `docker compose up -d` to recreate the container, `ollama pull <model>`, and tick "Planning chat" in ⚙.

**There is no login.** The server only answers loopback, the compose network and the addresses in `STICKY_ALLOW_FROM`, and only for allowed `Host` names. Do not put it on the open internet without something in front of it that does authentication.

## Keep it up to date

On the other machine, clone the repo and start it once as above. Then `scripts/update.sh` does the updating: it fetches `origin`, and only if there is something new it fast-forwards the clone and runs `docker compose up -d --build`. It does nothing when already current, and refuses to run over local commits. Your board and `.env` are not in the repo, so updates never touch them.

Run it every 5 minutes with a systemd user timer:

    mkdir -p ~/.config/systemd/user
    cp deploy/stickynotes-update.{service,timer} ~/.config/systemd/user/
    # edit ExecStart in the .service if the clone is not at ~/stickynotes
    systemctl --user daemon-reload
    systemctl --user enable --now stickynotes-update.timer
    loginctl enable-linger "$USER"          # keep the timer running when you are logged out

Or with cron: `*/5 * * * * /path/to/stickynotes/scripts/update.sh >> ~/stickynotes-update.log 2>&1`.

For a private repo the clone needs read access (a deploy key or credential helper); for a public one `git clone https://…` is enough. Check what happened with `journalctl --user -u stickynotes-update`.

## Claude over MCP

The MCP tools are `list_projects`, `list_tickets`, `get_ticket`, `add_ticket`, `update_ticket`, `check_step`, `move_ticket`, `attach_artifact`, `log_to_ticket`, `add_project`, `select_tickets` and `get_selected`. `get_selected` (with `purpose: work` or `plan`) returns the tickets marked with "Select for work" plus instructions for working on them; pass `project` to get only one project's tickets.

### One Claude per project (optional, tmux)

`scripts/claude-route` sends selected tickets to the Claude that owns their project, assuming one tmux window per project folder. Its map of board project to folder lives in `~/.config/stickynotes/claude-map.json` (`claude-route sync` creates entries; set each `dir`). Commands: `map`, `whoami [dir]`, `sync`, `ensure`, `send <ticket-id>`, `dispatch`; `--dry-run` shows what would be typed, and it won't type into a window that looks busy unless you add `--force`. It needs `tmux` and a window layout like the one the script's header describes; skip it if you only use one Claude.

**The ▶ button.** Each project column has a ▶ "Work on selected" button (the web page and the Android app). The server often runs in Docker and can't reach your tmux, so the button only queues a request (`POST /api/execute`). `claude-route watch` runs on the host, polls the queue every few seconds, types the work prompt into that project's window (starting the window if it isn't running) and reports back, so the page shows "✓ Sent". Without it running the button says "no dispatcher is running". It also adds new board projects to the map and starts their window; `--create-dirs` additionally makes `~/projects/<name>`. A busy Claude (one showing "esc to interrupt") keeps the request queued for up to two minutes. Requests older than ten minutes expire. The prompt text is fixed in `claude-route`; the page can only name a project, but anyone who may reach the server can trigger it, so keep to the access rules above.

Run it in a terminal (`scripts/claude-route watch`) or as a user service: `deploy/claude-route-watch.service` (set `PATH` for tmux, zsh and claude; `systemctl --user enable --now claude-route-watch`). The unit file has not been run under systemd yet.

## Tickets

Every ticket has a **priority**: 0 hold, 1 low, 2 normal (the default), 3 high. Columns sort by priority, then due date. A ticket on hold is dimmed, is skipped by "select all", and is never handed to Claude: `get_selected` leaves it out and lists it under `held`. Over MCP, `add_ticket` and `update_ticket` take `priority` (0-3 or the words hold, low, normal, high).

**Run fully in a subagent** (a select in the ticket dialog: Off, Sonnet or Haiku; the same selector in the Android app; `subagent` in `add_ticket` / `update_ticket`) marks work that doesn't need the main session's context. When such a ticket is selected, the instructions from `get_selected` tell Claude to hand the whole ticket to a fresh subagent of that model with a self-contained brief instead of doing it itself, which saves tokens. Sonnet is for real work, Haiku for simple, mechanical tickets. The subagent has no board access, so Claude checks its result and writes the details (what was done, which model, files changed, test results, open questions) into the ticket's log.

**Categories** are a dropdown in the ticket dialog: twelve built-ins (feature, fix, idea, test, release, ops, research, decision, security, content, docs, personal), each with its own fixed note color, then every other category already used on the board, then "Custom…" for a new one. Custom categories get a muted color from a separate palette, so they never look like a built-in; no category is light grey. The Android app has the same dropdown and the same colors.

**Ticket menu:** right-click a ticket on the page (long-press it in the Android app) for quick actions without opening it: **Work on now** (sends just that ticket to its project's Claude, whether or not it is selected, and leaves the selection alone; not for tickets on hold or done), mark done or reopen, select or deselect for work, duplicate, expand a simple ticket, a Priority submenu, a Move to submenu and Delete (asks first). Under the hood Work on now is `POST /api/execute {project, ticket}`, and the typed message names the ticket id so `get_selected` is called with `ticket=<id>`; it needs a current `claude-route watch`. The watcher restarts itself when `scripts/claude-route` changes (after the file has settled and still compiles; a broken edit is ignored with a warning in its output; `--no-reload` turns it off), so after `git pull` it picks up the new script on its own. A watcher started before this existed has to be restarted by hand once.

"Hide done" and "Hide hold" in the header hide the Done group and the tickets on hold in every column (remembered per browser; the Android app has a filter menu in its top bar). A project's ⋯ dialog has "Move left" and "Move right" to reorder the columns; the order is part of the board and syncs.

Two kinds: full tickets (category, due date, steps, artifacts) and simple ones (just a description). The top bar adds a simple task to the chosen project; each column has "+ Ticket" and "+ Simple". Enter accepts dialogs; Ctrl+Enter accepts from multi-line boxes. "Select for work" marks tickets for Claude to pick up.

## Planning chat (optional, off by default)

Turn it on in ⚙ settings. It uses, in order: Claude when the page is hosted inside Claude, the local model behind `/ai/` if `STICKY_AI_UPSTREAM` is set, or an Anthropic API key you paste into ⚙ (stored in the browser only, sent only to api.anthropic.com).

## Data

The server keeps the board in one JSON file (`~/.local/share/stickynotes/board.json`, or `$STICKY_DATA`). Opened from `file://`, the board is stored in the browser instead. Export / Import in the page backs up or moves a board.
