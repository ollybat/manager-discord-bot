"""Tickets: opening one, what happens when somebody writes in it, the line of players waiting for staff, and calling
staff. How one ends is in closing.py, what staff do with one in actions.py, and the card on top of it in live.py.
"""

from __future__ import annotations

import json
import logging
import os
import uuid
from collections.abc import Sequence
from datetime import datetime
from functools import partial
from typing import Any

import discord

from spinback.ai.assistant import (
    auto_close_enabled,
    says_keep_open,
    staff_wants_close,
    strip_mentions,
    wants_close,
)
from spinback.core import background
from spinback.core.database import Database
from spinback.core.utils import (
    DEFAULT_PRIORITY,
    PRIORITIES,
    TICKET_REGION_VALUES,
    TICKET_REGIONS,
    staff_member,
    ticket_channel_name,
    ticket_topic,
    utcnow,
)
from spinback.staff import duty
from spinback.staff.stats import collect, parse_time, row_value
from spinback.tickets import actions, cards, panel, quiet, reply_tracker
from spinback.tickets.closing import Closing
from spinback.tickets.live import NOBODY, LiveCard, pings
from spinback.tickets.player_updates import PlayerUpdates
from spinback.tickets.player_updates import enabled as dms_enabled
from spinback.ui import kit
from spinback.ui.kit import Refused

log = logging.getLogger(__name__)

NEEDED = {
    "view_channel": "View Channel",
    "send_messages": "Send Messages",
    "embed_links": "Embed Links",
    "attach_files": "Attach Files",
}
"""What the bot has to be allowed in the log channel, where every closed ticket is saved."""

CAN_WRITE = {
    "view_channel": True,
    "send_messages": True,
    "read_message_history": True,
    "attach_files": True,
}


def unclaimed_reminder_minutes() -> int:
    """How long a ticket waits before staff are called again (UNCLAIMED_REMINDER_MINUTES: 30 unless set, 0 for never)."""
    try:
        return max(0, int(os.getenv("UNCLAIMED_REMINDER_MINUTES", "30")))
    except ValueError:
        return 30


def queue_messages_on() -> bool:
    """Whether players hear their place in line (QUEUE_POSITION, on unless switched off)."""
    return os.getenv("QUEUE_POSITION", "1").strip().lower() not in {"0", "off", "false", "no"}


def bot_was_tagged(message: discord.Message) -> bool:
    """Whether the message mentions the bot itself: not a role it has, and not only by being a reply to it."""
    me = getattr(getattr(message, "guild", None), "me", None)
    words = message.content or ""
    return me is not None and (f"<@{me.id}>" in words or f"<@!{me.id}>" in words)


