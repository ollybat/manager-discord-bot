# SpinBack Manager: project map

`python bot.py` starts the bot, locally and on Railway. That file only calls `spinback.bot.run()`.

## Start-up

1. `spinback/bot.py` imports `spinback/client.py`, which reads the settings (`.env` locally, Railway Variables when hosted), sets up logging and creates the one `bot` object.
2. `spinback/bot.py` then imports every module in `spinback/commands/`. Importing a command module registers its commands on the bot.
3. When the bot connects, `setup_hook` (in `client.py`) migrates the SQLite database (the schema version is 28), restores the persistent buttons (tickets, polls, giveaways, feedback, suggestions and rules), starts the background loops, locks every command that isn't a player command to staff, turns commands into panels and publishes the global command list. Stale per-server copies are cleared once the gateway is ready.

Imports only go one way: command modules import the bot from `client.py`, and `client.py` never imports a command module at the top.

## Where everything lives

### `spinback/`

- `spinback/bot.py`: Start-up and events: loads every command module, answers messages (anti-links, the tickets-only hint), handles command errors and runs the bot.
- `spinback/client.py`: The SpinBack Manager bot itself: settings, intents, start-up (setup_hook) and the background loops.

### `spinback/commands/`: Slash and ! commands, the /help catalog, and the panels every command opens.

- `spinback/commands/access.py`: Who may run what: the five staff roles, the staff lock on every non-player command, and the checks commands use.
- `spinback/commands/ai.py`: /ai: turn the ticket AI on or off, tell it about the server, and check its setup.
- `spinback/commands/community.py`: Community commands: /giveaway, /suggestion, /rules and the community panels (bounties, clan offers, links, store and /account).
- `spinback/commands/general.py`: General commands: /help, /avatar, /slowmode, /modstats, /embed, /embed-edit, /info user and /info bot, plus the bot owner's /ping and /sync.
- `spinback/commands/guides.py`: Live command catalog and permission-aware help guide.
- `spinback/commands/info.py`: /info: server, member and bot info.
- `spinback/commands/moderation.py`: Moderation: /kick, /ban, /warn, /timeout, /unban, /untimeout, /purge, /modlog, /report and /anti-links.
- `spinback/commands/panels.py`: Every slash command opens a SpinBack panel instead of asking for options.
- `spinback/commands/prefix.py`: The quick ! commands: !help, !whois, !serverinfo, !stats, !mytickets, !aigaps, !weekly, !clear, !lock and !unlock.
- `spinback/commands/setup.py`: /setup, /dashboard, /welcomer, /roles and /verifypanel: what a server owner uses to set the bot up.
- `spinback/commands/staff.py`: Staff commands: /staffhub, /duty, /staffboard, /reply and the bot owner's /backup.
- `spinback/commands/tickets.py`: /ticket: the commands staff and players use inside a ticket, plus /reimburse.

### `spinback/tickets/`: Support tickets: opening and closing them, the staff tools row, transcripts and updates for players.

- `spinback/tickets/feedback_alerts.py`: What players say after a ticket closes, brought to staff.
- `spinback/tickets/player_updates.py`: Private DM updates for the ticket owner, so nobody has to sit and watch their ticket.
- `spinback/tickets/reply_tracker.py`: Who spoke last in each ticket: the player or staff.
- `spinback/tickets/saved_replies.py`: Saved replies: ready-made answers staff send in one click from Staff tools.
- `spinback/tickets/service.py`: Tickets from start to finish: opening one (region, type and form), staff claims and hand-overs, the queue, the reimbursement form, closing with a transcript, and the inactivity checks.
- `spinback/tickets/tools.py`: The ticket's control row and the staff tools menu.
- `spinback/tickets/transcript.py`: Render a ticket channel's history as the plain-text archive staff keep.

### `spinback/ai/`: The ticket AI: the assistant itself, its providers, its request budget and what it learns and remembers.

