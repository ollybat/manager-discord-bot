"""How a ticket ends: the few seconds in which "Keep it open" still works, the chat saved in the log channel, and the
player's own copy.

`Closing.close` is the only way to close one. The chat is saved first, and when that doesn't work the ticket stays open.
"""

from __future__ import annotations

import asyncio
import gzip
import io
import logging
import os
import re
from datetime import timedelta
from functools import partial
from typing import Any

import discord

from spinback.ai.assistant import AUTO_CLOSE_REASON
from spinback.core.utils import parse_ticket_topic, staff_member, utcnow
from spinback.staff.stats import row_value
from spinback.tickets import cards, rating
from spinback.tickets.transcript import render
from spinback.ui import kit
from spinback.ui.kit import Refused

log = logging.getLogger(__name__)

STAFF_CLOSE_REASON = "Closed by staff in the ticket"
KEEP_OPEN_ID = "spinback:ticket:keep_open"
DEFAULT_CLOSE_GRACE = 10.0
NOBODY = discord.AllowedMentions.none()
STAYS = "The ticket stays open, so nothing is lost."


def close_grace_seconds() -> float:
    """How long "Keep it open" works before a ticket closes (CLOSE_GRACE_SECONDS: 10 unless set, 0 for straight away,
    at most 60)."""
    try:
        value = float(os.getenv("CLOSE_GRACE_SECONDS", DEFAULT_CLOSE_GRACE))
    except ValueError:
        return DEFAULT_CLOSE_GRACE
    return max(0.0, min(value, 60.0))


def transcript_file(name: str, text: str, limit: int) -> tuple[str, bytes]:
    """The name and the bytes of the saved chat, packed when it's too big for Discord as text."""
    clean = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-.") or "ticket"
    data = text.encode("utf-8")
    if len(data) <= limit:
        return f"{clean}-transcript.txt", data
    return f"{clean}-transcript.txt.gz", gzip.compress(data)


def upload_limit(guild: Any) -> int:
    return int(getattr(guild, "filesize_limit", 0) or 10_000_000)


class Countdown:
    """The seconds between the goodbye and the end. `kept` is set when someone wants to keep the ticket."""

    def __init__(self) -> None:
        self.kept = asyncio.Event()
        self.over = False


