"""/ticket: the commands staff and players use inside a ticket, plus /reimburse."""

from __future__ import annotations

import io
import json
import logging

import discord
from discord import app_commands

from spinback.client import bot
from spinback.commands.access import guild, staff
from spinback.core.utils import (
    PRIORITIES,
    PRIORITY_LABELS,
    active_ticket_owner,
    is_ticket,
    staff_member,
)
from spinback.staff.stats import collect as collect_ticket_stats
from spinback.staff.stats import note_lines, queue_overview
from spinback.tickets.service import ReimburseModal, claim
from spinback.ui.embeds import embed, priority_embed, ticket_stats_embed

log = logging.getLogger("spinback-manager")


ticket_group = app_commands.Group(name="ticket", description="Work on support tickets")
bot.tree.add_command(ticket_group)


@ticket_group.command(name="add", description="Give a member access to this ticket")
@app_commands.default_permissions(manage_messages=True)
@staff()
@app_commands.describe(user="Member who should see and reply in this ticket")
async def ticket_add(i: discord.Interaction, user: discord.Member):
    if not isinstance(i.channel, discord.TextChannel) or not is_ticket(i.channel):
        return await i.response.send_message("❌ This only works inside an active ticket.", ephemeral=True)
    row = bot.database.ticket_by_channel(i.channel.id)
    if not row:
        return await i.response.send_message(
            "⚠️ This ticket is already closed or unavailable.", ephemeral=True
        )
    if user.bot:
        return await i.response.send_message("❌ Bots cannot be added to tickets.", ephemeral=True)
    if i.channel.permissions_for(user).view_channel:
        return await i.response.send_message(f"ℹ️ {user.mention} can already see this ticket.", ephemeral=True)
    await i.response.defer(ephemeral=True)
    try:
        await i.channel.set_permissions(
            user,
            overwrite=discord.PermissionOverwrite(
                view_channel=True, send_messages=True, read_message_history=True, attach_files=True
            ),
            reason=f"Added to ticket by {i.user}",
        )
    except discord.Forbidden:
        return await i.followup.send(
            "❌ I cannot add that member. Check that I have Manage Channels and Manage Permissions.",
            ephemeral=True,
        )
    bot.database.audit(
        i.guild.id, row["ticket_id"], i.user.id, "member_added", json.dumps({"member_id": user.id})
    )
    await i.channel.send(
        f"➕ {user.mention} was added to this ticket by {i.user.mention}.",
        allowed_mentions=discord.AllowedMentions(users=[user]),
    )
    await i.followup.send(f"✅ Added {user.mention} to this ticket.", ephemeral=True)


@ticket_group.command(name="remove", description="Remove a member from this ticket")
@app_commands.default_permissions(manage_messages=True)
@staff()
@app_commands.describe(user="Member who should lose access to this ticket")
async def ticket_remove(i: discord.Interaction, user: discord.Member):
    if not isinstance(i.channel, discord.TextChannel) or not is_ticket(i.channel):
        return await i.response.send_message("❌ This only works inside an active ticket.", ephemeral=True)
    row = bot.database.ticket_by_channel(i.channel.id)
    if not row:
        return await i.response.send_message(
            "⚠️ This ticket is already closed or unavailable.", ephemeral=True
        )
    if user.id == row["owner_id"]:
        return await i.response.send_message("❌ You cannot remove the ticket owner.", ephemeral=True)
    if i.guild.me and user.id == i.guild.me.id:
        return await i.response.send_message("❌ I need to stay in the ticket to run it.", ephemeral=True)
    await i.response.defer(ephemeral=True)
    try:
        await i.channel.set_permissions(
            user,
            overwrite=discord.PermissionOverwrite(
                view_channel=False, send_messages=False, read_message_history=False
            ),
            reason=f"Removed from ticket by {i.user}",
        )
    except discord.Forbidden:
        return await i.followup.send(
            "❌ I cannot remove that member. Check that I have Manage Channels and Manage Permissions.",
            ephemeral=True,
        )
    bot.database.audit(
        i.guild.id, row["ticket_id"], i.user.id, "member_removed", json.dumps({"member_id": user.id})
    )
    await i.followup.send(f"✅ Removed {user.mention} from this ticket.", ephemeral=True)


@ticket_group.command(name="claim", description="Claim this ticket")
@app_commands.default_permissions(manage_messages=True)
@staff()
async def ticket_claim(i):
    await claim(i, bot.tickets)


