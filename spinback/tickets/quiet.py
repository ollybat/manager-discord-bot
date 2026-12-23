"""Tickets nobody writes in any more. The player is asked whether they still need help, and a day later it closes.

They are asked in private, or in the ticket when they don't take private messages. Somebody who left the server isn't
asked at all.
"""

from __future__ import annotations

import json
import logging
from datetime import timedelta
from typing import Any

import discord

from spinback.core.utils import active_ticket_owner, inactivity_custom_id, utcnow
from spinback.staff.stats import parse_time
from spinback.tickets import cards
from spinback.ui import kit
from spinback.ui.kit import Refused

log = logging.getLogger(__name__)

TO_ANSWER = timedelta(hours=24)
GAVE_UP = "Closed because nobody wrote in it any more"


async def check(service: Any, channel: Any, row: Any, *, hours: float) -> None:
    """Looks after one ticket: asks, closes, or leaves it alone."""
    if cards.quiet(row["last_activity_at"], hours, bool(row["owner_left"])) != "🔴":
        return
    closes = parse_time(row["auto_close_at"])
    if closes is not None:
        if closes <= utcnow():
            await service.close(channel, channel.guild.me, GAVE_UP)
        return
    if row["owner_left"]:
        _note(service, row, "inactivity_owner_left", auto_close_reason="owner_left")
        return
    player = channel.guild.get_member(row["owner_id"])
    if player is None:
        try:
            player = await channel.guild.fetch_member(row["owner_id"])
        except discord.NotFound:
            _note(service, row, "inactivity_owner_missing", owner_left=1, auto_close_reason="owner_left")
            return
        except discord.HTTPException as error:
            log.warning("Could not look up the player of ticket %s: %s", row["ticket_id"], error)
            return
    if await _ask(service, channel, row, player):
        _note(service, row, "inactivity_notice")


def _note(service: Any, row: Any, what: str, **changes: Any) -> None:
    now = utcnow()
    service.db.update_ticket(
        row["ticket_id"],
        inactivity_notice_at=now.isoformat(),
        auto_close_at=(now + TO_ANSWER).isoformat(),
        **changes,
    )
    service.db.audit(row["guild_id"], row["ticket_id"], 0, what, json.dumps({"auto_close_hours": 24}))


async def _ask(service: Any, channel: Any, row: Any, player: Any) -> bool:
    silent = kit.lasting((utcnow() - parse_time(row["last_activity_at"])).total_seconds() / 60)
    closes = utcnow() + TO_ANSWER

    def question(mention: str = "") -> kit.Card:
        choices = buttons(service, row["ticket_id"])
        if not mention:
            choices.append(cards.open_ticket(channel.jump_url))
        return cards.still_there_card(row, silent, closes, choices, mention=mention)

    try:
        await player.send(view=question())
        return True
    except discord.DiscordException:
        log.info("Asking the player of ticket %s in the ticket itself", row["ticket_id"])
    try:
        await channel.send(
            view=question(player.mention),
            allowed_mentions=discord.AllowedMentions(everyone=False, users=[player]),
        )
        return True
    except discord.DiscordException as error:
        log.warning("Could not ask the player of ticket %s: %s", row["ticket_id"], error)
        return False


# ---------------------------------------------------------------- the answers


def _gone() -> Refused:
    return Refused("Too late", "This question no longer needs an answer.", kind="info")


def buttons(service: Any, ticket_id: str) -> list[kit.Button]:
    """The three answers. They work for as long as the ticket is open, also after a restart."""

    async def about(interaction: discord.Interaction) -> tuple[Any, Any]:
        """The ticket and its channel, for the player only."""
        row = service.db.ticket(ticket_id)
        if not active_ticket_owner(row, interaction.user.id):
            raise _gone()
        guild = interaction.client.get_guild(row["guild_id"])
        channel = await service.resolve_ticket_channel(guild, row["channel_id"]) if guild else None
        if not isinstance(channel, discord.TextChannel):
            raise _gone()
        return row, channel

    async def keep(interaction: discord.Interaction) -> None:
        row, channel = await about(interaction)
        if not service.db.keep_ticket_open(ticket_id):
            raise _gone()
        service.db.audit(row["guild_id"], ticket_id, interaction.user.id, "inactivity_kept_open")
        await kit.redraw(
            interaction, _answered("Your ticket stays open", "Staff know you still need them.", channel)
        )
        await service.notify_staff(channel.guild, channel, ticket_id, "The player still needs help")
        await service.refresh_status(channel)

    async def staff(interaction: discord.Interaction) -> None:
        row, channel = await about(interaction)
        service.db.keep_ticket_open(ticket_id)
        service.db.set_claim(ticket_id, None)
        service.db.audit(row["guild_id"], ticket_id, interaction.user.id, "staff_requested")
        await kit.redraw(
            interaction, _answered("Staff were called", "Somebody else will look at your ticket.", channel)
        )
        await service.notify_staff(channel.guild, channel, ticket_id, "The player asks for a person")
        await service.refresh_status(channel)

    async def close(interaction: discord.Interaction) -> None:
        _row, channel = await about(interaction)
        await kit.redraw(
            interaction, kit.notice("ok", "Closing your ticket", "You get your copy of the chat in a moment.")
        )
        await service.close(channel, interaction.user, "The player didn't need it any more")

    return [
        kit.button(label, press, style=style, emoji=emoji, id=inactivity_custom_id(name, ticket_id))
        for label, press, style, emoji, name in (
            ("Keep it open", keep, "green", "🔓", "keep"),
            ("Get staff", staff, "blue", "📣", "staff"),
            ("Close it", close, "grey", "🔒", "close"),
        )
    ]


def _answered(title: str, words: str, channel: Any) -> kit.Card:
    return kit.notice("ok", title, words, kit.row(cards.open_ticket(channel.jump_url)))
