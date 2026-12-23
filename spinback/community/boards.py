"""Community panels and commands: bounty board, clan offers, links, gems, store and /account.

Everything here is stored in its own tables, created by ensure_tables() at start-up:

- bounties: the clans with a price on them, shown on one live board message that updates itself;
- clan_offer_requests: one request per clan per weekly window, posted to the staff channel;
- community_panels: each server's posted panels (links, store, gems, clan offers) and their settings.

The links, gems, store and clan-offer panels use Discord's newer layout messages (a coloured box
with text rows and buttons on the right), so they look like modern bot panels.
"""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import discord
from discord import app_commands

from spinback.brand.identity import BRAND_SHORT
from spinback.brand.theme import BLUE, SKY
from spinback.core.utils import utcnow

log = logging.getLogger(__name__)

CURRENCIES = {"GBP": "£", "EUR": "€", "USD": "$"}
DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
OFFERS_DEFAULT = {
    "open_day": 2,
    "open_hour": 0,
    "close_day": 5,
    "close_hour": 18,
}  # Wed 00:00 → Sat 18:00 UTC
OFFERS_REQUEST_ID = "spinback:clanoffers:request"
OFFERS_LIST_ID = "spinback:clanoffers:list"
ACCOUNT_BUTTON_ID = "spinback:account:show"
REFRESH_SECONDS = 300


# ---------------------------------------------------------------- storage


def ensure_tables(database: Any) -> None:
    with database.connect() as db:
        db.execute(
            """CREATE TABLE IF NOT EXISTS bounties (
                bounty_id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                clan_tag TEXT NOT NULL,
                clan_name TEXT NOT NULL,
                grid TEXT NOT NULL DEFAULT '',
                role_id INTEGER,
                reward INTEGER NOT NULL,
                wipes_total INTEGER NOT NULL DEFAULT 3,
                wipes_done INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'active',
                claimed_by INTEGER,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )"""
        )
        db.execute("CREATE INDEX IF NOT EXISTS idx_bounties_guild ON bounties(guild_id, status)")
        db.execute(
            """CREATE TABLE IF NOT EXISTS clan_offer_requests (
                request_id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                window TEXT NOT NULL,
                clan_key TEXT NOT NULL,
                clan_name TEXT NOT NULL,
                user_id INTEGER NOT NULL,
                wanted TEXT NOT NULL,
                team TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                UNIQUE (guild_id, window, clan_key)
            )"""
        )
        db.execute(
            """CREATE TABLE IF NOT EXISTS community_panels (
                guild_id INTEGER NOT NULL,
                panel TEXT NOT NULL,
                channel_id INTEGER,
                message_id INTEGER,
                settings TEXT NOT NULL DEFAULT '{}',
                state TEXT NOT NULL DEFAULT '',
                PRIMARY KEY (guild_id, panel)
            )"""
        )


@dataclass(frozen=True)
class Panel:
    channel_id: int | None
    message_id: int | None
    settings: dict[str, Any]
    state: str


def get_panel(database: Any, guild_id: int, panel: str) -> Panel:
    with database.connect() as db:
        row = db.execute(
            "SELECT channel_id, message_id, settings, state FROM community_panels WHERE guild_id=? AND panel=?",
            (guild_id, panel),
        ).fetchone()
    if not row:
        return Panel(None, None, {}, "")
    try:
        settings = json.loads(row["settings"] or "{}")
    except ValueError:
        settings = {}
    return Panel(
        row["channel_id"], row["message_id"], settings if isinstance(settings, dict) else {}, row["state"]
    )


def save_panel(database: Any, guild_id: int, panel: str, **changes: Any) -> Panel:
    current = get_panel(database, guild_id, panel)
    settings = {**current.settings, **changes.get("settings", {})}
    channel_id = changes.get("channel_id", current.channel_id)
    message_id = changes.get("message_id", current.message_id)
    state = changes.get("state", current.state)
    with database.connect() as db:
        db.execute(
            """INSERT INTO community_panels(guild_id, panel, channel_id, message_id, settings, state)
               VALUES (?,?,?,?,?,?)
               ON CONFLICT(guild_id, panel) DO UPDATE SET channel_id=excluded.channel_id,
               message_id=excluded.message_id, settings=excluded.settings, state=excluded.state""",
            (guild_id, panel, channel_id, message_id, json.dumps(settings), state),
        )
    return Panel(channel_id, message_id, settings, state)


def panels_named(database: Any, panel: str) -> list[tuple[int, Panel]]:
    with database.connect() as db:
        rows = db.execute("SELECT guild_id FROM community_panels WHERE panel=?", (panel,)).fetchall()
    return [(int(r["guild_id"]), get_panel(database, int(r["guild_id"]), panel)) for r in rows]


# ---------------------------------------------------------------- bounties


def clean_tag(tag: str) -> str:
    return tag.strip().strip("[]").strip().upper()[:12]


def active_bounties(database: Any, guild_id: int) -> list[Any]:
    with database.connect() as db:
        return db.execute(
            "SELECT * FROM bounties WHERE guild_id=? AND status='active' ORDER BY reward DESC, bounty_id",
            (guild_id,),
        ).fetchall()


def find_bounty(database: Any, guild_id: int, tag: str) -> Any:
    with database.connect() as db:
        return db.execute(
            "SELECT * FROM bounties WHERE guild_id=? AND status='active' AND clan_tag=?",
            (guild_id, clean_tag(tag)),
        ).fetchone()