class TicketService(Closing):
    def __init__(self, database: Database, assistant: Any = None) -> None:
        super().__init__()
        self.db = database
        self.assistant = assistant
        self.updates = PlayerUpdates()
        self.live = LiveCard(self)

    # ---------------------------------------------------------------- somebody writes in a ticket

    def start_assistant(self, channel: Any, row: Any = None, *, immediately: bool = False) -> None:
        """Lets the AI helper answer in the background, where it is switched on."""
        if self.assistant is None:
            return
        row = row or self.db.ticket_by_channel(channel.id)
        self.assistant.schedule(channel, row, self.on_assistant_answer, delay=0 if immediately else None)

    def on_ticket_message(self, message: discord.Message, row: Any) -> None:
        """One message in a ticket:

        - "close it" from the player, or "close" from staff, starts the countdown; "wait" stops it
        - whoever tags the bot gets an answer from the AI helper
        - what the player writes is answered by the AI helper, as long as no person has the ticket
        - the first answer from staff takes the ticket, and the AI helper steps back
        """
        channel, author = message.channel, message.author
        is_owner = author.id == row["owner_id"]
        is_staff = staff_member(author, self.db) and not is_owner  # in their own ticket they are the player
        words = strip_mentions(message.content or "")
        if self.is_closing(channel.id) and (is_owner or is_staff) and says_keep_open(words):
            try:
                self.keep_open(channel.id, author)
            except Refused:
                pass  # a moment too late: it is being closed
            return
        if is_owner and auto_close_enabled() and wants_close(words):
            background.later(self.close_on_request(channel), "closing a ticket the player is done with")
            return
        if is_staff and staff_wants_close(words):
            background.later(self.close_on_request(channel, by_staff=author.id), "closing a ticket for staff")
            return
        if row_value(row, "auto_close_at"):
            background.later(self.live.refresh(channel), "drawing a ticket card again")
        if self.assistant is not None and bot_was_tagged(message):
            if self.assistant.can_answer_mention(row):
                answer = self.assistant.answer_mention(
                    message, row, from_staff=is_staff, on_answer=self.on_assistant_answer
                )
                background.later(answer, "answering a question to the AI helper")
            return
        if is_owner:
            self.updates.owner_wrote(row["ticket_id"])
            reply_tracker.player_wrote(self.db, row)
            self.start_assistant(channel, row)
        elif is_staff:
            self._staff_answered(message, row)

    def _staff_answered(self, message: discord.Message, row: Any) -> None:
        channel, author, ticket_id = message.channel, message.author, row["ticket_id"]
        reply_tracker.staff_wrote(self.db, row)
        background.later(
            self.updates.staff_replied(channel.guild.get_member(int(row["owner_id"])), message, ticket_id),
            "telling a player about an answer",
        )
        if not row["claimed_by"]:
            state, _before = self.db.assign_ticket(
                ticket_id, author.id, actor_id=author.id, allow_reassign=False
            )
            if state == "assigned":
                background.later(actions.announce_claim(self, channel, author), "saying who has a ticket")
        if self.assistant is not None and self.assistant.can_reply(row):
            self.db.set_ticket_ai_paused(ticket_id, True)
            self.db.audit(row["guild_id"], ticket_id, author.id, "ai_paused_staff_replied")

    async def on_assistant_answer(self, channel: Any, row: Any, answer: Any) -> None:
        """After every answer of the AI helper: an urgent problem moves up, and staff are called when it can't solve it."""
        ticket_id, wanted = row["ticket_id"], answer.suggested_priority
        now = row_value(row, "priority") or DEFAULT_PRIORITY
        if wanted in {"high", "urgent"} and PRIORITIES.index(wanted) > PRIORITIES.index(now):
            if self.db.set_priority(ticket_id, wanted, 0):
                background.later(self.sync_channel_name(channel), "renaming a ticket's channel")
        if answer.needs_staff:
            if answer.staff_summary:  # kept for whoever gets the player's next ticket
                told = json.dumps({"summary": answer.staff_summary[:500]})
                self.db.audit(row["guild_id"], ticket_id, 0, "ai_staff_summary", told)
            await self.notify_staff(
                channel.guild,
                channel,
                ticket_id,
                cards.HANDOVER,
                summary=answer.staff_summary,
                priority=wanted if answer.staff_summary or wanted in {"high", "urgent"} else "",
            )
            await self.post_queue_position(channel, row)
        background.later(self.live.refresh(channel), "drawing a ticket card again")

    # ---------------------------------------------------------------- waiting for staff

    def waiting_since(self, row: Any) -> datetime | None:
        """When this ticket started to wait for a person. None while somebody has it or the AI helper is busy with it."""
        if row["claimed_by"]:
            return None
        assistant = self.assistant
        if assistant is not None and assistant.enabled_for(row["guild_id"]) and assistant.can_reply(row):
            return None
        return parse_time(self.db.ticket_ai(row["ticket_id"]).get("handed_off_at") or row["opened_at"])

    def queue_position(self, row: Any) -> tuple[int, int] | None:
        """The place in line and how many are waiting. None when this ticket doesn't wait for staff."""
        waiting = sorted(
            (since, other["ticket_id"])
            for other in self.db.open_tickets(row["guild_id"])
            if (since := self.waiting_since(other)) is not None
        )
        places = [ticket_id for _since, ticket_id in waiting]
        return (places.index(row["ticket_id"]) + 1, len(places)) if row["ticket_id"] in places else None

    def typical_wait(self, guild_id: int) -> float | None:
        """How many minutes it usually takes before staff take a ticket."""
        return collect(self.db, guild_id).average_claim_minutes

    async def post_queue_position(self, channel: Any, row: Any) -> bool:
        """Tells the player their place in line, once their ticket needs a person."""
        place = self.queue_position(self.db.ticket(row["ticket_id"])) if queue_messages_on() else None
        if place is None:
            return False
        card = cards.queue_card(place[0], self.typical_wait(row["guild_id"]), dms=dms_enabled())
        try:
            await channel.send(view=card, allowed_mentions=NOBODY)
        except discord.DiscordException:
            log.info("Could not post the place in line in channel %s", channel.id)
            return False
        return True

    async def nudge_claimer(self, channel: Any, row: Any, now: datetime | None = None) -> bool:
        """Calls whoever has the ticket when the player has waited too long for them."""
        waited = reply_tracker.due_for_nudge(self.db, row, now)
        if waited is None:
            return False
        reply_tracker.mark_nudged(self.db, row, now)
        called = await self.notify_staff(
            channel.guild,
            channel,
            row["ticket_id"],
            "The player is waiting for you",
            f"They wrote {kit.lasting(waited)} ago.",
            only=row["claimed_by"],
        )
        if called:
            told = json.dumps({"minutes": int(waited)})
            self.db.audit(row["guild_id"], row["ticket_id"], 0, "claimed_nudge", told)
        return called

    async def remind_unclaimed(self, guild: Any, channel: Any, row: Any, now: datetime | None = None) -> bool:
        """Calls staff once more when a ticket has waited too long and nobody has it."""
        minutes = unclaimed_reminder_minutes()
        since = self.waiting_since(row) if minutes else None
        if since is None:
            return False
        waited = ((now or utcnow()) - since).total_seconds() / 60
        if waited < minutes or self.db.has_audit(row["ticket_id"], "unclaimed_reminder"):
            return False
        told = json.dumps({"minutes": int(waited)})
        self.db.audit(guild.id, row["ticket_id"], 0, "unclaimed_reminder", told)
        return await self.notify_staff(
            guild,
            channel,
            row["ticket_id"],
            "Nobody has this ticket yet",
            f"It has waited {kit.lasting(waited)}.",
        )

    async def look_after(self, guild: Any) -> None:
        """Every few minutes, for every open ticket: calls staff again when somebody waits too long, asks a player who
        went quiet, and draws the card again. One ticket that goes wrong doesn't stop the others."""
        config = self.db.config(guild.id)
        if not config:
            return
        hours = int(config["inactivity_hours"])
        for row in self.db.open_tickets(guild.id):
            channel = await self.resolve_ticket_channel(guild, row["channel_id"])
            if not isinstance(channel, discord.TextChannel):
                continue
            for step in (
                partial(self.remind_unclaimed, guild, channel, row),
                partial(self.nudge_claimer, channel, row),
                partial(quiet.check, self, channel, row, hours=hours),
                partial(self.refresh_status, channel),
            ):
                try:
                    await step()
                except Exception:
                    log.exception("Looking after ticket %s failed", row["ticket_id"])

    # ---------------------------------------------------------------- calling staff

    def duty_members(self, guild: Any) -> list[discord.Member]:
        """Staff who are on duty and still on the server."""
        if not duty.pings_enabled():
            return []
        found = [guild.get_member(user_id) for user_id, _since in duty.on_duty(self.db, guild.id)]
        return [member for member in found if member is not None]

    def staff_to_call(self, guild: Any) -> list[Any]:
        """Whoever is on duty, or the staff roles when nobody is."""
        roles = [guild.get_role(role_id) for role_id in self.db.configured_permission_role_ids(guild.id)]
        return self.duty_members(guild) or [role for role in roles if role is not None]

    async def notify_staff(
        self,
        guild: Any,
        channel: Any,
        ticket_id: str,
        title: str,
        more: str = "",
        *,
        summary: str = "",
        priority: str = "",
        only: int | None = None,
    ) -> bool:
        """Calls staff to a ticket: `title` says what for. `only` is the one who should come, if they are still here.
        False when nobody could be called."""
        holder = guild.get_member(int(only)) if only else None
        called = [holder] if holder is not None else self.staff_to_call(guild)
        if not called:
            return False
        asked = " ".join(one.mention for one in called)
        card = cards.staff_call(asked, title, more, summary=summary, priority=priority)
        try:
            await channel.send(view=card, allowed_mentions=pings(called))
        except discord.DiscordException as error:
            log.warning("Could not call staff to ticket %s: %s", ticket_id, error)
            return False
        return True

    # ---------------------------------------------------------------- opening one

    async def create(
        self,
        interaction: discord.Interaction,
        issue: str,
        region: str | None,
        details: str,
        files: Sequence[Any] = (),
    ) -> None:
        """Opens a ticket for whoever sent the form, and shows them the way."""
        await interaction.response.defer(ephemeral=True, thinking=True)
        guild = interaction.guild
        try:
            channel = await self._open(
                guild, interaction.user, issue, str(region or "").strip().upper(), details
            )
        except Refused as no:
            await kit.answer(interaction, no.card())
            return
        row = self.db.ticket_by_channel(channel.id)
        if not await self.live.post(channel, row, self.staff_to_call(guild)):
            await self.notify_staff(guild, channel, row["ticket_id"], "A new ticket")
        await kit.answer(
            interaction,
            kit.notice(
                "ok",
                "Your ticket is open",
                "Only you and staff can see it. Everything else happens there.",
                kit.row(cards.open_ticket(channel.jump_url, "Go to your ticket")),
            ),
        )
        if files:
            await self.live.put_files(channel, interaction.user.id, files)
        self.start_assistant(channel, immediately=True)
        if self.assistant is None or not self.assistant.enabled_for(guild.id):
            await self.post_queue_position(channel, row)

    async def _open(self, guild: Any, player: Any, issue: str, region: str, details: str) -> Any:
        """The new ticket's channel, saved. Raises Refused with what stands in the way."""
        if guild is None or region not in TICKET_REGION_VALUES:
            offered = kit.in_words([value for value, _flag, _hint in TICKET_REGIONS], "or")
            raise Refused(f"Pick {offered}", "That's the server you play on.")
        await self._no_other_ticket(guild, player)
        category = self._ready(guild)
        ticket_id = uuid.uuid4().hex[:8].upper()
        writes = discord.PermissionOverwrite(**CAN_WRITE)
        sees = {guild.default_role: discord.PermissionOverwrite(view_channel=False), player: writes}
        if guild.me is not None:
            sees[guild.me] = discord.PermissionOverwrite(
                view_channel=True, send_messages=True, manage_channels=True, attach_files=True
            )
        for role_id in self.db.ticket_access_role_ids(guild.id):
            role = guild.get_role(role_id)
            if role is not None:
                sees[role] = writes
        try:
            channel = await guild.create_text_channel(
                ticket_channel_name(issue, player.name, ticket_id, region=region),
                category=category,
                overwrites=sees,
                topic=ticket_topic(ticket_id, player.id, issue, region),
            )
        except discord.Forbidden:
            log.exception("Discord won't let the bot make a ticket channel on server %s", guild.id)
            raise Refused(
                "I may not make a channel for you",
                "Tell an admin: I need **Manage Channels** in the ticket category.",
            ) from None
        except discord.HTTPException:
            log.exception("Making a ticket channel failed on server %s", guild.id)
            raise Refused("Discord didn't answer", "Try again in a moment.") from None
        now = utcnow().isoformat()
        try:
            self.db.create_ticket(
                ticket_id=ticket_id,
                guild_id=guild.id,
                channel_id=channel.id,
                owner_id=player.id,
                issue=issue,
                region=region,
                opened_at=now,
                last_activity_at=now,
                details=details,
            )
        except Exception:
            log.exception("Could not save ticket %s", ticket_id)
            try:
                await channel.delete(reason="The ticket could not be saved")
            except discord.DiscordException:
                log.exception("Channel %s of a ticket that wasn't saved is still there", channel.id)
            raise Refused(
                "Your ticket couldn't be saved", "Nothing was opened. Try again in a moment."
            ) from None
        return channel

    async def _no_other_ticket(self, guild: Any, player: Any) -> None:
        """One open ticket each. One whose channel is gone doesn't count, and is closed."""
        row = self.db.open_ticket_for_owner(guild.id, player.id)
        if row is None:
            return
        channel = guild.get_channel(row["channel_id"])
        if channel is None:
            try:
                channel = await guild.fetch_channel(row["channel_id"])
            except discord.NotFound:
                self.db.close_orphaned_ticket(row["ticket_id"])
                log.info("Closed ticket %s: its channel is gone", row["ticket_id"])
                return
            except discord.HTTPException as error:
                log.warning("Could not look up ticket channel %s: %s", row["channel_id"], error)
                raise Refused(
                    "Discord didn't answer",
                    "I can't see whether your last ticket is still open. Try again in a moment.",
                ) from None
        raise panel.already_open(channel)

    def _ready(self, guild: Any) -> discord.CategoryChannel:
        """The category for new tickets, once everything a ticket needs is there."""
        config = self.db.config(guild.id)
        if not config or not config["ticket_category"] or not config["logs_channel"]:
            raise panel.not_set_up()
        admin = "Tell an admin. They can pick another one with `/setup tickets`."
        logs = guild.get_channel(config["logs_channel"])
        if not isinstance(logs, discord.TextChannel):
            raise Refused("The ticket log channel is gone", admin)
        category = guild.get_channel(config["ticket_category"])
        if not isinstance(category, discord.CategoryChannel):
            raise Refused("The ticket category is gone", admin)
        allowed = logs.permissions_for(guild.me) if guild.me is not None else None
        missing = [f"**{name}**" for key, name in NEEDED.items() if allowed and not getattr(allowed, key)]
        if missing:
            raise Refused(
                "Tickets can't be saved right now",
                f"Tell an admin: I need {kit.in_words(missing)} in {logs.mention}.",
            )
        return category

    # ---------------------------------------------------------------- its channel and card

    async def refresh_status(self, channel: Any, row: Any = None) -> None:
        """Draws the ticket's card again when something changed, also in the game."""
        await self.live.refresh(channel, row, look_up=True)

    async def sync_channel_name(self, channel: Any, row: Any = None, priority: str | None = None) -> bool:
        """Puts the priority's colour in front of the channel's name. True when the name changed."""
        row = row or self.db.ticket_by_channel(channel.id)
        if row is None:
            return False
        owner = channel.guild.get_member(int(row["owner_id"]))
        wanted = ticket_channel_name(
            str(row["issue"]),
            owner.name if owner else f"user-{row['owner_id']}",
            row["ticket_id"],
            priority or row_value(row, "priority") or DEFAULT_PRIORITY,
            region=row_value(row, "region"),
            own=row_value(row, "channel_name") or "",
        )
        if channel.name == wanted:
            return False
        try:
            await channel.edit(name=wanted, reason="The ticket's priority or name changed")
        except discord.HTTPException as error:
            log.info("Could not rename the channel of ticket %s: %s", row["ticket_id"], error)
            return False
        return True

    async def resolve_ticket_channel(self, guild: Any, channel_id: int) -> Any:
        """The channel of a ticket, also when Discord hasn't sent it yet. None when it's gone (that closes the ticket)
        or can't be looked up right now."""
        channel = guild.get_channel(channel_id)
        if channel is not None:
            return channel
        try:
            return await guild.fetch_channel(channel_id)
        except discord.NotFound:
            self.db.mark_channel_missing(channel_id)
        except discord.HTTPException as error:
            log.warning("Could not look up ticket channel %s: %s", channel_id, error)
        return None
