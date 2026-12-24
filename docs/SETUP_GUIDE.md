# Setting up SpinBack Manager

## In Discord

Run **`/dashboard`**. On top stands the one thing to do next with a button for it, below it how every part is doing, and a
menu opens the page of each part. You can stop at any time; it goes on where you left it.

1. **Staff roles** (`/setup roles`, only the server's owner). Pick the roles for owner, co-owner, head admin, admin and
   moderator in one form. It fills in roles whose names fit, and **Make the missing ones** makes the rest. These five are
   the only roles that count as staff. Owner and co-owner can open the dashboard.
2. **Tickets** (`/setup tickets`). **Make them for me** makes the support channel, the ticket category and the log
   channel. Or pick your own: the log channel must be one that only staff can read.
3. **Permissions and health** on the dashboard says which permission is missing and what it's for.
4. **Reports.** Pick a channel only staff can read, or let the bot make one.
5. **The rules.** `/rules post` puts the panel in a channel, `/rules edit` changes the words, `/rules preview` shows it.

Give your staff roles **Manage Messages** in Discord, and whoever sets the bot up **Manage Server**. Discord hides
commands from people without them; the bot checks the roles either way.

### Panels for players

The page **Panels for players** on the dashboard has them all with a button to open each:

- **Links, Gems and store** (`/panel links`, `gems`, `store`). They fill themselves in from the website.
- **The bounty board** (`/bounty board`) and **clan offers** (`/clanoffers post`, `offers`, `schedule`).
- **Ideas** (`/suggestion config`) and **giveaways** (`/giveaway start`).
- **The welcome card** (`/setup welcomer`), **verification** (`/verifypanel`) and **the role list** (`/roles setchannel`).

Pick a channel and the panel is posted there; pick another and it moves. Panels change by themselves when something about
them does, and panels from older versions take on the new look by themselves.

## The AI helper

1. Get a free key at [console.groq.com](https://console.groq.com). No card needed. `.env.example` lists other services.
2. In Railway open the bot's service, **Variables**, and add it as `GROQ_API_KEY`. Railway starts the bot again.
3. In Discord run **`/ai setup`**, switch it on, and write down what it should know: regions, wipe days, group limits,
   common fixes. It makes a channel only staff can read, where everything it does is written down.

`/ai status` says whether it's ready and what's missing. **Teach it** on the same page answers questions it couldn't.

## Your own logo

Ticket cards carry the bundled SpinBack mark. Run `/setup logo` and upload a PNG, JPEG, GIF or WebP up to 512 KB to use
your own; the same page takes it off again.

The name above every message is the name of the Discord application. Change it in the Developer Portal under **General
Information**.

## Link with the SpinBack RCE bot

Give both services in the Railway project the same long random key: `PARTNER_API_KEY` on the RCE bot and `RCE_API_KEY` on
this one, and set `RCE_API_URL=http://rust-console-discord-bot.railway.internal:8080` here. It also gives the cards their
banners.

## On Railway

**Keep the data.** Attach a Volume to the bot's service with mount path `/data`, and set
`DATABASE_PATH=/data/manager.sqlite3`. Keep the Volume when you deploy again: deleting it deletes the database. The nightly
copies can also go to a bucket, see the README under **Copies in a Railway bucket, and going back to one**.

**A public address isn't needed.** If the service has one, the bot answers there with a small status page:

```json
{"checked_at": "2026-11-16T15:12:42+00:00", "connected_servers": 1, "gateway_latency_ms": 42, "schema_version": 28, "service": "spinback-manager", "status": "ok", "uptime_seconds": 5400}
```

For Railway's health check set `PORT=8080` and `HEALTH_PORT=8080`, point the address at port 8080, and set the path to
`/healthz` (Settings, Deploy). `HEALTH_DISABLED=1` turns the page off.

Keep the bot's token, its database, transcripts and logs private.