class Closing:
    """The part of the ticket service that ends tickets."""

    db: Any
    assistant: Any
    updates: Any

    def __init__(self) -> None:
        self.close_grace = close_grace_seconds()
        self._countdowns: dict[int, Countdown] = {}  # by channel
        self._saving: set[int] = set()  # channels whose chat is being saved right now

    def is_closing(self, channel_id: int) -> bool:
        return channel_id in self._countdowns

    # ---------------------------------------------------------------- the countdown

    def keep_open(self, channel_id: int, member: Any) -> kit.Card:
        """Somebody wants to keep a ticket that is about to close."""
        countdown = self._countdowns.get(channel_id)
        row = self.db.ticket_by_channel(channel_id)
        if row is None or (countdown is not None and countdown.over):
            raise Refused("Too late", "This ticket is closed.", kind="info")
        if row["owner_id"] != member.id and not staff_member(member, self.db):
            raise Refused("Only for the player and staff", "Ask one of them to keep it open.")
        if countdown is None or countdown.kept.is_set():
            raise Refused("This ticket is still open", "Nothing is about to close it.", kind="info")
        countdown.kept.set()
        return kit.notice("ok", "This ticket stays open")

    async def close_on_request(
        self, channel: Any, *, by_staff: int | None = None, from_ai: bool = False, reason: str = ""
    ) -> None:
        """The player is done, or `by_staff` wrote that it can close: say goodbye, wait a few seconds in which it can
        still be stopped, and close it. `from_ai` when the AI helper decided it. Whoever gives a `reason` has written
        down already what happened."""
        row = self.db.ticket_by_channel(channel.id)
        if row is None or self.is_closing(channel.id):
            return
        countdown = self._countdowns[channel.id] = Countdown()
        cancel = getattr(self.assistant, "cancel_pending", None)
        if cancel is not None:
            cancel(channel.id)  # an answer that is still being written must not come after the goodbye
        try:
            await self._goodbye(channel, countdown, "ai" if from_ai else "staff" if by_staff else "player")
            actor = by_staff or int(row["owner_id"])
            if countdown.kept.is_set():
                self.db.keep_ticket_open(row["ticket_id"])
                self.db.audit(row["guild_id"], row["ticket_id"], actor, "ai_close_cancelled")
                await self._say(channel, cards.note("👍 This ticket stays open."))
                return
            if not from_ai and not reason:
                what = "staff_typed_close" if by_staff else "ai_auto_closed"
                self.db.audit(row["guild_id"], row["ticket_id"], actor, what)
            usual = STAFF_CLOSE_REASON if by_staff else AUTO_CLOSE_REASON
            await self._close_or_call(channel, row, reason or usual)
        finally:
            self._countdowns.pop(channel.id, None)

    async def _goodbye(self, channel: Any, countdown: Countdown, by: str) -> None:
        async def pressed(interaction: discord.Interaction) -> None:
            await kit.answer(interaction, self.keep_open(channel.id, interaction.user))

        wait = self.close_grace
        closes = utcnow() + timedelta(seconds=wait) if wait > 0 else None
        keep = kit.button("Keep it open", pressed, emoji="🔓", id=KEEP_OPEN_ID) if wait > 0 else None
        goodbye = await self._say(channel, cards.goodbye_card(by, closes, keep))
        if wait > 0:
            try:
                await asyncio.wait_for(countdown.kept.wait(), wait)
            except TimeoutError:
                pass
        countdown.over = True
        if wait > 0:
            await kit.take_buttons_off(goodbye)

    async def _say(self, channel: Any, card: kit.Card) -> Any:
        try:
            return await channel.send(view=card, allowed_mentions=NOBODY)
        except discord.DiscordException:
            log.warning("Could not post in ticket channel %s", channel.id)
            return None

    async def _close_or_call(self, channel: Any, row: Any, reason: str) -> None:
        """Closes a ticket nobody is waiting for an answer about. When it doesn't work, staff have to do it."""
        try:
            await self.close(channel, channel.guild.me, reason)
            return
        except Refused as no:
            why = f"{no.title}. {no.more}".strip()
        except Exception:
            log.exception("Could not close ticket %s", row["ticket_id"])
            why = "Something went wrong on my side. The bot's log says what."
        still_open = self.db.ticket_by_channel(channel.id) is not None
        title = (
            "This ticket has to be closed by hand" if still_open else "This channel has to be deleted by hand"
        )
        await self.notify_staff(channel.guild, channel, row["ticket_id"], title, why)

    # ---------------------------------------------------------------- the end

    async def transcript(self, channel: Any, *, closed_by: Any = None, reason: str | None = None) -> str:
        """The whole chat as text, oldest first. `closed_by` and `reason` while the ticket is being closed."""
        messages = [message async for message in channel.history(limit=None, oldest_first=True)]
        topic = parse_ticket_topic(channel)
        row = self.db.ticket(topic.get("id", str(channel.id)))
        called = self.live.called(row) if row else ""
        return await render(messages, channel, topic, row, closed_by=closed_by, reason=reason, called=called)

    async def close(self, channel: Any, closer: Any, reason: str) -> None:
        """Saves the chat in the log channel, closes the ticket, writes to the player and deletes the channel.
        Raises kit.Refused when something stands in the way."""
        row = self.db.ticket_by_channel(channel.id)
        if row is None:
            raise Refused("This ticket is closed", "Nothing can be changed here any more.")
        if channel.id in self._saving:
            raise Refused("It's closing already", "Give it a moment.", kind="info")
        self._saving.add(channel.id)
        try:
            filename, payload = await self._save(channel, row, closer, reason)
            self._record(channel, row, closer, reason, filename)
        finally:
            self._saving.discard(channel.id)
        await self.updates.closed(
            channel.guild.get_member(int(row["owner_id"])),
            channel,
            row,
            reason,
            filename,
            payload,
            stars=partial(rating.stars, self.db, row["ticket_id"]),
        )
        try:
            await channel.delete(reason=f"Ticket {row['ticket_id']} closed")
        except discord.DiscordException as error:
            log.warning("Ticket %s is closed, but its channel is still there: %s", row["ticket_id"], error)
            raise Refused(
                "The ticket is closed, but the channel is still here",
                "The chat is saved. Delete the channel by hand, and check that I have **Manage Channels**.",
                kind="warn",
            ) from None

    async def _save(self, channel: Any, row: Any, closer: Any, reason: str) -> tuple[str, bytes]:
        guild, ticket_id = channel.guild, row["ticket_id"]
        config = self.db.config(guild.id)
        logs = guild.get_channel(config["logs_channel"]) if config and config["logs_channel"] else None
        if not isinstance(logs, discord.TextChannel):
            raise Refused(
                "The ticket log channel is gone",
                "The chat has to be saved there first. Pick a channel with `/setup tickets`, then close it again.",
            )
        try:
            text = await self.transcript(channel, closed_by=closer, reason=reason)
        except discord.DiscordException:
            log.exception("Could not read the chat of ticket %s", ticket_id)
            raise Refused("The chat couldn't be read", f"{STAYS} Try again in a moment.") from None
        filename, payload = transcript_file(channel.name, text, upload_limit(guild))
        if len(payload) > upload_limit(guild):
            log.error("The chat of ticket %s is too big for Discord: %s bytes", ticket_id, len(payload))
            raise Refused(
                "The chat is too long to save", f"{STAYS} Save it another way, then delete the channel."
            )
        try:
            await logs.send(
                view=cards.archive_card(row, closer, reason, filename),
                file=discord.File(io.BytesIO(payload), filename=filename),
                allowed_mentions=NOBODY,
            )
        except discord.DiscordException:
            log.exception("Could not save the chat of ticket %s", ticket_id)
            raise Refused(
                "The chat couldn't be saved",
                f"{STAYS} Check that I can post cards and files in {logs.mention}, then try again.",
            ) from None
        return filename, payload

    def _record(self, channel: Any, row: Any, closer: Any, reason: str, filename: str) -> None:
        try:
            closed = self.db.finalize_ticket_close(
                row["ticket_id"],
                closed_by=closer.id,
                reason=reason,
                closed_at=utcnow().isoformat(),
                region=row_value(row, "region") or "EU",
                issue=row_value(row, "issue") or "general",
                transcript_filename=filename,
            )
        except Exception:
            log.exception("The chat of ticket %s is saved, but closing it is not", row["ticket_id"])
            raise Refused(
                "The ticket couldn't be closed", "The chat is saved. Try again in a moment."
            ) from None
        if not closed:
            raise Refused("This ticket is closed", "Somebody else was a moment faster.", kind="info")
