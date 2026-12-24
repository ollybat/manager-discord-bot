"""/ai: the AI helper that answers players in tickets."""

from __future__ import annotations

import discord
from discord import app_commands

from spinback.ai.pages import AiPages
from spinback.client import bot
from spinback.commands.access import admin

ai_group = app_commands.Group(name="ai", description="The AI helper that answers players in tickets")
bot.tree.add_command(ai_group)


@ai_group.command(name="setup", description="Switch the AI helper on or off, and what it knows")
@admin()
async def ai_setup(i: discord.Interaction):
    await AiPages(bot, i.guild).show(i)


@ai_group.command(name="info", description="Tell the AI helper about your server")
@admin()
async def ai_info(i: discord.Interaction):
    pages = AiPages(bot, i.guild)
    pages.guards = tuple(i.extras.get("guards", ())) if hasattr(i, "extras") else ()
    await pages.ask(pages.notes_form)(i)


@ai_group.command(name="status", description="How the AI helper is doing")
@admin()
async def ai_status(i: discord.Interaction):
    pages = AiPages(bot, i.guild)
    await pages.show(i, pages.status)
