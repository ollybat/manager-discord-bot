"""One page per member behind /modlog, /warn, /timeout, /untimeout, /kick, /ban and /unban: who they are, what staff did
to them before, and doing it."""

from __future__ import annotations

import logging
from collections import Counter
from datetime import timedelta
from typing import Any

import discord

from spinback.commands.errors import permission_names
from spinback.core import rce
from spinback.core.utils import staff_member, utcnow
from spinback.staff import records
from spinback.staff.records import ACTIONS
from spinback.ui import kit
from spinback.ui.kit import Refused
from spinback.ui.panel import Panel

log = logging.getLogger(__name__)

LENGTHS = (1, 5, 10, 30, 60, 180, 360, 720, 1440, 2880, 4320, 10080, 20160, 40320)
"""Minutes a time-out can last; Discord takes up to 28 days."""
FORGET = {0: "Keep them", 3600: "The last hour", 86400: "The last day", 604800: "The last 7 days"}
QUESTIONS = {
    "": "Who do you want to look up?",
    "warn": "Who gets the warning?",
    "timeout": "Who do you want to time out?",
    "kick": "Who do you want to kick?",
    "ban": "Who do you want to ban?",
}


class MemberPages(Panel):
    """`wants` is what the command was for: its button is the blue one."""

    def __init__(self, bot: Any, guild: Any, staff: Any, wants: str = "", who: Any = None) -> None:
        self.bot, self.guild, self.staff, self.wants = bot, guild, staff, wants
        self.who = who
        self.gone = False  # kicked or banned from this panel
        self.entries: list[Any] | None = None
        self.looks_for = ""
        super().__init__()

    # ---------------------------------------------------------------- picking somebody

    def home(self) -> kit.Card:
        return self.card(
            "## 🛡️ Moderation",
            f"**{QUESTIONS.get(self.wants, QUESTIONS[''])}**\nYou see who they are and their records first.",
            kit.pick_member("Pick somebody", self._picked),
            kit.row(
                kit.button("Bans", self.go(self.bans), emoji="🔨"),
                kit.button("Timed out now", self.go(self.timed_out), emoji="⏳"),
            ),
            banner="moderation",
        )

    async def _picked(self, interaction: Any, picked: list[Any]) -> None:
        await self._open(interaction, picked[0])

    async def _open(self, interaction: Any, who: Any) -> None:
        self.who, self.gone, self.number = self.guild.get_member(who.id) or who, False, 0
        await self.show(interaction, self.member)

    def timed_out(self) -> kit.Card:
        now = utcnow()
        them = [m for m in self.guild.members if m.timed_out_until and m.timed_out_until > now]
        them.sort(key=lambda member: member.timed_out_until)
        shown, turning = self.paged(them, 15)

        async def picked(interaction: Any, values: list[str]) -> None:
            who = self.guild.get_member(int(values[0]))
            if who is None:
                raise Refused("They left the server", kind="info")
            await self._open(interaction, who)

        return self.card(
            "## ⏳ Timed out now",
            "\n".join(f"- {m.mention} until {kit.when(m.timed_out_until)}" for m in shown)
            or "Nobody is timed out.",
            kit.menu("Open somebody", [(m.display_name, m.id, f"@{m.name}") for m in shown], picked),
            turning,
            self.back(),
        )

    # ---------------------------------------------------------------- one member

    async def member(self) -> kit.Card:
        who, guild = self.who, self.guild
        here = isinstance(who, discord.Member) and not self.gone
        banned = None if here else await self._ban_of(who)
        rows = self.bot.database.member_history(guild.id, who.id, 25)
        player = await rce.soon(self.bot.rce, guild.id, who.id) if self.bot.rce.configured else None
        out = here and who.timed_out_until and who.timed_out_until > utcnow()
        open_ticket = self.bot.database.open_ticket_for_owner(guild.id, who.id)
        facts = [f"<@{who.id}>, {kit.code(who.id)}"]
        if banned:
            facts.append(
                "🔨 **Banned**" + (f": {kit.escape(kit.clip(banned.reason, 150))}" if banned.reason else "")
            )
        elif not here:
            facts.append("⚫ Not on this server")
        elif out:
            facts.append(f"⏳ **Timed out** until {kit.when(who.timed_out_until, 'f')}")
        more = (
            [f"**Discord account:** made {kit.when(who.created_at)}"]
            if getattr(who, "created_at", None)
            else []
        )
        if here:
            if who.joined_at:
                more.append(f"**Joined:** {kit.when(who.joined_at)}")
            roles = [role.mention for role in reversed(who.roles) if not role.is_default()]
            more.append(
                f"**Roles:** {', '.join(roles[:12]) or 'none'}" + (" and more" if len(roles) > 12 else "")
            )
        if player is not None and player.linked:
            clan = f", {kit.escape(player.clan_name)}" if player.clan_name else ""
            more.append(f"**Gamer tag:** {kit.escape(player.gamer_tag)}{clan}")
        if open_ticket:
            more.append(f"**Open ticket:** <#{open_ticket['channel_id']}>")
        more.append(f"**Records:** {records.totals(rows)}")
        keys = (
            ("warn", "untimeout" if out else "timeout", "kick", "ban")
            if here
            else ("unban",)
            if banned
            else ("ban",)
        )
        no = {key: records.why_not(guild, self.staff, who, key) for key in keys}
        said = next((why for key, why in no.items() if why and (key == self.wants or not self.wants)), None)
        said = said or next((why for why in no.values() if why), None)
        return self.card(
            f"## {kit.escape(getattr(who, 'display_name', None) or who.name)}",
            self._face("\n".join(facts)),
            "\n".join(more),
            [kit.divider(), "\n".join(records.line(row) for row in rows[:3])] if rows else None,
            kit.divider(),
            f"⚠️ **{said.title}.** {said.more}" if said else None,
            kit.row(*(self._button(key, bool(no[key])) for key in keys)),
            kit.row(
                kit.button(f"All {len(rows)} records", self.go(self.history), emoji="📋")
                if len(rows) > 3
                else None,
                kit.button("Somebody else", self.go(self.home), emoji="🔎"),
                self.way_out(),
            ),
        )

    def _face(self, words: str) -> Any:
        picture = getattr(getattr(self.who, "display_avatar", None), "url", None)
        return kit.section(words, picture) if picture else kit.text(words)

    async def _ban_of(self, who: Any) -> Any:
        try:
            return await self.guild.fetch_ban(who)
        except discord.HTTPException:
            return None

    def _button(self, key: str, off: bool) -> kit.Button:
        action = ACTIONS[key]
        style = (
            "red"
            if key == "ban"
            else "blue"
            if key == self.wants or key in {"unban", "untimeout"}
            else "grey"
        )
        return kit.button(
            action.label, self.ask(lambda: self._form(key)), style=style, emoji=action.icon, off=off
        )

    def _form(self, key: str) -> kit.Form:
        boxes = {
            "why": kit.field(
                "What did they do?",
                "For example: spamming in chat after a warning",
                long=True,
                most=400,
                about="They read this too when you tell them.",
            )
        }
        if key == "timeout":
            boxes["long"] = kit.choice("How long?", [(kit.lasting(m), m, "", None, m == 60) for m in LENGTHS])
        if key == "ban":
            boxes["forget"] = kit.choice(
                "Delete their messages?",
                [(words, value, "", None, not value) for value, words in FORGET.items()],
            )
        if key != "unban":
            boxes["tell"] = kit.choice(
                "Tell them in a private message?", [("Yes", "yes", "", None, True), ("No", "no")]
            )

        async def sent(interaction: Any, given: dict[str, Any]) -> str:
            said = await records.carry_out(
                self.bot,
                self.guild,
                interaction.user,
                self.who,
                key,
                given["why"],
                minutes=int(given.get("long") or 60) if key == "timeout" else 0,
                tell=given.get("tell") != "no",
                forget=int(given.get("forget") or 0),
            )
            self.gone = self.gone or key in {"kick", "ban"}
            self.entries = None
            return said

        return kit.Form(f"{ACTIONS[key].label}: {self.who.name}", self.do(sent, self.member), **boxes)

    def history(self) -> kit.Card:
        rows = self.bot.database.member_history(self.guild.id, self.who.id, 25)
        shown, turning = self.paged(rows, 8)
        return self.card(
            f"## 📋 Records of {kit.escape(getattr(self.who, 'display_name', None) or self.who.name)}",
            f"**In all:** {records.totals(rows)}",
            "\n".join(records.line(row) for row in shown),
            turning,
            self.back(self.member),
        )

    # ---------------------------------------------------------------- the bans

    async def bans(self) -> kit.Card:
        if self.entries is None:
            try:
                self.entries = [entry async for entry in self.guild.bans(limit=2000)]
            except discord.Forbidden:
                raise Refused(
                    "I can't read the bans", f"Give my role {permission_names(['ban_members'])}."
                ) from None
            except discord.HTTPException:
                raise Refused("Discord didn't answer", "Try again in a moment.") from None
        wanted = self.looks_for.lower()
        found = [e for e in self.entries if wanted in e.user.name.lower() or wanted == str(e.user.id)]
        shown, turning = self.paged(found, 10)

        async def picked(interaction: Any, values: list[str]) -> None:
            entry = next(e for e in self.entries or [] if str(e.user.id) == values[0])
            await self._open(interaction, entry.user)

        def why(entry: Any) -> str:
            return f": {kit.escape(kit.clip(entry.reason, 100))}" if entry.reason else ""

        count = len(self.entries)
        if not count:
            said = "Nobody is banned."
        else:
            said = "1 person is banned." if count == 1 else f"{count:,} people are banned."
        if wanted:
            said += f" {kit.plural(len(found), 'match', 'matches')} for {kit.code(self.looks_for)}."
        return self.card(
            "## 🔨 Bans",
            said,
            "\n".join(f"- **{kit.escape(entry.user.name)}**{why(entry)}" for entry in shown) or None,
            kit.menu("Who may come back?", [(e.user.name, e.user.id, e.reason or "") for e in shown], picked),
            turning,
            kit.row(
                kit.button("Search", self.ask(self._search), emoji="🔎") if count else None,
                kit.button("Show all", self.do(self._all)) if wanted else None,
                self.back_button(),
            ),
        )

    async def _all(self, _interaction: Any) -> str:
        self.looks_for, self.number = "", 0
        return ""

    def _search(self) -> kit.Form:
        async def sent(_interaction: Any, given: dict[str, Any]) -> str:
            self.looks_for, self.number = given["name"], 0
            return ""

        return kit.Form(
            "Search the bans",
            self.do(sent),
            name=kit.field("Name or user ID", "For example: raider29", value=self.looks_for),
        )


