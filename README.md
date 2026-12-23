# SpinBack Manager Discord Bot

This repository preserves the existing SQLite deployment and `DATABASE_PATH` contract. SQLite migrations are additive and schema version 27; use `Database.backup()` before upgrades. A startup schema/integrity check runs before the Discord client starts.

PostgreSQL is not a runtime backend or a tested SQLite migration path: `spinback/core/database.py` always uses SQLite and `DATABASE_PATH`. The separate `spinback/core/postgres.py` module is an optional operator helper with a baseline schema sketch; it does not migrate data or switch the bot runtime. Setting `DATABASE_URL` has no effect on the bot. The SQLite source is never modified. Install `requirements-postgres-tools.txt` only if you explicitly use that helper.

## Where things are

```text
bot.py              start the bot: python bot.py (Railway runs the same)
spinback/
  bot.py            start-up and events
  client.py         the bot itself: settings, start-up and background loops
  commands/         slash and ! commands, one file per area, plus /help
  tickets/          opening, working on and closing tickets
  ai/               the ticket AI
  staff/            duty, staff leaderboard, staff hub, stats, weekly report
  community/        boards, giveaways, polls, suggestions, welcomes, wipes, rules
  ui/               dashboard, buttons and forms, embeds
  brand/            names, colours and the logo
  core/             settings, database, backups, status endpoint, RCE link
tests/              the test suite (python -m pytest -q)
scripts/            source checks run by CI
docs/               PROJECT_MAP.md (every file explained) and SETUP_GUIDE.md
```

## AI on the free Groq plan

Groq's free plan allows about 8,000 tokens a minute per model, so the AI keeps every request small:
- It always reads the player's first message (their form answers) and as many of the newest messages as fit.
- From the server's rules, saved replies and info channels, it picks the parts that match the ticket.
- If Groq asks it to wait a few seconds, it waits and tries again.
- If the main model's limit is used up, it answers with a backup model (`openai/gpt-oss-20b`, then `llama-3.1-8b-instant`). Each model has its own limit.

`AI_PROMPT_TOKENS` changes the size limit (default 2,000 on Groq; `0` means no limit). Paid services such as Anthropic always get the full prompt.

## Database backups

Railway's volume backups need the Pro plan, so the bot keeps its own:
- Once a day it saves a copy of its database in `backups/` on the volume and keeps the newest 7 (`BACKUP_KEEP`). The same copy goes to a Railway bucket, away from the volume, which keeps the last 7 days and one for each of the last 4 weeks. `BACKUPS=0` turns both off.
- These copies sit on the same volume as the database, so download one now and then with **`/backup`**. It's bot owner only and sends a gzipped copy that only you can see.

## Staff-only commands

Every slash command is for the staff roles saved by `/setup roles`, except the ones players need: `/help`, `/account`, `/report`, `/reimburse`, `/suggestion send`, `/ticket requestclose`, `/avatar` and `/info`. Staff commands are hidden from players in Discord's command list. If someone gets one anyway, the bot refuses unless they hold a staff role (the server owner always can). To change who sees a command in the list, use Server Settings → Integrations → SpinBack Manager.

**`/staffhub`** is a private overview for staff: who is waiting for staff (longest first, with links), the tickets you hold, urgent and high tickets, what the AI helper did today, and this week's ratings. It has a 🔄 Refresh button.

**`/duty`** clocks you on or off. While anyone is on duty, staff pings (AI handovers, players asking for staff, urgent tickets) mention the on-duty staff instead of every staff role; when nobody is on duty the staff roles are pinged as before. A shift ends by itself after 12 hours. Set `DUTY_PINGS=0` in Railway Variables to always ping the roles. The staff hub shows who is on duty and has a **Go on / off duty** button.

**`/reply`** sends one of the server's saved replies in the ticket you're in, picked from a list. `{player}` and `{staff}` are filled in, and it counts as your reply (it claims an unclaimed ticket and pauses the AI). Add or change saved replies from the ticket's **Staff tools → Saved replies**.

**`/staffboard`** ranks staff over the last 7 days: tickets closed, tickets claimed, the average rating on tickets they held, how fast they picked tickets up, and hours on duty. It's also a button on the staff hub.

## Commands open panels

No slash command asks for options any more. Type the command, for example `/ban`, `/ticket transfer` or `/setup tickets`, and a private SpinBack panel opens:

