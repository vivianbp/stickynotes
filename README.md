# Sticky Notes

A planning board for your own work, and for an AI agent that works alongside you. You get **one column per project** (plus a permanent Catchall for small one-offs). Each project holds tickets with steps, due dates, priorities and notes. It is a single web page plus a small Python server, so it runs on a home server, a laptop or a Raspberry Pi. An AI agent such as Claude Code can read the board over MCP and pick up the tickets you select.

![The board](docs/screenshots/web-board.png)

(All screenshots show made-up demo data.)

## Why

Most task boards are built for teams, and most agent tools keep their to-do list inside a chat that disappears. This one is the planning board you use yourself: you drop ideas and chores into projects, tick steps, set due dates and priorities. When you want help, you select a few tickets and tell your agent "work on selected". The agent reads exactly those tickets, does the work, ticks the steps and writes what it did back into the ticket. You stay in control: tickets on hold are never touched, and "plan first" tickets wait for your approval before anything is done.

## Features

**Columns per project, tickets that hold what you need.** A ticket has a title, category, due date, description, checkable steps and text artifacts (notes, drafts, specs). Full tickets sort by priority and then due date; overdue dates show in red. Done tickets drop into a Done group at the bottom.

![A ticket](docs/screenshots/web-ticket.png)

*A full ticket: category, due date, priority, steps and an attached artifact.*

- **Categories.** A dropdown with twelve built-in categories (feature, fix, idea, test, release, ops, research, decision, security, content, docs, personal), each with its own note colour, plus any custom category you type.
- **Priorities.** Hold (0), low (1), normal (2, the default) or high (3). A ticket on hold is dimmed, skipped by "select all" and never handed to the agent.
- **Simple notes.** A one-line (or one-paragraph) note with no extra fields, for quick things. Expand it to a full ticket later.
- **Hide done / Hide hold.** Header buttons that tidy the columns (remembered per browser).
- **Project list.** The header's "☰ Projects" button toggles a thin sidebar listing every column with its open-ticket count; click one to scroll the board to it (remembered per browser).
- **Waiting on you / Just worked on.** Two extra columns at the left that appear only when they have something. **Waiting on you** gathers open tickets that need you: a plan-first plan that is ready for review, or a ticket where the agent set `waiting` (one line saying what it needs, e.g. an account or a decision; cleared with "Got it" in the ticket, or automatically when the ticket is done). **Just worked on** shows the tickets an agent changed in the last 24 hours (newest first, up to 12; **Clear** empties it). They are views only: every ticket also stays in its own project column.
- **Reorder projects** with the project's ⋯ dialog (Move left / Move right).

**Select for work, then press play.** Use "Select for work" in the header to pick notes (click a column header to pick all its open tickets). "work on selected" in your agent session then handles exactly those. Each column's ▶ button asks the agent that owns that project to start (see "Claude in tmux" below).

![Selecting tickets](docs/screenshots/web-select.png)

*Select-for-work mode: the picked notes have a blue outline.*

**Right-click menu and "Work on now".** Right-click a ticket (long-press in the Android app) to hand just that ticket to the agent, mark it done, select it, duplicate it, change its priority or mode, move it to another project or delete it.

![Ticket menu](docs/screenshots/web-menu.png)

*The ticket menu.*

**Plan first or auto.** Each ticket has a mode. In **auto** the agent just does the work. In **plan first** it writes a plan instead: it reads the project, updates the description and steps, attaches a `plan.md`, marks the plan "ready" and unselects the ticket. You review the plan, edit it if you like, and press **Execute plan**; then the ticket is handed to the agent again to carry it out. "Plan again" throws the plan away.

![A plan-first ticket with a ready plan](docs/screenshots/web-plan.png)

*A plan-first ticket whose plan is ready for review.*

**Run fully in a subagent.** A per-ticket option (Off, Sonnet or Haiku) for work that does not need the main session's context. The agent is told to hand the whole ticket to a fresh subagent of that model with a self-contained brief, then check the result and log the details in the ticket. This saves tokens on mechanical jobs.