class Activity(Panel):
    """/modstats: what staff did lately, and who did most of it."""

    def __init__(self, bot: Any, guild: Any) -> None:
        self.bot, self.guild, self.days = bot, guild, "7"
        super().__init__()

    def home(self) -> kit.Card:
        since = (utcnow() - timedelta(days=int(self.days))).isoformat()
        rows = self.bot.database.moderation_activity(self.guild.id, since)
        kinds = Counter(row["action"] for row in rows)
        people = Counter(row["actor_id"] for row in rows if row["actor_id"])
        return self.card(
            "## 🛡️ What staff did",
            self._tabs(),
            f"**{kit.plural(len(rows), 'thing')}** in the last {self.days} days"
            if rows
            else f"Nothing in the last {self.days} days. A quiet server!",
            [
                "\n".join(
                    f"{ACTIONS[key].icon} **{ACTIONS[key].name}:** {kinds[key]}"
                    for key in ACTIONS
                    if kinds[key]
                ),
                kit.divider(),
                "**Who did the most**\n"
                + "\n".join(f"- <@{who}>: {count}" for who, count in people.most_common(5)),
                kit.divider(),
                "**The newest**\n" + "\n".join(records.line(row, named=True) for row in rows[:5]),
            ]
            if rows
            else None,
            banner="moderation",
        )

    def _tabs(self) -> Any:
        return self.tabs("days", **{"7": "7 days", "30": "30 days", "90": "90 days"})


def for_staff(bot: Any, member: Any) -> None:
    if not staff_member(member, bot.database):
        raise Refused("Only for staff")
