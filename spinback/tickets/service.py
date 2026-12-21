"""Tickets from start to finish: opening one (region, type and form), staff claims and hand-overs,
the queue, the reimbursement form, closing with a transcript, and the inactivity checks."""

from __future__ import annotations

import asyncio
import gzip
import io
import json
import logging
import os
import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

import discord

from spinback.ai.assistant import (
    AUTO_CLOSE_REASON,
    auto_close_enabled,
    handover_embed,
    says_keep_open,
    staff_wants_close,
    strip_mentions,
    wants_close,
)
from spinback.brand import logo
from spinback.brand.theme import CYAN
from spinback.core.database import Database
from spinback.core.utils import (
    DEFAULT_PRIORITY,
    TICKET_REGION_VALUES,
    TICKET_REGIONS,
    is_ticket,
    parse_ticket_topic,
    staff_member,
    ticket_channel_name,
    ticket_status_title,
    ticket_topic,
    utcnow,
)
from spinback.staff import duty
from spinback.tickets import reply_tracker
from spinback.tickets.player_updates import PlayerUpdates
from spinback.tickets.player_updates import enabled as dms_enabled
from spinback.ui.embeds import embed, feedback_embed, inactivity_indicator, ticket_archive_embed, ticket_embed

REIMBURSE_ISSUE = "reimburse"
REIMBURSE_LABEL = "Reimbursement"
REIMBURSE_PROMPTS = (
    ("Gamertag", "Your PSN or Xbox name", False),
    ("Clan Name", "The clan you belong to, or N/A", False),
    ("Grid Location", "Where it happened, for example the A1 monument area", False),
    ("What Happened", "What went wrong and what you lost, with dates if you can", True),
)


def reimbursement_details(answers: dict[str, str]) -> str:
    """Turn the reimbursement form into the ticket's initial report."""
    lines: list[str] = []
    for label, _hint, _paragraph in REIMBURSE_PROMPTS:
        value = " ".join(str(answers.get(label, "") or "").split())
        lines.append(f"{label}: {value or 'Not provided'}")
    return "\n".join(lines)


class ReimburseModal(discord.ui.Modal, title="Reimbursement request"):
    """The four-question form that opens a reimbursement ticket."""

    def __init__(self, service: TicketService, region: str | None = None):
        super().__init__(timeout=900.0)
        self.service = service
        self.region = region
        self.inputs: dict[str, discord.ui.TextInput] = {}
        self.region_field: discord.ui.TextInput | None = None
        if region is None:
            self.region_field = discord.ui.TextInput(
                label="Region",
                placeholder="EU or NA",
                default="EU",
                max_length=8,
                required=True,
            )
            self.add_item(self.region_field)
        for label, hint, paragraph in REIMBURSE_PROMPTS:
            field = discord.ui.TextInput(
                label=label,
                placeholder=hint,
                style=discord.TextStyle.paragraph if paragraph else discord.TextStyle.short,
                max_length=600 if paragraph else 100,
                required=label != "Clan Name",
            )
            self.inputs[label] = field
            self.add_item(field)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        answers = {label: str(field.value or "") for label, field in self.inputs.items()}
        await self.service.create(
            interaction,
            REIMBURSE_ISSUE,
            REIMBURSE_LABEL,
            self.region or str(self.region_field.value or "EU"),
            reimbursement_details(answers),
        )


log = logging.getLogger(__name__)


def transcript_file(channel_name: str, text: str, limit: int) -> tuple[str, bytes]:
    """Return the archive filename and bytes, gzipping a transcript too big to upload as text."""
    data = text.encode("utf-8")
    if len(data) <= limit:
        return f"{channel_name}-transcript.txt", data
    return f"{channel_name}-transcript.txt.gz", gzip.compress(data)


def _spawn(coro) -> None:
    """Run a coroutine in the background; outside an event loop (tests) it is simply dropped."""
    try:
        asyncio.get_running_loop().create_task(coro)
    except RuntimeError:
        coro.close()


def unclaimed_reminder_minutes() -> int:
    """UNCLAIMED_REMINDER_MINUTES (default 30; 0 turns the reminder off)."""
    try:
        return max(0, int(os.getenv("UNCLAIMED_REMINDER_MINUTES", "30")))
    except ValueError:
        return 30


def queue_messages_on() -> bool:
    """QUEUE_POSITION (default on): tell players their place in line when their ticket needs staff."""
    return os.getenv("QUEUE_POSITION", "1").strip().lower() not in {"0", "off", "false", "no"}


def queue_embed(position: int, waiting: int, typical_minutes: float | None, dms: bool) -> discord.Embed:
    """The player-facing "you're in line" card."""
    from spinback.brand.theme import SKY
    from spinback.staff.stats import format_duration

    if position <= 1:
        headline = "You're **next in line**."
    else:
        headline = f"You're **#{position}** in line ({waiting} tickets waiting)."
    lines = [headline]
    if typical_minutes is not None and typical_minutes >= 1:
        lines.append(f"Staff usually pick up a ticket in about **{format_duration(typical_minutes)}**.")
    lines.append("You don't need to do anything. Add any extra details or screenshots here while you wait.")
    if dms:
        lines.append("📬 I'll DM you when a staff member takes it, so you can leave this channel.")
    card = discord.Embed(title="🕒 Waiting for staff", description="\n".join(lines), colour=SKY)
    card.set_footer(text="Your place updates as staff work through the queue")
    return card


def _member(guild, user_id):
    """The guild member with this ID, or None (also for test doubles without a member cache)."""
    get_member = getattr(guild, "get_member", None)
    return get_member(int(user_id)) if callable(get_member) else None