- **Members, channels and roles** are picked from menus.
- **Choices and yes/no** are dropdowns. Things Discord used to autocomplete, like polls, giveaways, wipes, bounties and `/help` topics, are dropdowns of the same list.
- **Text, numbers and images** go in the **✏️ Details** form. Numbers are checked against their limits before anything runs.
- **Run** unlocks once everything required is filled in, and then the command does exactly what it did before. **Cancel** closes the panel.

Only the person who opened a panel can use it, and permissions are checked when the panel opens, as before. Commands without options work as they always did.

## Setup

For interactive setup, open `/dashboard` and use the module buttons. Permission roles, ticket channels, welcome channels, verification, announcements, and report routing use Discord role/channel dropdowns instead of copying IDs. Publishing public panels is a separate, clearly labeled action.

### Giveaways

Community polls moved to the SpinBack RCE bot. Polls opened here before the move keep their vote menus and still end on time.

Server managers can use `/giveaway config` to choose an announcement channel, optionally ping a role, enter a free-text reward, set 1–50 winners, and choose a duration (24 hours by default). Members get one persistent entry per giveaway; the bot draws winners when the timer expires or when staff run `/giveaway end giveaway_id`. Active giveaways and entries survive restarts.

### Support panel

The support panel (posted by `/setup tickets`, and updated in place automatically) is one box: the heading **🎟️ SpinBack Support**, a short intro, the four ticket types (🎮 In-game inquiries, 🛒 Billing, 🗂️ Bounty claims, 🎟️ General), the "What's your ticket about?" picker and a small reply-time note, all inside the box. When `/panel links` has your Discord invite, the note ends with it. Each type asks its own two questions. Tickets opened before the change keep their old type names. Name a server emoji `spinback`, `support` or `ticket` to use it in the heading.

### Inside a ticket: four buttons, one staff menu

Every ticket has four buttons: **🙋 Claim**, **🛠️ Staff tools**, **📣 Get staff** and **🔒 Close**.

- **Staff don't have to press anything to start.** The first staff member who types in a ticket claims it, and the AI steps back.
- **🛠️ Staff tools** opens one private menu: claim or hand back, transfer, set priority, add a member, AI summary, AI draft reply (with a **Send it** button that posts it under your name), add or read staff notes, **player history** (their earlier tickets, how each ended, staff notes and ratings), AI on or off for this ticket, and close with a reason.
- **Saved replies.** Staff tools → **💬 Saved replies** sends a ready-made answer under your name in one click (it claims the ticket and pauses the AI, like typing). Every server starts with three (*Need more details*, *Looking into it*, *All sorted*); staff add and remove their own, up to 25. `{player}` becomes the player's mention and `{staff}` your name.
- **Nobody forgotten.** When a ticket needs a person (the AI handed it over, or the AI is off) and nobody has claimed it after `UNCLAIMED_REMINDER_MINUTES` (default 30, `0` = off), staff get one reminder ping.
- **🌐 Translate.** Staff tools → Translate shows the player's messages in English. **Reply in their language** lets staff write in English; the AI translates it and posts it under their name, with the English underneath for other staff.
- **Place in line.** When a ticket needs a person (the AI handed it over, or the AI is off), the player sees their place in the queue, how long staff usually take, and that they'll get a DM when someone takes it. `QUEUE_POSITION=0` turns it off.
- **Nobody left on read.** When the staff member who has a ticket hasn't answered the player for `CLAIMED_NUDGE_MINUTES` (default 60, `0` = off), the bot pings just them, once per player message. Staff type `!mytickets` to see their open tickets, with the ones waiting on them first and how long each has waited.
- **Hear what players think.** After rating a closed ticket, players can press **💬 Tell us more** to leave a comment, which is posted in the ticket logs channel. A rating of `FEEDBACK_ALERT_STARS` or fewer (default 2, `0` = off) posts one **⚠️ Low rating** card there, showing who handled the ticket, why it was closed and what the player said.
- **The AI learns from your staff.** It treats your saved replies as the server's approved answers, so it gives the same facts staff would. It also reads how staff solved recent tickets of the same type that went well (rated 4–5 stars, or "That fixed it") and follows the same approach, without ever mentioning other players. `AI_LEARN=0` turns this off.
- **The AI knows what's happening now.** It knows the current time, so "when is wipe?" gets "Thursday 19:00 UTC, in about 2 days". With the RCE bot linked, it also sees live whether the game server is answering and how many players are on (a count only), so "is the server down?" gets a real answer: console fixes if it's up, or a high-priority handover to staff if it isn't.
- **The AI tells you what it didn't know.** When a player asks something about your server that the AI can't answer (wipe days, prices, how to get a role), it notes the question. The weekly report lists them under **❓ The AI didn't know**, and `!aigaps` shows the last 30 days. Add a saved reply for one and the AI uses it from the next ticket on.
- **Weekly support report.** Every Monday (from `WEEKLY_REPORT_HOUR` UTC, default 9) the ticket logs channel gets last week's numbers: tickets opened and closed, how many the AI solved, claim and close times, the player rating, who took the most tickets, and an AI summary of what players needed most with ideas to save staff time. `!weekly` shows it any time; `WEEKLY_REPORT=0` turns it off.
- **Claiming gives you a catch-up.** Press Claim (button or Staff tools) and you privately get an AI summary of the ticket: the problem, what's already given, what's missing and the next step.
- **Players get DM updates.** The ticket owner gets a DM when staff pick up their ticket, when staff reply while they've been quiet for 10+ minutes (at most one every 30 minutes), and when the ticket closes (with the reason and a copy of the transcript). Closed DMs are skipped quietly; `PLAYER_DMS=0` in Railway turns this off.
- **The AI remembers players.** It reads the player's earlier tickets on your server, so it doesn't ask again for what's already known, spots a repeat problem, and hands over to staff when the same request (like a reimbursement) was handled recently. Staff notes are never shown to the AI. The AI summary adds a *Past tickets* line when it matters.
- **📣 Get staff** lets the player call staff (or the staff member who has the ticket), at most once every 10 minutes. **🔒 Close** closes with a reason for staff, and asks staff to close it for the player.
- **Tag the bot** (`@SpinBack Manager …`) in a ticket and the AI answers, even after staff claimed it. Staff get a staff-facing answer ("summarise this", "what should I say?"). Outside tickets, or in DMs, the bot replies that it only helps inside tickets and points to the support panel.