@ticket_group.command(name="transfer", description="Hand this ticket to another staff member")
@app_commands.default_permissions(manage_messages=True)
@staff()
@app_commands.describe(target_member="Staff member who should receive the ticket")
async def ticket_transfer(i, target_member: discord.Member):
    await claim(i, bot.tickets, target_member)


@ticket_group.command(name="requestclose", description="Ask for this ticket to be closed")
@app_commands.describe(reason="Why the ticket can be closed")
async def ticket_requestclose(i, reason: str):
    if not isinstance(i.channel, discord.TextChannel) or not is_ticket(i.channel):
        return await i.response.send_message("❌ This only works inside an active ticket.", ephemeral=True)
    row = bot.database.ticket_by_channel(i.channel.id)
    if not row:
        return await i.response.send_message(
            "⚠️ This ticket is already closed or unavailable.", ephemeral=True
        )
    is_staff = staff_member(i.user, bot.database)
    if not is_staff and not active_ticket_owner(row, i.user.id):
        return await i.response.send_message(
            "🔒 Only the ticket owner or staff can ask for closure.", ephemeral=True
        )
    if row["status"] == "close_requested":
        return await i.response.send_message("⏳ Closure has already been requested.", ephemeral=True)
    if not bot.database.request_ticket_close(row["ticket_id"], i.user.id):
        return await i.response.send_message(
            "⚠️ This ticket closed while the request was being sent.", ephemeral=True
        )
    clean_reason = discord.utils.escape_markdown(reason)[:500]
    bot.database.audit(
        guild(i).id,
        row["ticket_id"],
        i.user.id,
        "close_requested" if is_staff else "owner_close_requested",
        json.dumps({"reason": clean_reason}),
    )
    who = "A staff member" if is_staff else i.user.mention
    await i.response.send_message(
        embed=embed(
            "🔒 Closure requested", f"{who} asked for this ticket to be closed.\n\n**Reason:** {clean_reason}"
        ),
        allowed_mentions=discord.AllowedMentions.none(),
    )
    if not is_staff:
        await bot.tickets.notify_staff(
            i.guild, i.channel, row["ticket_id"], notice="The ticket owner asked to close"
        )


@ticket_group.command(name="close", description="Save the transcript and close this ticket")
@app_commands.default_permissions(manage_messages=True)
@staff()
@app_commands.describe(reason="Resolution or closure reason saved with the transcript")
async def ticket_close(i, reason: str = "No reason provided"):
    await bot.tickets.close(i, reason)


@ticket_group.command(name="priority", description="Set how urgent this ticket is")
@app_commands.default_permissions(manage_messages=True)
@staff()
@app_commands.describe(priority="Priority this ticket should be worked at")
@app_commands.choices(
    priority=[app_commands.Choice(name=PRIORITY_LABELS[value], value=value) for value in PRIORITIES]
)
async def ticket_priority(i: discord.Interaction, priority: app_commands.Choice[str]):
    if not isinstance(i.channel, discord.TextChannel) or not is_ticket(i.channel):
        return await i.response.send_message("❌ This only works inside an active ticket.", ephemeral=True)
    row = bot.database.ticket_by_channel(i.channel.id)
    if not row:
        return await i.response.send_message(
            "⚠️ This ticket is already closed or unavailable.", ephemeral=True
        )
    if row["priority"] == priority.value:
        return await i.response.send_message(
            f"ℹ️ This ticket is already **{PRIORITY_LABELS[priority.value]}**.", ephemeral=True
        )
    if not bot.database.set_priority(row["ticket_id"], priority.value, i.user.id):
        return await i.response.send_message(
            "⚠️ This ticket closed while the priority was being set.", ephemeral=True
        )
    await i.response.send_message(embed=priority_embed(priority.value, i.user))
    if await bot.tickets.sync_channel_name(i.channel, row, priority.value):
        await i.followup.send("🏷️ Renamed the channel to match its new priority.", ephemeral=True)


