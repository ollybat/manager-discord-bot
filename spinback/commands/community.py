"""Community commands: /giveaway, /suggestion, /rules and the community panels (bounties, clan offers,
links, store and /account)."""

from __future__ import annotations

import discord
from discord import app_commands

from spinback.brand import logo
from spinback.brand.identity import RULES_SECTIONS
from spinback.client import bot
from spinback.commands.access import admin, staff
from spinback.community.boards import register_community_commands
from spinback.community.giveaways import register_giveaway_commands
from spinback.community.rules import RulesEditModal
from spinback.community.suggestions import (
    SuggestionModal,
    suggestion_line,
)
from spinback.ui.embeds import embed

giveaway_group = app_commands.Group(name="giveaway", description="Run giveaways")
bot.tree.add_command(giveaway_group)


register_giveaway_commands(bot, giveaway_group, admin=admin)
bot.community_offers = register_community_commands(bot, admin=admin, staff=staff)


# --- Suggestions and reimbursement -------------------------------------------
suggestion_group = app_commands.Group(name="suggestion", description="Share and vote on ideas")
bot.tree.add_command(suggestion_group)


@suggestion_group.command(name="send", description="Suggest an idea for the server to vote on")
@app_commands.guild_only()
@app_commands.checks.cooldown(3, 600.0, key=lambda i: (i.guild_id, i.user.id))
async def suggestion_send(i: discord.Interaction):
    """Open the suggestion form; the result is posted for public voting."""
    await i.response.send_modal(SuggestionModal(bot.suggestions))


@suggestion_group.command(name="list", description="Show the newest suggestions and votes")
@app_commands.default_permissions(manage_messages=True)
@app_commands.guild_only()
@app_commands.checks.cooldown(4, 60.0, key=lambda i: (i.guild_id, i.user.id))
async def suggestion_list(i: discord.Interaction):
    if not i.guild:
        return await i.response.send_message("💡 Suggestions only exist inside a server.", ephemeral=True)
    rows = bot.suggestions.listing(i.guild.id, limit=10)
    if not rows:
        return await i.response.send_message(
            "💡 No suggestions yet. Use /suggestion send to add the first one.", ephemeral=True
        )
    counts = bot.database.suggestion_votes_many([row["suggestion_id"] for row in rows])
    panel = embed(
        f"💡 Suggestions — {i.guild.name}",
        f"The **{len(rows)}** newest ideas, newest first, with the votes they have collected.",
    )
    blocks = [suggestion_line(row, counts[row["suggestion_id"]]) for row in rows]
    fields: list[str] = []
    current = ""
    for item in blocks:
        if current and len(current) + len(item) + 2 > 1000:
            fields.append(current)
            current = ""
        current = f"{current}\n\n{item}".strip() if current else item
    if current:
        fields.append(current)
    for index, value in enumerate(fields):
        panel.add_field(
            name="Newest first" if index == 0 else f"More suggestions ({index + 1})",
            value=value[:1024],
            inline=False,
        )
    panel.set_footer(text="Vote on a suggestion in the channel where it was posted")
    await i.response.send_message(embed=panel)


@suggestion_group.command(name="config", description="Choose the suggestions channel")
@app_commands.default_permissions(manage_guild=True)
@admin()
@app_commands.guild_only()
@app_commands.describe(channel="Text channel where new suggestions should be posted for voting")
async def suggestion_config(i: discord.Interaction, channel: discord.TextChannel):
    await i.response.defer(ephemeral=True)
    bot.database.upsert_config(i.guild.id, suggestion_channel=channel.id)
    await i.followup.send(
        f"✅ Suggestions will be posted in {channel.mention}. Members submit them with the suggestion send "
        "command and everyone can vote with the buttons on each post.",
        ephemeral=True,
    )


# --- Rules panel (SpinBack branding) -----------------------------------------
rules_group = app_commands.Group(name="rules", description="Post and edit the rules panel")
bot.tree.add_command(rules_group)


@rules_group.command(name="post", description="Post the rules panel")
@app_commands.default_permissions(manage_guild=True)
@admin()
@app_commands.guild_only()
@app_commands.describe(channel="Text channel that should hold the rules panel")
async def rules_post(i: discord.Interaction, channel: discord.TextChannel):
    await bot.rules.post(i, channel)


@rules_group.command(name="edit", description="Rewrite one rules section")
@app_commands.default_permissions(manage_guild=True)
@admin()
@app_commands.guild_only()
@app_commands.describe(section="Which set of rules to rewrite")
@app_commands.choices(
    section=[
        app_commands.Choice(name=f"{label} {emoji}".strip(), value=key)
        for key, label, emoji, _summary in RULES_SECTIONS
    ]
)
async def rules_edit(i: discord.Interaction, section: app_commands.Choice[str]):
    if not i.guild:
        return await i.response.send_message("❌ Edit the rules inside a server.", ephemeral=True)
    current = bot.rules.text(i.guild.id, section.value)
    await i.response.send_modal(RulesEditModal(bot.rules, section.value).with_current_text(current))


@rules_group.command(name="preview", description="Preview the rules panel privately")
@app_commands.default_permissions(manage_guild=True)
@admin()
@app_commands.guild_only()
async def rules_preview(i: discord.Interaction):
    await i.response.send_message(
        view=bot.rules.panel(i.guild),
        file=logo.logo_file(getattr(i.guild, "id", 0), bot.database),
        ephemeral=True,
    )