def bot_was_tagged(message: discord.Message) -> bool:
    """True when the message @mentions the bot itself (not a role, and not a reply ping alone)."""
    me = getattr(getattr(message, "guild", None), "me", None)
    if me is None:
        return False
    return f"<@{me.id}>" in (message.content or "") or f"<@!{me.id}>" in (message.content or "")


def _row_value(row, key: str):
    """Read an optional column from a sqlite row or dict."""
    try:
        return row[key]
    except (IndexError, KeyError, TypeError):
        return None


async def _respond(interaction, *args, **kwargs):
    """Answer once, using a follow-up when a handler already deferred."""
    if interaction.response.is_done():
        followup = getattr(interaction, "followup", None)
        if followup is None:
            return None
        return await followup.send(*args, **kwargs)

    return await interaction.response.send_message(*args, **kwargs)


async def _followup(interaction, *args, **kwargs):
    """Send a follow-up only when the caller is a user-facing interaction."""
    followup = getattr(interaction, "followup", None)
    if followup is None:
        return None
    try:
        return await followup.send(*args, **kwargs)
    except discord.HTTPException as error:
        # The ticket channel was just deleted (a normal close), so there is nowhere left to reply.
        # Discord reports that as 404 or as 400 "Unknown Channel" (code 10003).
        if error.status != 404 and getattr(error, "code", 0) != 10003:
            raise
        log.debug("Skipped a follow-up: its channel no longer exists")
        return None


STAFF_CLOSE_REASON = "Closed by staff in the ticket"
DEFAULT_CLOSE_GRACE = 10.0
KEEP_OPEN_ID = "spinback:ticket:keep_open"


def close_grace_seconds() -> float:
    """Seconds between "closing your ticket" and the close, while Keep it open can stop it
    (CLOSE_GRACE_SECONDS, default 10, 0 to close straight away, at most 60)."""
    try:
        value = float(os.getenv("CLOSE_GRACE_SECONDS", DEFAULT_CLOSE_GRACE))
    except ValueError:
        return DEFAULT_CLOSE_GRACE
    return max(0.0, min(value, 60.0))


