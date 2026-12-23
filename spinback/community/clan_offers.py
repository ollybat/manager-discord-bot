"""The weekly clan offers: once a week a clan can ask for its VIPs and ranks.

Players have one panel that opens and closes by itself. Every request goes to the staff channel as a card with buttons,
and whoever asked hears about it in a private message. Staff see the whole week with /clanoffers.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta
from typing import Any

import discord

from spinback.brand.theme import BLUE, MUTED, SUCCESS
from spinback.community import posted
from spinback.core import background, rce
from spinback.core.utils import staff_member, utcnow
from spinback.ui import kit, posting
from spinback.ui.kit import Refused

log = logging.getLogger(__name__)

DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
TIMES = {"open_day": 2, "open_hour": 0, "close_day": 5, "close_hour": 18}
"""Wednesday 00:00 to Saturday 18:00 UTC, until staff pick other times."""
REQUEST_ID = "spinback:clanoffers:request"
LIST_ID = "spinback:clanoffers:list"
REMEMBERED = timedelta(days=14)
"""How long the buttons on a staff card keep working."""
STATES = {"waiting": "⏳", "done": "✅", "no": "❌"}


# ---------------------------------------------------------------- what is kept

COLUMNS = {
    "status": "TEXT NOT NULL DEFAULT 'waiting'",
    "handled_by": "INTEGER",
    "channel_id": "INTEGER",
    "message_id": "INTEGER",
    "in_game": "TEXT NOT NULL DEFAULT ''",
    "answers": "TEXT NOT NULL DEFAULT '[]'",
}


def ensure_table(database: Any) -> None:
    with database.connect() as db:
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
        there = {row["name"] for row in db.execute("PRAGMA table_info(clan_offer_requests)")}
        for column, kind in COLUMNS.items():
            if column not in there:
                db.execute(f"ALTER TABLE clan_offer_requests ADD COLUMN {column} {kind}")


def requests(database: Any, guild_id: int, week: str) -> list[Any]:
    """What clans asked for in this week, the ones that still wait first."""
    with database.connect() as db:
        return db.execute(
            "SELECT * FROM clan_offer_requests WHERE guild_id=? AND window=? "
            "ORDER BY status<>'waiting', created_at, request_id",
            (guild_id, week),
        ).fetchall()


def request(database: Any, request_id: int) -> Any:
    with database.connect() as db:
        return db.execute(
            "SELECT * FROM clan_offer_requests WHERE request_id=?", (int(request_id),)
        ).fetchone()


def recent(database: Any) -> list[Any]:
    """Requests whose buttons still have to work, of every server."""
    with database.connect() as db:
        return db.execute(
            "SELECT * FROM clan_offer_requests WHERE created_at>=?", ((utcnow() - REMEMBERED).isoformat(),)
        ).fetchall()


def _write(database: Any, request_id: int, **values: Any) -> None:
    with database.connect() as db:
        db.execute(
            f"UPDATE clan_offer_requests SET {', '.join(f'{column}=?' for column in values)} WHERE request_id=?",
            (*values.values(), int(request_id)),
        )


def set_state(database: Any, request_id: int, state: str, by: int) -> None:
    _write(database, request_id, status=state, handled_by=by)


def same_clan(name: str) -> str:
    """'  Alpha  Team' and 'alpha team' are the same clan."""
    return " ".join(name.lower().split())[:60]


def add(
    database: Any, guild_id: int, week: str, *, clan: str, user_id: int, wanted: str, team: str
) -> tuple[Any, bool]:
    """A clan's request for this week. Gives back the row and whether it is new: a clan asks once a week, and again
    only after staff turned it down."""
    values = {
        "clan_name": " ".join(clan.split())[:60],
        "user_id": user_id,
        "wanted": wanted[:1000],
        "team": team[:1000],
        "created_at": utcnow().isoformat(),
        "status": "waiting",
        "handled_by": None,
        "channel_id": None,
        "message_id": None,
        "in_game": "",
        "answers": "[]",
    }
    key = (guild_id, week, same_clan(clan))
    with database.connect() as db:
        there = db.execute(
            "SELECT * FROM clan_offer_requests WHERE guild_id=? AND window=? AND clan_key=?", key
        ).fetchone()
        if there is None:
            columns = ("guild_id", "window", "clan_key", *values)
            made = db.execute(
                f"INSERT INTO clan_offer_requests({', '.join(columns)}) VALUES ({', '.join('?' * len(columns))})",
                (*key, *values.values()),
            )
            number = made.lastrowid
    if there is not None:
        if there["status"] != "no":
            return there, False
        number = there["request_id"]
        _write(database, number, **values)
    return request(database, number), True


def answers(row: Any) -> list[tuple[int, str]]:
    """What staff wrote about it: who, and the words."""
    return [(int(who), str(words)) for who, words in json.loads(row["answers"] or "[]")]


# ---------------------------------------------------------------- when it is open


def times(settings: dict[str, Any]) -> dict[str, int]:
    found = dict(TIMES)
    for key in found:
        try:
            found[key] = int(settings.get(key, found[key]))
        except (TypeError, ValueError):
            pass
    return found


def window(when: dict[str, int], now: datetime | None = None) -> tuple[bool, datetime, datetime]:
    """Whether it is open, and when it opens and closes: this time, or the next one when it is closed. All in UTC."""
    now = now or utcnow()
    monday = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    lasts = timedelta(days=when["close_day"] - when["open_day"], hours=when["close_hour"] - when["open_hour"])
    if lasts <= timedelta(0):
        lasts += timedelta(weeks=1)
    start = monday + timedelta(days=when["open_day"], hours=when["open_hour"]) - timedelta(weeks=1)
    while start + lasts <= now:
        start += timedelta(weeks=1)
    return start <= now, start, start + lasts


def in_days(when: dict[str, int], bold: str = "") -> str:
    """'Open every week from Wednesday 00:00 to Saturday 18:00 (UTC).'"""
    if (when["open_day"], when["open_hour"]) == (when["close_day"], when["close_hour"]):
        return "Open all week."
    opens = f"{DAYS[when['open_day']]} {when['open_hour']:02d}:00"
    closes = f"{DAYS[when['close_day']]} {when['close_hour']:02d}:00"
    return f"Open every week from {bold}{opens} to {closes}{bold} (UTC)."


def _settings(bot: Any, guild_id: int) -> dict[str, Any]:
    return posted.get(bot.database, guild_id, "clanoffers").settings


def _now(bot: Any, guild_id: int) -> tuple[bool, datetime, datetime]:
    return window(times(_settings(bot, guild_id)), utcnow())


def _named(start: datetime) -> str:
    """How a week is kept: by the day it opened."""
    return start.date().isoformat()


def this_week(bot: Any, guild_id: int, back: int = 0) -> str:
    """The week that is open, or the one that closed last. `back` is how many weeks before that."""
    is_open, start, _end = _now(bot, guild_id)
    return _named(start - timedelta(weeks=back + (not is_open)))


# ---------------------------------------------------------------- what players see


def offers_card(settings: dict[str, Any], now: datetime | None = None) -> kit.Card:
    """The panel. Its buttons have fixed names, so they work after a restart too."""
    is_open, start, end = window(times(settings), now)
    if is_open:
        state = f"🟢 **Open now** until {kit.when(end, 'F')}, {kit.when(end)}"
    else:
        state = f"🔴 **Closed.** Opens {kit.when(start, 'F')}, {kit.when(start)}"
    return kit.Card(
        kit.banner("offers", "## 🛡️ Clan offers", plain=True),
        "Leaders and co-leaders: ask for your clan's VIPs and ranks here, once a week.",
        state,
        kit.divider(),
        "- **Ask for your clan** opens a short form.\n"
        "- **Offer list** shows what you can ask for.\n"
        "- Staff check your team, and you get a private message when it's sorted.",
        kit.divider(),
        "-# Everyone on your team has to be on this Discord and in your clan, and on no other team's list this "
        f"wipe. {in_days(times(settings))}",
        kit.row(
            kit.button(
                "Ask for your clan" if is_open else "Closed",
                ask,
                style="green" if is_open else "grey",
                emoji="🛡️" if is_open else "🔒",
                id=REQUEST_ID,
                off=not is_open,
            ),
            kit.button("Offer list", show_list, emoji="📋", id=LIST_ID),
        ),
        timeout=None,
    )


def card(bot: Any, guild: Any = None) -> kit.Card:
    """The panel of one server. Without a server it is the one that listens for presses after a restart."""
    return offers_card(_settings(bot, guild.id) if guild else {}, utcnow())


async def show_list(interaction: Any) -> None:
    offers = str(_settings(interaction.client, interaction.guild.id).get("offers") or "")
    if not offers:
        raise Refused("Staff haven't filled in the list yet", "Ask them in a ticket.", kind="info")
    await kit.answer(interaction, kit.Card("## 📋 What your clan can ask for", offers))


async def ask(interaction: Any) -> None:
    """Somebody wants to ask for their clan: the form, or how their request stands."""
    bot, guild, user = interaction.client, interaction.guild, interaction.user
    is_open, start, end = _now(bot, guild.id)
    if not is_open:
        raise Refused(
            "Clan offers are closed", f"They open {kit.when(start, 'F')}, {kit.when(start)}.", kind="info"
        )
    week = _named(start)
    mine = [row for row in requests(bot.database, guild.id, week) if row["user_id"] == user.id]
    if mine:
        before = mine[0] if mine[0]["status"] == "no" else None  # they ask for the same again
        return await kit.answer(interaction, _standing(mine[0], lambda i: _open_form(i, week, end, before)))
    await _open_form(interaction, week, end)


def _standing(row: Any, again: Any) -> kit.Card:
    """How somebody's request stands."""
    state, name = row["status"], kit.escape(row["clan_name"])
    heading = {
        "waiting": "⏳ Staff have your request",
        "done": "✅ Your clan offer is sorted",
        "no": "❌ Your clan offer was turned down",
    }[state]
    said = [words for _who, words in answers(row)]
    return kit.Card(
        f"### {heading}",
        f"**{name}** asked for\n{kit.quote(kit.escape(row['wanted']))}",
        "**Staff wrote**\n" + "\n".join(kit.quote(kit.escape(words)) for words in said) if said else None,
        "You get a private message when it's sorted." if state == "waiting" else None,
        kit.divider(),
        kit.row(kit.button("Ask again" if state == "no" else "Ask for another clan", again, emoji="🛡️")),
        colour=MUTED if state == "no" else SUCCESS,
    )


