"""/info and /avatar: about somebody, about this server and about the bot."""

from __future__ import annotations

import discord
from discord import app_commands

from spinback.client import bot
from spinback.community import people
from spinback.ui import kit

info_group = app_commands.Group(name="info", description="About somebody, this server or the bot")
bot.tree.add_command(info_group)


@info_group.command(name="user", description="When somebody joined, and their roles")
@app_commands.guild_only()
async def info_user(i: discord.Interaction):
    await people.People(bot, i.guild, i.user).show(i)


@bot.tree.command(name="avatar", description="Somebody's picture, as big as it is")
@app_commands.guild_only()
async def avatar(i: discord.Interaction):
    pages = people.People(bot, i.guild, i.user)
    await pages.show(i, pages.picture)


@info_group.command(name="server", description="This server in numbers, for everybody to see")
@app_commands.guild_only()
@app_commands.checks.cooldown(5, 60.0, key=lambda i: (i.guild_id, i.user.id))
async def info_server(i: discord.Interaction):
    await kit.answer(i, people.server_card(bot, i.guild), private=False)


@info_group.command(name="bot", description="Whether the bot is quick, and since when it runs")
async def info_bot(i: discord.Interaction):
    await kit.answer(i, people.bot_card(bot))
