"""The AI log: one private staff channel where everything the ticket AI does is posted as a card.

`/ai setup on` creates #spinback-ai-logs (or reuses it), visible to staff and the bot only, and saves it.
Replies, warnings, timeouts, hand-overs, closes, knowledge gaps and errors are posted there. Until the
channel exists, or if someone deletes it, cards go to the ticket logs channel instead.
"""

from __future__ import annotations

import logging
import secrets
from typing import Any

import discord

from spinback.brand.theme import CYAN, ICE, NAVY, SKY, STEEL
from spinback.core.utils import utcnow

log = logging.getLogger("spinback-ai")

CHANNEL_NAME = "spinback-ai-logs"
CHANNEL_TOPIC = (
    "Everything the SpinBack AI does in tickets: replies, warnings, timeouts, hand-overs and closes."
)

# kind -> (emoji, colour)
KINDS: dict[str, tuple[str, discord.Colour]] = {
    "ai_reply": ("💬", CYAN),
    "ai_handover": ("🙋", SKY),
    "ai_warning": ("⚠️", SKY),
    "ai_timeout": ("⏳", NAVY),
    "ai_timeout_failed": ("🚫", NAVY),
    "ai_closed": ("🔒", STEEL),
    "ai_knowledge_gap": ("❓", ICE),
    "ai_unavailable": ("🛑", NAVY),
    "ai_setup": ("⚙️", STEEL),
}


def log_id() -> str:
    """A short ID staff can quote ("AI-7F3K2Q") to find one log card."""
    return "AI-" + secrets.token_hex(3).upper()


def clip(text: Any, limit: int = 300) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def log_card(
    kind: str,
    *,
    title: str,
    lines: list[str] | None = None,
    ticket_id: str | None = None,
    member: Any = None,
    channel: Any = None,
) -> discord.Embed:
    """A log card: emoji title, the facts as lines, who and where, and an ID in the footer."""
    emoji, colour = KINDS.get(kind, ("🤖", CYAN))
    facts = [line for line in (lines or []) if line]
    if member is not None:
        facts.append(f"**Player:** {getattr(member, 'mention', member)} (`{getattr(member, 'id', '?')}`)")
    if channel is not None:
        facts.append(
            f"**Ticket:** {getattr(channel, 'mention', channel)}" + (f" · `{ticket_id}`" if ticket_id else "")
        )
    elif ticket_id:
        facts.append(f"**Ticket:** `{ticket_id}`")
    card = discord.Embed(
        title=f"{emoji} {title}",
        description="\n".join(facts)[:4000] or None,
        colour=colour,
        timestamp=utcnow(),
    )
    card.set_footer(text=f"SpinBack AI log · {log_id()} · {kind}")
    return card


def log_channel(guild: Any, database: Any) -> Any:
    """Where AI cards go: the AI log channel, else the ticket logs channel, else nowhere."""
    if guild is None:
        return None
    guild_id = getattr(guild, "id", 0)
    try:
        chosen = database.ai_settings(guild_id).get("log_channel")
    except Exception:  # logging must never break a reply
        chosen = None
    channel = guild.get_channel(chosen) if chosen else None
    if channel is not None:
        return channel
    try:
        config = database.config(guild_id)
    except Exception:
        config = None
    if config and config["logs_channel"]:
        return guild.get_channel(config["logs_channel"])
    return None


async def post(guild: Any, database: Any, kind: str, **card: Any) -> bool:
    """Post one card to the AI log. Never raises: a missing channel or permission just skips it."""
    channel = log_channel(guild, database)
    if channel is None:
        return False
    try:
        await channel.send(embed=log_card(kind, **card), allowed_mentions=discord.AllowedMentions.none())
    except (discord.DiscordException, AttributeError, TypeError):
        log.warning("Could not post an AI log card (%s) in %s", kind, getattr(guild, "id", "?"))
        return False
    return True


def private_overwrites(guild: Any, database: Any) -> dict[Any, discord.PermissionOverwrite]:
    """Hidden from @everyone; the bot and every staff role (from /setup roles) can read it."""
    overwrites: dict[Any, discord.PermissionOverwrite] = {
        guild.default_role: discord.PermissionOverwrite(view_channel=False),
        guild.me: discord.PermissionOverwrite(
            view_channel=True, send_messages=True, embed_links=True, read_message_history=True
        ),
    }
    try:
        role_ids = list(database.configured_permission_role_ids(guild.id))
    except Exception:
        role_ids = []
    for role_id in role_ids:
        role = guild.get_role(int(role_id))
        if role is not None:
            overwrites[role] = discord.PermissionOverwrite(view_channel=True, read_message_history=True)
    return overwrites


async def ensure_channel(guild: Any, database: Any, actor_id: int = 0) -> Any:
    """The AI log channel: the saved one, else one already named #spinback-ai-logs, else a new private
    one next to the ticket logs channel. Saves it and returns it, or None when the bot may not create it."""
    saved = database.ai_settings(guild.id).get("log_channel")
    channel = guild.get_channel(saved) if saved else None
    if channel is None:
        channel = discord.utils.get(getattr(guild, "text_channels", []), name=CHANNEL_NAME)
    if channel is None:
        category = None
        config = database.config(guild.id)
        logs = guild.get_channel(config["logs_channel"]) if config and config["logs_channel"] else None
        category = getattr(logs, "category", None)
        try:
            channel = await guild.create_text_channel(
                CHANNEL_NAME,
                category=category,
                topic=CHANNEL_TOPIC,
                overwrites=private_overwrites(guild, database),
                reason="SpinBack AI log channel (/ai setup)",
            )
        except discord.DiscordException:
            log.warning("Could not create the AI log channel in %s", guild.id)
            return None
    if saved != channel.id:
        database.set_ai_settings(guild.id, log_channel=channel.id, actor_id=actor_id)
    return channel
