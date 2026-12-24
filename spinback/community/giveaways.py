"""Giveaways: one press to enter, and the winners are drawn by themselves when the time is up.

Staff start one with a short form (/giveaway start) and get a last look before it goes up. Winners are announced under
the giveaway and read in private how to get their prize. When one of them doesn't turn up, staff draw another.
"""

from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime, timedelta
from typing import Any, NamedTuple

import discord

from spinback.brand.theme import MUTED, SUCCESS
from spinback.community import posted
from spinback.core import background
from spinback.core.utils import safe_json_list, utcnow
from spinback.staff.stats import parse_time
from spinback.tickets.panel import support_channel
from spinback.ui import kit, posting
from spinback.ui.kit import Refused
from spinback.ui.panel import Panel

log = logging.getLogger(__name__)

HOURS = {
    1: "1 hour",
    6: "6 hours",
    12: "12 hours",
    24: "1 day",
    48: "2 days",
    72: "3 days",
    168: "1 week",
    336: "2 weeks",
    720: "30 days",
}
WINNERS = (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 15, 20, 25, 50)
CLAIM = "Open a ticket to get your prize."
"""What winners read until staff write something else."""
SHOWN = 5
"""Giveaways on one page of the staff list."""


class Plan(NamedTuple):
    """A giveaway that hasn't started yet."""

    prize: str = ""
    hours: int = 24
    winners: int = 1
    channel_id: int | None = None
    role: Any = None


def ends(row: Any) -> datetime:
    """When it ends, or ended."""
    return parse_time(row["ended_at"] or row["ends_at"]) or utcnow()


def winners_of(row: Any) -> list[int]:
    return safe_json_list(row["winners_json"], int)


def claim_words(database: Any, guild_id: int) -> str:
    return posted.get(database, guild_id, "giveaway").settings.get("claim") or CLAIM


def _people(user_ids: list[int]) -> str:
    return kit.in_words([f"<@{user_id}>" for user_id in user_ids])


def _link(row: Any) -> str:
    return f"https://discord.com/channels/{row['guild_id']}/{row['channel_id']}/{row['message_id']}"


def _entries(bot: Any, row: Any) -> str:
    return kit.plural(bot.database.giveaway_entry_count(row["giveaway_id"]), "entry", "entries")


# ---------------------------------------------------------------- what everyone sees


def enter_button(bot: Any, giveaway_id: str) -> kit.Button:
    async def pressed(interaction: Any) -> None:
        await enter(bot, giveaway_id, interaction)

    return kit.button("Enter", pressed, style="blue", emoji="🎉", id=f"spinback:giveaway:{giveaway_id}:enter")


def card(bot: Any, row: Any) -> kit.Card:
    """The giveaway in its channel: open for entries, or who won."""
    heading = f"## 🎁 {kit.escape(row['reward_type'])}"
    if row["status"] == "open":
        entries = bot.database.giveaway_entry_count(row["giveaway_id"])
        return kit.Card(
            kit.banner("giveaway", None),
            heading,
            f"**Winners:** {row['winner_count']}\n"
            f"**Ends:** {kit.when(ends(row))}, {kit.when(ends(row), 'f')}\n"
            f"**Entries:** {entries or 'none yet'}",
            kit.row(enter_button(bot, row["giveaway_id"])),
            f"-# <@&{row['ping_role_id']}>" if row["ping_role_id"] else None,
            timeout=None,
        )
    if row["status"] == "cancelled":
        return kit.Card(heading, "This giveaway was called off.", colour=MUTED, timeout=None)
    winners = winners_of(row)
    return kit.Card(
        heading,
        f"🎉 **{'Winner' if len(winners) == 1 else 'Winners'}:** {_people(winners)}\n"
        f"**Ended:** {kit.when(ends(row))}, {_entries(bot, row)}"
        if winners
        else "Nobody entered this one.",
        colour=SUCCESS if winners else MUTED,
        timeout=None,
    )


async def enter(bot: Any, giveaway_id: str, interaction: Any) -> None:
    """Somebody pressed Enter: the count on the card goes up, and they read that they're in."""
    guild, database = interaction.guild, bot.database
    state = database.enter_giveaway(guild.id, giveaway_id, interaction.user.id, utcnow().isoformat())
    row = database.giveaway_for_guild(guild.id, giveaway_id)
    if state == "missing" or row is None:
        raise Refused("This giveaway is gone", "Somebody took it down.", kind="info")
    if state == "ended":
        raise Refused(
            "This giveaway is over",
            "The winners are drawn any moment now."
            if row["status"] == "open"
            else "Good luck with the next one!",
            kind="info",
        )
    if state == "entered":
        fresh = card(bot, row)
        await kit.redraw(interaction, fresh)
        database.change_giveaway(giveaway_id, look=fresh.fingerprint())
    await kit.answer(interaction, _you_are_in(bot, guild, row, again=state != "entered"))