class KeepOpenView(discord.ui.View):
    """The Keep it open button on the goodbye card, live only during the close countdown."""

    def __init__(self, service: TicketService, grace: float) -> None:
        super().__init__(timeout=grace + 5)
        self.service = service

    @discord.ui.button(
        label="Keep it open", emoji="✋", style=discord.ButtonStyle.secondary, custom_id=KEEP_OPEN_ID
    )
    async def keep(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        result = self.service.keep_open(getattr(interaction.channel, "id", 0), interaction.user)
        if result == "denied":
            await interaction.response.send_message(
                "🔒 Only the player who opened this ticket or staff can keep it open.", ephemeral=True
            )
        elif result == "nothing":
            await interaction.response.send_message("ℹ️ This ticket isn't closing any more.", ephemeral=True)
        else:
            await interaction.response.send_message("✋ Got it, I won't close it.", ephemeral=True)


class TicketService:
    """Own ticket creation, staff notification, transcript, and closure flows."""

    def __init__(self, database: Database, assistant=None) -> None:
        self.db = database
        self.assistant = assistant
        self.updates = PlayerUpdates()  # DMs that keep the ticket owner in the loop
        self.close_grace = close_grace_seconds()  # how long "Keep it open" stays pressable before closing
        self._closing: dict[int, asyncio.Event] = {}  # channel id -> set when someone presses Keep it open
        self._committed: set[int] = set()  # channels whose countdown ended and are being closed now

    def start_assistant(self, channel: discord.TextChannel, row=None, *, immediately: bool = False) -> None:
        """Let the AI helper answer in a ticket in the background, if it is switched on there."""
        if self.assistant is None:
            return
        row = row or self.db.ticket_by_channel(channel.id)
        self.assistant.schedule(channel, row, self.on_assistant_answer, delay=0 if immediately else None)

    def on_ticket_message(self, message: discord.Message, row) -> None:
        """Route one message in a ticket.

        - Anyone who tags the bot gets an AI answer (staff get a staff-facing one).
        - The owner chatting gets the automatic AI reply.
        - The first staff message claims an unclaimed ticket and makes the AI step back.
        """
        is_owner = message.author.id == row["owner_id"]
        # In their own ticket the owner is the player, even when they are also staff.
        is_staff = staff_member(message.author, self.db) and not is_owner
        text = strip_mentions(getattr(message, "content", "") or "")
        channel_id = getattr(getattr(message, "channel", None), "id", None)
        if channel_id in self._closing and (is_owner or is_staff) and says_keep_open(text):
            self.keep_open(channel_id, message.author)  # typing "wait, don't close" works like the button
            return
        if (
            is_owner
            and auto_close_enabled()
            and wants_close(strip_mentions(getattr(message, "content", "") or ""))
        ):
            _spawn(self.close_on_request(message.channel, row))
            return
        if is_staff and staff_wants_close(strip_mentions(getattr(message, "content", "") or "")):
            _spawn(self.close_on_request(message.channel, row, by_staff=message.author.id))
            return
        if self.assistant is not None and bot_was_tagged(message):
            if self.assistant.can_answer_mention(row):
                _spawn(
                    self.assistant.answer_mention(
                        message, row, from_staff=is_staff, on_answer=self.on_assistant_answer
                    )
                )
            return
        if is_owner:
            self.updates.owner_wrote(row["ticket_id"])
            reply_tracker.player_wrote(self.db, row)
            self.start_assistant(message.channel, row)
            return
        if not is_staff:
            return
        reply_tracker.staff_wrote(self.db, row)
        owner = _member(getattr(message, "guild", None), row["owner_id"])
        _spawn(self.updates.staff_replied(owner, message, row["ticket_id"]))
        if not row["claimed_by"]:
            self.auto_claim(message, row)
        if self.assistant is not None and self.assistant.can_reply(row):
            self.db.set_ticket_ai_paused(row["ticket_id"], True)
            self.db.audit(row["guild_id"], row["ticket_id"], message.author.id, "ai_paused_staff_replied")

    def keep_open(self, channel_id: int, member) -> str:
        """Someone pressed Keep it open during a close countdown: 'cancelled', 'denied' (only the ticket's
        owner or staff may) or 'nothing' (no countdown is running)."""
        event = self._closing.get(channel_id)
        row = self.db.ticket_by_channel(channel_id)
        if event is None or row is None or event.is_set() or channel_id in self._committed:
            return "nothing"
        if int(row["owner_id"]) != getattr(member, "id", None) and not staff_member(member, self.db):
            return "denied"
        event.set()
        return "cancelled"

    async def close_on_request(
        self, channel, row, by_staff: int | None = None, *, from_ai: bool = False
    ) -> None:
        """The owner (or a staff member, by_staff) asked to close the ticket: say goodbye with a Keep it open
        button, wait close_grace seconds, then close it the usual way (archive, then delete the channel)."""
        fresh = self.db.ticket_by_channel(channel.id)
        if fresh is None or fresh["status"] not in {"open", "close_requested"} or channel.id in self._closing:
            return
        cancel = self._closing[channel.id] = asyncio.Event()
        cancel_pending = getattr(self.assistant, "cancel_pending", None)
        if cancel_pending is not None:
            cancel_pending(
                channel.id
            )  # an AI reply still waiting must not close the ticket behind the countdown
        try:
            await self._close_after_grace(channel, row, by_staff, cancel, from_ai)
        finally:
            self._closing.pop(channel.id, None)
            self._committed.discard(channel.id)

    async def _close_after_grace(
        self, channel, row, by_staff: int | None, cancel: asyncio.Event, from_ai: bool = False
    ) -> None:
        seconds = max(0, round(self.close_grace))
        if from_ai:
            text = "🔒 Closing this ticket."
        elif by_staff:
            text = "🔒 Closing this ticket, as staff asked."
        else:
            text = "👋 No problem, closing your ticket now. Thanks for reaching out, and good luck out there!"
        if seconds:
            text += f"\n-# Closing in {seconds} seconds. Press **Keep it open** if this was a mistake."
        box = discord.Embed(description=text, colour=CYAN)
        posted = None
        try:
            kwargs = {"embed": box, "allowed_mentions": discord.AllowedMentions.none()}
            if self.close_grace > 0:
                kwargs["view"] = KeepOpenView(self, self.close_grace)
            posted = await channel.send(**kwargs)
        except discord.DiscordException:
            log.warning("Could not post the goodbye in %s", channel.id)
        if self.close_grace > 0:
            try:
                await asyncio.wait_for(cancel.wait(), self.close_grace)
            except TimeoutError:
                pass
        if posted is not None and self.close_grace > 0:
            try:
                await posted.edit(view=None)
            except (discord.DiscordException, AttributeError):
                log.debug("Could not remove the Keep it open button in %s", channel.id)
        if cancel.is_set():
            self.db.audit(
                row["guild_id"], row["ticket_id"], by_staff or int(row["owner_id"]), "ai_close_cancelled"
            )
            try:
                await channel.send(
                    "👍 Okay, this ticket is staying open.", allowed_mentions=discord.AllowedMentions.none()
                )
            except discord.DiscordException:
                log.warning("Could not post the keep-open note in %s", channel.id)
            return
        self._committed.add(channel.id)  # from here a Keep it open press is too late
        reason = STAFF_CLOSE_REASON if by_staff else AUTO_CLOSE_REASON
        if not from_ai:  # the AI already recorded its own close
            self.db.audit(
                row["guild_id"],
                row["ticket_id"],
                by_staff or int(row["owner_id"]),
                "staff_typed_close" if by_staff else "ai_auto_closed",
            )
        try:
            await self.close_system(channel.guild, channel, reason)
        except Exception:
            log.exception("Could not close ticket %s on request", row["ticket_id"])
        after = self.db.ticket_by_channel(channel.id)
        if after is not None and after["status"] in {"open", "close_requested"}:
            log.warning(
                "Ticket %s is still open after the owner asked to close it (is the ticket logs channel set "
                "in /dashboard, and can the bot post there and delete this channel?)",
                row["ticket_id"],
            )
            try:
                await channel.send(
                    "⚠️ I couldn't close this ticket by myself. Staff have been asked to close it.",
                    allowed_mentions=discord.AllowedMentions.none(),
                )
                await self.notify_staff(
                    channel.guild,
                    channel,
                    row["ticket_id"],
                    notice="Staff asked to close this ticket"
                    if by_staff
                    else "The player asked to close this ticket",
                )
            except Exception:
                log.warning("Could not tell staff that ticket %s should be closed", row["ticket_id"])

    def waiting_since(self, row):
        """When this ticket started waiting for a person, or None while nobody needs to step in yet
        (it is claimed, or the AI is still helping the player)."""
        if row["claimed_by"]:
            return None
        assistant = self.assistant
        if assistant is not None and assistant.enabled_for(row["guild_id"]) and assistant.can_reply(row):
            return None
        state = self.db.ticket_ai(row["ticket_id"])
        stamp = state.get("handed_off_at") or row["opened_at"]
        try:
            moment = datetime.fromisoformat(str(stamp))
        except (TypeError, ValueError):
            return None
        return moment if moment.tzinfo else moment.replace(tzinfo=UTC)

    def queue_position(self, row) -> tuple[int, int] | None:
        """(place, how many are waiting) among tickets that need a person, or None if this one doesn't."""
        if self.waiting_since(row) is None:
            return None
        waiting = []
        for other in self.db.open_tickets(row["guild_id"]):
            try:
                since = self.waiting_since(other)
            except Exception:
                log.debug("Could not read the queue state of %s", other["ticket_id"])
                continue
            if since is not None:
                waiting.append((since, other["ticket_id"]))
        waiting.sort()
        ids = [ticket_id for _, ticket_id in waiting]
        if row["ticket_id"] not in ids:
            return None
        return ids.index(row["ticket_id"]) + 1, len(ids)

    def typical_wait(self, guild_id: int) -> float | None:
        """Average minutes before staff claim a ticket on this server."""
        from spinback.staff.stats import collect

        try:
            return collect(self.db, guild_id).average_claim_minutes
        except Exception:
            log.debug("Could not work out the typical wait for %s", guild_id)
            return None

    async def post_queue_position(self, channel, row) -> bool:
        """Tell the player where they are in line, once their ticket needs a person."""
        if not queue_messages_on():
            return False
        fresh = self.db.ticket(row["ticket_id"]) or row
        place = self.queue_position(fresh)
        if place is None:
            return False
        card = queue_embed(place[0], place[1], self.typical_wait(row["guild_id"]), dms_enabled())
        try:
            await channel.send(embed=card, allowed_mentions=discord.AllowedMentions.none())
        except discord.DiscordException:
            log.info("Could not post the queue position in %s", getattr(channel, "id", "?"))
            return False
        return True

    async def nudge_claimer(self, channel, row, now=None) -> bool:
        """Ping only the staff member who has the ticket when the player has waited too long on them."""
        waited = reply_tracker.due_for_nudge(self.db, row, now)
        if waited is None:
            return False
        reply_tracker.mark_nudged(self.db, row, now)
        try:
            await channel.send(
                reply_tracker.nudge_text(int(row["claimed_by"]), int(row["owner_id"]), waited),
                allowed_mentions=discord.AllowedMentions(users=[discord.Object(id=int(row["claimed_by"]))]),
            )
        except discord.DiscordException:
            log.info("Could not nudge the claimer in %s", getattr(channel, "id", "?"))
            return False
        self.db.audit(
            row["guild_id"], row["ticket_id"], 0, "claimed_nudge", json.dumps({"minutes": int(waited)})
        )
        return True

    async def remind_unclaimed(self, guild, channel, row, now=None) -> bool:
        """Ping staff once when a ticket that needs a person has waited too long with nobody on it."""
        minutes = unclaimed_reminder_minutes()
        since = self.waiting_since(row) if minutes > 0 else None
        if since is None:
            return False
        waited = ((now or utcnow()) - since).total_seconds() / 60
        if waited < minutes or self.db.has_audit(row["ticket_id"], "unclaimed_reminder"):
            return False
        self.db.audit(
            guild.id, row["ticket_id"], 0, "unclaimed_reminder", json.dumps({"minutes": int(waited)})
        )
        label = f"{int(waited)} min" if waited < 120 else f"{int(waited // 60)} h"
        return await self.notify_staff(
            guild, channel, row["ticket_id"], notice=f"⏰ This ticket has waited {label} with nobody on it"
        )

    def auto_claim(self, message: discord.Message, row) -> bool:
        """The first staff member to answer takes the ticket, so nobody has to press Claim."""
        state, _previous = self.db.assign_ticket(
            row["ticket_id"], message.author.id, actor_id=message.author.id, allow_reassign=False
        )
        if state != "assigned":
            return False
        _spawn(self._announce_claim(message))
        return True

    async def _announce_claim(self, message: discord.Message) -> None:
        try:
            await message.channel.send(
                f"🙋 {message.author.mention} is handling this ticket.",
                allowed_mentions=discord.AllowedMentions.none(),
            )
        except discord.DiscordException:
            log.info("Could not announce the auto-claim in %s", message.channel.id)

    async def on_assistant_answer(self, channel: discord.TextChannel, row, answer) -> None:
        """After an AI reply: raise the priority for urgent reports, and hand over to staff when asked."""
        current = str(row["priority"] if "priority" in row.keys() and row["priority"] else "normal")
        rank = {"low": 0, "normal": 1, "high": 2, "urgent": 3}
        if rank.get(answer.suggested_priority, 1) >= 2 and rank[answer.suggested_priority] > rank.get(
            current, 1
        ):
            if self.db.set_priority(row["ticket_id"], answer.suggested_priority, 0):
                try:
                    await self.sync_channel_name(channel, row, answer.suggested_priority)
                except discord.DiscordException:
                    log.warning("Could not rename %s after the AI raised its priority", channel.id)
        if not answer.needs_staff:
            return
        notice = "The AI helper handed this ticket over to staff"
        if answer.suggested_priority in {"high", "urgent"}:
            notice += f" ({answer.suggested_priority} priority)"
        if answer.staff_summary:
            # Kept so the player's next ticket (and its staff) can see what this one was about.
            self.db.audit(
                row["guild_id"],
                row["ticket_id"],
                0,
                "ai_staff_summary",
                json.dumps({"summary": answer.staff_summary[:500]}),
            )
        # One message for staff: the ping and the handover card together, so the chat stays tidy.
        card = (
            handover_embed(answer.staff_summary, answer.suggested_priority) if answer.staff_summary else None
        )
        sent = await self.notify_staff(channel.guild, channel, row["ticket_id"], notice=notice, embed=card)
        if not sent and card is not None:
            try:
                await channel.send(embed=card, allowed_mentions=discord.AllowedMentions.none())
            except discord.DiscordException:
                log.warning("Could not post the assistant's staff summary in %s", channel.id)
        await self.post_queue_position(channel, row)

    async def create(
        self,
        interaction: discord.Interaction,
        issue: str,
        label: str,
        region: str,
        details: str,
    ) -> None:
        """Create one private ticket, then save and announce it safely."""
        guild = interaction.guild
        if not interaction.response.is_done():
            await interaction.response.defer(ephemeral=True)

        if not guild or str(region).strip().upper() not in TICKET_REGION_VALUES:
            offered = " or ".join(value for value, _, _ in TICKET_REGIONS)
            await interaction.followup.send(
                f"❌ Choose {offered} support and try again.",
                ephemeral=True,
            )
            return
        region = str(region).strip().upper()

        config = self.db.config(guild.id)
        existing = self.db.open_ticket_for_owner(guild.id, interaction.user.id)
        if existing:
            existing_channel = guild.get_channel(existing["channel_id"])
            if existing_channel:
                await interaction.followup.send(
                    f"📌 You already have an open ticket: {existing_channel.mention}",
                    ephemeral=True,
                )
                return

            try:
                existing_channel = await guild.fetch_channel(existing["channel_id"])
            except discord.NotFound:
                self.db.close_orphaned_ticket(existing["ticket_id"])
                log.info(
                    "Closed orphaned ticket %s after Discord confirmed its channel is missing",
                    existing["ticket_id"],
                )
            except discord.Forbidden:
                await interaction.followup.send(
                    "⚠️ I cannot verify your existing ticket channel. "
                    "Please contact staff before opening another ticket.",
                    ephemeral=True,
                )
                return
            except discord.HTTPException as error:
                log.warning(
                    "Could not verify existing ticket channel %s: %s",
                    existing["channel_id"],
                    error,
                )
                await interaction.followup.send(
                    "⏳ I could not verify your existing ticket right now. Please try again shortly.",
                    ephemeral=True,
                )
                return
            else:
                await interaction.followup.send(
                    f"📌 You already have an open ticket: {existing_channel.mention}",
                    ephemeral=True,
                )
                return

        if not config or not config["ticket_category"] or not config["logs_channel"]:
            await interaction.followup.send(
                "⚠️ Tickets are not set up yet. Ask an admin to configure the panel, logs, "
                "and category in `/dashboard`.",
                ephemeral=True,
            )
            return

        logs_channel = guild.get_channel(config["logs_channel"])
        if not isinstance(logs_channel, discord.TextChannel):
            await interaction.followup.send(
                "❌ The configured ticket transcript channel is missing. "
                "Ask an admin to update `/dashboard` before opening a ticket.",
                ephemeral=True,
            )
            return

        if guild.me:
            archive_permissions = logs_channel.permissions_for(guild.me)
            required_permissions = (
                ("view_channel", "View Channel"),
                ("send_messages", "Send Messages"),
                ("embed_links", "Embed Links"),
                ("attach_files", "Attach Files"),
            )
            missing_permissions = [
                label for name, label in required_permissions if not getattr(archive_permissions, name)
            ]
            if missing_permissions:
                missing = ", ".join(missing_permissions)
                await interaction.followup.send(
                    f"⚠️ The ticket transcript channel is missing bot permissions: {missing}. "
                    "Ask an admin to update `/dashboard` or the channel permissions.",
                    ephemeral=True,
                )
                return

        category = guild.get_channel(config["ticket_category"])
        if not isinstance(category, discord.CategoryChannel):
            await interaction.followup.send(
                "❌ The configured ticket category is missing. Ask an admin to update `/dashboard`.",
                ephemeral=True,
            )
            return

        ticket_id = uuid.uuid4().hex[:8].upper()
        overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            interaction.user: discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                read_message_history=True,
                attach_files=True,
            ),
        }
        if guild.me:
            overwrites[guild.me] = discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                manage_channels=True,
                attach_files=True,
            )

        role_ids = set(self.db.ticket_access_role_ids(guild.id))
        for role_id in role_ids:
            role = guild.get_role(role_id)
            if role:
                overwrites[role] = discord.PermissionOverwrite(
                    view_channel=True,
                    send_messages=True,
                    read_message_history=True,
                    attach_files=True,
                )

        channel_name = ticket_channel_name(
            issue,
            interaction.user.name,
            ticket_id,
            region=region,
        )
        try:
            channel = await guild.create_text_channel(
                channel_name,
                category=category,
                overwrites=overwrites,
                topic=ticket_topic(ticket_id, interaction.user.id, issue, region),
            )
        except discord.Forbidden:
            log.exception("Ticket channel creation was denied for guild %s", guild.id)
            await interaction.followup.send(
                "❌ I could not create your private ticket channel. Ask staff to check the bot’s "
                "Manage Channels permission and category access.",
                ephemeral=True,
            )
            return
        except discord.HTTPException as error:
            log.exception(
                "Ticket channel creation failed for guild %s: %s",
                guild.id,
                error,
            )
            await interaction.followup.send(
                "⚠️ Discord could not create your ticket right now. "
                "Please try again shortly or contact staff.",
                ephemeral=True,
            )
            return

        try:
            self.db.create_ticket(
                ticket_id=ticket_id,
                guild_id=guild.id,
                channel_id=channel.id,
                owner_id=interaction.user.id,
                issue=issue,
                region=region,
                opened_at=utcnow().isoformat(),
                last_activity_at=utcnow().isoformat(),
                details=details,
            )
        except Exception as error:
            log.exception(
                "Could not save ticket %s after creating channel %s: %s",
                ticket_id,
                channel.id,
                error,
            )
            try:
                await channel.delete(reason="Ticket record could not be saved")
            except discord.DiscordException:
                log.exception(
                    "Could not remove orphaned channel %s after ticket database failure",
                    channel.id,
                )
            await interaction.followup.send(
                "❌ I could not save the ticket record, so the request was not opened. "
                "Please try again; if a ticket channel remains, contact staff.",
                ephemeral=True,
            )
            return

        from spinback.tickets.tools import TicketControls

        welcome = ticket_embed(
            issue,
            region,
            details,
            requester=f"{interaction.user.mention} ({interaction.user.display_name})",
            ticket_id=ticket_id,
            guild_id=guild.id,
            database=self.db,
        )
        welcome.title = f"🎫 {label} • Private support ticket"
        welcome.description = (
            f"👋 Welcome {interaction.user.mention}! Only you and staff can see this channel.\n"
            "Add screenshots or clips here, they help us sort it faster.\n\n"
            "📣 **Get staff** calls a person · 🔒 **Close** when you're sorted"
        )
        if self.assistant is not None and self.assistant.enabled_for(guild.id):
            welcome.description += (
                "\n\n🤖 **The AI helper will reply in a moment.** It answers quick questions and gathers "
                "what staff need. Tag the bot any time to ask it something. A real staff member still reads "
                "every ticket."
            )
        welcome.set_footer(text=f"🆔 Ticket {ticket_id} • Please keep replies in this channel")

        rce = getattr(self.assistant, "rce", None)
        if rce is not None and rce.configured:
            profile = await rce.player(guild.id, interaction.user.id)
            if profile is not None:
                welcome.add_field(name="In game (from the RCE bot)", value=profile.line(), inline=False)
                if profile.store is not None and (
                    issue in {"shop", "billing", REIMBURSE_ISSUE} or profile.store.orders
                ):
                    welcome.add_field(name="Store", value=profile.store.line()[:1024], inline=False)

        welcome_sent = False
        try:
            await channel.send(
                content=interaction.user.mention,
                embed=welcome,
                view=TicketControls(self),
                file=logo.logo_file(guild.id, self.db),
            )
            welcome_sent = True
        except discord.DiscordException:
            log.exception(
                "Ticket %s was created but its welcome message could not be posted",
                ticket_id,
            )

        staff_notified = await self.notify_staff(guild, channel, ticket_id)
        confirmation = f"✅ Ticket **{ticket_id}** created: {channel.mention}"
        if not welcome_sent:
            confirmation += (
                " — staff need to review the channel because I could not post its welcome controls."
            )
        elif not staff_notified:
            confirmation += " — the staff ping could not be delivered; please contact staff directly."

        await interaction.followup.send(confirmation, ephemeral=True)
        if welcome_sent:
            self.start_assistant(channel, immediately=True)
            assistant = self.assistant
            if assistant is None or not assistant.enabled_for(guild.id):
                # No AI on this server: the ticket waits for staff straight away.
                created = self.db.ticket(ticket_id)
                if created is not None:
                    await self.post_queue_position(channel, created)

    def duty_members(self, guild: discord.Guild) -> list[discord.Member]:
        """Staff on duty who are still in the server (none when DUTY_PINGS=0)."""
        if not duty.pings_enabled():
            return []
        try:
            current = duty.on_duty(self.db, guild.id)
        except Exception:
            log.exception("Could not read who is on duty in %s", guild.id)
            return []
        members = [guild.get_member(user_id) for user_id, _ in current]
        return [member for member in members if member is not None]

    async def notify_staff(
        self,
        guild: discord.Guild,
        channel: discord.TextChannel,
        ticket_id: str,
        notice: str = "A support ticket needs attention",
        embed: discord.Embed | None = None,
    ) -> bool:
        """Ping the on-duty staff, or the configured staff roles when nobody is on duty (with an optional card)."""
        on_duty = self.duty_members(guild)
        if on_duty:
            mentions = " ".join(member.mention for member in on_duty)
            allowed = discord.AllowedMentions(roles=False, users=on_duty, everyone=False)
        else:
            roles = [guild.get_role(role_id) for role_id in self.db.configured_permission_role_ids(guild.id)]
            roles = [role for role in roles if role]
            if not roles:
                return False
            mentions = " ".join(role.mention for role in roles)
            allowed = discord.AllowedMentions(roles=True)

        message = f"📣 {mentions} — {notice} (ticket **{ticket_id}**)."
        try:
            extra = {"embed": embed} if embed is not None else {}
            await channel.send(message, allowed_mentions=allowed, **extra)
            return True
        except discord.DiscordException as error:
            log.warning("Staff notification failed for ticket %s: %s", ticket_id, error)
            return False

    async def transcript(
        self, channel: discord.TextChannel, *, closed_by=None, reason: str | None = None
    ) -> str:
        """Render a complete, oldest-first plain-text transcript for a ticket.

        closed_by and reason are passed while the ticket is being closed, so Final Status says who closed it.
        """
        from spinback.tickets.transcript import render

        messages = [message async for message in channel.history(limit=None, oldest_first=True)]

        data = parse_ticket_topic(channel)
        ticket = self.db.ticket(data.get("id", str(channel.id)))
        return await render(messages, channel, data, ticket, closed_by=closed_by, reason=reason)

    async def request_feedback(self, owner: discord.Member | None, ticket_id: str) -> bool:
        """Privately ask the ticket owner to rate the support they received."""
        if owner is None:
            return False

        from spinback.ui.views import TicketFeedbackView

        try:
            await owner.send(embed=feedback_embed(), view=TicketFeedbackView(self, ticket_id))
        except discord.DiscordException as error:
            log.info("Could not send the feedback request for ticket %s: %s", ticket_id, error)
            return False
        return True

    async def close_system(
        self,
        guild: discord.Guild,
        channel: discord.TextChannel,
        reason: str,
    ) -> None:
        """Close an inactive ticket from the scheduled system loop."""
        row = self.db.ticket_by_channel(channel.id)
        if not row:
            return

        interaction_proxy = SimpleNamespace(
            channel=channel,
            guild=guild,
            user=guild.me,
            response=SimpleNamespace(is_done=lambda: True),
        )
        await self.close(interaction_proxy, reason, allow_owner=True)

    async def refresh_status(self, channel: discord.TextChannel, row=None) -> None:
        """Refresh the inactivity indicator and controls on one active ticket."""
        row = row or self.db.ticket_by_channel(channel.id)
        if not row:
            return

        config = self.db.config(row["guild_id"])
        threshold = int(config["inactivity_hours"] if config else 24)
        indicator, duration = inactivity_indicator(
            row["last_activity_at"],
            threshold,
            bool(row["owner_left"]),
        )

        try:
            async for message in channel.history(limit=20, oldest_first=True):
                if message.author != channel.guild.me or not message.embeds:
                    continue

                original_embed = message.embeds[0]
                ticket_embed = original_embed.copy()
                ticket_embed.title = ticket_status_title(ticket_embed.title, indicator)
                for index, field in enumerate(ticket_embed.fields):
                    status_fields = {
                        "🟢 Status",
                        "🟡 Status",
                        "🔴 Status",
                        "🟣 Status",
                        "Activity",
                        "🕒 Activity",
                    }
                    if field.name in status_fields:
                        ticket_embed.set_field_at(
                            index,
                            name=field.name,
                            value=f"Inactive for **{duration}**",
                            inline=True,
                        )

                if ticket_embed.to_dict() == original_embed.to_dict():
                    return

                from spinback.tickets.tools import TicketControls

                await message.edit(embed=ticket_embed, view=TicketControls(self))
                return
        except discord.DiscordException:
            log.info("Could not refresh status for %s", row["ticket_id"], exc_info=True)

    async def sync_channel_name(
        self, channel: discord.TextChannel, row=None, priority: str | None = None
    ) -> bool:
        """Rename a ticket channel so its urgency marker matches the triage state."""
        row = row or self.db.ticket_by_channel(channel.id)
        if not row:
            return False

        owner = channel.guild.get_member(int(row["owner_id"])) if row["owner_id"] else None
        owner_slug = getattr(owner, "name", None) or f"user-{int(row['owner_id'] or 0)}"
        try:
            row_region = str(row["region"])
        except (IndexError, KeyError, TypeError):
            row_region = None
        wanted = ticket_channel_name(
            str(row["issue"]),
            owner_slug,
            str(row["ticket_id"]),
            priority or str(row["priority"] or DEFAULT_PRIORITY),
            region=row_region,
        )
        if channel.name == wanted:
            return False

        try:
            await channel.edit(name=wanted, reason="Ticket priority changed")
        except (discord.Forbidden, discord.HTTPException):
            log.info("Could not rename ticket channel %s", row["ticket_id"], exc_info=True)
            return False
        return True

    async def resolve_ticket_channel(
        self,
        guild: discord.Guild,
        channel_id: int,
    ) -> discord.abc.GuildChannel | None:
        """Resolve a cached or uncached channel without deleting on API uncertainty."""
        channel = guild.get_channel(channel_id)
        if channel is not None:
            return channel

        try:
            return await guild.fetch_channel(channel_id)
        except discord.NotFound:
            self.db.mark_channel_missing(channel_id)
            return None
        except discord.HTTPException as error:
            log.warning(
                "Could not resolve ticket channel %s: %s",
                channel_id,
                error,
            )
            return None

    async def close_owner_from_dm(
        self,
        interaction: discord.Interaction,
        ticket_id: str,
        reason: str,
    ) -> None:
        """Route an owner's private inactivity-close action through normal archiving."""
        if not interaction.response.is_done():
            await interaction.response.defer(ephemeral=True)

        row = self.db.ticket(ticket_id)
        guild = interaction.client.get_guild(row["guild_id"]) if row else None
        channel = await self.resolve_ticket_channel(guild, row["channel_id"]) if guild and row else None
        if not row or not guild or not isinstance(channel, discord.TextChannel):
            await _respond(
                interaction,
                "⚠️ This ticket is closed or its channel is currently unavailable.",
                ephemeral=True,
            )
            return

        interaction_proxy = SimpleNamespace(
            channel=channel,
            guild=guild,
            user=interaction.user,
            response=interaction.response,
            followup=interaction.followup,
        )
        await self.close(interaction_proxy, reason, allow_owner=True)

    async def close(
        self,
        interaction,
        reason: str,
        allow_owner: bool = False,
    ) -> None:
        """Archive before marking closed or deleting the channel."""
        channel = interaction.channel
        if not isinstance(channel, discord.TextChannel) or not is_ticket(channel):
            await _respond(
                interaction,
                "❌ This only works inside an active ticket.",
                ephemeral=True,
            )
            return

        row = self.db.ticket_by_channel(channel.id)
        if not row:
            await _respond(
                interaction,
                "⚠️ This ticket is already closed or unavailable.",
                ephemeral=True,
            )
            return

        if not staff_member(interaction.user, self.db) and not allow_owner:
            await _respond(
                interaction,
                "🔒 Only ticket staff can close tickets.",
                ephemeral=True,
            )
            return

        guild = interaction.guild
        if not guild:
            await _respond(
                interaction,
                "❌ This ticket cannot be archived outside its server.",
                ephemeral=True,
            )
            return

        data = parse_ticket_topic(channel)
        config = self.db.config(guild.id)
        archive = guild.get_channel(config["logs_channel"]) if config else None
        if not isinstance(archive, discord.TextChannel):
            await _respond(
                interaction,
                "❌ The ticket logs channel is missing. Ask an admin to update `/dashboard`.",
                ephemeral=True,
            )
            return

        if not interaction.response.is_done():
            await interaction.response.defer(ephemeral=True)

        upload_limit = int(getattr(guild, "filesize_limit", 10_000_000) or 10_000_000)
        try:
            transcript_text = await self.transcript(channel, closed_by=interaction.user, reason=reason)
        except discord.DiscordException:
            log.exception("Could not read transcript for ticket %s", row["ticket_id"])
            await _followup(
                interaction,
                "❌ I could not read the ticket transcript, so the ticket remains open. "
                "Please retry or contact an administrator.",
                ephemeral=True,
            )
            return

        filename, payload = transcript_file(channel.name, transcript_text, upload_limit)
        if len(payload) > upload_limit:
            log.error(
                "Transcript for ticket %s exceeds guild upload limit (%s bytes) even compressed",
                row["ticket_id"],
                upload_limit,
            )
            await _followup(
                interaction,
                "❌ This transcript is too large for Discord, even compressed. "
                "The ticket stays open; ask an admin to save it another way.",
                ephemeral=True,
            )
            return

        ticket_id = row["ticket_id"]
        closed_at = utcnow().isoformat()
        region = _row_value(row, "region") or data.get("region", "EU")
        issue = _row_value(row, "issue") or data.get("issue", "unknown")
        archive_embed = ticket_archive_embed(
            ticket_id,
            region,
            issue,
            interaction.user,
            reason,
            priority=row["priority"],
        )

        try:
            await archive.send(
                embed=archive_embed,
                file=discord.File(io.BytesIO(payload), filename=filename),
            )
        except discord.DiscordException:
            log.exception("Could not archive ticket %s; leaving it open", ticket_id)
            await _followup(
                interaction,
                "❌ I could not archive the transcript, so the ticket remains open. "
                "Please retry or contact an administrator.",
                ephemeral=True,
            )
            return

        try:
            recorded = self.db.finalize_ticket_close(
                ticket_id,
                closed_by=interaction.user.id,
                reason=reason,
                closed_at=closed_at,
                region=region,
                issue=issue,
                transcript_filename=filename,
            )
        except Exception:
            log.exception(
                "Transcript for ticket %s was archived, but its closure could not be recorded",
                ticket_id,
            )
            await _followup(
                interaction,
                "⚠️ The transcript was uploaded, but I could not record the closure. "
                "The channel was left in place for staff to review.",
                ephemeral=True,
            )
            return

        if not recorded:
            await _followup(
                interaction,
                "⚠️ The transcript was archived, but this ticket is no longer active; "
                "the channel was not deleted.",
                ephemeral=True,
            )
            return

        owner = _member(channel.guild, row["owner_id"])
        await self.updates.closed(owner, channel, ticket_id, reason, filename, payload)
        await self.request_feedback(owner, ticket_id)

        try:
            await channel.delete(reason=f"SpinBack Manager ticket {ticket_id} closed")
        except discord.DiscordException as error:
            log.warning(
                "Ticket %s is closed and archived, but channel deletion failed: %s",
                ticket_id,
                error,
            )
            await _followup(
                interaction,
                "✅ Transcript archived and closure recorded, but I could not delete "
                "the channel. Staff can remove it manually.",
                ephemeral=True,
            )
            return

        await _followup(
            interaction,
            "✅ Transcript archived and ticket channel deleted.",
            ephemeral=True,
        )


