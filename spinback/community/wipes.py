"""Wipes that were planned with this bot before /wipe moved to the game bot: each is still announced on time."""

from __future__ import annotations

import logging
from typing import Any

import discord

from spinback.core.utils import utcnow
from spinback.staff.stats import parse_time
from spinback.ui import kit

log = logging.getLogger(__name__)


def planned(database: Any, guild_id: int) -> list[Any]:
    """The wipes that are still to come, the next one first."""
    now = utcnow().isoformat()
    rows = database.wipes(guild_id)
    return [row for row in rows if row["status"] == "scheduled" and row["scheduled_at"] > now]


def card(row: Any, role_id: int | None = None) -> kit.Card:
    moment = parse_time(row["scheduled_at"])
    time = f"\n**Time:** {kit.when(moment)}, {kit.when(moment, 'f')}" if moment else ""
    return kit.Card(
        kit.banner("wipe", None),
        f"## {kit.escape(row['title'])}",
        f"**Region:** {kit.escape(row['region'])}{time}",
        f"-# <@&{role_id}>" if role_id else None,
        timeout=None,
    )


async def announce(bot: Any) -> int:
    """Posts every wipe whose time has come, in the servers that have the posts switched on. Counts them."""
    posted = 0
    for guild in list(bot.guilds):
        config = bot.database.config(guild.id)
        channel = guild.get_channel(int(config["wipe_channel"] or 0)) if config else None
        if channel is None or not config["wipe_announce_enabled"]:
            continue
        role_id = config["wipe_ping_role"]
        pings = discord.AllowedMentions(
            everyone=False, users=False, roles=[discord.Object(role_id)] if role_id else False
        )
        for row in bot.database.due_wipes(utcnow().isoformat(), guild.id):
            try:
                message = await channel.send(view=card(row, role_id), allowed_mentions=pings)
            except discord.HTTPException as error:
                log.warning("Could not announce the wipe %s: %s", row["wipe_id"], error)
                break
            bot.database.mark_wipe_announced(
                guild.id,
                row["wipe_id"],
                channel_id=channel.id,
                message_id=message.id,
                when=utcnow().isoformat(),
            )
            posted += 1
    return posted
