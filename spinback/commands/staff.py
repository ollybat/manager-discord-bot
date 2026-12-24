"""/staffhub, /duty, /staffboard and /reply: what staff need while they answer tickets."""

from __future__ import annotations

import discord
from discord import app_commands

from spinback.client import bot
from spinback.commands.access import staff
from spinback.staff.hub import StaffHub
from spinback.tickets import tools


@bot.tree.command(name="staffhub", description="Who waits, your tickets, reports and who is on duty")
@app_commands.guild_only()
@staff()
async def staff_hub(i: discord.Interaction):
    await StaffHub(bot, i.guild, i.user).show(i)


@bot.tree.command(name="duty", description="Go on or off duty: tickets ping whoever is on")
@app_commands.guild_only()
@staff()
async def duty_command(i: discord.Interaction):
    pages = StaffHub(bot, i.guild, i.user)
    await pages.do(pages.switch, pages.shifts)(i)


@bot.tree.command(name="staffboard", description="Who did what in the last 7 days")
@app_commands.guild_only()
@staff()
async def staff_leaderboard(i: discord.Interaction):
    pages = StaffHub(bot, i.guild, i.user)
    await pages.show(i, pages.board)


@bot.tree.command(name="reply", description="Answer with one of your saved replies")
@app_commands.guild_only()
@staff()
async def saved_reply(i: discord.Interaction):
    here = tools.for_staff(bot.tickets, i)
    await here.show(i, here.saved)