async def claim(
    interaction: discord.Interaction,
    service: TicketService,
    member: discord.Member | None = None,
) -> None:
    """Assign an active ticket to the caller or another configured staff member."""
    if not interaction.response.is_done():
        await interaction.response.defer(ephemeral=True)

    if not staff_member(interaction.user, service.db):
        await interaction.followup.send(
            "🔒 Only ticket staff can claim tickets.",
            ephemeral=True,
        )
        return

    channel = interaction.channel
    if not isinstance(channel, discord.TextChannel) or not is_ticket(channel):
        await interaction.followup.send(
            "❌ This only works inside an active ticket.",
            ephemeral=True,
        )
        return

    row = service.db.ticket_by_channel(channel.id)
    if not row:
        await interaction.followup.send(
            "⚠️ This ticket is already closed or unavailable.",
            ephemeral=True,
        )
        return

    if member is not None and not staff_member(member, service.db):
        await interaction.followup.send(
            "🔒 Only configured ticket staff can receive a transfer.",
            ephemeral=True,
        )
        return

    target = member or interaction.user
    state, previous_assignee = service.db.assign_ticket(
        row["ticket_id"],
        target.id,
        actor_id=interaction.user.id,
        allow_reassign=member is not None,
    )
    if state == "inactive":
        return await interaction.followup.send(
            "⚠️ This ticket is already closed or unavailable.",
            ephemeral=True,
        )
    if state == "already_assigned":
        return await interaction.followup.send(
            f"ℹ️ This ticket is already assigned to {target.mention}.",
            ephemeral=True,
        )
    if state == "already_claimed":
        return await interaction.followup.send(
            f"🔒 This ticket is already assigned to <@{previous_assignee}>. "
            "Use an explicit staff transfer to reassign it.",
            ephemeral=True,
        )

    title = "Ticket reassigned" if previous_assignee is not None else "Ticket claimed"
    await interaction.followup.send(
        embed=embed(title, f"Assigned to {target.mention}."),
    )
    owner = _member(getattr(channel, "guild", None), row["owner_id"])
    _spawn(service.updates.claimed(owner, target, channel))
    if member is None:
        _spawn(claim_catch_up(interaction, service, row))


async def claim_catch_up(interaction: discord.Interaction, service: TicketService, row) -> None:
    """Right after a claim, give the new handler a private AI summary so they can answer straight away."""
    assistant = service.assistant
    if assistant is None or not assistant.enabled_for(row["guild_id"]):
        return
    try:
        text = await assistant.summarise(interaction.channel, row)
    except Exception as error:  # the claim already worked; the summary is a bonus
        log.info("No catch-up summary for ticket %s: %s", row["ticket_id"], error)
        return
    if not text:
        return
    try:
        await interaction.followup.send(
            embed=embed(f"🧠 Catch-up · {row['ticket_id']}", text[:4000]), ephemeral=True
        )
    except discord.DiscordException:
        log.info("Could not send the catch-up summary for ticket %s", row["ticket_id"])
