# SpinBack Manager: project map

`python bot.py` starts the bot, locally and on Railway. That file only calls `spinback.bot.run()`.

## Start-up

1. `spinback/bot.py` imports `spinback/client.py`, which reads the settings (`.env` locally, Railway Variables when hosted), sets up logging and creates the one `bot` object.
2. `spinback/bot.py` then imports every module in `spinback/commands/`. Importing a command module registers its commands on the bot.
3. When the bot connects, `setup_hook` (in `client.py`) migrates the SQLite database (the schema version is 28), puts the buttons on posted cards back to work, starts the background loops, locks every command that isn't a player command to staff and publishes the global command list. Stale per-server copies are cleared once the gateway is ready.

Imports only go one way: command modules import the bot from `client.py`, and `client.py` never imports a command module at the top.

## Where everything lives


### `spinback/`

- `spinback/bot.py`: Start-up and events: loads every command module, answers messages (anti-links, the tickets-only hint), handles command errors and runs the bot.
- `spinback/client.py`: The SpinBack Manager bot itself: settings, intents, start-up (setup_hook) and the background loops.

### `spinback/commands/`

Slash and ! commands. Each opens the right page of a panel; the panels live beside what they are about.

- `spinback/commands/access.py`: Who may run what: the five staff roles, the staff lock on every non-player command, and the checks commands use.
- `spinback/commands/ai.py`: /ai: the AI helper that answers players in tickets.
- `spinback/commands/community.py`: Community commands: the panels players use (/panel, /bounty, /clanoffers), /account, /giveaway, /suggestion and /rules.
- `spinback/commands/errors.py`: What people read when a command is refused or goes wrong. The handlers in bot.py send it.
- `spinback/commands/guides.py`: Every command the bot has, who may use it and where /help lists it.
- `spinback/commands/help.py`: /help: what somebody can use, in groups. Players get theirs on one page, staff pick an area.
- `spinback/commands/info.py`: /info and /avatar: about somebody, about this server and about the bot.
- `spinback/commands/moderation.py`: Moderation: /warn, /timeout, /untimeout, /kick, /ban, /unban, /modlog, /modstats, /purge, /slowmode, /anti-links and /report, and what a right-click on somebody or on a message offers.
- `spinback/commands/owner.py`: /ping, /sync and /backup: one page for the owner of the bot.
- `spinback/commands/player_hub.py`: /hub, /mytickets and /status: the player's own side of the bot. Each opens a page of the same private panel.
- `spinback/commands/posts.py`: /embed and /embed-edit: a post in the bot's own name.
- `spinback/commands/prefix.py`: The quick ! commands: !help, !whois, !serverinfo, !stats, !mytickets, !aigaps, !weekly, !clear, !lock and !unlock.
- `spinback/commands/setup.py`: /setup, /dashboard, /welcomer, /roles and /verifypanel: what a server owner uses to set the bot up.
- `spinback/commands/staff.py`: /staffhub, /duty, /staffboard and /reply: what staff need while they answer tickets.
- `spinback/commands/tickets.py`: /ticket, for staff inside a ticket, and /reimburse for everyone.

### `spinback/tickets/`

Support tickets: opening and closing them, the card on top, the staff tools, transcripts and the rating.

