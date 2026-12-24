"""/embed and /embed-edit: a post in the bot's own name."""

from __future__ import annotations

import discord
from discord import app_commands

from spinback.client import bot
from spinback.commands.access import staff
from spinback.staff.post_maker import PostMaker


@bot.tree.command(name="embed", description="Write a post, look at it, and the bot puts it in a channel")
@app_commands.guild_only()
@staff()
@app_commands.checks.has_permissions(manage_messages=True)
async def embed(i: discord.Interaction):
    await PostMaker(bot, i.guild, i.user, i.channel).show(i)


@bot.tree.command(name="embed-edit", description="Change or delete a post the bot put up")
@app_commands.guild_only()
@staff()
@app_commands.checks.has_permissions(manage_messages=True)
async def embed_edit(i: discord.Interaction):
    pages = PostMaker(bot, i.guild, i.user, i.channel)
    await pages.show(i, pages.old_ones)
