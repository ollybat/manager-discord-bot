"""The ticket's control row and the staff tools menu.

Every ticket shows four buttons:

    🙋 Claim       staff take the ticket (answering in the ticket also claims it)
    🛠️ Staff tools  one menu with everything else, only staff can open it
    📣 Get staff    the player pings staff (or the staff member who has the ticket)
    🔒 Close        staff close with a reason; the player asks for it to be closed

The staff tools menu is private to the staff member who opens it: claim or hand back, transfer,
priority, add a member, notes, the AI summary and draft (with a one-click send), saved replies,
translation (read the player in English, answer in their language), the AI on or off, and close.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import discord

from spinback.ai.player_memory import for_staff
from spinback.brand.theme import BLUE
from spinback.core.utils import PRIORITIES, PRIORITY_LABELS, active_ticket_owner, is_ticket, staff_member
from spinback.staff.stats import note_lines
from spinback.tickets import reply_tracker, saved_replies
from spinback.ui.embeds import embed, priority_embed

log = logging.getLogger(__name__)

GET_STAFF_COOLDOWN = timedelta(minutes=10)

TOOLS: tuple[tuple[str, str, str, str], ...] = (
    ("claim", "🙋", "Claim / hand back", "Take this ticket, or give it back to the queue"),
    ("transfer", "🔁", "Transfer", "Give this ticket to another staff member"),
    ("priority", "🚦", "Set priority", "Low, normal, high or urgent"),
    ("add", "➕", "Add a member", "Let someone else see and type in this ticket"),
    ("summary", "🧠", "AI summary", "What this ticket is about, in a few lines"),
    ("draft", "✍️", "AI draft reply", "A suggested answer you can send with one click"),
    ("note", "🗒️", "Add staff note", "A private note only staff can read"),
    ("notes", "📚", "Read staff notes", "Every note on this ticket"),
    ("history", "📜", "Player history", "This player's earlier tickets and how they ended"),
    ("translate", "🌐", "Translate", "Read the player in English, and answer in their language"),
    ("saved", "💬", "Saved replies", "Send a ready-made answer, or add your own"),
    ("ai", "🤖", "AI on / off here", "Let the AI keep answering the player, or stop it"),
    ("close", "🔒", "Close with reason", "Save the transcript and close the ticket"),
)


def _ticket_row(service: Any, interaction: discord.Interaction) -> Any:
    channel = interaction.channel
    if not isinstance(channel, discord.TextChannel) or not is_ticket(channel):
        return None
    return service.db.ticket_by_channel(channel.id)


async def _gone(interaction: discord.Interaction) -> None:
    text = "⚠️ This ticket is already closed or unavailable."
    if interaction.response.is_done():
        await interaction.followup.send(text, ephemeral=True)
    else:
        await interaction.response.send_message(text, ephemeral=True)


def is_staff(service: Any, user: Any) -> bool:
    return isinstance(user, discord.Member) and staff_member(user, service.db)


# ---------------------------------------------------------------- actions shared with the slash commands


async def set_priority(interaction: discord.Interaction, service: Any, value: str) -> None:
    row = _ticket_row(service, interaction)
    if not row:
        return await _gone(interaction)
    if row["priority"] == value:
        return await interaction.response.send_message(
            f"ℹ️ This ticket is already **{PRIORITY_LABELS[value]}**.", ephemeral=True
        )
    if not service.db.set_priority(row["ticket_id"], value, interaction.user.id):
        return await _gone(interaction)
    await interaction.response.send_message(embed=priority_embed(value, interaction.user))
    try:
        await service.sync_channel_name(interaction.channel, row, value)
    except discord.DiscordException:
        log.info("Could not rename %s after a priority change", interaction.channel.id)


async def add_member(interaction: discord.Interaction, service: Any, member: discord.Member) -> None:
    row = _ticket_row(service, interaction)
    if not row:
        return await _gone(interaction)
    if member.bot:
        return await interaction.response.send_message("❌ Bots cannot be added to tickets.", ephemeral=True)
    if interaction.channel.permissions_for(member).view_channel:
        return await interaction.response.send_message(
            f"ℹ️ {member.mention} can already see this ticket.", ephemeral=True
        )
    await interaction.response.defer(ephemeral=True)
    try:
        await interaction.channel.set_permissions(
            member,
            overwrite=discord.PermissionOverwrite(
                view_channel=True, send_messages=True, read_message_history=True, attach_files=True
            ),
            reason=f"Added to ticket by {interaction.user}",
        )
    except discord.Forbidden:
        return await interaction.followup.send(
            "❌ I cannot add that member. Check that I have Manage Channels and Manage Permissions.",
            ephemeral=True,
        )
    service.db.audit(
        interaction.guild.id,
        row["ticket_id"],
        interaction.user.id,
        "member_added",
        json.dumps({"member_id": member.id}),
    )
    await interaction.channel.send(
        f"➕ {member.mention} was added to this ticket by {interaction.user.mention}.",
        allowed_mentions=discord.AllowedMentions(users=[member]),
    )
    await interaction.followup.send(f"✅ Added {member.mention} to this ticket.", ephemeral=True)


async def hand_back(interaction: discord.Interaction, service: Any) -> None:
    row = _ticket_row(service, interaction)
    if not row:
        return await _gone(interaction)
    service.db.set_claim(row["ticket_id"], None)
    service.db.audit(row["guild_id"], row["ticket_id"], interaction.user.id, "ticket_unclaimed")
    await interaction.response.send_message(
        f"↩️ {interaction.user.mention} handed this ticket back to the staff queue.",
        allowed_mentions=discord.AllowedMentions.none(),
    )


def ai_unavailable_text(assistant: Any) -> str | None:
    if assistant is None or not assistant.available:
        return "⚠️ The AI helper isn't set up. Add a free `GROQ_API_KEY` in Railway Variables."
    return None


# ---------------------------------------------------------------- staff tools menu


class SendDraftView(discord.ui.View):
    """Under an AI draft: send it to the player as the staff member, in one click."""

    def __init__(self, service: Any, text: str):
        super().__init__(timeout=600)
        self.service = service
        self.text = text

    @discord.ui.button(label="Send it", emoji="📨", style=discord.ButtonStyle.success)
    async def send_it(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await post_as_staff(self.service, interaction, self.text)
        button.disabled = True
        await interaction.response.edit_message(content="✅ Sent.", view=self)


async def post_as_staff(service: Any, interaction: discord.Interaction, text: str, footer: str = "") -> None:
    """Post a message in the ticket under the staff member's name, as if they had typed it: it claims
    an unclaimed ticket, pauses the AI and lets an away player know by DM."""
    reply = discord.Embed(description=text[:4000], colour=BLUE)
    reply.set_author(name=interaction.user.display_name, icon_url=interaction.user.display_avatar.url)
    if footer:
        reply.set_footer(text=footer[:2048])
    await interaction.channel.send(embed=reply, allowed_mentions=discord.AllowedMentions.none())
    row = _ticket_row(service, interaction)
    if not row:
        return
    service.db.mark_activity(row["ticket_id"])
    reply_tracker.staff_wrote(service.db, row)
    if not row["claimed_by"]:
        service.db.assign_ticket(
            row["ticket_id"], interaction.user.id, actor_id=interaction.user.id, allow_reassign=False
        )
    if service.assistant is not None and service.assistant.can_reply(row):
        service.db.set_ticket_ai_paused(row["ticket_id"], True)
    updates = getattr(service, "updates", None)
    if updates is not None and interaction.guild is not None:
        owner = interaction.guild.get_member(int(row["owner_id"]))
        sent = SimpleNamespace(content=text, author=interaction.user, channel=interaction.channel)
        await updates.staff_replied(owner, sent, row["ticket_id"])


class TranslatedReplyModal(discord.ui.Modal, title="Reply in the player's language"):
    message = discord.ui.TextInput(
        label="Your reply, in English",
        style=discord.TextStyle.paragraph,
        max_length=1500,
        placeholder="The AI translates it and posts it under your name.",
    )

    def __init__(self, service: Any):
        super().__init__()
        self.service = service

    async def on_submit(self, interaction: discord.Interaction) -> None:
        service = self.service
        row = _ticket_row(service, interaction)
        if not row:
            return await _gone(interaction)
        problem = ai_unavailable_text(service.assistant)
        if problem:
            return await interaction.response.send_message(problem, ephemeral=True)
        await interaction.response.defer(ephemeral=True, thinking=True)
        english = str(self.message.value).strip()
        try:
            translated = await service.assistant.translate_reply(interaction.channel, row, english)
        except Exception as error:
            log.warning("Reply translation failed for ticket %s: %s", row["ticket_id"], error)
            return await interaction.followup.send(
                f"⚠️ The AI couldn't translate that: {error}", ephemeral=True
            )
        if not translated:
            return await interaction.followup.send("⚠️ The AI sent back nothing. Try again.", ephemeral=True)
        same = " ".join(translated.split()).lower() == " ".join(english.split()).lower()
        await post_as_staff(service, interaction, translated, "" if same else f"🌐 English: {english}")
        await interaction.followup.send("✅ Sent in the player's language.", ephemeral=True)


class TranslateView(discord.ui.View):
    """Under a translation: answer the player in their own language."""

    def __init__(self, service: Any):
        super().__init__(timeout=600)
        self.service = service

    @discord.ui.button(label="Reply in their language", emoji="✍️", style=discord.ButtonStyle.primary)
    async def reply(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_modal(TranslatedReplyModal(self.service))


def translation_card(ticket_id: str, text: str) -> discord.Embed | None:
    """The staff-facing translation, or None when the player already writes in English."""
    if text.strip().strip(".").upper() == "ENGLISH":
        return None
    return embed(f"🌐 Ticket {ticket_id} in English", text[:4000])


class SavedReplyModal(discord.ui.Modal, title="New saved reply"):
    name = discord.ui.TextInput(label="Name (what staff pick from the list)", max_length=60)
    body = discord.ui.TextInput(
        label="Message",
        style=discord.TextStyle.paragraph,
        max_length=1800,
        placeholder="Use {player} for the player's mention and {staff} for your name.",
    )

    def __init__(self, service: Any):
        super().__init__()
        self.service = service

    async def on_submit(self, interaction: discord.Interaction) -> None:
        try:
            name = saved_replies.save_reply(
                self.service.db,
                interaction.guild.id,
                str(self.name.value),
                str(self.body.value),
                interaction.user.id,
            )
        except ValueError as error:
            return await interaction.response.send_message(f"❌ {error}", ephemeral=True)
        await interaction.response.send_message(
            f"✅ Saved **{name}**. Find it under Staff tools → Saved replies.", ephemeral=True
        )


class SavedReplyPicker(discord.ui.Select):
    def __init__(self, service: Any, replies: list[tuple[str, str]], *, removing: bool = False):
        self.service = service
        self.removing = removing
        super().__init__(
            placeholder="Pick a reply to remove" if removing else "Pick a reply to send",
            options=[
                discord.SelectOption(
                    label=name[:100], value=name[:100], description=" ".join(body.split())[:100]
                )
                for name, body in replies[:25]
            ],
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        name = self.values[0]
        if self.removing:
            saved_replies.delete_reply(self.service.db, interaction.guild.id, name)
            return await interaction.response.edit_message(content=f"🗑️ Removed **{name}**.", view=None)
        row = _ticket_row(self.service, interaction)
        if not row:
            return await _gone(interaction)
        body = saved_replies.get_reply(self.service.db, interaction.guild.id, name)
        if body is None:
            return await interaction.response.edit_message(
                content="⚠️ That reply was just removed.", view=None
            )
        await post_as_staff(
            self.service,
            interaction,
            saved_replies.fill(body, row["owner_id"], interaction.user.display_name),
        )
        await interaction.response.edit_message(content=f"✅ Sent **{name}**.", view=None)


class SavedRepliesView(discord.ui.View):
    """Staff tools → Saved replies: send one, add a new one, or remove one."""

    def __init__(self, service: Any, guild_id: int):
        super().__init__(timeout=300)
        self.service = service
        self.replies = saved_replies.all_replies(service.db, guild_id)
        if self.replies:
            self.add_item(SavedReplyPicker(service, self.replies))

    @discord.ui.button(label="New reply", emoji="➕", style=discord.ButtonStyle.secondary)
    async def add(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_modal(SavedReplyModal(self.service))

    @discord.ui.button(label="Remove one", emoji="🗑️", style=discord.ButtonStyle.secondary)
    async def remove(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not self.replies:
            return await interaction.response.send_message("Nothing to remove yet.", ephemeral=True)
        view = discord.ui.View(timeout=120)
        view.add_item(SavedReplyPicker(self.service, self.replies, removing=True))
        await interaction.response.edit_message(content="Which saved reply should go?", view=view)


class NoteModal(discord.ui.Modal, title="Staff note"):
    text = discord.ui.TextInput(
        label="Only staff can read this", style=discord.TextStyle.paragraph, max_length=1000
    )

    def __init__(self, service: Any):
        super().__init__()
        self.service = service

    async def on_submit(self, interaction: discord.Interaction) -> None:
        row = _ticket_row(self.service, interaction)
        if not row:
            return await _gone(interaction)
        try:
            stored = self.service.db.add_ticket_note(
                row["ticket_id"], interaction.guild.id, interaction.user.id, str(self.text.value)
            )
        except ValueError as error:
            return await interaction.response.send_message(f"❌ {error}", ephemeral=True)
        await interaction.response.send_message(f"🗒️ Note saved:\n> {stored}", ephemeral=True)


class PickMemberView(discord.ui.View):
    def __init__(self, service: Any, action: str):
        super().__init__(timeout=180)
        self.service = service
        self.action = action
        picker = discord.ui.UserSelect(
            placeholder="Pick the staff member" if action == "transfer" else "Pick who to add",
            min_values=1,
            max_values=1,
        )
        picker.callback = self.picked
        self.picker = picker
        self.add_item(picker)

    async def picked(self, interaction: discord.Interaction) -> None:
        member = self.picker.values[0]
        if not isinstance(member, discord.Member):
            member = interaction.guild.get_member(member.id)
        if member is None:
            return await interaction.response.send_message(
                "❌ That member isn't in this server.", ephemeral=True
            )
        if self.action == "transfer":
            from spinback.tickets.service import claim

            await claim(interaction, self.service, member)
        else:
            await add_member(interaction, self.service, member)


class PriorityView(discord.ui.View):
    def __init__(self, service: Any):
        super().__init__(timeout=180)
        self.service = service
        picker = discord.ui.Select(
            placeholder="Pick a priority",
            options=[discord.SelectOption(label=PRIORITY_LABELS[p], value=p) for p in PRIORITIES],
        )
        picker.callback = self.picked
        self.picker = picker
        self.add_item(picker)

    async def picked(self, interaction: discord.Interaction) -> None:
        await set_priority(interaction, self.service, self.picker.values[0])


class StaffToolsSelect(discord.ui.Select):
    def __init__(self, service: Any):
        self.service = service
        super().__init__(
            placeholder="What do you want to do?",
            options=[
                discord.SelectOption(value=key, emoji=emoji, label=label, description=details)
                for key, emoji, label, details in TOOLS
            ],
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        service = self.service
        row = _ticket_row(service, interaction)
        if not row:
            return await _gone(interaction)
        if not is_staff(service, interaction.user):
            return await interaction.response.send_message("🔒 Staff only.", ephemeral=True)
        choice = self.values[0]
        if choice == "claim":
            if row["claimed_by"] == interaction.user.id:
                return await hand_back(interaction, service)
            from spinback.tickets.service import claim

            return await claim(interaction, service)
        if choice in {"transfer", "add"}:
            return await interaction.response.send_message(
                view=PickMemberView(service, choice), ephemeral=True
            )
        if choice == "priority":
            return await interaction.response.send_message(view=PriorityView(service), ephemeral=True)
        if choice == "note":
            return await interaction.response.send_modal(NoteModal(service))
        if choice == "notes":
            lines = note_lines(service.db.ticket_notes(interaction.guild.id, row["ticket_id"]))
            text = "\n".join(lines) or "No notes yet. Pick **Add staff note** to write one."
            return await interaction.response.send_message(
                embed=embed("📚 Staff notes", text[:4000]), ephemeral=True
            )
        if choice == "saved":
            view = SavedRepliesView(service, interaction.guild.id)
            text = (
                "💬 **Saved replies.** Pick one to send it here under your name."
                if view.replies
                else "💬 No saved replies yet. Press **New reply** to add one."
            )
            return await interaction.response.send_message(text, view=view, ephemeral=True)
        if choice == "history":
            past = service.db.player_history(row["guild_id"], row["owner_id"], exclude=row["ticket_id"])
            return await interaction.response.send_message(
                embed=embed("📜 Player history", f"<@{row['owner_id']}>\n{for_staff(past)}"[:4000]),
                ephemeral=True,
            )
        if choice == "ai":
            state = service.db.ticket_ai(row["ticket_id"])
            turning_on = bool(state["paused"] or state["handed_off_at"])
            if turning_on:
                service.db.resume_ticket_ai(row["ticket_id"])
                text = "🤖 AI helper is back on here. It answers the player's next message"
                text += " (it stays quiet while the ticket is claimed)." if row["claimed_by"] else "."
            else:
                service.db.set_ticket_ai_paused(row["ticket_id"], True)
                text = (
                    "🤖 AI helper is off for this ticket. Anyone can still tag the bot to ask it something."
                )
            service.db.audit(
                row["guild_id"],
                row["ticket_id"],
                interaction.user.id,
                "ai_ticket_toggle",
                json.dumps({"enabled": turning_on}),
            )
            return await interaction.response.send_message(text, ephemeral=True)
        if choice == "close":
            from spinback.ui.views import CloseModal

            return await interaction.response.send_modal(CloseModal(service))
        if choice == "translate":
            problem = ai_unavailable_text(service.assistant)
            if problem:
                return await interaction.response.send_message(problem, ephemeral=True)
            await interaction.response.defer(ephemeral=True, thinking=True)
            try:
                text = await service.assistant.translate(interaction.channel, row)
            except Exception as error:
                log.warning("AI translate failed for ticket %s: %s", row["ticket_id"], error)
                return await interaction.followup.send(f"⚠️ The AI couldn't do that: {error}", ephemeral=True)
            if not text:
                return await interaction.followup.send("⚠️ Nothing to translate yet.", ephemeral=True)
            card = translation_card(row["ticket_id"], text)
            if card is None:
                return await interaction.followup.send(
                    "🌐 The player already writes in English.", ephemeral=True
                )
            return await interaction.followup.send(embed=card, view=TranslateView(service), ephemeral=True)
        if choice in {"summary", "draft"}:
            problem = ai_unavailable_text(service.assistant)
            if problem:
                return await interaction.response.send_message(problem, ephemeral=True)
            await interaction.response.defer(ephemeral=True, thinking=True)
            try:
                if choice == "summary":
                    text = await service.assistant.summarise(interaction.channel, row)
                else:
                    text = await service.assistant.draft(interaction.channel, row)
            except Exception as error:
                log.warning("AI %s failed for ticket %s: %s", choice, row["ticket_id"], error)
                return await interaction.followup.send(
                    f"⚠️ The AI helper couldn't do that: {error}", ephemeral=True
                )
            if not text:
                return await interaction.followup.send("⚠️ Nothing to work with yet.", ephemeral=True)
            if choice == "summary":
                return await interaction.followup.send(
                    embed=embed(f"🧠 Ticket {row['ticket_id']}", text[:4000]), ephemeral=True
                )
            return await interaction.followup.send(
                f"✍️ **Suggested reply** (send as is, or copy and edit):\n>>> {text[:1800]}",
                view=SendDraftView(service, text),
                ephemeral=True,
            )


class StaffToolsView(discord.ui.View):
    def __init__(self, service: Any):
        super().__init__(timeout=300)
        self.add_item(StaffToolsSelect(service))


# ---------------------------------------------------------------- the ticket's control row


class TicketControls(discord.ui.View):
    """Four buttons under every ticket's welcome message."""

    def __init__(self, service: Any):
        super().__init__(timeout=None)
        self.service = service

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if _ticket_row(self.service, interaction) is None:
            await interaction.response.send_message(
                "⚠️ This ticket is already closed or unavailable.", ephemeral=True
            )
            return False
        return True

    @discord.ui.button(
        label="Claim", emoji="🙋", style=discord.ButtonStyle.primary, custom_id="spinback:ticket:claim"
    )
    async def claim_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        from spinback.tickets.service import claim

        await claim(interaction, self.service)

    @discord.ui.button(
        label="Staff tools", emoji="🛠️", style=discord.ButtonStyle.secondary, custom_id="spinback:ticket:tools"
    )
    async def tools_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not is_staff(self.service, interaction.user):
            return await interaction.response.send_message(
                "🔒 Staff tools are for staff. Need a person? Press **Get staff**.", ephemeral=True
            )
        row = _ticket_row(self.service, interaction)
        holder = f"<@{row['claimed_by']}>" if row["claimed_by"] else "nobody yet"
        await interaction.response.send_message(
            f"🛠️ **Ticket {row['ticket_id']}** · handled by {holder} · "
            f"{PRIORITY_LABELS.get(row['priority'] or 'normal', 'Normal')}",
            view=StaffToolsView(self.service),
            ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none(),
        )

    @discord.ui.button(
        label="Get staff",
        emoji="📣",
        style=discord.ButtonStyle.secondary,
        custom_id="spinback:ticket:get-staff",
    )
    async def get_staff(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        row = _ticket_row(self.service, interaction)
        if not active_ticket_owner(row, interaction.user.id):
            return await interaction.response.send_message(
                "🔒 Only the player who opened this ticket can use this.", ephemeral=True
            )
        now = datetime.now(UTC)
        last = row["urgent_at"] if "urgent_at" in row.keys() else None
        if last:
            try:
                previous = datetime.fromisoformat(last)
                previous = previous if previous.tzinfo else previous.replace(tzinfo=UTC)
            except ValueError:
                previous = None
            if previous and now - previous < GET_STAFF_COOLDOWN:
                ready = discord.utils.format_dt(previous + GET_STAFF_COOLDOWN, "R")
                return await interaction.response.send_message(
                    f"⏳ Staff were already called. You can call again {ready}.", ephemeral=True
                )
        await interaction.response.defer(ephemeral=True)
        self.service.db.update_ticket(
            row["ticket_id"], urgent_at=now.isoformat(), urgent_by=interaction.user.id
        )
        self.service.db.mark_ticket_ai_handed_off(row["ticket_id"])
        self.service.db.audit(row["guild_id"], row["ticket_id"], interaction.user.id, "staff_requested")
        if row["claimed_by"]:
            try:
                await interaction.channel.send(
                    f"📣 <@{row['claimed_by']}>, {interaction.user.mention} is waiting for you here.",
                    allowed_mentions=discord.AllowedMentions(users=True),
                )
                notified = True
            except discord.DiscordException:
                notified = False
        else:
            notified = await self.service.notify_staff(
                interaction.guild,
                interaction.channel,
                row["ticket_id"],
                notice="The player asked for a staff member",
            )
        await interaction.followup.send(
            "✅ Staff were called. Please stay in this ticket."
            if notified
            else "⚠️ I couldn't ping staff. Please mention them here.",
            ephemeral=True,
        )

    @discord.ui.button(
        label="Close", emoji="🔒", style=discord.ButtonStyle.danger, custom_id="spinback:ticket:close-any"
    )
    async def close_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if is_staff(self.service, interaction.user):
            from spinback.ui.views import CloseModal

            return await interaction.response.send_modal(CloseModal(self.service))
        row = _ticket_row(self.service, interaction)
        if not active_ticket_owner(row, interaction.user.id):
            return await interaction.response.send_message(
                "🔒 Only staff or the ticket owner can close.", ephemeral=True
            )
        if row["status"] == "close_requested":
            return await interaction.response.send_message(
                "⏳ Staff already know you want it closed.", ephemeral=True
            )
        await interaction.response.defer(ephemeral=True)
        if not self.service.db.request_ticket_close(row["ticket_id"], interaction.user.id):
            return await _gone(interaction)
        self.service.db.audit(row["guild_id"], row["ticket_id"], interaction.user.id, "owner_close_requested")
        await interaction.channel.send(
            embed=embed(
                "🔒 Closure requested", f"{interaction.user.mention} says this ticket can be closed."
            ),
            allowed_mentions=discord.AllowedMentions.none(),
        )
        await self.service.notify_staff(
            interaction.guild,
            interaction.channel,
            row["ticket_id"],
            notice="The player says it can be closed",
        )
        await interaction.followup.send("✅ Staff will close it shortly. Thanks!", ephemeral=True)
