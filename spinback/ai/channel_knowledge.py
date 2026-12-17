"""The AI reads the server's own info channels (rules, announcements, wipes, FAQ, store...).

No setup: the bot picks text channels whose name sounds like information and that ordinary members
cannot post in (so only staff words reach the AI), reads their newest posts and refreshes every
15 minutes. AI_KNOWLEDGE_CHANNELS in Railway can name the channels instead (names or IDs, comma
separated), or turn it off with "off".
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from typing import Any

import discord

from spinback.ai.player_memory import when

log = logging.getLogger("spinback-ai")

KEYWORDS = (
    "rule",
    "info",
    "announce",
    "news",
    "update",
    "wipe",
    "faq",
    "changelog",
    "patch",
    "guide",
    "store",
    "shop",
    "event",
)
REFRESH_SECONDS = 15 * 60
MAX_CHANNELS = 8
PER_CHANNEL_MESSAGES = 10
PER_CHANNEL_CHARS = 1500
TOTAL_CHARS = 6000


def configured() -> tuple[bool, set[str]]:
    """(enabled, chosen channel names/IDs) from AI_KNOWLEDGE_CHANNELS; an empty set means automatic."""
    raw = (os.getenv("AI_KNOWLEDGE_CHANNELS", "") or "").strip()
    if raw.lower() in {"off", "0", "false", "none", "no"}:
        return False, set()
    chosen = {part.strip().lstrip("#").lower() for part in raw.split(",") if part.strip()}
    return True, chosen


def _readable(channel: Any, me: Any) -> bool:
    perms = channel.permissions_for(me)
    return bool(perms.view_channel and perms.read_message_history)


def _members_can_post(channel: Any, guild: Any) -> bool:
    return bool(channel.permissions_for(guild.default_role).send_messages)


def pick_channels(guild: Any, chosen: set[str] | None = None) -> list[Any]:
    """The channels the AI should read, in the server's channel order."""
    me = getattr(guild, "me", None)
    if me is None:
        return []
    picked = []
    for channel in sorted(getattr(guild, "text_channels", []) or [], key=lambda c: c.position):
        name = channel.name.lower()
        if chosen:
            if name not in chosen and str(channel.id) not in chosen:
                continue
        elif not any(word in name for word in KEYWORDS) or _members_can_post(channel, guild):
            continue  # automatic mode: info-sounding names, and only channels members cannot post in
        if _readable(channel, me):
            picked.append(channel)
        if len(picked) >= MAX_CHANNELS:
            break
    return picked


def message_text(message: Any) -> str:
    """A post's words, including its embeds (announcements are often embeds)."""
    parts = [(getattr(message, "content", "") or "").strip()]
    for item in getattr(message, "embeds", []) or []:
        parts.append(getattr(item, "title", None) or "")
        parts.append(getattr(item, "description", None) or "")
        for embed_field in getattr(item, "fields", []) or []:
            parts.append(f"{getattr(embed_field, 'name', '')}: {getattr(embed_field, 'value', '')}")
    return " ".join(" ".join(part.split()) for part in parts if part).strip()


class ChannelKnowledge:
    """Per-server cache of what the info channels say, refreshed at most every 15 minutes."""

    def __init__(self) -> None:
        self._cache: dict[int, tuple[float, str, list[str]]] = {}
        self._locks: dict[int, asyncio.Lock] = {}

    def text(self, guild_id: int) -> str:
        return self._cache.get(guild_id, (0.0, "", []))[1]

    def status(self, guild_id: int) -> tuple[list[str], float | None]:
        """Channel names last read for this server, and when (epoch seconds), for /ai status."""
        if guild_id not in self._cache:
            return [], None
        stamp, _text, names = self._cache[guild_id]
        return names, stamp

    async def ensure(self, guild: Any) -> str:
        """Fresh text for this server, reading the channels again only when the cache is old."""
        enabled, _chosen = configured()
        if not enabled or guild is None:
            return ""
        cached = self._cache.get(guild.id)
        if cached and time.time() - cached[0] < REFRESH_SECONDS:
            return cached[1]
        lock = self._locks.setdefault(guild.id, asyncio.Lock())
        async with lock:
            cached = self._cache.get(guild.id)
            if cached and time.time() - cached[0] < REFRESH_SECONDS:
                return cached[1]
            return await self.refresh(guild)

    async def refresh(self, guild: Any) -> str:
        _enabled, chosen = configured()
        blocks: list[str] = []
        names: list[str] = []
        total = 0
        for channel in pick_channels(guild, chosen):
            try:
                posts = [message async for message in channel.history(limit=PER_CHANNEL_MESSAGES)]
            except (discord.DiscordException, AttributeError):
                log.info("Could not read #%s for the AI", getattr(channel, "name", "?"))
                continue
            lines, used = [], 0
            for message in posts:  # newest first: the latest wipe or rule change wins
                text = message_text(message)
                if not text:
                    continue
                stamp = getattr(message, "created_at", None)
                line = f"- [{when(stamp.isoformat()) if stamp else 'recently'}] {text[:600]}"
                if used + len(line) > PER_CHANNEL_CHARS:
                    break
                lines.append(line)
                used += len(line)
            if not lines or total + used > TOTAL_CHARS:
                continue
            blocks.append(f"#{channel.name}:\n" + "\n".join(lines))
            names.append(channel.name)
            total += used
        text = "\n\n".join(blocks)
        self._cache[guild.id] = (time.time(), text, names)
        return text
