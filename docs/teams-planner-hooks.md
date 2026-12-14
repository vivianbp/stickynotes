# Hooks for MS Teams and Planner (idea, not built)

Status: design notes only. Nothing implemented.

## Approach

Add a small event layer to `server/server.py`. On each `Store` change, diff the old and new board and emit events:
`ticket.created`, `ticket.done`, `ticket.moved`, `ticket.due_soon`.

- Targets come from a git-ignored config file or env vars.
- Use only `urllib` (no new dependencies, keeps the stdlib-only rule).
- The same layer could also fire generic webhooks.

## MS Teams

- **Outgoing (easy):** post to a Teams Workflows webhook URL (the old Office 365 connectors are retired, so use a Workflows "post to channel" trigger). Post when a ticket is created, completed or overdue, or when an agent edits one.
- **Incoming (harder):** commands from Teams (e.g. "add ticket") need a bot with a public HTTPS endpoint. The server is LAN-only with no auth, so this would need a tunnel or relay. Skip unless wanted.

## Planner (Microsoft Graph)

Mapping:

| Board | Planner |
|---|---|
| Project | Plan, or a bucket in one shared plan |
| Ticket | Task |
| Steps | Checklist items |
| Due date | `dueDateTime` |
| Done | `percentComplete: 100` |

- **Extra ticket fields:** add `planner_id` and an etag to the ticket. Both `norm()` copies (server.py and index.html) must keep them, like `app_id`, `num`, `created_at`, `updated_at`.
- **Auth:** needs an Entra app registration; a work tenant may require admin consent. Simplest is delegated auth with a device-code login, refresh token stored on kerrigan.
- **Sync:** one-way (board to Planner) is simple and safe. Two-way works by polling Planner with etags (no delta query exists). Change notifications need a public endpoint, so polling is the practical choice. Conflict rule: board wins.

## Recommendation

Start with outgoing Teams notifications plus a one-way push to Planner. Both are small, safe and need no inbound access. Add two-way sync later if wanted.

## Open questions

1. Is this for the work (UW) tenant? That decides whether the Entra app can be registered without an admin.
2. Should Planner mirror the board, or be a second place to edit tickets?