**Planning chat (optional, off by default).** A per-ticket chat with an LLM that can draft and refine tickets. Turn it on under the settings (gear icon). It uses Claude when the page is hosted inside Claude, a local Ollama server behind the server's `/ai/` proxy if you configure one, or an Anthropic API key you paste into the settings (kept in the browser only, sent only to api.anthropic.com). Most people will not need it: the main way to use AI here is the agent connecting over MCP.

## Quick start

You need Python 3 for a bare run, or Docker with the compose plugin.

**Plain Python** (standard library only, nothing to install):

    git clone https://github.com/vivianbp/stickynotes.git
    cd stickynotes
    python3 server/server.py

Open http://127.0.0.1:8787/. The board is stored in `~/.local/share/stickynotes/board.json` (or the file named by `$STICKY_DATA` / `--data`). Options: `--port` (default 8787), `--data`, `--host` (default 127.0.0.1) and the allow-list flags described under Security.

**Docker:**

    cp .env.example .env              # then edit it, see Configuration below
    mkdir -p ~/.local/share/stickynotes
    docker compose up -d --build

The container is called `stickynotes`, restarts unless stopped, and keeps the board in the same `~/.local/share/stickynotes` folder on the host. Open http://127.0.0.1:8787/ (or whatever `STICKY_PUBLISH` says). After changing `server/` or `web/`, run `docker compose up -d --build` again.

**Without a server at all:** open `web/index.html` directly in a browser (`file://`). The page works on its own and keeps the board in the browser's localStorage. You lose MCP, multi-device sync and the ▶ buttons. Export / Import in the page backs up or moves a board as a JSON file.

When the page is served by the server, every open page and the Android app share one board; a page polls for changes every few seconds. If the server's board moved on while you were editing (Claude logged to a ticket, another device saved), the page keeps what you changed, field by field, and takes the rest from the server, so neither side's edits are lost.

## Connect Claude Code

Add the server as an MCP server:

    claude mcp add --transport http stickynotes http://localhost:8787/mcp

Then, in a Claude Code session:

- **"work on selected (from kanban)"** calls `get_selected` with `purpose: work`. It returns the tickets you picked (never ones on hold) plus instructions: do the work, tick steps, attach artifacts, log what happened, then mark the ticket done. Plan-first tickets get a plan written instead; subagent tickets are handed to a subagent.
- **"plan stickynotes"** (or "plan selected") calls `get_selected` with `purpose: plan` and asks the agent to turn rough tickets into proper ones with a description, steps and a category.
- **"go over my tasks"** lets it read the board (`list_projects`, `list_tickets`).