async def _open_form(interaction: Any, week: str, end: datetime, before: Any = None) -> None:
    """The form. `before` is the request that staff turned down, to change and send again."""
    bot, guild, user = interaction.client, interaction.guild, interaction.user
    profile = await rce.soon(getattr(bot, "rce", None), guild.id, user.id)

    async def sent(press: Any, given: dict[str, Any]) -> None:
        await _submit(press, week, end, given, profile)

    form = kit.Form(
        "Ask for your clan",
        sent,
        clan=kit.field(
            "Clan name", value=before["clan_name"] if before else profile and profile.clan_name, most=60
        ),
        wanted=kit.field(
            "What do you still need?",
            "The VIPs, the clan rank, the role",
            value=before["wanted"] if before else "",
            long=True,
            about="See the Offer list.",
        ),
        team=kit.field(
            "Your team",
            "One gamer tag on each line",
            value=before["team"] if before else "",
            long=True,
            needed=False,
        ),
    )
    await interaction.response.send_modal(form)


async def _submit(interaction: Any, week: str, end: datetime, given: dict[str, Any], profile: Any) -> None:
    bot, guild, user = interaction.client, interaction.guild, interaction.user
    row, new = add(
        bot.database,
        guild.id,
        week,
        clan=given["clan"],
        user_id=user.id,
        wanted=given["wanted"],
        team=given["team"],
    )
    wanted = kit.quote(kit.escape(row["wanted"]))
    if not new:
        when = kit.when(datetime.fromisoformat(row["created_at"]))
        raise Refused(
            f"{kit.escape(row['clan_name'])} asked already this week",
            f"It was {when}, by <@{row['user_id']}>. They asked for\n{wanted}",
            kind="info",
        )
    if profile is not None:
        _write(bot.database, row["request_id"], in_game=profile.line()[:500])
    background.later(tell_staff(bot, guild, row["request_id"]), "telling staff about a clan offer")
    await kit.answer(
        interaction,
        kit.notice(
            "ok",
            "Sent to staff",
            f"**{kit.escape(row['clan_name'])}** asked for\n{wanted}\nYou get a private message when it's sorted. "
            f"This week's offers close {kit.when(end)}.",
        ),
    )