- `spinback/ai/ai_log.py`: The AI log: the private #spinback-ai-logs channel and the cards posted there.
- `spinback/ai/actions.py`: Things the AI helper can do in a ticket, each one behind a button the player has to press.
- `spinback/ai/assistant.py`: SpinBack ticket assistant: answers players inside their ticket until staff take over.
- `spinback/ai/budget.py`: Keep each AI request small enough for free plans, without losing what matters.
- `spinback/ai/channel_knowledge.py`: The AI reads the server's own info channels (rules, announcements, wipes, FAQ, store...).
- `spinback/ai/learning.py`: What the ticket AI learns from the server's own staff.
- `spinback/ai/player_memory.py`: Player memory: a player's earlier tickets, for the AI helper and for staff.
- `spinback/ai/server_layout.py`: The Discord server's public channels and roles, as text for the AI.
- `spinback/ai/providers.py`: Which AI service answers tickets: Anthropic, or a free OpenAI-compatible one (Groq, Google Gemini).

### `spinback/staff/`: Staff tools: on-duty shifts, the staff leaderboard, the staff hub, workload stats and the weekly report.

- `spinback/staff/duty.py`: On-duty shifts: staff clock on with /duty so players' tickets ping the people who are actually around.
- `spinback/staff/hub.py`: /staffhub: one panel with everything a staff member needs before they pick up work.
- `spinback/staff/leaderboard.py`: /staffboard: how each staff member did over the last 7 days.
- `spinback/staff/stats.py`: Read-only ticket workload statistics for the staff statistics command.
- `spinback/staff/weekly_report.py`: The weekly support report: last week's tickets in one card, posted to the ticket logs channel.

### `spinback/community/`: Community features: the bounty and clan boards, giveaways, polls, suggestions, welcomes, wipes and rules.

- `spinback/community/boards.py`: Community panels and commands: bounty board, clan offers, links, gems, store and /account.
- `spinback/community/giveaways.py`: Persistent giveaways with a private setup wizard and audited random draws.
- `spinback/community/polls.py`: Polls opened before /poll moved to the RCE bot: their vote menus keep working (one vote per member, which they may change) and each poll still ends on time.
- `spinback/community/rules.py`: The SpinBack rules panel: stored rule sections, the public panel, and the edit form.
- `spinback/community/suggestions.py`: Member suggestions: storage helpers, the vote view, and the submit modal.
- `spinback/community/welcomer.py`: Welcome messages: the welcome card for new members and the check for which welcome channels are set.
- `spinback/community/wipes.py`: Wipe scheduling: storage helpers, embeds, and posting. New wipes are planned with the RCE bot's /wipe; schedules saved here before that still post on time.

### `spinback/ui/`: Shared Discord UI: the dashboard, persistent buttons and forms, and the embed builders.

- `spinback/ui/dashboard_setup.py`: Interactive dropdown-based dashboard setup flows.
- `spinback/ui/embeds.py`: The embed builders: ticket cards, the support panel text, priority and feedback cards, stats and archives.
- `spinback/ui/views.py`: Persistent buttons, menus and forms: the /dashboard shell, the ticket panel and its form, region and type pickers, verification, confirmations and the post-ticket rating.

### `spinback/brand/`: How SpinBack looks: names, colours, the logo and the starter rule texts.

- `spinback/brand/identity.py`: Product branding and the starter rule texts used by the rules panel.
- `spinback/brand/logo.py`: Server logos: the bundled SpinBack mark, a per-server upload, and the helpers that post them.
- `spinback/brand/logo_image.py`: The SpinBack logo the bot ships with.
- `spinback/brand/theme.py`: SpinBack's blue theme: every embed colour in the bot comes from here.

### `spinback/core/`: The plumbing every feature uses: settings, the SQLite database, backups, the status endpoint and the RCE bot link.