### Bounty board, clan offers and community panels

- **Bounty board.** `/bounty board` posts a live board that updates itself. Staff use `/bounty add` (tag, name, reward, wipes, grid, optional clan role), `/bounty wipe` (count a survived wipe; the bounty ends after the last one), `/bounty claim` (pays a raider and removes it), `/bounty remove` and `/bounty list`. Choose £, € or $ and a note line with `/bounty board`.
- **Clan offers.** `/clanoffers post` posts the weekly request panel (default Wednesday 00:00 to Saturday 18:00 UTC; change it with `/clanoffers schedule`). The button opens and closes on its own. Clans send one request a week; it goes to the staff channel with their linked game account, and the leader gets a DM copy. `/clanoffers offers` edits the Offer list, and `/clanoffers requests` shows the week.
- **Panels.** `/panel links` (Discord, website, store, leaderboards, clans), `/panel store` (store, privacy and terms links) and `/panel gems`. Re-running a command updates the panel in place and remembers the links you set before.
- **`/account`.** Any member sees their linked gamer tag, gems, VIP and recent store orders from the RCE bot (only they can see it). The store and gems panels get a "My orders"/"My gems" button for the same.

### Your own logo

Every panel and message the bot posts carries the SpinBack picture: the support panel as its main image, the rules panel beside the *Powered by SpinBack* footer, and the welcome, help, ticket, and bot-status cards as their thumbnail. The bot ships with a bundled 400×400 mark, and `/setup logo image:` replaces it for **your server only** with your own PNG, JPEG, GIF, or WebP up to 512 KB. The picture is checked from its own bytes rather than its filename, stored in SQLite so it survives restarts and redeploys, and the posted support and rules panels are refreshed straight away. `/setup logo clear: True` removes it and returns to the bundled mark, `/setup status` reports which one your server uses, and servers that never upload a picture keep the bundled mark without configuring anything.

### AI ticket helper