def _you_are_in(bot: Any, guild: Any, row: Any, again: bool) -> kit.Card:
    async def leave(interaction: Any) -> None:
        if not bot.database.leave_giveaway(row["giveaway_id"], interaction.user.id):
            raise Refused("This giveaway is over", "So you can't leave it any more.", kind="info")
        await kit.redraw(
            interaction, kit.notice("ok", "You're out", "Press **Enter** again if you change your mind.")
        )
        background.later(draw_again(bot, guild, row["giveaway_id"]), "a giveaway somebody left")

    winners = row["winner_count"]
    who = "The winner is" if winners == 1 else f"{winners} winners are"
    return kit.Card(
        f"### 🎟️ You're in{' already' if again else ''}",
        f"{who} drawn {kit.when(ends(row))}. You get a private message if you win.",
        kit.row(kit.button("Leave", leave)),
        signed=False,
    )


# ---------------------------------------------------------------- starting and ending one


async def publish(bot: Any, guild: Any, member: Any, plan: Plan) -> Any:
    """Puts a giveaway up in its channel and gives back its row."""
    database = bot.database
    channel = guild.get_channel(plan.channel_id) if plan.channel_id else None
    if channel is None:
        raise Refused("Pick a channel first", "That's where the giveaway goes.")
    if plan.role and not plan.role.mentionable and not channel.permissions_for(guild.me).mention_everyone:
        raise Refused(
            f"I can't ping <@&{plan.role.id}>",
            "Make the role mentionable, or give me **Mention Everyone** in that channel.",
        )
    giveaway_id, now = uuid.uuid4().hex[:10].upper(), utcnow()
    database.create_giveaway(
        giveaway_id=giveaway_id,
        guild_id=guild.id,
        channel_id=channel.id,
        creator_id=member.id,
        reward_type=plan.prize,
        ping_role_id=plan.role.id if plan.role else None,
        winner_count=plan.winners,
        created_at=now.isoformat(),
        ends_at=(now + timedelta(hours=plan.hours)).isoformat(),
    )
    fresh = card(bot, database.giveaway_for_guild(guild.id, giveaway_id))
    pings = discord.AllowedMentions(everyone=False, users=False, roles=[plan.role] if plan.role else False)
    try:
        message = await channel.send(view=fresh, allowed_mentions=pings)
    except discord.HTTPException as error:
        database.discard_unpublished_giveaway(giveaway_id)
        if isinstance(error, discord.Forbidden):
            raise posting.cant_post(channel) from None
        raise Refused("Discord didn't take the giveaway", "Try again in a moment.") from None
    database.change_giveaway(giveaway_id, message_id=message.id, look=fresh.fingerprint())
    return database.giveaway_for_guild(guild.id, giveaway_id)


async def finish(bot: Any, guild: Any, giveaway_id: str, *, by: int = 0) -> list[int] | None:
    """Draws the winners and tells everyone. Gives back who won; None when it was over already."""
    row, winners, state = bot.database.finalize_giveaway(
        guild.id, giveaway_id, utcnow().isoformat(), ended_by=by, force=by != 0
    )
    if state != "ended":
        return None
    await draw_again(bot, guild, giveaway_id)
    if winners:
        await _congratulate(bot, guild, row, winners)
    return winners


async def finish_due(bot: Any) -> None:
    """Ends every giveaway whose time is up."""
    for row in bot.database.giveaways_due(utcnow().isoformat()):
        guild = bot.get_guild(row["guild_id"])
        if guild is None:
            continue
        try:
            await finish(bot, guild, row["giveaway_id"])
        except Exception:  # one giveaway must not stop the others
            log.exception("Could not end the giveaway %s", row["giveaway_id"])


async def _congratulate(bot: Any, guild: Any, row: Any, winners: list[int]) -> None:
    """The news under the giveaway, which pings only the winners, and a private message for each of them."""
    channel = guild.get_channel(row["channel_id"])
    news = kit.Card(
        f"### 🎉 {_people(winners)} won",
        f"**{kit.escape(row['reward_type'])}**",
        kit.row(kit.link("The giveaway", _link(row))),
        colour=SUCCESS,
        timeout=None,
        signed=False,
    )
    pings = discord.AllowedMentions(
        everyone=False, roles=False, users=[discord.Object(user_id) for user_id in winners]
    )
    if channel is not None:
        try:
            await channel.send(view=news, allowed_mentions=pings)
        except discord.HTTPException as error:
            log.warning("Could not post who won the giveaway %s: %s", row["giveaway_id"], error)
    background.later(_tell(bot, guild, row, winners), "the winners of a giveaway")


