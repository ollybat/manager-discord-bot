"""Private messages to the player, so that nobody has to sit and watch their ticket:

- when somebody from staff takes it
- when staff answer and the player hasn't written for a while (at most one every half hour)
- when it is closed: why, their copy of the chat, and the stars

Players who don't take private messages are skipped. PLAYER_DMS=0 turns them off; the stars are still sent then.
"""

from __future__ import annotations

import io
import logging
import os
import time
from collections.abc import Callable, Iterable
from typing import Any

import discord

from spinback.tickets import cards
from spinback.ui import kit

log = logging.getLogger(__name__)

AWAY_SECONDS = 10 * 60  # someone who hasn't written for this long isn't watching their ticket
REPLY_DM_GAP_SECONDS = 30 * 60
SNIPPET_CHARS = 300


def enabled() -> bool:
    return (os.getenv("PLAYER_DMS", "1") or "1").strip().lower() not in {"0", "off", "false", "no"}


async def _send(player: Any, card: kit.Card, **more: Any) -> bool:
    if player is None or player.bot:
        return False
    try:
        await player.send(view=card, **more)
    except discord.DiscordException as error:
        log.info("Could not write to player %s in private: %s", player.id, error)
        return False
    return True


class PlayerUpdates:
    def __init__(self) -> None:
        self._wrote: dict[str, float] = {}  # ticket -> when its player last wrote there
        self._told: dict[str, float] = {}  # ticket -> when they last heard about an answer

    def owner_wrote(self, ticket_id: str, now: float | None = None) -> None:
        self._wrote[ticket_id] = time.monotonic() if now is None else now

    def owner_away(self, ticket_id: str, now: float) -> bool:
        wrote = self._wrote.get(ticket_id)
        return wrote is None or now - wrote >= AWAY_SECONDS

    async def claimed(self, owner: Any, staff: Any, channel: Any) -> bool:
        """A person has taken their ticket."""
        if not enabled() or owner is None or owner.id == staff.id:
            return False
        return await _send(owner, cards.taken_card(staff.display_name, channel.jump_url))

    async def staff_replied(self, owner: Any, message: Any, ticket_id: str, now: float | None = None) -> bool:
        """Staff answered: the start of what they said, for a player who isn't looking."""
        now = time.monotonic() if now is None else now
        told = self._told.get(ticket_id)
        if not enabled() or not self.owner_away(ticket_id, now):
            return False
        if told is not None and now - told < REPLY_DM_GAP_SECONDS:
            return False
        words = kit.clip(" ".join((message.content or "").split()), SNIPPET_CHARS)
        card = cards.answered_card(
            message.author.display_name, discord.utils.escape_mentions(words), message.channel.jump_url
        )
        if not await _send(owner, card):
            return False
        self._told[ticket_id] = now
        return True

    async def closed(
        self,
        owner: Any,
        channel: Any,
        row: Any,
        reason: str,
        filename: str = "",
        payload: bytes = b"",
        stars: Callable[[], Iterable[discord.ui.Item]] = list,
    ) -> bool:
        """Their ticket is closed. `stars` makes the rating buttons: a button belongs to one card, so every try needs
        its own."""
        self._wrote.pop(row["ticket_id"], None)
        self._told.pop(row["ticket_id"], None)
        if not enabled():
            return await _send(owner, cards.rating_card(stars()))
        server = channel.guild.name
        if filename and payload:
            card = cards.closed_card(row, reason, filename, server=server, stars=stars())
            if await _send(owner, card, file=discord.File(io.BytesIO(payload), filename=filename)):
                return True  # otherwise the file may be too big for them: once more without it
        return await _send(owner, cards.closed_card(row, reason, server=server, stars=stars()))