def add_bounty(
    database: Any,
    guild_id: int,
    *,
    tag: str,
    name: str,
    reward: int,
    wipes_total: int = 3,
    grid: str = "",
    role_id: int | None = None,
) -> tuple[Any, bool]:
    """Add a bounty, or update the clan's live one. Returns the row and whether it is new."""
    now = utcnow().isoformat()
    existing = find_bounty(database, guild_id, tag)
    with database.connect() as db:
        if existing:
            db.execute(
                """UPDATE bounties SET clan_name=?, reward=?, wipes_total=?, grid=?, role_id=?, updated_at=?
                   WHERE bounty_id=?""",
                (
                    name.strip()[:60],
                    reward,
                    wipes_total,
                    grid.strip().upper()[:6],
                    role_id,
                    now,
                    existing["bounty_id"],
                ),
            )
        else:
            db.execute(
                """INSERT INTO bounties(guild_id, clan_tag, clan_name, grid, role_id, reward, wipes_total,
                   created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)""",
                (
                    guild_id,
                    clean_tag(tag),
                    name.strip()[:60],
                    grid.strip().upper()[:6],
                    role_id,
                    reward,
                    wipes_total,
                    now,
                    now,
                ),
            )
    return find_bounty(database, guild_id, tag), existing is None


def set_wipes(database: Any, bounty_id: int, wipes_done: int) -> None:
    with database.connect() as db:
        db.execute(
            "UPDATE bounties SET wipes_done=?, updated_at=? WHERE bounty_id=?",
            (wipes_done, utcnow().isoformat(), bounty_id),
        )


def close_bounty(database: Any, bounty_id: int, status: str, claimed_by: int | None = None) -> None:
    with database.connect() as db:
        db.execute(
            "UPDATE bounties SET status=?, claimed_by=?, updated_at=? WHERE bounty_id=?",
            (status, claimed_by, utcnow().isoformat(), bounty_id),
        )


def bounty_line(row: Any, symbol: str) -> str:
    who = f"<@&{row['role_id']}>" if row["role_id"] else f"[{row['clan_tag']}] {row['clan_name']}"
    grid = f"{row['grid']} " if row["grid"] else ""
    wipes = f"`{row['wipes_done']}/{row['wipes_total']} wipes`"
    return f"{grid}**{who}** — 💵 **{symbol}{row['reward']:,}** {wipes}"


def bounty_board(rows: list[Any], *, currency: str = "GBP", note: str = "") -> discord.Embed:
    symbol = CURRENCIES.get(currency, "£")
    if rows:
        lines = [bounty_line(row, symbol) for row in rows[:40]]
        total = sum(int(row["reward"]) for row in rows)
        lines += ["", f"💵 **Total: {symbol}{total:,} {currency}**"]
    else:
        lines = ["No bounties right now. Check back soon!"]
    if note:
        lines += ["", f"> {note}"]
    board = discord.Embed(title="💎 Bounty Board 💎", description="\n".join(lines)[:4000], colour=BLUE)
    board.set_footer(text=f"{BRAND_SHORT} Bounties • Claim with a Bounty claims ticket and your clips")
    board.timestamp = utcnow()
    return board


# ---------------------------------------------------------------- clan offers window


def offers_schedule(settings: dict[str, Any]) -> dict[str, int]:
    out = dict(OFFERS_DEFAULT)
    for key in out:
        try:
            out[key] = int(settings.get(key, out[key]))
        except (TypeError, ValueError):
            pass
    return out


def offers_window(schedule: dict[str, int], now: datetime | None = None) -> tuple[bool, datetime, datetime]:
    """(open now?, this or the next window's opening, its closing), all in UTC."""
    now = now or utcnow()
    monday = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    for week in (-1, 0, 1):
        start = monday + timedelta(weeks=week, days=schedule["open_day"], hours=schedule["open_hour"])
        end = monday + timedelta(weeks=week, days=schedule["close_day"], hours=schedule["close_hour"])
        if end <= start:
            end += timedelta(weeks=1)
        if start <= now < end:
            return True, start, end
        if now < start:
            return False, start, end
    start = monday + timedelta(weeks=2, days=schedule["open_day"], hours=schedule["open_hour"])
    return False, start, start + (end - start)


def window_key(start: datetime) -> str:
    return start.date().isoformat()


def clan_key(name: str) -> str:
    return " ".join(name.lower().split())[:60]


def offer_requests(database: Any, guild_id: int, window: str) -> list[Any]:
    with database.connect() as db:
        return db.execute(
            "SELECT * FROM clan_offer_requests WHERE guild_id=? AND window=? ORDER BY created_at",
            (guild_id, window),
        ).fetchall()


def add_offer_request(
    database: Any, guild_id: int, window: str, clan: str, user_id: int, wanted: str, team: str
) -> tuple[bool, Any]:
    """Save the clan's request for this window. Returns (saved, the earlier request if there was one)."""
    key = clan_key(clan)
    with database.connect() as db:
        earlier = db.execute(
            "SELECT * FROM clan_offer_requests WHERE guild_id=? AND window=? AND clan_key=?",
            (guild_id, window, key),
        ).fetchone()
        if earlier:
            return False, earlier
        db.execute(
            """INSERT INTO clan_offer_requests(guild_id, window, clan_key, clan_name, user_id, wanted, team,
               created_at) VALUES (?,?,?,?,?,?,?,?)""",
            (
                guild_id,
                window,
                key,
                clan.strip()[:60],
                user_id,
                wanted[:1000],
                team[:1000],
                utcnow().isoformat(),
            ),
        )
    return True, None


