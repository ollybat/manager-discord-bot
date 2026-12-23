"""Staff commands: /staffhub, /duty, /staffboard, /reply and the bot owner's /backup."""

from __future__ import annotations

import asyncio
import logging

import discord
from discord import app_commands

from spinback.client import bot
from spinback.core import snapshots
from spinback.staff import duty, leaderboard
from spinback.staff.hub import StaffHubView, duty_message
from spinback.tickets import saved_replies
from spinback.tickets.tools import post_as_staff

log = logging.getLogger("spinback-manager")


@bot.tree.command(name="staffhub", description="Your support overview: queue, your tickets, AI and ratings")
@app_commands.guild_only()
@app_commands.default_permissions(manage_messages=True)
async def staff_hub(i: discord.Interaction):
    """Everything a staff member needs before picking up work, on one private panel."""
    view = StaffHubView(bot.database, bot.tickets, i.user.id)
    await i.response.send_message(embed=view.render(i.guild), view=view, ephemeral=True)


@bot.tree.command(
    name="duty", description="Go on or off duty, so ticket pings come to the staff who are around"
)
@app_commands.guild_only()
@app_commands.default_permissions(manage_messages=True)
async def duty_command(i: discord.Interaction):
    """Clock on or off. While anyone is on duty, staff pings go to them instead of every staff role."""
    on, minutes = duty.toggle(bot.database, i.guild.id, i.user.id)
    current = duty.on_duty(bot.database, i.guild.id)
    team = ", ".join(f"<@{user_id}>" for user_id, _ in current[:10]) or "nobody"
    await i.response.send_message(
        f"{duty_message(on, minutes)}\n-# On duty now: {team}",
        ephemeral=True,
        allowed_mentions=discord.AllowedMentions.none(),
    )


@bot.tree.command(name="staffboard", description="See how each staff member did over the last 7 days")
@app_commands.guild_only()
@app_commands.default_permissions(manage_messages=True)
async def staff_leaderboard(i: discord.Interaction):
    """Closes, claims, ratings, pick-up speed and duty hours for every staff member this week."""
    rows = leaderboard.collect(bot.database, i.guild.id, ignore={bot.user.id} if bot.user else None)
    await i.response.send_message(
        embed=leaderboard.leaderboard_embed(i.guild, rows, i.user.id),
        ephemeral=True,
        allowed_mentions=discord.AllowedMentions.none(),
    )


@bot.tree.command(name="reply", description="Send one of the server's saved replies in this ticket")
@app_commands.guild_only()
@app_commands.default_permissions(manage_messages=True)
@app_commands.describe(name="The saved reply to send")
async def saved_reply(i: discord.Interaction, name: str):
    """Post a saved reply under your name; {player} and {staff} are filled in."""
    row = bot.database.ticket_by_channel(i.channel_id) if i.channel_id else None
    if row is None or row["status"] not in ("open", "close_requested"):
        await i.response.send_message(
            "⚠️ Use `/reply` inside an open ticket. Add or change saved replies from the ticket's "
            "**Staff tools → Saved replies**.",
            ephemeral=True,
        )
        return
    body = saved_replies.get_reply(bot.database, i.guild.id, name)
    if body is None:
        await i.response.send_message(
            f"⚠️ There's no saved reply called **{name[:60]}**. Pick one from the list.", ephemeral=True
        )
        return
    await post_as_staff(bot.tickets, i, saved_replies.fill(body, row["owner_id"], i.user.display_name))
    await i.response.send_message(f"✅ Sent **{name[:60]}**.", ephemeral=True)


@saved_reply.autocomplete("name")
async def saved_reply_autocomplete(i: discord.Interaction, current: str):
    if not i.guild:
        return []
    needle = (current or "").strip().lower()
    return [
        app_commands.Choice(name=name[:100], value=name[:100])
        for name, body in saved_replies.all_replies(bot.database, i.guild.id)
        if not needle or needle in name.lower() or needle in body.lower()
    ][:25]


@bot.tree.command(name="backup", description="Bot owner: download a copy of the bot's database")
@app_commands.default_permissions(administrator=True)
async def backup_command(i: discord.Interaction):
    """Send the owner a fresh, gzipped copy of the database to keep somewhere other than Railway."""
    if bot.settings_owner_id is None or i.user.id != bot.settings_owner_id:
        await i.response.send_message(
            "🔒 Only the bot owner (OWNER_ID) can download backups.", ephemeral=True
        )
        return
    await i.response.defer(ephemeral=True, thinking=True)
    try:
        upload = await asyncio.to_thread(snapshots.latest_upload, bot.database)
    except Exception:
        log.exception("Backup download failed")
        await i.followup.send("⚠️ I couldn't make a copy right now. Check the Railway logs.", ephemeral=True)
        return
    kept = snapshots.existing(bot.database)
    note = (
        f"Nightly copies on the volume: **{len(kept)}** (newest `{kept[0].name}`)."
        if kept
        else "Nightly copies on the volume: none yet (the first is made within an hour of starting)."
    )
    note += "\n-# " + bot.offsite.note()
    if upload is None:
        await i.followup.send(
            "⚠️ The database is too big to send through Discord (over 9 MB compressed). " + note,
            ephemeral=True,
        )
        return
    name, data = upload
    await i.followup.send(
        "🗄️ **Database backup.** Save this file somewhere safe: it holds every ticket, note and setting.\n-# "
        + note,
        file=snapshots.as_file(name, data),
        ephemeral=True,
    )