@ticket_group.command(name="list", description="Show open tickets, most urgent first")
@app_commands.default_permissions(manage_messages=True)
@staff()
@app_commands.checks.cooldown(5, 60.0, key=lambda i: (i.guild_id, i.user.id))
async def ticket_list(i: discord.Interaction):
    if not i.guild:
        return await i.response.send_message("❌ Open the ticket queue inside a server.", ephemeral=True)
    rows = bot.database.open_tickets(i.guild.id)
    lines, hidden = queue_overview(rows)
    result = embed(
        f"🗂️ Open ticket queue — {i.guild.name}",
        f"**{len(rows)}** open ticket{'s' if len(rows) != 1 else ''}, most urgent first, oldest at the top of each priority.",
    )
    result.add_field(
        name="Tickets",
        value="\n".join(lines) or "Nothing is open right now. 🎉",
        inline=False,
    )
    if hidden:
        result.set_footer(text=f"…and {hidden} more not shown. Clear the oldest tickets first.")
    await i.response.send_message(embed=result, ephemeral=True)


@ticket_group.command(name="note", description="Add a staff-only note to this ticket")
@app_commands.default_permissions(manage_messages=True)
@staff()
@app_commands.describe(text="Note only staff can read; the ticket owner never sees it")
async def ticket_note(i: discord.Interaction, text: str):
    if not isinstance(i.channel, discord.TextChannel) or not is_ticket(i.channel):
        return await i.response.send_message("❌ This only works inside an active ticket.", ephemeral=True)
    row = bot.database.ticket_by_channel(i.channel.id)
    if not row:
        return await i.response.send_message(
            "⚠️ This ticket is already closed or unavailable.", ephemeral=True
        )
    try:
        stored = bot.database.add_ticket_note(row["ticket_id"], i.guild.id, i.user.id, text)
    except ValueError as error:
        return await i.response.send_message(f"❌ {error}", ephemeral=True)
    await i.response.send_message(
        embed=embed(
            "🗒️ Note saved",
            f"Internal note recorded on this ticket:\n> {stored}\n\nUse /ticket notes to read the history.",
        ),
        ephemeral=True,
    )


@ticket_group.command(name="notes", description="Read this ticket's staff notes")
@app_commands.default_permissions(manage_messages=True)
@staff()
async def ticket_notes(i: discord.Interaction):
    if not isinstance(i.channel, discord.TextChannel) or not is_ticket(i.channel):
        return await i.response.send_message("❌ This only works inside an active ticket.", ephemeral=True)
    row = bot.database.ticket_by_channel(i.channel.id)
    if not row:
        return await i.response.send_message(
            "⚠️ This ticket is already closed or unavailable.", ephemeral=True
        )
    lines = note_lines(bot.database.ticket_notes(i.guild.id, row["ticket_id"]))
    result = embed("🗂️ Internal ticket notes", f"Staff-only notes on {i.channel.mention}, newest first.")
    result.add_field(
        name="Notes", value="\n".join(lines) or "No notes yet. Add one with /ticket note.", inline=False
    )
    await i.response.send_message(embed=result, ephemeral=True)


@ticket_group.command(name="stats", description="Show ticket workload, response times and top staff")
@app_commands.default_permissions(manage_messages=True)
@staff()
@app_commands.checks.cooldown(5, 60.0, key=lambda i: (i.guild_id, i.user.id))
async def ticket_stats(i: discord.Interaction):
    g = guild(i)
    if g is None:
        return await i.response.send_message(
            "❌ Statistics are only available inside a server.", ephemeral=True
        )
    await i.response.defer(ephemeral=True)
    await i.followup.send(
        embed=ticket_stats_embed(g, collect_ticket_stats(bot.database, g.id)), ephemeral=True
    )


@ticket_group.command(name="transcript", description="Get a transcript without closing the ticket")
@app_commands.default_permissions(manage_messages=True)
@staff()
@app_commands.checks.cooldown(3, 60.0, key=lambda i: (i.guild_id, i.user.id))
async def ticket_transcript(i: discord.Interaction):
    if not isinstance(i.channel, discord.TextChannel) or not is_ticket(i.channel):
        return await i.response.send_message("❌ This only works inside an active ticket.", ephemeral=True)
    await i.response.defer(ephemeral=True)
    try:
        text = await bot.tickets.transcript(i.channel)
    except discord.DiscordException:
        log.warning("Could not render an on-demand transcript for channel %s", i.channel.id)
        return await i.followup.send(
            "❌ I could not read this channel's history. Please retry.", ephemeral=True
        )
    await i.followup.send(
        f"📄 Transcript for {i.channel.mention}. The ticket stays open.",
        file=discord.File(io.BytesIO(text.encode("utf-8")), filename=f"{i.channel.name}-transcript.txt"),
        ephemeral=True,
    )