- `spinback/core/config.py`: Settings from the environment (.env locally, Railway Variables when hosted), start-up checks and logging.
- `spinback/core/database.py`: The SQLite database: schema and migrations, tickets, configs, polls, giveaways, audit records and backups. It holds the schema, migrations, config and backups, and mixes in one class per topic from `spinback/core/db/`.
- `spinback/core/db/tickets.py`: Tickets: opening, updating, notes, history, feedback, closing and the audit trail.
- `spinback/core/db/staff_roles.py`: Staff roles: which Discord roles count as staff and which can see tickets.
- `spinback/core/db/ai.py`: The ticket AI: per-server settings and each ticket's AI state.
- `spinback/core/db/polls.py`: Polls: settings, polls, options and votes.
- `spinback/core/db/giveaways.py`: Giveaways: creating, entering and drawing winners.
- `spinback/core/db/wipes.py`: Wipe announcements: scheduled wipes and when they were announced.
- `spinback/core/db/rules.py`: Rules and branding: rule texts, the rules panel, reaction emojis and the server logo.
- `spinback/core/db/suggestions.py`: Suggestions: posted suggestions and their votes.
- `spinback/core/db/constants.py`: Role fields and audit action names the database parts share.
- `spinback/core/health.py`: Optional read-only status endpoint for hosted deployments.
- `spinback/core/postgres.py`: Optional PostgreSQL adapter helpers.
- `spinback/core/rce.py`: Link to the SpinBack RCE bot: who is this Discord member in game?
- `spinback/core/bucket.py`: Small client for Railway's file storage (S3 API), standard library only.
- `spinback/core/snapshots.py`: Nightly copies of the bot's database, on the Railway volume and in a Railway bucket, and putting one back.
- `spinback/core/utils.py`: Shared ticket metadata, time, naming, and access-control helpers.

### Around the package

- `tests/`: one test file per feature, plus `tests/test_core.py` for the database and the command layer. `pytest.ini` points pytest here.
- `scripts/validate_bot.py` and `scripts/validate_dashboard.py`: parse every module and refuse placeholders or relay tools.
- `docs/`: this map and `SETUP_GUIDE.md`.

## Adding a command

1. Put it in the `spinback/commands/` module for its area, decorated with `@bot.tree.command` (`from spinback.client import bot`) or added to that module's command group.
2. It is staff-only automatically. Only the names in `PLAYER_COMMANDS` (`spinback/commands/access.py`) stay open to players.
3. Add it to the catalog in `spinback/commands/guides.py` (`COMMAND_ACCESS` and a help section). The tests check that every command is listed.
4. Run the checks: `ruff check . && ruff format --check .`, `python scripts/validate_bot.py`, `python scripts/validate_dashboard.py` and `python -m pytest -q`.

## Configuration contract

`/setup roles owner_role co_owner_role head_admin_role admin_role moderator_role` accepts exactly five distinct normal roles and is server-owner-only. Those five roles grant staff permissions and are the ticket notification targets. There is no `/setup staff` command. `/dashboard` is restricted to configured owner/co-owner roles and its checks are repeated on every interaction; setup flows use Discord role/channel selectors. Any server member may use `/report`; reports are delivered to the staff-only channel selected in the dashboard. Ticket inactivity is persisted in SQLite and views are re-registered at startup. `/help` is rendered from the live command tree, so it stays accurate without hand-written lists. `/setup logo image:` stores one server's own picture (PNG, JPEG, GIF, or WebP up to 512 KB) in SQLite and `clear: True` removes it again; every server that never uploads one keeps the bundled mark.

## Reliability notes

SQLite startup creates base tables before inspecting or adding columns, so the priority column and the feedback table arrive on existing databases without a rebuild; then creates indexes and records the schema version. Railway startup checks that `DATABASE_PATH` is inside the attached `RAILWAY_VOLUME_MOUNT_PATH`; a missing/mismatched volume logs a warning because the volume itself must be attached in Railway service settings. Ticket creation and closure defer before slow Discord/history operations and respond through followups. A ticket is marked closed only after the transcript archive succeeds; its ticket, closure-history, and audit rows are finalized atomically. Inactivity and feedback component IDs are unique per ticket, a feedback DM that the owner has blocked is logged and skipped without blocking closure, scans confirm a missing channel with Discord before cleaning an open row, and reachable owners are not auto-closed if their notice could not be delivered. Unexpected loop errors are isolated per guild/ticket so one bad record does not stop maintenance. The status endpoint is inert if its port cannot be bound, reports a degraded 503 when its own status report fails, and exposes no tokens, IDs, guild names, or member data. All operator-facing failures use actionable messages where possible.

Keep tokens, SQLite files, logs, and transcripts private.
