"""Channels only staff can read: making one, and refusing one that everybody can read."""

from __future__ import annotations

import logging
from typing import Any

import discord

from spinback.ui.kit import Refused

log = logging.getLogger(__name__)


def staff_only(guild: Any, database: Any) -> dict[Any, discord.PermissionOverwrite]:
    """Nobody but the bot and the staff roles (from /setup roles) can read it."""
    sees: dict[Any, discord.PermissionOverwrite] = {
        guild.default_role: discord.PermissionOverwrite(view_channel=False),
        guild.me: discord.PermissionOverwrite(
            view_channel=True,
            send_messages=True,
            embed_links=True,
            attach_files=True,
            read_message_history=True,
        ),
    }
    for role_id in database.configured_permission_role_ids(guild.id):
        role = guild.get_role(int(role_id))
        if role is not None:
            sees[role] = discord.PermissionOverwrite(view_channel=True, read_message_history=True)
    return sees


async def make(guild: Any, database: Any, name: str, topic: str, *, category: Any = None) -> Any:
    """A new channel that only staff can read."""
    try:
        return await guild.create_text_channel(
            name,
            category=category,
            topic=topic,
            overwrites=staff_only(guild, database),
            reason="Set up by staff with the bot",
        )
    except discord.HTTPException as error:
        log.warning("Could not make #%s on server %s: %s", name, guild.id, error)
        raise Refused(
            f"I can't make #{name}", "Give my role **Manage Channels**, or pick a channel you have already."
        ) from None


def everybody_reads(guild: Any, channel: Any) -> bool:
    return bool(channel.permissions_for(guild.default_role).view_channel)


def must_be_private(guild: Any, channel: Any) -> None:
    """Raises Refused for a channel that isn't for staff alone."""
    if everybody_reads(guild, channel):
        raise Refused(f"Everybody can read #{channel.name}", "Pick a channel that only staff can see.")