async def _tell(bot: Any, guild: Any, row: Any, winners: list[int]) -> None:
    support = support_channel(bot.database, guild)
    for member in filter(None, map(guild.get_member, winners)):
        news = kit.Card(
            f"### 🎉 You won: {kit.escape(row['reward_type'])}",
            f"In the giveaway on {kit.escape(guild.name)}.",
            claim_words(bot.database, guild.id),
            kit.row(
                kit.link("Open a ticket", support.jump_url, "🎫") if support else None,
                kit.link("The giveaway", _link(row)),
            ),
            colour=SUCCESS,
        )
        try:
            await member.send(view=news)
        except discord.HTTPException:
            log.info("A winner of the giveaway %s takes no private messages", row["giveaway_id"])


async def draw_again(bot: Any, guild: Any, giveaway_id: str) -> None:
    """Changes the card in the channel to how the giveaway stands now."""
    row = bot.database.giveaway_for_guild(guild.id, giveaway_id)
    channel = guild.get_channel(row["channel_id"]) if row and row["message_id"] else None
    if channel is None:
        return
    fresh = card(bot, row)
    try:
        message = await posting.publish_again(channel, fresh, row["message_id"])
    except discord.HTTPException as error:
        log.warning("Could not draw the giveaway %s again: %s", giveaway_id, error)
        return
    if message is not None:
        bot.database.change_giveaway(giveaway_id, message_id=message.id, look=fresh.fingerprint())


async def refresh(bot: Any) -> None:
    """Draws the running giveaways again that should look different by now."""
    for row in bot.database.open_giveaways_all():
        guild = bot.get_guild(row["guild_id"])
        if guild is not None and card(bot, row).fingerprint() != row["look"]:
            await draw_again(bot, guild, row["giveaway_id"])


def listeners(bot: Any) -> list[kit.Card]:
    """The buttons that have to work after a restart."""
    return [
        kit.Card(kit.row(enter_button(bot, row["giveaway_id"])), timeout=None)
        for row in bot.database.open_giveaways_all()
    ]


# ---------------------------------------------------------------- the staff side