def stamp(moment: datetime, style: str = "F") -> str:
    return discord.utils.format_dt(moment, style=style)


# ---------------------------------------------------------------- layout panels


def _box(*items: discord.ui.Item, colour: discord.Colour = BLUE) -> discord.ui.Container:
    return discord.ui.Container(*items, accent_colour=colour)


def _link(label: str, url: str) -> discord.ui.Button:
    return discord.ui.Button(label=label, url=url, style=discord.ButtonStyle.link)


LINK_ROWS = (
    ("discord", "Discord", "Join"),
    ("website", "Website", "Open"),
    ("store", "Store", "Open"),
    ("leaderboards", "Leaderboards", "Open"),
    ("clans", "Clans", "Open"),
)


class LinksPanel(discord.ui.LayoutView):
    def __init__(self, links: dict[str, str]):
        super().__init__(timeout=None)
        rows: list[discord.ui.Item] = [
            discord.ui.TextDisplay(f"## {BRAND_SHORT} Community"),
            discord.ui.TextDisplay(
                f"-# Everything you need to play, compete and keep up with {BRAND_SHORT}."
            ),
            discord.ui.Separator(),
        ]
        for key, name, verb in LINK_ROWS:
            if links.get(key):
                title = f"{BRAND_SHORT} Discord" if key == "discord" else name
                rows.append(discord.ui.Section(f"**{title}**", accessory=_link(verb, links[key])))
        self.add_item(_box(*rows))


GEMS_TEXT = (
    "**What are Gems?**\n"
    f"• Gems are earned **just by playing** on {BRAND_SHORT}.\n"
    "• Every hour you spend online pays out more gems.",
    "**Gem Shop**\n"
    "• Spend your gems on **in-game items**, delivered straight to you.\n"
    "• New items are added to the shop over time.",
    "**Feeling Lucky?**\n• Trade gems for spins on:\n• Clan Crate\n• Lucky Dip\n\nWin big or risk it all!",
)


