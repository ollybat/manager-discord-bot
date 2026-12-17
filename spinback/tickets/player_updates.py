"""Private DM updates for the ticket owner, so nobody has to sit and watch their ticket.

- when a staff member picks the ticket up;
- when staff reply while the player has been quiet for a while (at most one DM per half hour);
- when the ticket is closed, with the reason and a copy of the transcript.

Players with DMs closed are skipped silently. PLAYER_DMS=0 in Railway turns all of it off.
"""

from __future__ import annotations

import io
import logging
import os
import time
from typing import Any

import discord

from spinback.brand.theme import BLUE, CYAN, MIDNIGHT

log = logging.getLogger("spinback-manager")

AWAY_SECONDS = 10 * 60  # the player counts as away after this long without writing in the ticket
REPLY_DM_GAP_SECONDS = 30 * 60  # at most one "staff replied" DM per ticket in this time
SNIPPET_CHARS = 300


def enabled() -> bool:
    return (os.getenv("PLAYER_DMS", "1") or "1").strip().lower() not in {"0", "off", "false", "no"}


def jump_url(channel: Any) -> str:
    guild_id = getattr(getattr(channel, "guild", None), "id", 0)
    return f"https://discord.com/channels/{guild_id}/{getattr(channel, 'id', 0)}"


def _card(title: str, text: str, colour: discord.Colour, channel: Any) -> discord.Embed:
    box = discord.Embed(title=title, description=text, colour=colour)
    server = getattr(getattr(channel, "guild", None), "name", "") or "SpinBack"
    box.set_footer(text=f"{server} · support")
    return box


class PlayerUpdates:
    def __init__(self) -> None:
        self._owner_seen: dict[str, float] = {}  # ticket id -> last time the owner wrote
        self._reply_dm_at: dict[str, float] = {}  # ticket id -> last "staff replied" DM

    def owner_wrote(self, ticket_id: str, now: float | None = None) -> None:
        self._owner_seen[ticket_id] = time.monotonic() if now is None else now

    def owner_away(self, ticket_id: str, now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        seen = self._owner_seen.get(ticket_id)
        return seen is None or now - seen >= AWAY_SECONDS

    async def _send(self, member: Any, **kwargs: Any) -> bool:
        if member is None or not enabled() or getattr(member, "bot", False):
            return False
        try:
            await member.send(**kwargs)
            return True
        except (discord.DiscordException, AttributeError):
            log.info("Could not DM ticket owner %s (DMs closed?)", getattr(member, "id", "?"))
            return False

    async def claimed(self, owner: Any, staff: Any, channel: Any) -> bool:
        """Tell the player a person has picked up their ticket."""
        if owner is None or getattr(owner, "id", None) == getattr(staff, "id", None):
            return False
        text = (
            f"🙋 **{getattr(staff, 'display_name', 'A staff member')}** is now handling your ticket.\n"
            f"[Open your ticket]({jump_url(channel)})"
        )
        return await self._send(owner, embed=_card("Staff are on it", text, CYAN, channel))

    async def staff_replied(self, owner: Any, message: Any, ticket_id: str, now: float | None = None) -> bool:
        """Tell an away player that staff answered, with the start of the reply."""
        now = time.monotonic() if now is None else now
        if not self.owner_away(ticket_id, now):
            return False
        last = self._reply_dm_at.get(ticket_id)
        if last is not None and now - last < REPLY_DM_GAP_SECONDS:
            return False
        words = " ".join((getattr(message, "content", "") or "").split())
        if not words:
            words = "(sent an attachment)"
        if len(words) > SNIPPET_CHARS:
            words = words[: SNIPPET_CHARS - 1].rstrip() + "…"
        quoted = discord.utils.escape_mentions(words)
        name = getattr(getattr(message, "author", None), "display_name", "Staff")
        text = f"💬 **{name}** replied in your ticket:\n> {quoted}\n\n[Reply in your ticket]({jump_url(message.channel)})"
        sent = await self._send(owner, embed=_card("New reply", text, BLUE, message.channel))
        if sent:
            self._reply_dm_at[ticket_id] = now
        return sent

    async def closed(
        self, owner: Any, channel: Any, ticket_id: str, reason: str, filename: str = "", payload: bytes = b""
    ) -> bool:
        """Tell the player their ticket is closed, why, and give them the transcript."""
        self._owner_seen.pop(ticket_id, None)
        self._reply_dm_at.pop(ticket_id, None)
        text = f"🔒 Your ticket **{ticket_id}** was closed."
        if reason:
            text += f"\n**Reason:** {discord.utils.escape_mentions(reason)[:500]}"
        text += "\nA copy of the conversation is attached. Need more help? Open a new ticket any time."
        kwargs: dict[str, Any] = {"embed": _card("Ticket closed", text, MIDNIGHT, channel)}
        if payload and filename:
            kwargs["file"] = discord.File(io.BytesIO(payload), filename=filename)
            if await self._send(owner, **kwargs):
                return True
            kwargs.pop("file")  # too big for a DM, or DMs closed: try once more without the file
        return await self._send(owner, **kwargs)