- `spinback/tickets/actions.py`: What can be done with a ticket. The buttons under it, the staff tools and the /ticket commands all come here.
- `spinback/tickets/cards.py`: What everything about a ticket looks like: the support panel, the card on top of a ticket, the notes in it, the private messages to the player, the rating, the card in the log and the numbers.
- `spinback/tickets/closing.py`: How a ticket ends: the few seconds in which "Keep it open" still works, the chat saved in the log channel, and the player's own copy.
- `spinback/tickets/live.py`: The card on top of every ticket. It is drawn again when something about the ticket changes, and only then.
- `spinback/tickets/panel.py`: Asking for help: the support panel, the one form behind it (also behind /reimburse), and posting the panel.
- `spinback/tickets/player_updates.py`: Private messages to the player, so that nobody has to sit and watch their ticket.
- `spinback/tickets/queue.py`: The open tickets of a server: `/ticket list` for staff, and `!mytickets` for the ones a member of staff has.
- `spinback/tickets/quiet.py`: Tickets nobody writes in any more. The player is asked whether they still need help, and a day later it closes.
- `spinback/tickets/rating.py`: The stars a player gives after their ticket closed, and what they want to say about it.
- `spinback/tickets/reply_tracker.py`: Who spoke last in each ticket: the player or staff.
- `spinback/tickets/saved_replies.py`: Saved replies: ready-made answers staff send in one click from Staff tools.
- `spinback/tickets/service.py`: Tickets: opening one, what happens when somebody writes in it, the line of players waiting for staff, and calling staff. How one ends is in closing.py, what staff do with one in actions.py, and the card on top of it in live.py.
- `spinback/tickets/tools.py`: The buttons under a ticket, and the staff tools: one private panel with everything staff can do with it.
- `spinback/tickets/transcript.py`: Writes a ticket's chat down as the plain text file that staff and the player keep.

### `spinback/ai/`

The ticket AI: the assistant itself, its providers, its request budget and what it learns and remembers.

- `spinback/ai/actions.py`: The buttons under what the AI helper says. It only offers something: nothing happens until somebody presses.
- `spinback/ai/ai_log.py`: The AI log: one private channel where staff see everything the AI helper does in tickets.
- `spinback/ai/assistant.py`: SpinBack ticket assistant: answers players inside their ticket until staff take over.
- `spinback/ai/budget.py`: Keep each AI request small enough for free plans, without losing what matters.
- `spinback/ai/channel_knowledge.py`: The AI reads the server's own info channels (rules, announcements, wipes, FAQ, store...).
- `spinback/ai/learning.py`: What the ticket AI learns from the server's own staff.
- `spinback/ai/pages.py`: The AI helper's staff page (/ai setup, info and status): on or off, what it should know, how it's doing, and the questions it couldn't answer.
- `spinback/ai/player_memory.py`: Player memory: a player's earlier tickets. The AI helper reads them here, staff see them on a page of their own (tickets/cards.py).
- `spinback/ai/providers.py`: Which AI service answers tickets: Anthropic, or a free OpenAI-compatible one (Groq, Google Gemini).
- `spinback/ai/server_layout.py`: What the Discord server looks like, as text for the ticket AI: categories, channels and roles.

### `spinback/staff/`

For staff: the dashboard, the staff hub, duty, moderation, reports, numbers and posts in the bot's name.

- `spinback/staff/channel_tools.py`: Looking after one channel: clearing it (/purge and !clear) and its slowmode (/slowmode).
- `spinback/staff/channels.py`: Channels only staff can read: making one, and refusing one that everybody can read.
- `spinback/staff/dashboard.py`: The set-up dashboard: the one thing to do next, how every part of the bot is doing, and a page for each.
- `spinback/staff/duty.py`: On-duty shifts: staff clock on with /duty so players' tickets ping the people who are actually around.
- `spinback/staff/hub.py`: /staffhub, /duty and /staffboard: one private panel with what staff need before they pick up work.
- `spinback/staff/leaderboard.py`: /staffboard: how each staff member did over the last 7 days.
- `spinback/staff/link_guard.py`: Link protection (/anti-links): links from outside are taken away, unless staff said the website or the role is fine.
- `spinback/staff/members.py`: One page per member behind /modlog, /warn, /timeout, /untimeout, /kick, /ban and /unban: who they are, what staff did to them before, and doing it.
- `spinback/staff/post_maker.py`: Posts in the bot's own name: a title, words, a picture and a button with a link. Staff see it as it will look before anybody else does, and can change it later.
- `spinback/staff/records.py`: What staff did to a member: warnings, time-outs, kicks and bans. Doing it, telling them, and reading it back.
- `spinback/staff/reports.py`: Reports: a player tells staff about somebody, staff get a card with buttons, and whoever wrote it hears back.
- `spinback/staff/stats.py`: Read-only ticket workload statistics for the staff statistics command.
- `spinback/staff/weekly_report.py`: The weekly support report: last week's tickets in one card, posted to the ticket logs channel.