# ---------------------------------------------------------------- what staff see


def _facts(row: Any) -> list[Any]:
    """Everything about one request, for its card and for the staff panel."""
    team = kit.quote(kit.escape(row["team"])) if row["team"] else "They didn't say."
    state = {
        "done": f"✅ **Sorted** by <@{row['handled_by']}>",
        "no": f"❌ **Turned down** by <@{row['handled_by']}>",
    }.get(row["status"])
    return [
        f"**Asked by:** <@{row['user_id']}>, {kit.when(datetime.fromisoformat(row['created_at']))}\n"
        f"**In game:** {row['in_game'] or 'the game bot did not say'}",
        kit.divider(),
        f"**They need**\n{kit.quote(kit.escape(row['wanted']))}",
        f"**Their team**\n{team}",
        kit.divider() if state or answers(row) else None,
        "\n".join(f"**<@{who}> wrote:** {kit.escape(words)}" for who, words in answers(row)) or None,
        state,
    ]


def staff_card(bot: Any, row: Any) -> kit.Card:
    """One request in the staff channel. Its buttons work for two weeks, also after a restart."""
    number = row["request_id"]
    waiting = row["status"] == "waiting"

    def named(what: str) -> str:
        return f"spinback:clanoffers:{what}:{number}"

    async def sorted_(interaction: Any) -> None:
        for_staff(bot, interaction.user)
        await _from_card(bot, interaction, number, "done")

    def form(what: str) -> Any:
        async def pressed(interaction: Any) -> None:
            for_staff(bot, interaction.user)

            async def sent(press: Any, given: dict[str, Any]) -> None:
                await _from_card(bot, press, number, "no" if what == "no" else "waiting", given["words"])

            await interaction.response.send_modal(answer_form(what, sent))

        return pressed

    return kit.Card(
        f"### 🛡️ {kit.escape(row['clan_name'])} asks for their clan offer",
        *_facts(row),
        kit.divider(),
        kit.row(
            kit.button("Sorted", sorted_, style="green", emoji="✅", id=named("done")) if waiting else None,
            kit.button("Write to them", form("write"), emoji="💬", id=named("write")),
            kit.button("Turn it down", form("no"), style="red", id=named("no")) if waiting else None,
        ),
        colour={"done": SUCCESS, "no": MUTED}.get(row["status"], BLUE),
        timeout=None,
    )


