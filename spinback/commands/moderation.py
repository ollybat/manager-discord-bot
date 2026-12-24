"""Moderation: /warn, /timeout, /untimeout, /kick, /ban, /unban, /modlog, /modstats, /purge, /slowmode, /anti-links and
/report, and what a right-click on somebody or on a message offers."""

from __future__ import annotations

import discord
from discord import app_commands

from spinback.client import bot
from spinback.commands.access import admin, staff
from spinback.staff import reports
from spinback.staff.channel_tools import ClearPages, SlowPages
from spinback.staff.link_guard import LinkGuard
from spinback.staff.members import Activity, MemberPages
from spinback.ui.kit import Refused


@bot.tree.command(name="anti-links", description="Block links to other websites and Discord invites")
@app_commands.guild_only()
@admin()
async def anti_links(i: discord.Interaction):
    await LinkGuard(bot, i.guild).show(i)


# ---------------------------------------------------------------- reports


@bot.tree.command(name="report", description="Tell staff about somebody, in private")
@app_commands.guild_only()
async def report(i: discord.Interaction):
    await reports.start(i, bot)


@bot.tree.context_menu(name="Report message")
@app_commands.guild_only()
async def report_message(i: discord.Interaction, message: discord.Message):
    await reports.start(i, bot, about=message.author, message=message)


# ---------------------------------------------------------------- one member


def _pages(
    i: discord.Interaction, wants: str = "", who: discord.Member | discord.User | None = None
) -> MemberPages:
    return MemberPages(bot, i.guild, i.user, wants, who)


@bot.tree.context_menu(name="Look up")
@app_commands.guild_only()
@staff()
async def look_up(i: discord.Interaction, member: discord.Member):
    pages = _pages(i, who=member)
    await pages.show(i, pages.member)


@bot.tree.command(name="modlog", description="Who somebody is, and what staff did to them before")
@app_commands.guild_only()
@staff()
async def modlog(i: discord.Interaction):
    await _pages(i).show(i)


@bot.tree.command(name="warn", description="Warn a member")
@app_commands.guild_only()
@staff()
async def moderation_warn(i: discord.Interaction):
    await _pages(i, "warn").show(i)


@bot.tree.command(name="timeout", description="Time a member out (1 minute to 28 days)")
@app_commands.guild_only()
@staff()
async def moderation_timeout(i: discord.Interaction):
    await _pages(i, "timeout").show(i)


@bot.tree.command(name="untimeout", description="Who is timed out now, and ending it early")
@app_commands.guild_only()
@staff()
async def moderation_untimeout(i: discord.Interaction):
    pages = _pages(i, "untimeout")
    await pages.show(i, pages.timed_out)


@bot.tree.command(name="kick", description="Kick a member")
@app_commands.guild_only()
@staff()
async def moderation_kick(i: discord.Interaction):
    await _pages(i, "kick").show(i)


@bot.tree.command(name="ban", description="Ban a member")
@app_commands.guild_only()
@staff()
async def moderation_ban(i: discord.Interaction):
    await _pages(i, "ban").show(i)


@bot.tree.command(name="unban", description="Everybody who is banned, and letting somebody back in")
@app_commands.guild_only()
@staff()
async def moderation_unban(i: discord.Interaction):
    pages = _pages(i, "unban")
    await pages.show(i, pages.bans)


@bot.tree.command(name="modstats", description="What staff did lately, and who did the most")
@app_commands.guild_only()
@staff()
async def modstats(i: discord.Interaction):
    await Activity(bot, i.guild).show(i)


# ---------------------------------------------------------------- this channel


@bot.tree.command(name="purge", description="Delete messages in this channel, of everybody or of one person")
@app_commands.guild_only()
@staff()
@app_commands.checks.has_permissions(manage_messages=True)
async def moderation_purge(i: discord.Interaction):
    if not hasattr(i.channel, "purge"):
        raise Refused("Not here", "Use it in a text channel.")
    await ClearPages(bot, i.guild, i.channel).show(i)


@bot.tree.command(name="slowmode", description="How often somebody can write in a channel")
@app_commands.guild_only()
@staff()
async def slowmode(i: discord.Interaction):
    if not isinstance(i.channel, discord.TextChannel):
        raise Refused("Not here", "Use it in a text channel.")
    await SlowPages(bot, i.guild, i.channel).show(i)