Tickets can get an instant AI reply so players are not left waiting. When a player opens a ticket, the **SpinBack Assistant** answers straight away: it sorts common Rust Console questions on the spot (gameplay, raids, bases, connection, wipes), and asks for exactly what staff need — gamertag, region, server, grid, time, people involved and clips — so staff can act on their first read. The player keeps chatting with it in the ticket until a staff member claims the ticket, the per-ticket reply limit is reached, or it hands over. When a human is needed (reimbursements, reports, ban appeals, store problems, or the player asks for staff) it tells the player staff are coming, pings the staff roles once, and posts a one-line summary for them. It never promises refunds, items, unbans or anything else only staff can decide, and never asks for passwords or payment details.

It answers from your server's own facts: the rules panel text, scheduled wipes, `AI_SERVER_INFO`, and anything staff write in `/ai info` (servers, wipe days, group limits, store link, how to link your account with the RCE bot, common fixes).

What makes it easy for players:

- **Reads screenshots.** Players can just drop a picture (map with the grid, error message, raid damage) and the helper uses what it shows.
- **Answers in the player's language**, short and to the point, and never asks for something already given in the ticket form.
- **One reply to several quick messages.** It waits a few seconds (`AI_REPLY_DELAY`, default 4) so a player typing in bursts gets one answer, and a message sent while it is replying still gets answered.
- **Buttons under every reply:** ✅ *That fixed it* asks staff to close the ticket, 🙋 *Talk to staff* pings staff and posts an AI summary for them so nobody has to re-read the ticket.
- **Raises the priority** of urgent reports (a raid or cheating happening right now) and renames the channel to match; it never lowers a priority.
- **Steps back** the moment a staff member claims the ticket or types in it, even mid-reply. Staff can turn it back on with `/ticket assistant enabled:True`.

- `/ai setup enabled:` switches it on or off for the server (on by default once a key is set); `/ai status` shows whether it is ready.
- `/ticket draft` gives staff a private suggested reply to edit and send.
- `/ticket summary` gives staff a private AI summary of the current ticket: problem, details given, what is missing, next step.
- `/ticket assistant enabled:` pauses or resumes it inside one ticket.

Setup on Railway: add **one** AI key. Free: `GROQ_API_KEY` (console.groq.com, no card) or `GEMINI_API_KEY` (aistudio.google.com, also reads screenshots). Paid: `ANTHROPIC_API_KEY` (console.anthropic.com). Free keys win when several are set; `AI_PROVIDER` forces one, and `custom` uses any OpenAI-compatible `AI_BASE_URL` + `AI_API_KEY`. Optional: `AI_MODEL` (default depends on the service), `AI_MAX_REPLIES` (default 8), `AI_REPLY_DELAY` (seconds, default 4), `AI_SERVER_INFO`, and `AI_DISABLED=1`. Without a key the bot runs exactly as before.

**The AI can act.** When the player who opened the ticket says it's fixed or asks the AI to close or delete it, the AI says goodbye and closes the ticket itself (transcript, logs and feedback as usual). It understands everyday wording ("all good you can close it", "close it bro", "ticket can be closed") and never closes when the player says not to ("don't close it", "not yet", "wait"). The goodbye card has a **✋ Keep it open** button for 10 seconds, so a mistaken close can be stopped; `CLOSE_GRACE_SECONDS` changes the wait (0 closes straight away, at most 60). Staff can close the same way by typing a short `close`, `close ticket` or `delete ticket` in the ticket; a longer sentence about closing never closes it. Anyone else asking only gets a **✅ Close ticket** button the owner has to press, and `AI_AUTO_CLOSE=0` makes it always a button. For everything else the AI asks first: when they ask to unlink or change their gamer tag, it carries a **🔓 Unlink my gamer tag** button that unlinks them in the RCE bot (needs `RCE_API_URL` and `RCE_API_KEY`; without them the AI hands the request to staff). When a player wants a friend added (say, a raid witness) the reply shows **👥 Add a teammate**, and when they ask for a copy of the ticket it shows **📄 DM me a copy** (sent in the chat, visible only to them, when their DMs are closed). Nothing happens until the ticket owner presses the button. Staff may close from it too, but only the owner can unlink. **That fixed it** now closes the ticket straight away, with the transcript and feedback request as usual; set `AI_PLAYER_CLOSE=0` to go back to asking staff to close it.

