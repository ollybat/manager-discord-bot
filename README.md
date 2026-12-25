# SpinBack Manager

The Discord bot that looks after SpinBack's support: tickets with an AI helper that answers straight away, the panels
players use, and everything staff need to run the server. It runs on Railway next to the
[SpinBack RCE bot](https://github.com/ollybat/rust-console-discord-bot), which knows the game servers and the store.

![Some of the bot's cards as Discord shows them](docs/images/cards.jpg)

- **Setting it up:** [docs/SETUP_GUIDE.md](docs/SETUP_GUIDE.md)
- **How messages look, and adding one:** [docs/LOOK.md](docs/LOOK.md)
- **What every file does:** [docs/PROJECT_MAP.md](docs/PROJECT_MAP.md)

## How it works in Discord

**No command asks for anything.** Type it, press Enter, and a private page opens with buttons, menus and forms. The page
changes as you press, only you can use it, and it asks at every press whether you still have the role for it. `/help`
lists what you can use; press a command there to use it.

### For players

| Command | What it does |
| --- | --- |
| `/hub` | One place for their tickets, account, the game server and the rules |
| `/mytickets` | Their open ticket with their place in line, the ones closed lately, and opening a new one |
| `/status` | Is the game server up, how many are on, the queue, the next wipe and how to join |
| `/account` | Gamer tag, clan, Gems, VIP and last orders, from the RCE bot |
| `/reimburse` | Ask for items they lost to a bug |
| `/ticket requestclose` | Ask for their ticket to be closed |
| `/report` | Tell staff about somebody in private. Also with a right-click on a message, **Apps**, **Report message** |
| `/suggestion send` | Send an idea everyone can vote on |
| `/info server`, `/info user`, `/info bot`, `/avatar` | About the server, somebody, the bot, and somebody's picture |

### For staff

| Command | What it does |
| --- | --- |
| `/staffhub` | Who waits the longest, your tickets, reports, who is on duty, the AI helper's day and the week |
| `/duty` | On or off duty. While somebody is on duty, tickets ping them and not every staff role |
| `/staffboard` | Who did what in the last 7 days |
| `/reply` | Answer with a saved reply |
| `/ticket …` | Everything staff do in a ticket. The **Staff tools** button under a ticket opens the same pages |
| `/modlog`, `/warn`, `/timeout`, `/untimeout`, `/kick`, `/ban`, `/unban` | One page per member with what staff did before, then a form with the reason |
| `/modstats` | What staff did in 7, 30 or 90 days |
| `/purge`, `/slowmode`, `/anti-links` | Clear a channel, slow it down, and take away links to other places |
| `/embed`, `/embed-edit` | Write a post in the bot's name, see it first, and change it later |
| `/bounty …`, `/clanoffers …`, `/giveaway …`, `/suggestion list` | Run the things players take part in |

### For whoever runs the server

| Command | What it does |
| --- | --- |
| `/dashboard` (also `/setup status`) | The one next step with its button, how every part is doing, and a page for each |
| `/setup roles`, `tickets`, `logo`, `welcomer` | Straight to one of those pages |
| `/ai setup`, `info`, `status` | The AI helper: on or off, what it knows, and what it couldn't answer |
| `/rules …`, `/panel …`, `/verifypanel`, `/roles setchannel` | The panels that stay in your channels |
| `/ping`, `/sync`, `/backup` | Only for the owner of the bot (`OWNER_ID`) |

A few quick ones can be typed in the chat: `!help`, `!stats`, `!weekly`, `!whois`, `!mytickets`, `!serverinfo`,
`!aigaps`, `!clear`, `!lock` and `!unlock`.

### Who may use what

The five roles picked in `/setup roles` are staff. Discord's own Administrator permission doesn't make somebody staff
here; the server's owner always is. Every command is for staff unless it's in the players' list above, and staff commands
are hidden from players in Discord. Server Settings, **Integrations**, **SpinBack Manager** changes who sees what.

## Tickets

- **Opening one** takes one menu and one short form. The player sees their answers on the card on top of the ticket, with
  who has it, how urgent it is and their place in line.
- **The buttons:** **Not claimed** takes the ticket, **Close ticket**, **Rename ticket**, **View purchases** (what the player
  bought in the store), **Teleport** (to the player in the game, or the player to you), **Add staff** (asks a colleague to
  help; for the player it calls staff) and **Staff tools**. The first one on staff who writes also has
  the ticket from then on, and the AI helper steps back.
- **Staff tools:** hand it over, how urgent it is, let somebody in, notes only staff see, the player's earlier tickets,
  saved replies, a summary or an answer written by the AI, translating both ways, and closing with a reason.
- **Nobody is forgotten.** Staff are reminded when nobody took a ticket, and whoever has it when the player waits for an
  answer. A ticket nobody writes in is asked about, and closes a day later.
- **Closing** has ten seconds in which **Keep it open** still works. The chat is saved as a file in the log channel, the
  player gets a copy and can give stars and say why. Low ratings come back to staff.
- **Every Monday** the log channel gets the week: how many tickets, how quick, what they were about, and what the AI
  didn't know.

## The AI helper

It answers in a ticket within seconds until staff take over: from your rules, your own notes, your saved replies, your
info channels, the RCE bot's store, events and server status, and the player's earlier tickets. It reads screenshots,
answers in the player's language, only talks about Rust and your server, and never promises what only staff can decide.
Reports, refunds and anything it doesn't know go to staff with a summary.

It asks before it does something: unlinking a gamer tag, letting a friend in, sending the chat. When the player who
opened the ticket asks to close it, it closes. Somebody who keeps insulting it gets warnings and then a time-out.
Everything it does is in a channel only staff can read.

It needs one key. `GROQ_API_KEY` is free ([console.groq.com](https://console.groq.com)), and so is `GEMINI_API_KEY`
([aistudio.google.com](https://aistudio.google.com)). Groq's free plan takes about 8,000 tokens a minute for each model,
so every request is kept small, a busy model waits a moment, and staff are called when none answers.

### Your own logo

Ticket cards carry the SpinBack mark that is bundled with the bot. `/setup logo` puts your own picture there: a PNG,
JPEG, GIF or WebP up to 512 KB. It's kept in the database, and the page also takes it off again.

## Settings

Everything about a server is set in Discord. Railway Variables hold the keys and a few switches; `.env.example` has all
of them with what they do.

| Variable | What it's for |
| --- | --- |
| `DISCORD_TOKEN` | The bot's token. Every bot needs its own |
| `OWNER_ID` | Your Discord user ID, for `/ping`, `/sync` and `/backup` |
| `DATABASE_PATH` | `/data/manager.sqlite3`, on a Railway volume mounted at `/data` |
| `GROQ_API_KEY` or `GEMINI_API_KEY` | The AI helper |
| `RCE_API_URL`, `RCE_API_KEY` | The link with the RCE bot, see below |
| `BACKUP_…` | Copies in a Railway bucket, see below |

### Link with the RCE bot

With both bots in one Railway project, tickets show the player's gamer tag, clan and orders, and `/account`, `/status`,
the panels, banners and the AI helper get their facts from it.

1. Make one long random key (16+ characters).
2. RCE bot service → Variables: `PARTNER_API_KEY=<key>`.
3. Manager bot service → Variables: `RCE_API_KEY=<key>` and `RCE_API_URL=http://rust-console-discord-bot.railway.internal:8080`.

The link only reads, apart from unlinking a gamer tag and **Teleport**. It needs the key, and the RCE bot only answers it over Railway's private network. `/ai status` shows whether the link is set. If the RCE bot is down, tickets and the AI keep working without it.

## Data and copies

Everything is in one SQLite database on the Railway volume (schema version 29; changes only ever add to it). Without a
volume it's gone after the next update, and the bot warns about that in its log. Setting `DATABASE_URL` does nothing:
PostgreSQL isn't used. `spinback/core/postgres.py` is only a helper for whoever wants to try it.

Once a day the bot saves a copy in `backups/` on the volume and keeps the newest 7 (`BACKUP_KEEP`). The same copy goes to
the bucket, which keeps 7 days and one for each of the last 4 weeks. `BACKUPS=0` turns both off. `/backup` gives the owner
a copy in Discord.

### Copies in a Railway bucket, and going back to one

The bot saves its nightly copy to a Railway bucket too, so the data survives a lost volume. In the Railway project press **Create**, then **Bucket**, and name it `backups` (the RCE bot uses the same one). Then add these Variables to this service. They are references: Railway fills in the values, so nobody has to see or copy a key.

| Variable | Value |
| --- | --- |
| `BACKUP_ENDPOINT` | `${{backups.ENDPOINT}}` |
| `BACKUP_BUCKET` | `${{backups.BUCKET}}` |
| `BACKUP_REGION` | `${{backups.REGION}}` |
| `BACKUP_ACCESS_KEY_ID` | `${{backups.ACCESS_KEY_ID}}` |
| `BACKUP_SECRET_ACCESS_KEY` | `${{backups.SECRET_ACCESS_KEY}}` |

To go back to a copy, set `RESTORE_BACKUP` on this service to `latest`, or to a day such as `2026-12-23`. While the bot restarts it fetches that copy, checks it, and only then swaps it in; the log says `Restored the backup of …`. If anything is wrong it says what, and starts with the data it already had. It works once per value; remove the variable afterwards. What was there before stays in `backups/before-restore-<time>.sqlite3` (the last two). An empty volume gets the newest copy back by itself. The bot owner's `/backup` shows how many copies there are.

## Status page

If the service has a public address, `/`, `/health`, `/healthz` and `/status` answer with a few numbers about the bot, and
nothing about servers or people. `HEALTH_DISABLED=1` turns that off. The bot itself doesn't need an address.

## Working on it

Python 3.11, discord.py 2.7. `python bot.py` starts the bot, here and on Railway.

```bash
python scripts/validate_bot.py
python scripts/validate_dashboard.py
ruff check . && ruff format --check .
python -m pytest -q
```

The tests use a pretend Discord server (`tests/server.py`), so they need no token and no network. Keep tokens, databases,
transcripts and logs out of the repository.