class AccountButton(discord.ui.Button):
    def __init__(self, label: str = "My gems & VIP"):
        super().__init__(
            label=label, emoji="💎", style=discord.ButtonStyle.primary, custom_id=ACCOUNT_BUTTON_ID
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        await show_account(interaction, getattr(interaction.client, "rce", None))


class GemsPanel(discord.ui.LayoutView):
    def __init__(self, link: str = "", account_button: bool = False):
        super().__init__(timeout=None)
        rows: list[discord.ui.Item] = [discord.ui.TextDisplay(f"## 💎 {BRAND_SHORT} Gems System")]
        for block in GEMS_TEXT:
            rows += [discord.ui.Separator(), discord.ui.TextDisplay(block)]
        buttons: list[discord.ui.Item] = []
        if account_button:
            buttons.append(AccountButton("My gems"))
        if link:
            buttons.append(_link("Gem Shop", link))
        if buttons:
            rows += [discord.ui.Separator(), discord.ui.ActionRow(*buttons)]
        self.add_item(_box(*rows))


class StorePanel(discord.ui.LayoutView):
    def __init__(
        self, store_url: str, privacy_url: str = "", terms_url: str = "", account_button: bool = False
    ):
        super().__init__(timeout=None)
        buttons: list[discord.ui.Item] = [_link("Visit Store", store_url)]
        if privacy_url:
            buttons.append(_link("Privacy Policy", privacy_url))
        if terms_url:
            buttons.append(_link("Terms of Service", terms_url))
        if account_button:
            buttons.append(AccountButton("My orders"))
        self.add_item(
            _box(
                discord.ui.TextDisplay(f"## 🛒 {BRAND_SHORT} Store"),
                discord.ui.TextDisplay("-# Support the server and get a head start."),
                discord.ui.Separator(),
                discord.ui.TextDisplay("**⭐ VIP & Queue Skip**\nSkip the wait and get perks in game."),
                discord.ui.TextDisplay("**📦 Clan Packs**\nBoosts for your whole clan | Instant delivery."),
                discord.ui.Separator(),
                discord.ui.TextDisplay(
                    "-# All purchases are final. No refunds. By purchasing, you agree to our Terms of Service."
                ),
                discord.ui.ActionRow(*buttons),
            )
        )


class ClanOffersPanel(discord.ui.LayoutView):
    """The weekly clan offers panel. Its two buttons keep working after restarts (fixed custom IDs)."""

    def __init__(
        self, handler: Any = None, schedule: dict[str, int] | None = None, now: datetime | None = None
    ):
        super().__init__(timeout=None)
        self.handler = handler
        schedule = schedule or dict(OFFERS_DEFAULT)
        is_open, start, end = offers_window(schedule, now)
        if is_open:
            status = f"» **Open now.** Closes {stamp(end)} ({stamp(end, 'R')})"
        else:
            status = f"» Closed. Opens {stamp(start)} ({stamp(start, 'R')})"
        hours = (
            f"**{DAYS[schedule['open_day']]} {schedule['open_hour']:02d}:00 to {DAYS[schedule['close_day']]} "
        )
        hours += f"{schedule['close_hour']:02d}:00** (UTC)"
        request = discord.ui.Button(
            label="Request offer" if is_open else "Closed",
            style=discord.ButtonStyle.success if is_open else discord.ButtonStyle.secondary,
            disabled=not is_open,
            custom_id=OFFERS_REQUEST_ID,
        )
        offers = discord.ui.Button(
            label="Offer list", style=discord.ButtonStyle.secondary, custom_id=OFFERS_LIST_ID
        )
        request.callback = self._request
        offers.callback = self._offers
        self.add_item(
            _box(
                discord.ui.TextDisplay("## 🛡️ Clan offers"),
                discord.ui.TextDisplay(
                    f"Clan leaders and co-leaders: request your clan's **VIPs and ranks** here, once a week, {hours}.\n"
                    + status
                ),
                discord.ui.Separator(),
                discord.ui.TextDisplay(
                    "» Press **Request offer** and fill in the short form\n"
                    "» Pick what you still need from the **Offer list**\n"
                    "» Staff check your team and sort it out"
                ),
                discord.ui.Separator(),
                discord.ui.TextDisplay(
                    "-# Everyone on the list must be in this Discord and in your clan, and on no other team's "
                    "list this wipe. One request per clan each week."
                ),
                discord.ui.ActionRow(request, offers),
                colour=SKY,
            )
        )

    async def _request(self, interaction: discord.Interaction) -> None:
        await self.handler.request(interaction)

    async def _offers(self, interaction: discord.Interaction) -> None:
        await self.handler.offer_list(interaction)


# ---------------------------------------------------------------- /account


def account_embed(member: discord.abc.User, profile: Any) -> discord.Embed:
    result = discord.Embed(title=f"💙 {member.display_name} • Your {BRAND_SHORT} account", colour=BLUE)
    result.set_thumbnail(url=member.display_avatar.url)
    if profile is None:
        result.description = "The game bot can't be reached right now. Try again in a minute."
        return result
    if profile.linked:
        result.add_field(name="🎮 Gamer tag", value=profile.line()[:1024], inline=False)
    else:
        result.add_field(
            name="🎮 Gamer tag", value="Not linked yet. Link your account in the link channel.", inline=False
        )
    store = profile.store
    if store is None:
        result.add_field(name="💎 Store", value="Store details aren't available yet.", inline=False)
        return result
    result.add_field(name="💎 Gems", value=f"**{store.gems:,}**", inline=True)
    result.add_field(name="⭐ VIP", value=store.vip_text().capitalize(), inline=True)
    if store.waiting_for_payment:
        result.add_field(
            name="⏳ Waiting for payment", value=f"{store.waiting_for_payment} checkout(s)", inline=True
        )
    if store.orders:
        lines = [
            f"`{order.paid_at or '—'}` {order.items} · **{order.money()}** · {order.state()}"
            for order in store.orders[:5]
        ]
        result.add_field(name="🧾 Recent orders", value="\n".join(lines)[:1024], inline=False)
    else:
        result.add_field(name="🧾 Recent orders", value="No orders yet.", inline=False)
    result.set_footer(text="Only you can see this • Problem with an order? Open a Billing ticket")
    return result


async def show_account(interaction: discord.Interaction, rce: Any) -> None:
    if interaction.guild is None:
        return await interaction.response.send_message("❌ Use this inside the server.", ephemeral=True)
    if rce is None or not getattr(rce, "configured", False):
        return await interaction.response.send_message(
            "➖ The game bot link isn't set up on this server yet.", ephemeral=True
        )
    await interaction.response.defer(ephemeral=True, thinking=True)
    profile = await rce.player(interaction.guild.id, interaction.user.id)
    await interaction.followup.send(embed=account_embed(interaction.user, profile), ephemeral=True)


# ---------------------------------------------------------------- clan offer flow


class OfferRequestModal(discord.ui.Modal, title="Request your clan's offer"):
    clan = discord.ui.TextInput(label="Clan name", max_length=60, placeholder="Your clan's name in game")
    wanted = discord.ui.TextInput(
        label="What do you still need?",
        style=discord.TextStyle.paragraph,
        max_length=800,
        placeholder="Pick from the Offer list, e.g. 4x VIP, clan rank",
    )
    team = discord.ui.TextInput(
        label="Your team (gamer tags)",
        style=discord.TextStyle.paragraph,
        max_length=1000,
        required=False,
        placeholder="One gamer tag per line",
    )

    def __init__(self, flow: ClanOffers, window: str, closes: datetime):
        super().__init__()
        self.flow = flow
        self.window = window
        self.closes = closes

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self.flow.submit(interaction, self)


class ClanOffers:
    def __init__(self, bot: Any):
        self.bot = bot

    @property
    def db(self) -> Any:
        return self.bot.database

    def panel(self, guild_id: int) -> Panel:
        return get_panel(self.db, guild_id, "clanoffers")

    def view(self, guild_id: int) -> ClanOffersPanel:
        return ClanOffersPanel(self, offers_schedule(self.panel(guild_id).settings))

    async def request(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            return
        schedule = offers_schedule(self.panel(interaction.guild.id).settings)
        is_open, start, end = offers_window(schedule)
        if not is_open:
            return await interaction.response.send_message(
                f"🔒 Clan offers are closed. They open {stamp(start)} ({stamp(start, 'R')}).", ephemeral=True
            )
        await interaction.response.send_modal(OfferRequestModal(self, window_key(start), end))

    async def offer_list(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            return
        text = str(self.panel(interaction.guild.id).settings.get("offers") or "").strip()
        body = text or "Staff haven't added this week's offers yet. Ask in a General ticket."
        await interaction.response.send_message(
            embed=discord.Embed(title="📋 Clan offer list", description=body[:4000], colour=SKY),
            ephemeral=True,
        )

    async def submit(self, interaction: discord.Interaction, form: OfferRequestModal) -> None:
        guild = interaction.guild
        if guild is None:
            return
        clan = str(form.clan.value).strip()
        saved, earlier = add_offer_request(
            self.db,
            guild.id,
            form.window,
            clan,
            interaction.user.id,
            str(form.wanted.value),
            str(form.team.value or ""),
        )
        if not saved:
            when = datetime.fromisoformat(earlier["created_at"])
            return await interaction.response.send_message(
                f"⚠️ **{earlier['clan_name']}** already requested this week ({stamp(when, 'R')} by <@{earlier['user_id']}>):\n"
                f">>> {earlier['wanted'][:1500]}",
                ephemeral=True,
            )
        await interaction.response.send_message(
            f"✅ Request sent for **{clan}**. Staff will sort it before {stamp(form.closes)}.\n"
            f"**You asked for:**\n>>> {str(form.wanted.value)[:1500]}",
            ephemeral=True,
        )
        rce = getattr(self.bot, "rce", None)
        profile = await rce.player(guild.id, interaction.user.id) if rce and rce.configured else None
        staff = discord.Embed(title=f"🛡️ Clan offer request • {clan}", colour=SKY, timestamp=utcnow())
        staff.add_field(
            name="👤 Requested by", value=f"{interaction.user.mention} ({interaction.user})", inline=False
        )
        if profile is not None:
            staff.add_field(name="🎮 Game account", value=profile.line()[:1024], inline=False)
        staff.add_field(name="📦 Wants", value=str(form.wanted.value)[:1024], inline=False)
        if form.team.value:
            staff.add_field(name="👥 Team", value=str(form.team.value)[:1024], inline=False)
        staff.set_footer(text=f"Window {form.window} • /clanoffers requests shows the week")
        channel_id = self.panel(guild.id).settings.get("staff_channel")
        channel = guild.get_channel(int(channel_id)) if channel_id else None
        if isinstance(channel, discord.abc.Messageable):
            try:
                await channel.send(embed=staff, allowed_mentions=discord.AllowedMentions.none())
            except discord.HTTPException as error:
                log.warning("Could not post a clan offer request: %s", error)
        try:
            await interaction.user.send(
                f"🛡️ Your clan offer request for **{clan}** in **{guild.name}** was sent to staff.\n>>> "
                + str(form.wanted.value)[:1500]
            )
        except discord.HTTPException:
            pass

    async def refresh(self) -> None:
        """Flip the posted panels between Open and Closed when the window changes."""
        for guild_id, panel in panels_named(self.db, "clanoffers"):
            is_open, start, _end = offers_window(offers_schedule(panel.settings))
            state = f"{is_open}:{window_key(start)}"
            if state == panel.state or not panel.channel_id or not panel.message_id:
                continue
            channel = self.bot.get_channel(panel.channel_id)
            if channel is None:
                continue
            try:
                message = channel.get_partial_message(panel.message_id)
                await message.edit(view=self.view(guild_id))
            except discord.NotFound:
                save_panel(self.db, guild_id, "clanoffers", message_id=None)
                continue
            except discord.HTTPException as error:
                log.warning("Could not refresh the clan offers panel: %s", error)
                continue
            save_panel(self.db, guild_id, "clanoffers", state=state)


# ---------------------------------------------------------------- commands


def _https(url: str | None) -> str | None:
    if url is None:
        return None
    url = url.strip()
    if not url:
        return ""
    if not url.startswith(("https://", "http://")):
        url = "https://" + url
    return url[:512]


def register_community_commands(bot: Any, *, admin: Any, staff: Any) -> ClanOffers:
    offers = ClanOffers(bot)

    async def post_or_edit(
        interaction: discord.Interaction,
        name: str,
        channel: discord.TextChannel | None,
        *,
        view=None,
        embed=None,
    ) -> None:
        """Edit the panel where it already is, or post it in the chosen channel."""
        guild = interaction.guild
        panel = get_panel(bot.database, guild.id, name)
        target = (
            channel
            or (guild.get_channel(panel.channel_id) if panel.channel_id else None)
            or interaction.channel
        )
        if panel.message_id and panel.channel_id == target.id:
            try:
                if view is not None:
                    await target.get_partial_message(panel.message_id).edit(view=view)
                else:
                    await target.get_partial_message(panel.message_id).edit(embed=embed)
                return await interaction.followup.send(
                    f"✅ Updated the panel in {target.mention}.", ephemeral=True
                )
            except discord.NotFound:
                pass
        kwargs = {"view": view} if view is not None else {"embed": embed}
        try:
            message = await target.send(**kwargs, allowed_mentions=discord.AllowedMentions.none())
        except discord.Forbidden:
            return await interaction.followup.send(f"❌ I can't post in {target.mention}.", ephemeral=True)
        save_panel(bot.database, guild.id, name, channel_id=target.id, message_id=message.id)
        await interaction.followup.send(f"✅ Posted in {target.mention}.", ephemeral=True)

    # /panel ---------------------------------------------------------------
    panel_group = app_commands.Group(
        name="panel",
        description="Post the community panels",
        guild_only=True,
    )

    @panel_group.command(
        name="links", description="Post the community links panel (Discord, website, store...)"
    )
    @app_commands.default_permissions(manage_guild=True)
    @admin()
    @app_commands.describe(
        channel="Where to post it (default: here, or where it already is)",
        discord_invite="Your Discord invite link",
        website="Website link",
        store="Store link",
        leaderboards="Leaderboards link",
        clans="Clans page link",
    )
    async def panel_links(
        interaction: discord.Interaction,
        channel: discord.TextChannel | None = None,
        discord_invite: str | None = None,
        website: str | None = None,
        store: str | None = None,
        leaderboards: str | None = None,
        clans: str | None = None,
    ) -> None:
        changes = {
            k: _https(v)
            for k, v in {
                "discord": discord_invite,
                "website": website,
                "store": store,
                "leaderboards": leaderboards,
                "clans": clans,
            }.items()
            if v is not None
        }
        saved = save_panel(bot.database, interaction.guild.id, "links", settings=changes)
        if not any(saved.settings.get(key) for key, _n, _v in LINK_ROWS):
            return await interaction.response.send_message(
                "➕ Add at least one link, e.g. run `/panel links` and fill in **Website** on the panel.",
                ephemeral=True,
            )
        await interaction.response.defer(ephemeral=True)
        await post_or_edit(interaction, "links", channel, view=LinksPanel(saved.settings))

    @panel_group.command(name="gems", description="Post the gems system panel")
    @app_commands.default_permissions(manage_guild=True)
    @admin()
    @app_commands.describe(channel="Where to post it", gem_shop="Link to your gem shop page")
    async def panel_gems(
        interaction: discord.Interaction,
        channel: discord.TextChannel | None = None,
        gem_shop: str | None = None,
    ) -> None:
        saved = save_panel(
            bot.database,
            interaction.guild.id,
            "gems",
            settings={} if gem_shop is None else {"link": _https(gem_shop)},
        )
        await interaction.response.defer(ephemeral=True)
        view = GemsPanel(saved.settings.get("link") or "", account_button=bot.rce.configured)
        await post_or_edit(interaction, "gems", channel, view=view)

    @panel_group.command(name="store", description="Post the store panel")
    @app_commands.default_permissions(manage_guild=True)
    @admin()
    @app_commands.describe(
        channel="Where to post it",
        store="Store link",
        privacy="Privacy policy link",
        terms="Terms of service link",
    )
    async def panel_store(
        interaction: discord.Interaction,
        channel: discord.TextChannel | None = None,
        store: str | None = None,
        privacy: str | None = None,
        terms: str | None = None,
    ) -> None:
        changes = {
            k: _https(v)
            for k, v in {"store": store, "privacy": privacy, "terms": terms}.items()
            if v is not None
        }
        saved = save_panel(bot.database, interaction.guild.id, "store", settings=changes)
        if not saved.settings.get("store"):
            return await interaction.response.send_message(
                "➕ Add your store link first: run `/panel store` and fill in **Store** on the panel.",
                ephemeral=True,
            )
        await interaction.response.defer(ephemeral=True)
        view = StorePanel(
            saved.settings["store"],
            saved.settings.get("privacy") or "",
            saved.settings.get("terms") or "",
            account_button=bot.rce.configured,
        )
        await post_or_edit(interaction, "store", channel, view=view)

    bot.tree.add_command(panel_group)

    # /bounty --------------------------------------------------------------
    bounty_group = app_commands.Group(
        name="bounty",
        description="Run the bounty board",
        guild_only=True,
    )

    async def refresh_board(guild: discord.Guild) -> None:
        panel = get_panel(bot.database, guild.id, "bounty")
        if not panel.channel_id or not panel.message_id:
            return
        channel = guild.get_channel(panel.channel_id)
        if channel is None:
            return
        board = bounty_board(
            active_bounties(bot.database, guild.id),
            currency=panel.settings.get("currency", "GBP"),
            note=panel.settings.get("note", ""),
        )
        try:
            await channel.get_partial_message(panel.message_id).edit(embed=board)
        except discord.NotFound:
            save_panel(bot.database, guild.id, "bounty", message_id=None)
        except discord.HTTPException as error:
            log.warning("Could not update the bounty board: %s", error)

    async def tag_autocomplete(
        interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        rows = active_bounties(bot.database, interaction.guild_id) if interaction.guild_id else []
        current = current.lower()
        return [
            app_commands.Choice(name=f"[{r['clan_tag']}] {r['clan_name']}"[:100], value=r["clan_tag"])
            for r in rows
            if current in r["clan_tag"].lower() or current in r["clan_name"].lower()
        ][:25]

    @bounty_group.command(name="add", description="Put a bounty on a clan, or change one that's already up")
    @app_commands.default_permissions(manage_messages=True)
    @staff()
    @app_commands.describe(
        tag="Clan tag, e.g. KOS",
        name="Clan name",
        reward="Reward amount (whole number)",
        wipes="How many wipes the bounty runs (default 3)",
        grid="Where their base is, e.g. W25",
        role="The clan's Discord role, to show it on the board",
    )
    async def bounty_add(
        interaction: discord.Interaction,
        tag: app_commands.Range[str, 1, 12],
        name: app_commands.Range[str, 1, 60],
        reward: app_commands.Range[int, 1, 100000],
        wipes: app_commands.Range[int, 1, 20] = 3,
        grid: app_commands.Range[str, 0, 6] = "",
        role: discord.Role | None = None,
    ) -> None:
        row, new = add_bounty(
            bot.database,
            interaction.guild.id,
            tag=tag,
            name=name,
            reward=reward,
            wipes_total=wipes,
            grid=grid,
            role_id=role.id if role else None,
        )
        symbol = CURRENCIES.get(
            get_panel(bot.database, interaction.guild.id, "bounty").settings.get("currency", "GBP")
        )
        await interaction.response.send_message(
            f"{'🎯 Added' if new else '✏️ Updated'}: {bounty_line(row, symbol or '£')}",
            ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none(),
        )
        await refresh_board(interaction.guild)

    @bounty_group.command(
        name="wipe", description="Count a wipe the clan survived; the bounty ends after the last one"
    )
    @app_commands.default_permissions(manage_messages=True)
    @staff()
    @app_commands.describe(tag="The clan", wipes_done="Set the count yourself instead of adding one")
    @app_commands.autocomplete(tag=tag_autocomplete)
    async def bounty_wipe(
        interaction: discord.Interaction, tag: str, wipes_done: app_commands.Range[int, 0, 20] | None = None
    ) -> None:
        row = find_bounty(bot.database, interaction.guild.id, tag)
        if not row:
            return await interaction.response.send_message("❌ No live bounty on that clan.", ephemeral=True)
        done = row["wipes_done"] + 1 if wipes_done is None else wipes_done
        if done >= row["wipes_total"] and wipes_done is None:
            close_bounty(bot.database, row["bounty_id"], "expired")
            text = f"⌛ **[{row['clan_tag']}] {row['clan_name']}** survived all {row['wipes_total']} wipes. Bounty removed."
        else:
            set_wipes(bot.database, row["bounty_id"], min(done, row["wipes_total"]))
            text = f"✅ **[{row['clan_tag']}]** is now on `{min(done, row['wipes_total'])}/{row['wipes_total']} wipes`."
        await interaction.response.send_message(text, ephemeral=True)
        await refresh_board(interaction.guild)

    @bounty_group.command(
        name="claim", description="Mark a bounty as claimed by the raider and take it off the board"
    )
    @app_commands.default_permissions(manage_messages=True)
    @staff()
    @app_commands.describe(tag="The clan that was raided", raider="Who gets the reward")
    @app_commands.autocomplete(tag=tag_autocomplete)
    async def bounty_claim(interaction: discord.Interaction, tag: str, raider: discord.Member) -> None:
        row = find_bounty(bot.database, interaction.guild.id, tag)
        if not row:
            return await interaction.response.send_message("❌ No live bounty on that clan.", ephemeral=True)
        close_bounty(bot.database, row["bounty_id"], "claimed", raider.id)
        symbol = CURRENCIES.get(
            get_panel(bot.database, interaction.guild.id, "bounty").settings.get("currency", "GBP"), "£"
        )
        await interaction.response.send_message(
            f"🏆 {raider.mention} claimed the **{symbol}{row['reward']:,}** bounty on **[{row['clan_tag']}] {row['clan_name']}**!",
            allowed_mentions=discord.AllowedMentions(users=[raider]),
        )
        await refresh_board(interaction.guild)

    @bounty_group.command(name="remove", description="Take a bounty off the board")
    @app_commands.default_permissions(manage_messages=True)
    @staff()
    @app_commands.describe(tag="Which bounty: the clan's tag")
    @app_commands.autocomplete(tag=tag_autocomplete)
    async def bounty_remove(interaction: discord.Interaction, tag: str) -> None:
        row = find_bounty(bot.database, interaction.guild.id, tag)
        if not row:
            return await interaction.response.send_message("❌ No live bounty on that clan.", ephemeral=True)
        close_bounty(bot.database, row["bounty_id"], "removed")
        await interaction.response.send_message(
            f"🗑️ Removed the bounty on **[{row['clan_tag']}]**.", ephemeral=True
        )
        await refresh_board(interaction.guild)

    @bounty_group.command(name="board", description="Post the live bounty board (it updates itself)")
    @app_commands.default_permissions(manage_guild=True)
    @admin()
    @app_commands.describe(
        channel="Where to post it",
        note="A line under the board, e.g. make a ticket before raiding",
        currency="Money shown on the board",
    )
    @app_commands.choices(currency=[app_commands.Choice(name=c, value=c) for c in CURRENCIES])
    async def bounty_board_cmd(
        interaction: discord.Interaction,
        channel: discord.TextChannel | None = None,
        note: app_commands.Range[str, 0, 200] | None = None,
        currency: app_commands.Choice[str] | None = None,
    ) -> None:
        changes: dict[str, Any] = {}
        if note is not None:
            changes["note"] = note
        if currency is not None:
            changes["currency"] = currency.value
        saved = save_panel(bot.database, interaction.guild.id, "bounty", settings=changes)
        await interaction.response.defer(ephemeral=True)
        board = bounty_board(
            active_bounties(bot.database, interaction.guild.id),
            currency=saved.settings.get("currency", "GBP"),
            note=saved.settings.get("note", ""),
        )
        await post_or_edit(interaction, "bounty", channel, embed=board)

    @bounty_group.command(name="list", description="See every live bounty")
    @app_commands.default_permissions(manage_messages=True)
    @staff()
    async def bounty_list(interaction: discord.Interaction) -> None:
        panel = get_panel(bot.database, interaction.guild.id, "bounty")
        board = bounty_board(
            active_bounties(bot.database, interaction.guild.id),
            currency=panel.settings.get("currency", "GBP"),
            note=panel.settings.get("note", ""),
        )
        await interaction.response.send_message(embed=board, ephemeral=True)

    bot.tree.add_command(bounty_group)

    # /clanoffers ----------------------------------------------------------
    offers_group = app_commands.Group(
        name="clanoffers",
        description="Weekly clan VIP and rank requests",
        guild_only=True,
    )
    day_choices = [app_commands.Choice(name=day, value=index) for index, day in enumerate(DAYS)]

    @offers_group.command(name="post", description="Post the clan offers panel")
    @app_commands.default_permissions(manage_guild=True)
    @admin()
    @app_commands.describe(
        channel="Where players request offers", staff_channel="Where requests are sent for staff"
    )
    async def offers_post(
        interaction: discord.Interaction,
        channel: discord.TextChannel | None = None,
        staff_channel: discord.TextChannel | None = None,
    ) -> None:
        changes = {"staff_channel": staff_channel.id} if staff_channel else {}
        saved = save_panel(bot.database, interaction.guild.id, "clanoffers", settings=changes)
        await interaction.response.defer(ephemeral=True)
        await post_or_edit(interaction, "clanoffers", channel, view=offers.view(interaction.guild.id))
        if not saved.settings.get("staff_channel"):
            await interaction.followup.send(
                "💡 Pick where requests go: run `/clanoffers post` and pick a **Staff channel** on the panel.",
                ephemeral=True,
            )

    @offers_group.command(name="schedule", description="Set when requests open and close each week (UTC)")
    @app_commands.default_permissions(manage_guild=True)
    @admin()
    @app_commands.describe(
        open_day="The day clans can start asking",
        open_hour="The hour it opens, 0 to 23 (UTC)",
        close_day="The last day they can ask",
        close_hour="The hour it closes, 0 to 23 (UTC)",
    )
    @app_commands.choices(open_day=day_choices, close_day=day_choices)
    async def offers_schedule_cmd(
        interaction: discord.Interaction,
        open_day: app_commands.Choice[int],
        open_hour: app_commands.Range[int, 0, 23],
        close_day: app_commands.Choice[int],
        close_hour: app_commands.Range[int, 0, 23],
    ) -> None:
        save_panel(
            bot.database,
            interaction.guild.id,
            "clanoffers",
            state="",
            settings={
                "open_day": open_day.value,
                "open_hour": open_hour,
                "close_day": close_day.value,
                "close_hour": close_hour,
            },
        )
        await interaction.response.send_message(
            f"🗓️ Clan offers now open **{open_day.name} {open_hour:02d}:00** and close **{close_day.name} "
            f"{close_hour:02d}:00** (UTC). The panel updates within a few minutes.",
            ephemeral=True,
        )
        await offers.refresh()

    class OfferListModal(discord.ui.Modal, title="Clan offer list"):
        text = discord.ui.TextInput(
            label="What clans can request",
            style=discord.TextStyle.paragraph,
            max_length=3000,
            placeholder="• VIP for up to 4 members\n• Clan rank colour\n• ...",
        )

        async def on_submit(self, modal_interaction: discord.Interaction) -> None:
            save_panel(
                bot.database,
                modal_interaction.guild.id,
                "clanoffers",
                settings={"offers": str(self.text.value)},
            )
            await modal_interaction.response.send_message("✅ Offer list saved.", ephemeral=True)

    @offers_group.command(name="offers", description="Edit the Offer list players see")
    @app_commands.default_permissions(manage_guild=True)
    @admin()
    async def offers_list_cmd(interaction: discord.Interaction) -> None:
        modal = OfferListModal()
        modal.text.default = str(
            get_panel(bot.database, interaction.guild.id, "clanoffers").settings.get("offers") or ""
        )
        await interaction.response.send_modal(modal)

    @offers_group.command(name="requests", description="See this week's clan requests")
    @app_commands.default_permissions(manage_messages=True)
    @staff()
    async def offers_requests(interaction: discord.Interaction) -> None:
        schedule = offers_schedule(get_panel(bot.database, interaction.guild.id, "clanoffers").settings)
        is_open, start, _end = offers_window(schedule)
        if not is_open:
            start -= timedelta(weeks=1)  # closed: show the window that just ended
        rows = offer_requests(bot.database, interaction.guild.id, window_key(start))
        lines = [f"**{r['clan_name']}** · <@{r['user_id']}> · {r['wanted'][:120]}" for r in rows]
        result = discord.Embed(
            title=f"🛡️ Clan requests • week of {window_key(start)}",
            description="\n".join(lines)[:4000] or "No requests yet.",
            colour=SKY,
        )
        await interaction.response.send_message(embed=result, ephemeral=True)

    bot.tree.add_command(offers_group)

    # /account -------------------------------------------------------------
    @bot.tree.command(
        name="account", description="See your linked gamer tag, gems, VIP and recent store orders"
    )
    @app_commands.guild_only()
    async def account(interaction: discord.Interaction) -> None:
        await show_account(interaction, bot.rce)

    return offers


def start_community(bot: Any, offers: ClanOffers) -> None:
    """Register the buttons that must keep working after a restart, and the clan offers timer."""
    ensure_tables(bot.database)
    bot.add_view(offers.view(0))
    button_view = discord.ui.View(timeout=None)
    button_view.add_item(AccountButton())
    bot.add_view(button_view)

    async def loop() -> None:
        await bot.wait_until_ready()
        while not bot.is_closed():
            try:
                await offers.refresh()
            except Exception:  # never let the timer die
                log.exception("Clan offers refresh failed")
            await asyncio.sleep(REFRESH_SECONDS)

    bot.community_task = asyncio.create_task(loop())