`get_selected` also takes `project` (return only that project's tickets) and `ticket` (just that one ticket, selected or not; this is what "Work on now" uses).

The MCP tools: `list_projects`, `list_tickets`, `get_ticket`, `add_ticket`, `update_ticket`, `check_step`, `move_ticket`, `attach_artifact`, `log_to_ticket`, `add_project`, `select_tickets` and `get_selected`. `add_ticket` and `update_ticket` accept `priority` (0-3 or hold, low, normal, high), `mode` (auto or plan), `plan_state`, `subagent` (sonnet, haiku or off), `waiting` (what the agent needs from you; empty clears it), `category`, `due` and `steps`. The endpoint is plain JSON-RPC over HTTP (POST `/mcp`), so any MCP client that supports streamable HTTP can use it.

## Security

**There is no login.** The server is meant for your own machine or home network:

- It binds to 127.0.0.1 by default and rejects non-local `Host` and `Origin` headers (a DNS-rebinding guard).
- Binding to another address is refused unless you also say which clients may connect (`--allow-from IP[/CIDR]`, repeatable, or `STICKY_ALLOW_FROM`). Loopback and those addresses are answered; everything else gets 403.
- To reach it by a name other than localhost, add that name with `--allow-host` / `STICKY_ALLOW_HOST`.

Anyone who can reach the server can read and edit the whole board, and can trigger the ▶ buttons. Do not put it on the open internet. If you expose it beyond your LAN, put a reverse proxy with authentication (or a VPN / SSH tunnel) in front of it.

## Configuration

Settings for the Docker setup live in `.env` (git-ignored; copy `.env.example`). The server reads the same variables when run directly, as defaults for its flags. Lists are comma- or space-separated.

| Variable | Meaning |
|---|---|
| `STICKY_PUBLISH` | Host address and port the container is published on. `127.0.0.1:8787` keeps it on this machine; `0.0.0.0:8787` opens it to your network. Docker only. |
| `STICKY_ALLOW_FROM` | Client addresses allowed to connect. Keep `172.31.87.0/24` (the compose network, so the Docker gateway works) and add your LAN, e.g. `192.168.1.0/24`. |
| `STICKY_ALLOW_HOST` | Extra `Host` names to accept, e.g. `myserver,myserver.lan,192.168.1.10`. localhost and 127.0.0.1 always work. |
| `STICKY_UID` / `STICKY_GID` | User the container runs as and which owns the board folder; match `id -u` and `id -g`. |
| `STICKY_DATA` | Path of the board file (bare run; the container always uses its bind-mounted `/data`). |
| `STICKY_PORT`, `STICKY_HOST` | Port and bind address of a bare run (compose sets the host to 0.0.0.0 inside the container). |
| `STICKY_AI_UPSTREAM` | Optional. Seeds the first Ollama server for `/ai/` when no server list has been saved yet (after that the list is managed in the page's Settings; see below). For an Ollama on the same machine use `http://host.docker.internal:11434` (not `localhost`, which would be the container itself) and start Ollama with `OLLAMA_HOST=0.0.0.0`. |
| `STICKY_AI_MODEL` | Default model name for the planning chat (else the upstream's first model). |
| `STICKY_AI_THINK` | `1` lets the model "think" by default (a per-browser setting overrides it). |
| `STICKY_AI_UI` | A link to the AI server's own web UI, shown in the settings. |
| `STICKY_FILES_URL` | Optional. Address of the `stickyfiles` service (below) so the planning chat's model can read files. Off when empty. |
| `COMPOSE_PROFILES` | Set to `files` to start the `stickyfiles` container with the rest. |
| `STICKY_FILES_NAME_1..3`, `STICKY_FILES_DIR_1..3` | Up to three folders `stickyfiles` may read, and the root name the model sees for each. |

To use a local model: open the settings (gear), add your Ollama server under "Local AI servers" (or set `STICKY_AI_UPSTREAM` once), `ollama pull <model>`, and tick "Planning chat". The proxy forwards only chat completions, the model list and version calls (no pull or delete) and sits behind the same client guard as the board.

**Several Ollama servers, with fallback.** The settings list any number of servers (up to 8): pick which one is tried first (the radio button), reorder the others, switch one off, and press Test to see whether it answers and which models it has. If the first one can't be reached (connection refused, timeout, 502-504, or a 404 because the model isn't there), the next enabled one in the list answers; a server that just failed is tried last for 30 seconds. Any other answer, including a 4xx or a 500 from the model itself, is passed back as it is. The model the page asks for is used wherever that server has it; otherwise the server's own "model" field, otherwise its first model, so a fallback with different models still works. A server can be Ollama or any OpenAI-compatible one (llama.cpp and similar): model names come from `/api/tags` or else `/v1/models`. When more than one server is configured, a planning reply's log line shows which one answered. The list is stored in `ai.json` next to the board and is shared by every device that uses this server, including the Android app (which only needs the `/ai` address). Like everything here it has no login: anyone who can reach the page can change the list, and the server will then send requests to the addresses they enter (only `http(s)` addresses without credentials are accepted), so keep it on a trusted network.

**API keys, for servers behind a login (for example a friend's LibreChat).** Each server row has an optional "API key" box. The key is sent as `Authorization: Bearer <key>` on every request to that server (model list and chat). It is stored in `ai.json` (written with mode 0600, so back it up like a secret) and is never sent back to the page: the list only says a key is saved, and typing in the box replaces it, "Remove key" forgets it. A saved key is dropped when the server's address is changed, and Test only uses a saved key for the address it was saved for, so editing the list can't aim a key at another host. A server that answers 401/403 (no key, or a wrong one) is treated like one that is down: the next server answers, and the error says the key is missing or wrong. Use `https://` for any server outside your own network; the page warns when a key would go over plain `http` to such a host. LibreChat: its OpenAI-compatible "Agents API" (beta) takes an API key and serves `/api/agents/v1/chat/completions`, with an agent id as the model, so enter `https://<their-host>/api/agents` as the server address (this proxy adds `/v1/...`) and put the agent id in the server's "model" field. LibreChat's username/password login gives a short-lived session token for its web UI instead of an API key, which this setting does not use.

### Letting the model read files (optional)

`files/` is a small read-only file service. With it on, the planning chat's model can list folders, read text files and search them (tools `list_dir`, `read_file`, `search`), so "plan this using the README in that project" works. Turn it on in `.env`: `COMPOSE_PROFILES=files`, `STICKY_FILES_URL=http://stickyfiles:8788`, and one to three `STICKY_FILES_DIR_n` / `STICKY_FILES_NAME_n` pairs; then `docker compose up -d --build`, and tick "Let the model read files on the server" in the page's settings (per browser, off by default). The ticket log then lists every file the model read.

What keeps it safe: the folders are mounted read-only into a separate container with no published port, the service has no verb that writes anything, every path is resolved (symlinks included) and must stay inside its root, and names like `.env*`, `*.cred`, `*.key`, `*.pem`, `.ssh`, `.git`, `id_*` or anything containing `secret`, `token` or `password` are never listed, read or searched. Reads and results are size-capped. Two limits remain: text in a file can try to steer the model (the proxy tells it to treat file text as data, but a small model can still be fooled), and there is no login anywhere, so anyone who can reach the board server can ask the model about the mounted folders. Mount only what you would be fine with them reading. Tests: `python3 -I files/test.py` (the service) and `python3 -I files/test_loop.py` (the tool loop against a stand-in model). With Ollama the model's context is small (4096 tokens by default), so file text is capped at about 7,000 characters per request.

## Android app

A native Android client exists (offline-first, with a quick tour behind the "?" button, dictation, and the same priorities, modes, plan-first flow, ticket menu and ▶ button). It is **not part of this repository**; it lives in a separate project and there is no public download yet. It talks to this server's `/api/board`, so any server you run here works with it. The screenshots below are from it.

| Board | Ticket menu | Ticket | Quick tour |
|---|---|---|---|
| ![Android board](docs/screenshots/android-board.png) | ![Android menu](docs/screenshots/android-menu.png) | ![Android ticket](docs/screenshots/android-ticket.png) | ![Android tour](docs/screenshots/android-tour.png) |

If you write your own client, the board is one JSON document at `GET/PUT /api/board`: `PUT {rev, board}` returns 409 plus the current board when `rev` is stale, and `GET /api/board?since=<rev>` answers `{unchanged: true}` cheaply. Keep unknown ticket fields when you write it back.

## Claude in tmux (optional)

If you run Claude Code in tmux with one window per project folder, the board can start work for you. Pressing a column's ▶ button, or "Work on now" in the ticket menu, only queues a request on the server (it often runs in Docker and cannot reach your tmux). A small watcher on the host, `claude-route watch`, polls that queue and types the fixed work prompt into the window of the Claude that owns the project, starting the window if needed. A busy Claude keeps the request queued for up to two minutes, and requests expire after ten. Without the watcher the buttons say "no dispatcher is running".

Setup, the project-to-folder map, the zsh helpers and the systemd units are described in [tmux/docs/claude-tmux.md](tmux/docs/claude-tmux.md). `tmux/install.sh` installs the pieces on a non-NixOS machine and `tmux/test.sh` runs their tests against a throwaway tmux server. Skip all of this if you use a single Claude session: "work on selected" works without it.

## Keeping it up to date

On the machine that runs it, clone the repo and start it once as above. Then `scripts/update.sh` does the updating: it fetches `origin`, and only if there is something new it fast-forwards the clone and runs `docker compose up -d --build`. It also rebuilds when the running container is older than the clone (after a `git pull` by hand, or a failed build), does nothing when both are current, and refuses to merge into a clone that has diverged. Your board and `.env` are not in the repo, so updates never touch them.

Run it every 5 minutes with a systemd user timer:

    mkdir -p ~/.config/systemd/user
    cp deploy/stickynotes-update.{service,timer} ~/.config/systemd/user/
    # edit ExecStart in the .service if the clone is not at ~/stickynotes
    systemctl --user daemon-reload
    systemctl --user enable --now stickynotes-update.timer
    loginctl enable-linger "$USER"          # keep the timer running when you are logged out

Or with cron: `*/5 * * * * /path/to/stickynotes/scripts/update.sh >> ~/stickynotes-update.log 2>&1`.

On a machine that uses Podman instead of Docker, run the script with `--podman` (it then calls `podman compose` and `podman image prune`). In the systemd unit, add it to `ExecStart` (`.../update.sh --podman`); in cron, after the script path. Start the container the first time with `STICKY_UID=0 STICKY_GID=0 podman compose up -d --build`. The script needs `podman compose` to work there (it runs `podman-compose` or `docker-compose` underneath).

Rootless Podman differs from Docker in ways that matter:

- **User in the container:** it must be 0 (which is you on the host), or the board can be read but not saved. `update.sh --podman` sets this; by hand, set `STICKY_UID=0` and `STICKY_GID=0` in `.env` or in front of the command.
- **Client addresses:** every client, including other machines on the LAN, appears to come from the compose network, so **`STICKY_ALLOW_FROM` does not restrict anyone**. There is no login: publish on `127.0.0.1` only, or limit the port with the host firewall.
- **Switching from Docker on the same machine:** run `docker compose down` first. Both use the same subnet and port, and Podman refuses to create a network on a subnet already in use.

For a private repo the clone needs read access (a deploy key or credential helper); for a public one `git clone https://...` is enough. Check what happened with `journalctl --user -u stickynotes-update`.

### The Update button

The server asks GitHub (at most every few hours) for the latest release of `vivianbp/stickynotes`. When that is newer than its own `VERSION`, the page shows **Update to X** in the header. The container can't rebuild itself, so pressing it only leaves a file next to the board; a systemd user unit on the host sees it and runs `scripts/update.sh`:

```sh
mkdir -p ~/.config/systemd/user
cp ~/stickynotes/deploy/stickynotes-update.{service,path} ~/.config/systemd/user/
systemctl --user daemon-reload && systemctl --user enable --now stickynotes-update.path
```

Adjust `ExecStart` in the service if you cloned elsewhere. The timer above is not needed for the button. Anyone who can open the page can press it; it only fast-forwards to what your `origin` has and rebuilds. Set `STICKY_RELEASE_REPO` in `.env` to watch a fork, or leave it empty to never ask GitHub. New releases are made with `scripts/release.sh X.Y.Z`.

## Version

`VERSION` holds the version number (semver; bump it when you ship). The server reports it, with the git commit it was built from, at `GET /api/version`, and the page shows it at the bottom of the settings, for example "Sticky Notes v0.1.0 · abc1234". `scripts/update.sh` passes the commit to the build (`STICKY_REV`, a compose build argument); a plain `docker compose up -d --build` shows the version only.

## Development

- `web/index.html` is the entire page: HTML, CSS and JS in one file, no build step, no dependencies, no test suite, no linter. Edit it and reload.
- `server/server.py` is the whole backend, Python standard library only: board storage (one JSON file, atomic writes, a revision counter), the MCP endpoint, the execute queue behind the ▶ buttons, and the optional `/ai/` proxy.
- The ticket shape is normalised by `norm()` in both files. When you change it, change both, and keep unknown fields.
- Test on a scratch port with a copy of a board, never your real one:

      python3 -I server/server.py --port 8798 --data /tmp/test-board.json

  Then open http://127.0.0.1:8798/ or POST JSON-RPC `tools/call` requests to `/mcp`.

Layout:

    web/index.html        the page
    server/server.py      server + MCP
    Dockerfile, compose.yml, .env.example
    VERSION
    scripts/update.sh     pull and rebuild when origin has news
    deploy/               systemd units for the update timer
    tmux/                 optional Claude-in-tmux pieces (claude-route, zsh helpers, units, install and test scripts)
    docs/                 notes and the screenshots used in this README

Inspired by [Nitepone/agent-stickynotes](https://github.com/Nitepone/agent-stickynotes); this is an independent implementation with no shared code.

## Licence

There is no licence file yet, so all rights are reserved for now. Ask before reusing the code.
