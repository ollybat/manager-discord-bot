"""/setup, /dashboard, /welcomer, /roles and /verifypanel: what a server owner uses to set the bot up."""

from __future__ import annotations

import discord
from discord import app_commands

from spinback.client import bot
from spinback.commands.access import admin, dashboard_access, server_owner_only
from spinback.community import welcomer
from spinback.community.role_list import RoleList
from spinback.community.verification import VerifyPages
from spinback.community.welcomer import WelcomePages
from spinback.staff.dashboard import Dashboard
from spinback.ui import kit

setup_group = app_commands.Group(
    name="setup", description="Set up staff roles, tickets, welcomes and the logo"
)
welcomer_group = app_commands.Group(name="welcomer", description="Preview and test welcome messages")
bot.tree.add_command(setup_group)
bot.tree.add_command(welcomer_group)


@bot.tree.command(name="dashboard", description="Set the bot up and see how it is doing")
@dashboard_access()
async def dashboard(i: discord.Interaction):
    pages = Dashboard(bot, i.guild, i.user)
    await pages.show(i, pages.home)


@setup_group.command(name="status", description="What is set up, and what to do next")
@admin()
async def setup_status(i: discord.Interaction):
    pages = Dashboard(bot, i.guild, i.user)
    await pages.show(i, pages.home)


@setup_group.command(name="roles", description="Pick the five staff roles")
@server_owner_only()
async def setup_roles(i: discord.Interaction):
    pages = Dashboard(bot, i.guild, i.user)
    await pages.show(i, pages.roles)


@setup_group.command(name="tickets", description="Where tickets, their panel and their log go")
@admin()
async def setup_tickets(i: discord.Interaction):
    pages = Dashboard(bot, i.guild, i.user)
    await pages.show(i, pages.tickets)


@setup_group.command(name="logo", description="The picture on ticket cards")
@admin()
async def setup_logo(i: discord.Interaction):
    pages = Dashboard(bot, i.guild, i.user)
    await pages.show(i, pages.logo)


@bot.tree.command(name="verifypanel", description="New members get a role once they say yes to the rules")
@app_commands.guild_only()
@admin()
async def verifypanel(i: discord.Interaction):
    await VerifyPages(bot, i.guild).show(i)


roles_group = app_commands.Group(name="roles", description="The list of roles for everyone")
bot.tree.add_command(roles_group)


@roles_group.command(name="setchannel", description="Post the list of roles in a channel")
@admin()
async def roles_setchannel(i: discord.Interaction):
    await RoleList(bot, i.guild).show(i)


@setup_group.command(name="welcomer", description="Where new members are welcomed and what they read")
@admin()
async def setup_welcomer(i: discord.Interaction):
    await WelcomePages(bot, i.guild).show(i)


@welcomer_group.command(name="preview", description="See the welcome card, only for you")
@admin()
async def welcomer_preview(i: discord.Interaction):
    await kit.answer(i, welcomer.card(bot, i.guild, i.user))


@welcomer_group.command(name="test", description="Post the welcome card in its channel, without a ping")
@admin()
async def welcomer_test(i: discord.Interaction):
    channel = await welcomer.try_out(bot, i.user)
    await kit.answer(i, kit.notice("ok", "Posted", f"The welcome card is in <#{channel.id}>."))
