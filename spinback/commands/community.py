"""Community commands: the panels players use (/panel, /bounty, /clanoffers), /account, /giveaway, /suggestion and
/rules.

A command opens the page it is about, so nothing has to be typed behind it.
"""

from __future__ import annotations

import discord
from discord import app_commands

from spinback.brand.identity import RULES_SECTIONS
from spinback.client import bot
from spinback.commands.access import admin, is_admin, staff
from spinback.community.account import show_account
from spinback.community.bounties import Bounties
from spinback.community.clan_offers import OfferPages
from spinback.community.giveaways import register_giveaway_commands
from spinback.community.links import LinkPanels
from spinback.community.rules import RulesEditModal
from spinback.community.suggestions import (
    SuggestionModal,
    suggestion_line,
)
from spinback.ui.embeds import embed

giveaway_group = app_commands.Group(name="giveaway", description="Run giveaways")
bot.tree.add_command(giveaway_group)


register_giveaway_commands(bot, giveaway_group, admin=admin)


# --- The links, Gems and store panels ----------------------------------------
panel_group = app_commands.Group(
    name="panel", description="The panels that show players the way", guild_only=True
)
bot.tree.add_command(panel_group)


@panel_group.command(name="links", description="The panel with all your links")
@admin()
async def panel_links(i: discord.Interaction):
    panels = LinkPanels(bot, i.guild)
    await panels.show(i, panels.our_links)


@panel_group.command(name="gems", description="The panel that tells players about Gems")
@admin()
async def panel_gems(i: discord.Interaction):
    panels = LinkPanels(bot, i.guild)
    await panels.show(i, panels.gems)


@panel_group.command(name="store", description="The panel that shows players the store")
@admin()
async def panel_store(i: discord.Interaction):
    panels = LinkPanels(bot, i.guild)
    await panels.show(i, panels.store)


# --- The bounty board --------------------------------------------------------
bounty_group = app_commands.Group(
    name="bounty", description="Clans with a price on their head", guild_only=True
)
bot.tree.add_command(bounty_group)


def _bounties(i: discord.Interaction) -> Bounties:
    return Bounties(bot, i.guild, manages=is_admin(i))


@bounty_group.command(name="list", description="Every bounty, and what you can do with it")
@staff()
async def bounty_list(i: discord.Interaction):
    await _bounties(i).show(i)


@bounty_group.command(name="add", description="Put a bounty on a clan")
@staff()
async def bounty_add(i: discord.Interaction):
    board = _bounties(i)
    await i.response.send_modal(board.form())


@bounty_group.command(name="wipe", description="Count a wipe for the clans nobody raided")
@staff()
async def bounty_wipe(i: discord.Interaction):
    board = _bounties(i)
    await board.show(i, board.wipe)


@bounty_group.command(name="claim", description="Somebody raided a clan: give them the reward")
@staff()
async def bounty_claim(i: discord.Interaction):
    board = _bounties(i)
    await board.show(i, board.raided)


@bounty_group.command(name="remove", description="Take a clan off the board")
@staff()
async def bounty_remove(i: discord.Interaction):
    board = _bounties(i)
    await board.show(i, board.off)


@bounty_group.command(name="board", description="Pick where players see the bounty board")
@admin()
async def bounty_board(i: discord.Interaction):
    board = _bounties(i)
    await board.show(i, board.where)


# --- The weekly clan offers --------------------------------------------------
offers_group = app_commands.Group(
    name="clanoffers", description="The VIPs and ranks clans ask for each week", guild_only=True
)
bot.tree.add_command(offers_group)


def _offers(i: discord.Interaction) -> OfferPages:
    return OfferPages(bot, i.guild, manages=is_admin(i))


@offers_group.command(name="requests", description="Which clans asked this week")
@staff()
async def offers_requests(i: discord.Interaction):
    await _offers(i).show(i)


@offers_group.command(name="post", description="Pick where clans ask, and where staff read it")
@admin()
async def offers_post(i: discord.Interaction):
    pages = _offers(i)
    await pages.show(i, pages.panel)


@offers_group.command(name="offers", description="Write the list of what clans can ask for")
@admin()
async def offers_list(i: discord.Interaction):
    await i.response.send_modal(_offers(i).list_form())


@offers_group.command(name="schedule", description="Pick when it opens and closes each week")
@admin()
async def offers_schedule(i: discord.Interaction):
    pages = _offers(i)
    await pages.show(i, pages.times)


@bot.tree.command(name="account", description="Your gamer tag, clan, Gems, VIP and last orders")
@app_commands.guild_only()
async def account_command(i: discord.Interaction):
    await show_account(i, bot)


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
    await i.response.send_message(view=bot.rules.panel(i.guild), ephemeral=True)