**The AI follows up.** If a player goes quiet for `AI_FOLLOWUP_MINUTES` (default 30, `0` turns it off) after an AI answer, the AI checks in once ("Did that sort it?") with a **✅ Close ticket** button. It never checks in after a hand-over, once staff have claimed the ticket, or when anyone has written since the answer.

The AI only talks about Rust: ask it about anything else and it politely steers back. A player who mocks or insults the AI in their ticket gets **Warning 1/3**, **2/3** and **3/3** under its reply; the next one is a 10-minute timeout and their count starts again. Warnings expire after 24 hours. Change it with `AI_MOCK_WARNINGS` (3), `AI_MOCK_TIMEOUT_MINUTES` (10, `0` = warnings only) and `AI_STRIKE_HOURS` (24). Swearing at the game, saying an answer was wrong or asking for a human never counts, and staff, admins and members above the bot's role are never warned or timed out. Give the bot the **Timeout Members** permission; `/ai status` warns when it is missing.

**AI log channel.** `/ai setup enabled:True` creates a private **#spinback-ai-logs** channel (staff and the bot only; give the bot **Manage Channels**) and posts every AI event there as a card with an ID: replies, hand-overs, closes, warnings, timeouts, questions it could not answer and errors. Until it exists, the cards go to the ticket logs channel.

**What the AI knows.** Your `/ai info` notes, your rules, the RCE bot's rules and website terms, wipes, live server status, saved staff answers, your info channels' newest posts, and the server itself: every public channel (with its topic) by category, your roles and member count. With the RCE bot linked it also knows the store (every product and price) and the clan events with their next times. It is re-read every 15 minutes.

The AI also reads your info channels by itself: text channels whose name sounds like information (rules, info, announcements, news, updates, wipe, FAQ, changelog, guide, store, shop, events) and that ordinary members cannot post in. It reads the 10 newest posts in each (up to 8 channels), refreshes every 15 minutes, and trusts the newest post when two disagree, so a new wipe announcement replaces an old one. `/ai status` lists the channels it reads. With the RCE bot linked, the AI also knows every rule set from the RCE bot's `/send rules` and the website's Terms page (refunds, bans), re-read every 15 minutes; `/ai status` shows how many rule sets it loaded. To choose them yourself, set `AI_KNOWLEDGE_CHANNELS` in Railway (channel names or IDs, comma separated), or `off` to turn it off.

### Link with the SpinBack RCE bot

When both bots run in the same Railway project, the manager bot can ask the RCE bot who a ticket owner is in game. Every new ticket then shows staff the player's linked gamer tag, platform, clan and whether they are on the server now, and the AI helper uses those facts instead of asking the player for them.

**Store link.** The same lookup carries the player's last five store orders (items, total, paid or refunded, delivered or not), checkouts still waiting on Stripe, gem balance and VIP. Shop and reimbursement tickets show a **Store** line to staff, and the AI names the order it can see instead of asking for an order number. A paid order that was never delivered is handed straight to staff at high priority.

1. Make one long random key (16+ characters).
2. RCE bot service → Variables: `PARTNER_API_KEY=<key>`.
3. Manager bot service → Variables: `RCE_API_KEY=<key>` and `RCE_API_URL=http://rust-console-discord-bot.railway.internal:8080`.

The lookup is read-only, needs the key, and the RCE bot only answers it over Railway's private network. `/ai status` shows whether the link is set. If the RCE bot is down, tickets and the AI keep working without it.

### Renamed to SpinBack

The code package is now `spinback/` and every button ID starts with `spinback:`. Panels, buttons and ticket channels posted before the rename keep working: the bot also answers the old IDs and still recognises older ticket channels. Re-posting a panel (for example `/setup tickets` or `/rules post`) moves it onto the new IDs.

### Ticket transcripts

Closing a ticket uploads a plain-text transcript to the transcript channel before the channel is deleted: a bordered header with the server, ticket channel, message count, created and closed times, the ticket owner and the staff member who claimed it, then one indented block per message, then a generated-by footer. All times are UTC. Attachments are kept as links, so transcripts stay small and upload quickly. A transcript too big for Discord's upload limit is saved gzipped (`.txt.gz`) instead of blocking the close.

### Owner feedback

When a ticket closes, the owner receives a private message asking them to rate the help they received from 1 to 5 stars. Ratings are stored per ticket, can be changed at any time, and staff only ever see the average and the number of ratings in `/ticket stats`. If the owner has private messages blocked the request is logged and skipped, and it never blocks the closure.