### `spinback/community/`

For players: the hub, giveaways, ideas, the bounty board, clan offers, links, the welcome card, verification and rules.

- `spinback/community/account.py`: What a player has with SpinBack: gamer tag, clan, Gems, VIP and orders. Only they can see it.
- `spinback/community/bounties.py`: The bounty board: clans with a price on their head.
- `spinback/community/clan_offers.py`: The weekly clan offers: once a week a clan can ask for its VIPs and ranks.
- `spinback/community/giveaways.py`: Giveaways: one press to enter, and the winners are drawn by themselves when the time is up.
- `spinback/community/hub.py`: The player hub: one private panel with somebody's tickets, their account, the game server and the rules.
- `spinback/community/links.py`: The three panels that show players the way: our links, Gems and the store.
- `spinback/community/people.py`: /info and /avatar: a page about somebody, about the server and about the bot.
- `spinback/community/posted.py`: The panels staff post for everyone: the links, Gems and store panels, the bounty board and the clan offers.
- `spinback/community/role_list.py`: The role list: every role with how many people have it, highest first, posted with /roles setchannel.
- `spinback/community/rules.py`: The rules: a panel with a button for every set, the set it opens in private, and the staff page behind /rules.
- `spinback/community/start.py`: What the community panels need from the moment the bot is online: their tables, their buttons, and a look every few minutes at whether a posted panel should be drawn again.
- `spinback/community/suggestions.py`: Ideas from players: everyone can vote on them, and staff say what becomes of each.
- `spinback/community/verification.py`: The verification panel: a new member says yes to the rules and gets the role that opens the server.
- `spinback/community/welcomer.py`: The card for new members: who joined, and the few places to go first. Staff set it up with /setup welcomer.
- `spinback/community/wipes.py`: Wipes that were planned with this bot before /wipe moved to the game bot: each is still announced on time.

### `spinback/ui/`

What every message is made of: the blocks (kit.py), private panels with pages (panel.py) and cards that stay up.

- `spinback/ui/kit.py`: The blocks every message of the bot is made of.
- `spinback/ui/panel.py`: A private panel with pages: every press changes the same message.
- `spinback/ui/posting.py`: Putting up a card that stays in a channel: one message, changed where it is, that moves when staff pick another channel.

### `spinback/brand/`

How SpinBack looks: names, colours, the logo and the starter rule texts.

- `spinback/brand/banners.py`: The banners on top of the bot's cards.
- `spinback/brand/emblem.py`: The bot's own small pictures for panel text, uploaded once as application emojis.
- `spinback/brand/icons.py`: The bot's own icons, in place of ordinary emoji.
- `spinback/brand/identity.py`: Product branding and the starter rule texts used by the rules panel.
- `spinback/brand/logo.py`: Server logos: the bundled SpinBack mark, a per-server upload, and the helpers that post them.
- `spinback/brand/logo_image.py`: The SpinBack logo the bot ships with.
- `spinback/brand/theme.py`: SpinBack's blue theme: every colour of a card comes from here.

### `spinback/core/`

The plumbing every feature uses: settings, the SQLite database, backups, the status endpoint and the RCE bot link.

