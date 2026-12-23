"""/hub, /mytickets and /status: the player's own side of the bot. Each opens a page of the same private panel."""

from __future__ import annotations

import discord
from discord import app_commands

from spinback.client import bot
from spinback.community.hub import PlayerHub

_now_and_then = app_commands.checks.cooldown(3, 30.0, key=lambda i: (i.guild_id, i.user.id))


@bot.tree.command(name="hub", description="Your tickets, your account, the game server and the rules")
@app_commands.guild_only()
@_now_and_then
async def hub(i: discord.Interaction) -> None:
    await PlayerHub(bot, i.guild, i.user).show(i)


@bot.tree.command(
    name="mytickets", description="Your open ticket, the ones closed lately, and opening a new one"
)
@app_commands.guild_only()
@_now_and_then
async def mytickets(i: discord.Interaction) -> None:
    pages = PlayerHub(bot, i.guild, i.user)
    await pages.show(i, pages.tickets)


@bot.tree.command(name="status", description="Is the game server up, how many are on, and when is the wipe?")
@app_commands.guild_only()
@_now_and_then
async def status(i: discord.Interaction) -> None:
    pages = PlayerHub(bot, i.guild, i.user)
    await pages.show(i, pages.status)