Staff can run `/ticket stats` for a live workload panel: queue size split into claimed and unclaimed, closures in the last 7 and 30 days, average time to first staff claim, average time to closure, open tickets per region, open tickets per priority, the most active claimers with each claimer's average time to first claim, and the owner rating average. `/ticket transcript` writes a plain-text transcript of the current ticket on demand without closing it.

### Ticket priority and readable ticket names

Staff run `/ticket priority` inside a ticket to set it to 🟢 Low, 🔵 Normal, 🟠 High or 🔴 Urgent; new tickets default to Normal. The choice is confirmed in the ticket channel, recorded in the audit log, summarised in `/ticket stats`, and shown on the archive embed in the transcript channel. Changing the priority renames the channel so the urgency marker at the front of its name follows the ticket: 🔴-reimburse-kestrel-a1b2c3d4. The opening embed now shows who asked, the category, the region, the ticket reference, and each answer of the ticket form on its own line, so staff read a filled-in form instead of one wall of text.

### Reimbursement tickets

`/reimburse` is open to everyone and opens a private reimbursement ticket after a short four-question form: Gamertag, Clan Name, Grid Location, and What Happened. The answers become the ticket's opening report, one labeled field per answer, so staff see the full picture in the channel and in the plain-text transcript. The support panel offers the same category as 🧾 Ticket Reimbursement, and each member can open one request every 15 minutes.

### Wipe announcements

Wipes are planned with the SpinBack RCE bot's `/wipe`, so the manager no longer has its own copy. Wipes that were scheduled here before still post on time to the channel set in `/dashboard` → Wipe announcements.

### Rules panel

