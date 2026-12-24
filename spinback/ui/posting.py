"""Putting up a card that stays in a channel: one message, changed where it is, that moves when staff pick another
channel."""

from __future__ import annotations

import logging
from typing import Any

import discord

from spinback.ui import kit
from spinback.ui.kit import Refused

log = logging.getLogger(__name__)

Place = tuple[int | None, int | None]
"""The channel and the message something is in."""


async def publish(channel: Any, card: kit.Card, message_id: int | None = None) -> Any:
    """Change the message that is there already, or post a new one. Gives back the message it is in."""
    message = await publish_again(channel, card, message_id) if message_id else None
    return message or await channel.send(view=card, allowed_mentions=discord.AllowedMentions.none())


async def publish_again(channel: Any, card: kit.Card, message_id: int) -> Any:
    """Change a message that is there already. Gives back the message it is in, or None when somebody deleted it."""
    nobody = discord.AllowedMentions.none()
    try:
        message = await channel.fetch_message(message_id)
    except discord.NotFound:
        return None
    try:
        return await message.edit(
            content=None, embed=None, attachments=[], view=card, allowed_mentions=nobody
        )
    except discord.HTTPException as error:
        if error.status != 400:
            raise
    # Discord would not turn the old message into a card: a new one takes its place.
    log.info("Replacing the old message %s with a new one", message_id)
    fresh = await channel.send(view=card, allowed_mentions=nobody)
    await remove(channel, message_id)
    return fresh


async def remove(channel: Any, message_id: int | None) -> None:
    """Deletes a message the bot posted, if it's still there."""
    if channel is None or not message_id:
        return
    try:
        await channel.get_partial_message(message_id).delete()
    except discord.HTTPException:
        log.info("The message %s could not be deleted", message_id)


async def place(guild: Any, channel: Any, card: kit.Card, was: Place, what: str) -> Any:
    """Puts the card up in this channel, or changes it when it is there already. One in another channel goes away.
    `was` is where it is now; `what` names it when Discord doesn't take it, for example "the support panel"."""
    before, message_id = was
    here = bool(message_id) and before == channel.id
    try:
        message = await publish(channel, card, message_id if here else None)
    except discord.Forbidden:
        raise cant_post(channel) from None
    except discord.HTTPException as error:
        log.warning("Could not post %s in channel %s: %s", what, channel.id, error)
        raise Refused(f"Discord didn't take {what}", "Try again in a moment.") from None
    if message_id and not here:
        await remove(guild.get_channel(before) if before else None, message_id)
    return message


def cant_post(channel: Any) -> Refused:
    return Refused(
        f"I can't post in #{channel.name}",
        "Give me **View Channel**, **Send Messages** and **Embed Links** there, then try again.",
    )