def answer_form(what: str, sent: Any) -> kit.Form:
    if what == "no":
        return kit.Form(
            "Turn it down",
            sent,
            words=kit.field("Why", "For example: Wren is on another team's list", long=True, most=500),
        )
    return kit.Form(
        "Write to them",
        sent,
        words=kit.field(
            "Your message",
            "What do you need to know from them?",
            long=True,
            most=500,
            about="They get it in private.",
        ),
    )


def for_staff(bot: Any, member: Any) -> None:
    if not staff_member(member, bot.database):
        raise Refused("Only for staff")


async def tell_staff(bot: Any, guild: Any, request_id: int) -> None:
    """Posts the request in the staff channel."""
    row = request(bot.database, request_id)
    kept = _settings(bot, guild.id).get("staff_channel")
    channel = guild.get_channel(int(kept)) if kept else None
    if channel is None:
        return
    try:
        message = await posting.publish(channel, staff_card(bot, row))
    except discord.HTTPException as error:
        log.warning("Could not post a clan offer request on server %s: %s", guild.id, error)
        return
    _write(bot.database, request_id, channel_id=channel.id, message_id=message.id)


async def _draw_again(bot: Any, guild: Any, request_id: int) -> None:
    """The card in the staff channel, as the request is now."""
    row = request(bot.database, request_id)
    channel = guild.get_channel(row["channel_id"]) if row["channel_id"] else None
    if channel is None or not row["message_id"]:
        return
    try:
        await posting.publish_again(channel, staff_card(bot, row), row["message_id"])
    except discord.HTTPException as error:
        log.info("Could not change a clan offer request: %s", error)