class Giveaways(Panel):
    """Every giveaway, starting one, and what can be done with it."""

    def __init__(self, bot: Any, guild: Any) -> None:
        self.bot, self.guild = bot, guild
        self.sort, self.picked, self.plan = "running", "", Plan()
        super().__init__()

    def _open(self, giveaway_id: str) -> Any:
        async def pressed(interaction: Any) -> None:
            self.picked = giveaway_id
            await self.show(interaction, self.look)

        return pressed

    def _row(self) -> Any:
        row = self.bot.database.giveaway_for_guild(self.guild.id, self.picked)
        if row is None:
            raise Refused("This giveaway is gone", "Somebody took it down.")
        return row

    # ---------------------------------------------------------------- the list

    def _line(self, row: Any) -> str:
        where = f"in <#{row['channel_id']}>"
        if row["status"] == "open":
            winners = kit.plural(row["winner_count"], "winner")
            return f"{_entries(self.bot, row)}, {winners}, ends {kit.when(ends(row))} {where}"
        if row["status"] == "cancelled":
            return f"Called off {kit.when(ends(row))}, {where}"
        winners = winners_of(row)
        return (
            f"{f'{_people(winners[:5])} won' if winners else 'Nobody entered'}, {kit.when(ends(row))} {where}"
        )

    def home(self) -> kit.Card:
        rows = self.bot.database.giveaways_of(self.guild.id)
        running = sorted((row for row in rows if row["status"] == "open"), key=lambda row: row["ends_at"])
        over = [row for row in rows if row["status"] != "open"]
        here, turning = self.paged(running if self.sort == "running" else over, SHOWN)
        return self.card(
            "## 🎁 Giveaways",
            f"**{kit.plural(len(running), 'giveaway')}** running."
            if running
            else "No giveaway is running right now.",
            [
                kit.divider(),
                *(
                    kit.setting(
                        kit.escape(kit.clip(row["reward_type"], 80)),
                        self._line(row),
                        kit.button("Open", self._open(row["giveaway_id"])),
                    )
                    for row in here
                ),
                *turning,
            ]
            if here
            else None,
            self.tabs("sort", running="Running", ended="Ended") if over else None,
            kit.divider(),
            kit.row(
                kit.button("Start one", self.start_form, style="blue", emoji="🎉"),
                kit.button("Settings", self.go(self.settings), emoji="⚙️"),
            ),
            banner="giveaway",
        )

    def which(self) -> kit.Card:
        """Which one ends now; with only one running that is its own page."""
        running = [row for row in self.bot.database.giveaways_of(self.guild.id) if row["status"] == "open"]
        if len(running) < 2:
            self.picked = running[0]["giveaway_id"] if running else ""
            self.page = self.look if running else self.home
            return self.page()

        async def picked(interaction: Any, values: list[str]) -> None:
            await self._open(values[0])(interaction)

        return self.card(
            "## 🎁 Which one ends now?",
            "You can draw the winners on its page, or call it off.",
            kit.menu(
                "Pick a giveaway",
                [(row["reward_type"], row["giveaway_id"], _entries(self.bot, row), "🎁") for row in running],
                picked,
            ),
            self.back(),
        )

    # ---------------------------------------------------------------- starting one

    async def start_form(self, interaction: Any) -> None:
        plan = self.plan

        async def sent(answer: Any, given: dict[str, Any]) -> None:
            channel, role = given["channel"], given["role"]
            self.plan = Plan(
                given["prize"],
                int(given["hours"]),
                int(given["winners"]),
                channel[0].id if channel else None,
                role[0] if role else None,
            )
            await self.show(answer, self.last_look)

        await interaction.response.send_modal(
            kit.Form(
                "Start a giveaway",
                sent,
                prize=kit.field("What can they win?", "VIP for a month", value=plan.prize, most=200),
                hours=kit.choice(
                    "How long can people enter?",
                    [(name, hours, "", None, hours == plan.hours) for hours, name in HOURS.items()],
                ),
                winners=kit.choice(
                    "How many winners?",
                    [(kit.plural(n, "winner"), n, "", None, n == plan.winners) for n in WINNERS],
                ),
                channel=kit.pick(
                    "Channel",
                    kit.pick_channel("Where it goes", now=[plan.channel_id] if plan.channel_id else ()),
                ),
                role=kit.pick(
                    "Ping a role",
                    kit.pick_role("Nobody", now=[plan.role.id] if plan.role else ()),
                    needed=False,
                    about="Optional. They hear that it started.",
                ),
            )
        )

    def last_look(self) -> kit.Card:
        plan = self.plan

        async def start(interaction: Any) -> str:
            await publish(self.bot, self.guild, interaction.user, plan)
            self.plan = Plan()
            return kit.done("It's running", f"in <#{plan.channel_id}>")

        return self.card(
            "## 🎁 Ready to start?",
            f"**Prize:** {kit.escape(plan.prize)}\n"
            f"**Winners:** {plan.winners}\n"
            f"**Runs for:** {HOURS[plan.hours]}\n"
            f"**Goes to:** <#{plan.channel_id}>\n"
            f"**Pings:** {f'<@&{plan.role.id}>' if plan.role else 'nobody'}",
            kit.divider(),
            kit.row(
                kit.button("Start it", self.do(start, self.home), style="blue", emoji="🎉"),
                kit.button("Change it", self.start_form, emoji="✏️"),
                self.back_button(),
            ),
        )

    # ---------------------------------------------------------------- one giveaway

    def look(self) -> kit.Card:
        row = self._row()
        heading, back = f"## 🎁 {kit.escape(row['reward_type'])}", self.back_button()
        there = kit.link("Go to it", _link(row))
        by = f"**Started by:** <@{row['creator_id']}> in <#{row['channel_id']}>"
        if row["status"] == "open":
            return self.card(
                heading,
                f"**Entries:** {self.bot.database.giveaway_entry_count(self.picked) or 'none yet'}\n"
                f"**Winners:** {row['winner_count']}\n"
                f"**Ends:** {kit.when(ends(row))}, {kit.when(ends(row), 'f')}\n{by}",
                kit.divider(),
                kit.row(
                    kit.button(
                        "Draw now",
                        self.sure(
                            "Draw the winners now?",
                            f"{_entries(self.bot, row)} so far. It ends for everyone and can't be undone.",
                            "Draw now",
                            self._draw,
                        ),
                        style="blue",
                        emoji="🎉",
                    ),
                    kit.button("Change", self.ask(self._change_form), emoji="✏️"),
                    kit.button(
                        "Call it off",
                        self.sure(
                            "Call this giveaway off?",
                            "Nobody wins, and people can't enter any more. This can't be undone.",
                            "Call it off",
                            self._call_off,
                        ),
                        style="red",
                    ),
                ),
                kit.row(back, there),
            )
        winners = winners_of(row)
        return self.card(
            heading,
            f"**{'Winner' if len(winners) == 1 else 'Winners'}:** {_people(winners)}"
            if winners
            else "Nobody entered this one."
            if row["status"] == "ended"
            else "It was called off.",
            f"**Ended:** {kit.when(ends(row))}, {_entries(self.bot, row)}\n{by}",
            [
                kit.divider(),
                "Somebody doesn't turn up? Pick them, and another winner is drawn.",
                kit.menu(
                    "Draw another winner in place of…",
                    [(self._name(user_id), user_id, "", "👤") for user_id in winners],
                    self.do(self._draw_another),
                ),
            ]
            if winners
            else None,
            kit.divider(),
            kit.row(back, there),
        )

    def _name(self, user_id: int) -> str:
        member = self.guild.get_member(user_id)
        return member.display_name if member else f"Somebody who left ({user_id})"

    async def _draw(self, interaction: Any) -> str:
        winners = await finish(self.bot, self.guild, self.picked, by=interaction.user.id)
        if winners is None:
            raise Refused("It was over already", "Somebody was faster.", kind="info")
        return kit.done("It's over", f"{_people(winners)} won." if winners else "Nobody entered.")

    async def _call_off(self, interaction: Any) -> str:
        if not self.bot.database.cancel_giveaway(
            self.guild.id, self.picked, interaction.user.id, utcnow().isoformat()
        ):
            raise Refused("It was over already", "Somebody was faster.", kind="info")
        await draw_again(self.bot, self.guild, self.picked)
        return kit.done("Called off", "Nobody won.")

    async def _draw_another(self, interaction: Any, values: list[str]) -> str:
        gone = int(values[0])
        fresh = self.bot.database.draw_another(
            self.guild.id, self.picked, gone, interaction.user.id, utcnow().isoformat()
        )
        if fresh is None:
            raise Refused("Nobody is left to draw", "Everyone who entered has won or was drawn before.")
        await draw_again(self.bot, self.guild, self.picked)
        await _congratulate(self.bot, self.guild, self._row(), [fresh])
        return kit.done("Drawn again", f"<@{fresh}> takes the place of <@{gone}>.")

    def _change_form(self) -> kit.Form:
        row = self._row()

        async def save(interaction: Any, given: dict[str, Any]) -> str:
            changes = {"reward_type": given["prize"], "winner_count": int(given["winners"])}
            if given["hours"] != "stay":
                changes["ends_at"] = (utcnow() + timedelta(hours=int(given["hours"]))).isoformat()
            if self._row()["status"] != "open":
                raise Refused("This giveaway is over", "It can't be changed any more.")
            self.bot.database.change_giveaway(self.picked, **changes)
            self.bot.database.audit(
                self.guild.id,
                None,
                interaction.user.id,
                "giveaway_changed",
                json.dumps({"giveaway_id": self.picked, **changes}),
            )
            background.later(draw_again(self.bot, self.guild, self.picked), "a changed giveaway")
            return kit.done("Changed")

        now = row["winner_count"]
        return kit.Form(
            "Change the giveaway",
            self.do(save),
            prize=kit.field("What can they win?", value=row["reward_type"], most=200),
            winners=kit.choice(
                "How many winners?",
                [(kit.plural(n, "winner"), n, "", None, n == now) for n in sorted({*WINNERS, now})],
            ),
            hours=kit.choice(
                "How long can people enter?",
                [
                    ("As it is now", "stay", "", None, True),
                    *((f"{name} from now", hours) for hours, name in HOURS.items()),
                ],
            ),
        )

    # ---------------------------------------------------------------- settings

    def settings(self) -> kit.Card:
        now = claim_words(self.bot.database, self.guild.id)

        async def save(_interaction: Any, given: dict[str, Any]) -> str:
            posted.save(self.bot.database, self.guild.id, "giveaway", settings={"claim": given["claim"]})
            return kit.done("Saved")

        def form() -> kit.Form:
            return kit.Form(
                "What winners read",
                self.do(save),
                claim=kit.field(
                    "What winners read",
                    CLAIM,
                    value=now,
                    long=True,
                    most=500,
                    needed=False,
                    about="In the private message they get. Leave it empty for the usual words.",
                ),
            )

        return self.card(
            "## ⚙️ Giveaways: settings",
            kit.setting("What winners read", kit.quote(now), kit.button("Change", self.ask(form), emoji="✏️")),
            "Every winner gets this in a private message, with a button to your support channel.",
            kit.divider(),
            self.back(),
        )
