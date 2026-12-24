"""Looking after one channel: clearing it (/purge and !clear) and its slowmode (/slowmode)."""

from __future__ import annotations

import logging
import time
from typing import Any

import discord

from spinback.commands.errors import permission_names
from spinback.ui import kit
from spinback.ui.kit import Refused
from spinback.ui.panel import Panel

log = logging.getLogger(__name__)

BATCH = 100
SECONDS = 20.0
"""How long one clear may take. Discord deletes messages older than 14 days one at a time."""
LOOKED_AT = 1000
"""How far back it looks for the messages of one person."""
AMOUNTS = (5, 10, 25, 50, 100, 250, 500, 1000)
STEPS = (0, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200, 21600)
"""Discord's own steps of slowmode, in seconds."""


async def clear(
    channel: Any, *, count: int | None, reason: str, seconds: float = SECONDS, only: int | None = None
) -> tuple[int, bool]:
    """Deletes the newest messages, `count` of them or all. `only` leaves everybody else's alone. Gives back how many
    went, and whether it stopped because its time was up."""
    if only is not None:
        left = LOOKED_AT if count is None else count

        def theirs(message: Any) -> bool:
            nonlocal left
            if left <= 0 or message.author.id != only:
                return False
            left -= 1
            return True

        return len(await channel.purge(limit=LOOKED_AT, check=theirs, reason=reason)), False
    deleted, deadline = 0, time.monotonic() + seconds
    while True:
        want = BATCH if count is None else min(BATCH, count - deleted)
        if want <= 0:
            return deleted, False
        batch = await channel.purge(limit=want, reason=reason)
        deleted += len(batch)
        if len(batch) < want:
            return deleted, False
        if time.monotonic() >= deadline:
            return deleted, True


async def clear_and_tell(
    database: Any, channel: Any, actor: Any, count: int | None, *, only: int | None = None, why: str = ""
) -> str:
    """Clears the channel, writes it down and gives back the line about it."""
    try:
        reason = kit.clip(f"{why or 'Cleared'} (by {actor.name})", 500)
        deleted, stopped = await clear(channel, count=count, reason=reason, only=only)
    except discord.Forbidden:
        needs = permission_names(["manage_messages", "read_message_history"])
        raise Refused("I may not delete here", f"Give me {needs} in this channel.") from None
    except discord.HTTPException as error:
        log.warning("Clearing channel %s failed: %s", channel.id, error)
        raise Refused("Discord didn't take that", "Try again in a moment, or with fewer messages.") from None
    much = "everything" if count is None else f"limit={count}"
    who = f"from={only}; " if only else ""
    database.audit(
        channel.guild.id,
        None,
        actor.id,
        "purge",
        f"channel={channel.id}; deleted={deleted}; {much}; {who}{kit.escape(why)[:300]}",
    )
    if stopped:
        return kit.problem(
            f"{kit.plural(deleted, 'message')} deleted, and there are more",
            "Old messages go one at a time. Do it again to go on.",
        )
    if not deleted:
        return kit.done("Nothing to delete")
    return kit.done(f"{kit.plural(deleted, 'message')} deleted")


class ClearPages(Panel):
    """/purge: how many, from whom, and a question before anything goes."""

    def __init__(self, bot: Any, guild: Any, channel: Any) -> None:
        self.bot, self.guild, self.channel = bot, guild, channel
        self.only: Any = None
        super().__init__()

    def home(self) -> kit.Card:
        amounts = [(f"The newest {n:,}" if n < 1000 else "The newest 1,000", n) for n in AMOUNTS]

        async def person(interaction: Any, picked: list[Any]) -> None:
            self.only = picked[0]
            await self.show(interaction)

        async def everybody(interaction: Any) -> None:
            self.only = None
            await self.show(interaction)

        async def amount(interaction: Any, picked: list[str]) -> None:
            count = None if picked[0] == "all" else int(picked[0])
            await self._sure(count)(interaction)

        whose = f"Only from <@{self.only.id}>" if self.only else "Everybody's"
        return self.card(
            "## 🧹 Clear messages",
            f"**Where:** <#{self.channel.id}>\n**Whose:** {whose}",
            kit.pick_member("Only from one person", person),
            kit.menu("How many?", [*amounts, ("Everything", "all")], amount),
            kit.row(kit.button("Everybody's again", everybody)) if self.only else None,
        )

    def _sure(self, count: int | None) -> Any:
        async def work(interaction: Any) -> str:
            only = self.only.id if self.only else None
            return await clear_and_tell(self.bot.database, self.channel, interaction.user, count, only=only)

        whose = f" of <@{self.only.id}>" if self.only else ""
        what = (
            f"Every message{whose}" if count is None else f"The newest {kit.plural(count, 'message')}{whose}"
        )

        async def run(interaction: Any) -> None:
            await self.do(work, self.home, busy="Deleting")(interaction)

        async def asked(interaction: Any) -> None:
            def page() -> kit.Card:
                return self.card(
                    "### Delete them?",
                    f"{what} in <#{self.channel.id}>. They can't come back.",
                    kit.row(kit.button("Delete them", run, style="red", emoji="🗑️"), self.back_button()),
                )

            await self.show(interaction, page)

        return asked


def pace(seconds: int) -> str:
    if not seconds:
        return "off"
    if seconds < 60:
        return f"one message every {seconds} seconds"
    return f"one message every {'minute' if seconds == 60 else kit.lasting(seconds / 60)}"


class SlowPages(Panel):
    """/slowmode: how often somebody can write in a channel."""

    def __init__(self, bot: Any, guild: Any, channel: Any) -> None:
        self.bot, self.guild, self.channel = bot, guild, channel
        super().__init__()

    def home(self) -> kit.Card:
        now = int(getattr(self.channel, "slowmode_delay", 0) or 0)

        async def other(interaction: Any, picked: list[Any]) -> None:
            self.channel = self.guild.get_channel(picked[0].id) or self.channel
            await self.show(interaction)

        return self.card(
            "## ⏱️ Slowmode",
            f"**Channel:** <#{self.channel.id}>\n**Now:** {pace(now)}",
            kit.pick_channel("Another channel", other, now=[self.channel.id]),
            kit.menu(
                "How often can somebody write?",
                [(pace(step).capitalize(), step, "", None, step == now) for step in STEPS],
                self.do(self._set),
            ),
            "-# Staff who can manage messages don't have to wait.",
        )

    async def _set(self, interaction: Any, picked: list[str]) -> str:
        seconds = int(picked[0])
        try:
            await self.channel.edit(slowmode_delay=seconds, reason=f"Slowmode (by {interaction.user.name})")
        except discord.HTTPException:
            needs = permission_names(["manage_channels"])
            raise Refused("I can't change that channel", f"Give me {needs} there.") from None
        self.bot.database.audit(
            self.guild.id,
            None,
            interaction.user.id,
            "slowmode",
            f"seconds={seconds}; channel={self.channel.id}",
        )
        return kit.done("Saved")