`/rules post channel: #rules` publishes the SpinBack rules panel: one container with a cyan accent bar, the heading "SpinBack Rules ✅", the thank-you and purpose text, then one line per rule set with its own button inside that line — **Discord 🎧 (All discord related rules.)**, **Game 🎮 (General in-game rules.)** and **Store 💎 (Official store rules.)** — and a *Powered by SpinBack* footer with the small animated SpinBack logo in front of it (no big picture). The Store button opens the store rules with **Store**, **Terms** and **Privacy** link buttons to the website (`SPINBACK_WEBSITE_URL`, default https://spinback.up.railway.app). The Discord line shows the Discord logo (`spinback_discord`, from `spinback/brand/discord_icon.png`) unless the server has its own `discord` emoji. Both pictures are the bot's own application emojis: the logo is `spinback_emblem`, uploaded once from `spinback/brand/emblem.gif`, so it works in every server without an emoji slot; posted panels are redrawn with it each time the bot starts. Each button opens that set privately for the member who pressed it. The panel uses Discord's Components v2 layout, so the buttons sit inside the panel container instead of in a row underneath it. The **Discord** set is SpinBack's nine Server Rules (respect, safe content, spam, advertising, trading, politics, impersonation, voice channels, staff); a channel named in a rule, like `🎫┃ticket-support`, is shown as a link to that channel. When a new version of the bot brings newly written rules (`RULES_UPDATES` in `spinback/brand/identity.py`), they replace a server's own text once and the old text is kept in the audit log. `/rules edit section:` opens a form to replace one set with your own wording, and the posted panel refreshes immediately (the buttons never need re-posting). `/rules preview` shows the panel privately before you publish it, and the buttons keep working after a restart. Posting again removes the panel your previous post left behind, so re-running `/rules post` once replaces an panel an older version published — that is also how an existing panel moves onto the new layout. The panel needs discord.py 2.7 or newer, which `requirements.txt` now asks for.

The icons come from your own server: the panel uses your emoji named `discord`, `game`, and `spinback` (or `s`) when they exist, otherwise it falls back to 💬, 🎮, and no footer logo. `/rules edit` also has two optional boxes — the icon for that line and the footer logo — where you paste a server emoji like `<:discord:1234567890>` to force exactly what the panel shows.

### Suggestions

Members send ideas with `/suggestion send`; the request is posted in the channel chosen by `/suggestion config`, with 👍 Yes and 👎 No buttons that anyone can use. Votes are stored per member and per suggestion: pressing the same button again removes the vote, switching buttons moves it, and the totals, share, and your own vote are refreshed on the post. `/suggestion list` shows the newest ideas with their vote totals, and voting buttons keep working after a restart.

Run `/setup roles owner_role: ... co_owner_role: ... head_admin_role: ... admin_role: ... moderator_role: ...` if you need to initialize dashboard access first. These five roles are both permission roles and ticket notification targets. There is no `/setup staff` command.

### Command experience

`/help` is generated from the bot's live command tree, so it can never drift out of date: it lists every command the member may use, grouped into sections, with each usage line and the access that command needs, and it hides sections the member cannot use. `/help command:` opens a searchable picker and shows one command in full — purpose, usage, options, and access. Command descriptions are plain text with no emoji, so the picker and the guide read cleanly in every client, while the panels and messages the bot posts keep their styling.

### Member cards and moderation summaries

`/info user` renders a member card: account age, join date, roles, whether the roles saved by `/setup roles` give them staff access, and their recorded kick, ban, warn, and timeout history. `/info bot` describes the running instance instead — gateway latency, uptime, how many servers and members it reaches, how many commands it publishes, and whether the SQLite store passes its schema check. `/avatar` posts the full-size avatar, and the banner too when the member has one, so it can be saved or shared.

`/slowmode seconds: 30 channel: #general reason: ...` sets a channel's slowmode: it needs a configured staff role, accepts `0` to switch slowmode off, refuses anything above 21600 seconds (six hours), and writes the change to the audit log with the acting moderator. `/modstats days: 14` counts the recorded moderation actions in that window — a total per action plus the most active moderators — so staff can see what the team did this week without opening every member's history.

### Staff access comes from the server, not from Discord permissions

Run `/setup roles` first. The five roles saved there (owner, co-owner, head admin, admin, moderator) are the **only** roles that pass a staff command — Discord's own Administrator and Manage Server permissions no longer grant access on their own. The server owner and the bot owner keep control of their own server, which is what makes the first `/setup roles` possible. `/setup status` shows every role and setting with ✅ or ❌ and tells you the next command to run.

Every gated command also declares Discord's own default permission, so members without the matching permission do not see it in the command picker: staff tooling (`/modlog`, `/modstats`, `/slowmode`, `/kick`, `/ban`, `/warn`, `/timeout`, `/unban`, `/untimeout`, `/purge`, the `/ticket` staff set, `/embed`, `/embed-edit`) asks for **Manage Messages**, server setup (`/setup …`, `/rules …`, `/giveaway …`, `/verifypanel`, `/anti-links`, `/dashboard`) asks for **Manage Server**, and `/ping`, `/sync` and `/backup` are **Administrator**-only. Discord only hides what it knows about; the configured roles stay the real gate, so give the roles you save in `/setup roles` those Discord permissions if you want your staff to see the tooling.

### Prefix commands

A few quick tools also work with `!` for people who prefer typing: `!help`, `!stats`, `!weekly`, `!whois`, `!mytickets`, `!serverinfo`, `!clear`, `!lock`, `!unlock`, and `!aigaps`. Moderation itself (warn, timeout, kick, ban) is slash-only, so every action goes through one panel and one audit trail.

`!clear` takes an optional count (`!clear 50`) or nothing at all: with no count it empties the whole channel behind a confirmation prompt that only the caller can answer. Discord cannot bulk-delete messages older than 14 days, so those are removed one at a time; the job stops after about 20 seconds and reports how many are left, and running it again continues. `/purge` does the same thing with `everything:True`, and every run is recorded in the audit log with the channel and the number actually deleted.

Moderation covers both directions: `/kick`, `/ban`, `/warn`, and `/timeout` record every action against the member, and `/unban` (with a picker built from the server's live ban list), `/untimeout`, and `/purge` are there for the clean-up side, each reporting exactly what changed and what Discord refused. `/giveaway list` lists open giveaways soonest-ending first with entry and winner counts.

Staff tooling is built into the same layer: `/ticket list` shows the open queue ordered by priority and age with claimer and age per ticket, `/ticket note` stores an internal staff note that the ticket owner never sees, `/ticket notes` reads the note history back, `/ticket add` and `/ticket remove` give or take away a member's access to the ticket, `/ticket requestclose` lets the ticket owner or staff ask for closure, and `/modlog member:` lists the recorded kicks, bans, warnings, and timeouts for a member (newest first). Destructive commands ask first: `/giveaway end` sends a confirmation prompt that only the member who ran the command can answer, and an unanswered prompt expires with a clear "nothing was changed" note.

Command identifiers are autocompleted instead of copied by hand: `/giveaway end` suggests this server's active giveaways by reward. Expensive commands (`/report`, `/ticket stats`, `/ticket transcript`, `/info server`, `/embed`, `/embed-edit`) are rate-limited per member, and every failure answers once, privately and in plain language: a cooldown says how long to wait, a permission problem names the missing permission or points at `/help command:<name>`, and an unexpected error is logged while the member still gets a short explanation.

### Optional status endpoint (public domain / health checks)

The bot only connects outward to Discord, so a host that attaches a public domain gets nothing to answer with and shows `502 Application failed to respond` — that never affects commands, which run over the gateway connection. Two options: remove the domain in the host's settings (a gateway-only bot has nothing to serve), or keep it and let the built-in read-only endpoint answer. It starts before the Discord login, binds the port the host injects (`PORT`, falling back to 8080) and answers `/`, `/health`, `/healthz`, and `/status` with a small JSON document (status, uptime, connected servers, gateway latency, schema version). It never exposes tokens, IDs, guild names, ticket contents, or member data; a failing report answers 503, unknown paths 404, and anything but GET/HEAD 405. `HEALTH_DISABLED=1` turns it off, `HEALTH_PORT` and `HEALTH_HOST` override the port and bind address, and startup keeps running normally if the port cannot be bound.

### Keep data across Railway restarts and redeploys

SQLite already writes tickets, settings, reports, and audit records to `DATABASE_PATH`. On Railway, attach a persistent **Volume** to the bot service with mount path `/data`, then set `DATABASE_PATH=/data/manager.sqlite3`. Railway volume attachment is service configuration and cannot be created by a code deploy. Startup now warns if Railway does not expose a mounted volume or if `DATABASE_PATH` points outside it. Do not delete the volume when redeploying; doing so deletes the stored database.

#### Copies in a Railway bucket, and going back to one

The bot saves its nightly copy to a Railway bucket too, so the data survives a lost volume. In the Railway project press **Create**, then **Bucket**, and name it `backups` (the RCE bot uses the same one). Then add these Variables to this service. They are references: Railway fills in the values, so nobody has to see or copy a key.

| Variable | Value |
| --- | --- |
| `BACKUP_ENDPOINT` | `${{backups.ENDPOINT}}` |
| `BACKUP_BUCKET` | `${{backups.BUCKET}}` |
| `BACKUP_REGION` | `${{backups.REGION}}` |
| `BACKUP_ACCESS_KEY_ID` | `${{backups.ACCESS_KEY_ID}}` |
| `BACKUP_SECRET_ACCESS_KEY` | `${{backups.SECRET_ACCESS_KEY}}` |

To go back to a copy, set `RESTORE_BACKUP` on this service to `latest`, or to a day such as `2026-12-23`. While the bot restarts it fetches that copy, checks it, and only then swaps it in; the log says `Restored the backup of …`. If anything is wrong it says what, and starts with the data it already had. It works once per value; remove the variable afterwards. What was there before stays in `backups/before-restore-<time>.sqlite3` (the last two). An empty volume gets the newest copy back by itself. The bot owner's `/backup` shows how many copies there are.

All server members can use `/report member reason proof_link proof_file`. Reports go to the report channel selected in `/dashboard`; restrict that channel's visibility to trusted staff. A proof URL or uploaded evidence file is optional.

Keep tokens, databases, transcripts, and logs private. Validate with:

```bash
python scripts/validate_bot.py
python scripts/validate_dashboard.py
ruff check . && ruff format --check .
python -m pytest -q
```

These checks parse every Python module, reject truncation placeholders and destructive/tunnel tokens, and exercise migrations, report-channel persistence, safe proof URLs, ticket constraints, atomic closure, orphan cleanup, poll persistence/voting, schema columns, configured roles, persistent component IDs, `safe_json_list`, status-title formatting, channel-name sanitization, command/dashboard dropdown source behavior, ticket channel naming, the reimbursement form, suggestion votes, and the rules panel. The tests live in `tests/` (one file per feature, `tests/test_core.py` for the SQLite core); CI runs all of them through `pytest`. Do not execute the bot as part of validation.