- `spinback/core/background.py`: Work that goes on after somebody got their answer, such as a private message or renaming a channel.
- `spinback/core/bucket.py`: A small client for Railway's file storage (a "bucket"): put, get, delete and list.
- `spinback/core/config.py`: Settings from the environment (.env locally, Railway Variables when hosted), start-up checks and logging.
- `spinback/core/database.py`: The SQLite database: schema and migrations, tickets, settings, giveaways, audit records and backups.
- `spinback/core/health.py`: Optional read-only status endpoint for hosted deployments.
- `spinback/core/postgres.py`: Optional PostgreSQL adapter helpers.
- `spinback/core/rce.py`: Link to the SpinBack RCE bot: who is this Discord member in game?.
- `spinback/core/reading.py`: Reads what a message says, whatever it is made of: its own words, embeds, and the text on a card.
- `spinback/core/snapshots.py`: Nightly copies of the bot's database: one on the Railway volume, and one in a Railway bucket.
- `spinback/core/utils.py`: Shared ticket metadata, time, naming, and access-control helpers.

### `spinback/core/db/`

The SQLite database, split by topic. `spinback.core.database.Database` puts the parts together.

- `spinback/core/db/ai.py`: The ticket AI: per-server settings and each ticket's AI state.
- `spinback/core/db/constants.py`: Role fields and audit action names the database parts share.
- `spinback/core/db/giveaways.py`: Giveaways: creating, entering and drawing winners.
- `spinback/core/db/rules.py`: Rules and branding: rule texts, the rules panel, reaction emojis and the server logo.
- `spinback/core/db/staff_roles.py`: Staff roles: which Discord roles count as staff and which can see tickets.
- `spinback/core/db/suggestions.py`: Suggestions: posted suggestions and their votes.
- `spinback/core/db/tickets.py`: Tickets: opening, updating, notes, history, feedback, closing and the audit trail.
- `spinback/core/db/wipes.py`: Wipes planned with this bot before /wipe moved to the game bot, and when they were announced.

### Around the package

- `tests/`: one test file per feature. `tests/server.py` is a pretend Discord server and `tests/cards.py` reads and presses cards. `pytest.ini` points pytest here.
- `scripts/validate_bot.py` and `scripts/validate_dashboard.py`: parse every module and refuse placeholders or relay tools.
- `docs/`: this map, `SETUP_GUIDE.md` and `LOOK.md`.

## Adding a command

1. Put it in the `spinback/commands/` module for its area, without options, and let it open a page of a panel (`docs/LOOK.md`).
2. Give it `@staff()`, `@admin()` or `@dashboard_access()` from `spinback/commands/access.py`. A command for players goes into `PLAYER_COMMANDS` there; everything else is locked to staff by itself.
3. Add it to `COMMAND_ACCESS` and one of the `SECTIONS` in `spinback/commands/guides.py`, so `/help` lists it. The tests check that.
4. Run the checks: `ruff check . && ruff format --check .`, `python scripts/validate_bot.py`, `python scripts/validate_dashboard.py` and `python -m pytest -q`.

## Reliability notes

SQLite startup creates base tables before inspecting or adding columns, so the priority column and the feedback table arrive on existing databases without a rebuild; then creates indexes and records the schema version. Railway startup checks that `DATABASE_PATH` is inside the attached `RAILWAY_VOLUME_MOUNT_PATH`; a missing/mismatched volume logs a warning because the volume itself must be attached in Railway service settings. Ticket creation and closure defer before slow Discord/history operations and respond through followups. A ticket is marked closed only after the transcript archive succeeds; its ticket, closure-history, and audit rows are finalized atomically. Inactivity and feedback component IDs are unique per ticket, a feedback DM that the owner has blocked is logged and skipped without blocking closure, scans confirm a missing channel with Discord before cleaning an open row, and reachable owners are not auto-closed if their notice could not be delivered. Unexpected loop errors are isolated per guild/ticket so one bad record does not stop maintenance. The status endpoint is inert if its port cannot be bound, reports a degraded 503 when its own status report fails, and exposes no tokens, IDs, guild names, or member data. All operator-facing failures use actionable messages where possible.

Keep tokens, SQLite files, logs, and transcripts private.