async def settle(bot: Any, guild: Any, member: Any, request_id: int, state: str, words: str = "") -> bool:
    """Staff sorted a request, turned it down or wrote about it. Gives back whether the player got the message."""
    row = request(bot.database, request_id)
    if row is None or (state != "waiting" and row["status"] != "waiting"):
        raise Refused("Somebody was faster", "This request is handled already.", kind="info")
    if words:
        _write(bot.database, request_id, answers=json.dumps([*answers(row), (member.id, words[:500])][-5:]))
    if state != "waiting":
        set_state(bot.database, request_id, state, member.id)
    what = {"done": "clan_offer_done", "no": "clan_offer_turned_down"}.get(state, "clan_offer_answered")
    about = {"clan": row["clan_name"], "player": row["user_id"], **({"words": words[:200]} if words else {})}
    bot.database.audit(guild.id, None, member.id, what, json.dumps(about))
    await _draw_again(bot, guild, request_id)
    return await _tell_player(bot, guild, row, state, words)


async def _tell_player(bot: Any, guild: Any, row: Any, state: str, words: str) -> bool:
    player = guild.get_member(row["user_id"])
    if player is None:
        return False
    heading = {
        "done": "✅ Your clan offer is sorted",
        "no": "❌ Your clan offer was turned down",
        "waiting": "💬 Staff wrote about your clan offer",
    }[state]
    config = bot.database.config(guild.id)
    support = guild.get_channel(config["panel_channel"]) if config and config["panel_channel"] else None
    ask_again = "Your clan can ask again while the offers are open." if state == "no" else None
    news = kit.Card(
        f"### {heading}",
        f"**{kit.escape(row['clan_name'])}** on {kit.escape(guild.name)}",
        kit.quote(kit.escape(words)) if words else None,
        ask_again,
        kit.divider(),
        f"You asked for\n{kit.quote(kit.escape(row['wanted']))}",
        kit.row(kit.link("Answer in a ticket", support.jump_url, "🎫")) if support and words else None,
        colour=MUTED if state == "no" else SUCCESS,
    )
    try:
        await player.send(view=news)
    except discord.HTTPException:
        return False
    return True


async def _from_card(bot: Any, interaction: Any, request_id: int, state: str, words: str = "") -> None:
    """A press on the card in the staff channel: the card itself shows what happened."""
    await interaction.response.defer()
    if not await settle(bot, interaction.guild, interaction.user, request_id, state, words):
        await kit.answer(interaction, kit.notice("info", "They don't know yet", _no_message(bot, request_id)))


def _no_message(bot: Any, request_id: int) -> str:
    return f"<@{request(bot.database, request_id)['user_id']}> doesn't take private messages, so tell them yourself."


def listeners(bot: Any) -> list[kit.Card]:
    """Every card whose buttons have to work after a restart."""
    return [card(bot), *(staff_card(bot, row) for row in recent(bot.database))]