@ticket_group.command(name="summary", description="Get an AI summary of this ticket")
@app_commands.default_permissions(manage_messages=True)
@staff()
@app_commands.checks.cooldown(3, 60.0, key=lambda i: (i.guild_id, i.user.id))
async def ticket_summary(i: discord.Interaction):
    row = bot.database.ticket_by_channel(i.channel.id) if isinstance(i.channel, discord.TextChannel) else None
    if not row or not is_ticket(i.channel):
        return await i.response.send_message("❌ This only works inside an active ticket.", ephemeral=True)
    if not bot.assistant.available:
        return await i.response.send_message(
            "⚠️ The AI helper is not set up on this bot. Add a free `GROQ_API_KEY` in Railway Variables.",
            ephemeral=True,
        )
    await i.response.defer(ephemeral=True)
    try:
        text = await bot.assistant.summarise(i.channel, row)
    except Exception:
        log.exception("AI summary failed for ticket %s", row["ticket_id"])
        return await i.followup.send(
            "⚠️ The AI helper could not summarise this ticket right now. Please try again shortly.",
            ephemeral=True,
        )
    if not text:
        return await i.followup.send("⚠️ The AI helper had nothing to summarise yet.", ephemeral=True)
    await i.followup.send(embed=embed(f"🤖 Ticket {row['ticket_id']} summary", text[:4000]), ephemeral=True)


@ticket_group.command(name="draft", description="Get an AI-drafted reply to the player")
@app_commands.default_permissions(manage_messages=True)
@staff()
@app_commands.checks.cooldown(5, 60.0, key=lambda i: (i.guild_id, i.user.id))
async def ticket_draft(i: discord.Interaction):
    row = bot.database.ticket_by_channel(i.channel.id) if isinstance(i.channel, discord.TextChannel) else None
    if not row or not is_ticket(i.channel):
        return await i.response.send_message("❌ This only works inside an active ticket.", ephemeral=True)
    if not bot.assistant.available:
        return await i.response.send_message(
            "⚠️ The AI helper is not set up on this bot. Add a free `GROQ_API_KEY` in Railway Variables.",
            ephemeral=True,
        )
    await i.response.defer(ephemeral=True)
    try:
        text = await bot.assistant.draft(i.channel, row)
    except Exception:
        log.exception("AI draft failed for ticket %s", row["ticket_id"])
        return await i.followup.send(
            "⚠️ The AI helper could not draft a reply right now. Please try again shortly.", ephemeral=True
        )
    if not text:
        return await i.followup.send("⚠️ The AI helper had nothing to draft yet.", ephemeral=True)
    await i.followup.send(
        f"✏️ **Suggested reply** — copy, edit and send it yourself:\n```\n{text[:1800]}\n```", ephemeral=True
    )


@ticket_group.command(name="assistant", description="Turn the AI helper on or off in this ticket")
@app_commands.default_permissions(manage_messages=True)
@staff()
@app_commands.describe(enabled="On lets the AI helper keep answering the player until staff claim the ticket")
async def ticket_assistant(i: discord.Interaction, enabled: bool):
    row = bot.database.ticket_by_channel(i.channel.id) if isinstance(i.channel, discord.TextChannel) else None
    if not row or not is_ticket(i.channel):
        return await i.response.send_message("❌ This only works inside an active ticket.", ephemeral=True)
    if enabled:
        bot.database.resume_ticket_ai(row["ticket_id"])
    else:
        bot.database.set_ticket_ai_paused(row["ticket_id"], True)
    bot.database.audit(
        i.guild.id, row["ticket_id"], i.user.id, "ai_ticket_toggle", json.dumps({"enabled": enabled})
    )
    if enabled and row["claimed_by"]:
        note = "on, but it stays quiet while a staff member has the ticket claimed."
    elif enabled:
        note = "back on. It answers the player's next message."
    else:
        note = "off for this ticket. It also turns off by itself when staff reply here."
    await i.response.send_message(f"🤖 AI helper is {note}", ephemeral=True)


@bot.tree.command(name="reimburse", description="Ask staff to reimburse lost items or progress")
@app_commands.guild_only()
@app_commands.checks.cooldown(3, 900.0, key=lambda i: (i.guild_id, i.user.id))
async def reimburse(i: discord.Interaction):
    """Public entry point: everyone gets the reimbursement form and a private ticket."""
    await i.response.send_modal(ReimburseModal(bot.tickets))