# ---------------------------------------------------------------- the staff panel


class OfferPages(posted.PostedPages):
    """/clanoffers: who asked this week and what became of it. Admins also look after the panel, the list and the
    times (`manages`)."""

    def __init__(self, bot: Any, guild: Any, manages: bool = False) -> None:
        self.bot, self.guild, self.manages = bot, guild, manages
        self.back_a_week = 0
        self.number = 0  # the request that is open
        super().__init__()

    def drawn(self, _name: str) -> kit.Card:
        return card(self.bot, self.guild)

    @property
    def settings(self) -> dict[str, Any]:
        return self.kept("clanoffers").settings

    # ------------------------------------------------ the week

    def home(self) -> kit.Card:
        rows = requests(
            self.bot.database, self.guild.id, this_week(self.bot, self.guild.id, self.back_a_week)
        )
        is_open, start, end = _now(self.bot, self.guild.id)
        when = "this week" if not self.back_a_week else "last week"
        lines = [
            f"{STATES[row['status']]} **{kit.escape(row['clan_name'])}**, <@{row['user_id']}>: "
            + kit.escape(kit.clip(" ".join(row["wanted"].split()), 90))
            for row in rows
        ]
        waiting = sum(row["status"] == "waiting" for row in rows)
        count = f"**{kit.plural(len(rows), 'clan')} asked {when}.**"
        if rows:
            count += (
                f" {waiting} {'waits' if waiting == 1 else 'wait'} for an answer."
                if waiting
                else " All sorted."
            )
        else:
            count = f"No clan asked {when}{'' if self.back_a_week else ' yet'}."

        async def picked(interaction: Any, values: list[str]) -> None:
            self.number = int(values[0])
            await self.show(interaction, self.look)

        async def other_week(interaction: Any) -> None:
            self.back_a_week = 0 if self.back_a_week else 1
            await self.show(interaction)

        return self.card(
            "## 🛡️ Clan offers",
            f"🟢 Open until {kit.when(end, 'F')}."
            if is_open
            else f"🔴 Closed. Opens {kit.when(start, 'F')}.",
            self._missing(),
            kit.divider(),
            count,
            "\n".join(lines) or None,
            kit.divider(),
            kit.menu(
                "Open a request",
                [
                    (
                        row["clan_name"],
                        row["request_id"],
                        " ".join(row["wanted"].split()),
                        STATES[row["status"]],
                    )
                    for row in rows
                ],
                picked,
            ),
            kit.row(
                kit.button("This week" if self.back_a_week else "Last week", other_week, emoji="📅"),
                *(
                    (
                        kit.button("The panel", self.go(self.panel), emoji="📌"),
                        kit.button("Offer list", self.ask(self.list_form), emoji="📋"),
                        kit.button("Opening times", self.go(self.times), emoji="🕒"),
                    )
                    if self.manages
                    else ()
                ),
            ),
            banner="offers",
        )

    def _missing(self) -> str | None:
        """What keeps this from working, for admins."""
        if not self.manages:
            return None
        now, staff = self.kept("clanoffers"), self.settings.get("staff_channel")
        lines = [] if now.up else ["⚠️ Players can't see the panel yet. **The panel** puts it up."]
        if not staff or self.guild.get_channel(int(staff)) is None:
            lines.append("⚠️ Staff aren't told about new requests. Pick a channel under **The panel**.")
        if not self.settings.get("offers"):
            lines.append("⚠️ The offer list is empty. **Offer list** fills it in.")
        return "\n".join(lines) or None

    # ------------------------------------------------ one request

    def look(self) -> kit.Card:
        row = request(self.bot.database, self.number)
        waiting = row["status"] == "waiting"

        def form(what: str) -> Any:
            state = "no" if what == "no" else "waiting"
            work = self.do(lambda i, given: self._settle(i, state, given["words"]))
            return self.ask(lambda: answer_form(what, work))

        return self.card(
            f"## 🛡️ {kit.escape(row['clan_name'])}",
            *_facts(row),
            kit.divider(),
            kit.row(
                kit.button("Sorted", self.do(lambda i: self._settle(i, "done")), style="green", emoji="✅")
                if waiting
                else None,
                kit.button("Write to them", form("write"), emoji="💬"),
                kit.button("Turn it down", form("no"), style="red") if waiting else None,
                self.back_button(),
            ),
        )

    async def _settle(self, interaction: Any, state: str, words: str = "") -> str:
        told = await settle(self.bot, self.guild, interaction.user, self.number, state, words)
        what = {"done": "Sorted", "no": "Turned down"}.get(state, "Sent")
        return kit.done(what, "They got a private message." if told else _no_message(self.bot, self.number))

    # ------------------------------------------------ the panel, the list and the times

    def panel(self) -> kit.Card:
        """What /clanoffers post opens."""
        staff = self.settings.get("staff_channel")
        there = self.guild.get_channel(int(staff)) if staff else None
        return self.card(
            "## 📌 The clan offers panel",
            "Clans ask here. It opens and closes by itself.",
            kit.divider(),
            self.where_it_is("clanoffers"),
            kit.divider(),
            f"**Requests go to:** <#{there.id}>"
            if there
            else "**Requests go to:** no channel yet. Staff see them only with `/clanoffers requests`.",
            kit.pick_channel(
                "Pick a channel for staff", self.do(self._staff_channel), now=[there.id] if there else ()
            ),
            kit.divider(),
            kit.row(self.down_button("clanoffers", self.panel), self.back_button()),
        )

    async def _staff_channel(self, _interaction: Any, channels: list[Any]) -> str:
        channel = self.guild.get_channel(channels[0].id)
        if channel.permissions_for(self.guild.default_role).view_channel:
            raise Refused(f"Everybody can read #{channel.name}", "Pick a channel that only staff can see.")
        self.keep("clanoffers", staff_channel=channel.id)
        return kit.done("Saved", f"New requests go to <#{channel.id}>.")

    def list_form(self) -> kit.Form:
        """What /clanoffers offers opens."""

        async def save(_interaction: Any, given: dict[str, Any]) -> str:
            self.keep("clanoffers", offers=given["offers"])
            return kit.done("Saved", "Players see it under **Offer list**.")

        return kit.Form(
            "The offer list",
            self.do(save),
            offers=kit.field(
                "What clans can ask for",
                "- VIP for 4 members",
                value=str(self.settings.get("offers") or ""),
                long=True,
                most=3000,
                needed=False,
                about="Put each offer on a line of its own.",
            ),
        )

    def times(self) -> kit.Card:
        """What /clanoffers schedule opens."""
        when = times(self.settings)
        is_open, start, end = _now(self.bot, self.guild.id)

        def day(key: str, words: str) -> Any:
            lines = [(f"{words} {name}", n, "", "📅", n == when[key]) for n, name in enumerate(DAYS)]
            return kit.menu(f"{words} which day?", lines, self.do(self._time(key)))

        def hour(key: str, words: str) -> Any:
            lines = [(f"{words} {n:02d}:00 UTC", n, "", "🕒", n == when[key]) for n in range(24)]
            return kit.menu(f"{words} what time?", lines, self.do(self._time(key)))

        return self.card(
            "## 🕒 Opening times",
            in_days(when, "**"),
            f"For you that's {kit.when(start, 'F')} to {kit.when(end, 'F')}.",
            kit.divider(),
            day("open_day", "Opens on"),
            hour("open_hour", "Opens at"),
            day("close_day", "Closes on"),
            hour("close_hour", "Closes at"),
            self.back(),
        )

    def _time(self, key: str) -> Any:
        async def save(_interaction: Any, picked: list[str]) -> str:
            self.keep("clanoffers", **{key: int(picked[0])})
            return kit.done("Saved")

        return save
