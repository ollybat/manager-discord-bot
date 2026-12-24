"""Community commands: the panels players use (/panel, /bounty, /clanoffers), /account, /giveaway, /suggestion and
/rules.

A command opens the page it is about, so nothing has to be typed behind it.
"""

from __future__ import annotations

import discord
from discord import app_commands

from spinback.client import bot
from spinback.commands.access import admin, is_admin, staff
from spinback.community import suggestions
from spinback.community.account import show_account
from spinback.community.bounties import Bounties
from spinback.community.clan_offers import OfferPages
from spinback.community.giveaways import Giveaways
from spinback.community.links import LinkPanels
from spinback.community.rules import RulesPages
from spinback.community.rules import panel as rules_panel
from spinback.ui import kit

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


# --- Giveaways ---------------------------------------------------------------
giveaway_group = app_commands.Group(
    name="giveaway", description="Give something away to whoever presses Enter", guild_only=True
)
bot.tree.add_command(giveaway_group)


@giveaway_group.command(name="start", description="Start a giveaway: the prize, how long, how many winners")
@admin()
async def giveaway_start(i: discord.Interaction):
    await Giveaways(bot, i.guild).start_form(i)


@giveaway_group.command(
    name="list", description="Every giveaway that runs or ran, and what you can do with it"
)
@admin()
async def giveaway_list(i: discord.Interaction):
    await Giveaways(bot, i.guild).show(i)


@giveaway_group.command(name="end", description="Draw the winners now, or call a giveaway off")
@admin()
async def giveaway_end(i: discord.Interaction):
    pages = Giveaways(bot, i.guild)
    await pages.show(i, pages.which)


@giveaway_group.command(name="config", description="What the winners of a giveaway read")
@admin()
async def giveaway_config(i: discord.Interaction):
    pages = Giveaways(bot, i.guild)
    await pages.show(i, pages.settings)


# --- Suggestions -------------------------------------------------------------
suggestion_group = app_commands.Group(
    name="suggestion", description="Ideas for the server that everyone can vote on", guild_only=True
)
bot.tree.add_command(suggestion_group)


@suggestion_group.command(
    name="send", description="Suggest something for the server. Everyone can vote on it"
)
@app_commands.checks.cooldown(5, 60.0, key=lambda i: (i.guild_id, i.user.id))
async def suggestion_send(i: discord.Interaction):
    await suggestions.start(i, bot)


@suggestion_group.command(name="list", description="Every idea with its votes, and answering them")
@staff()
async def suggestion_list(i: discord.Interaction):
    await suggestions.Ideas(bot, i.guild, manages=is_admin(i)).show(i)


@suggestion_group.command(name="config", description="Where ideas go, and whether each gets a thread")
@admin()
async def suggestion_config(i: discord.Interaction):
    pages = suggestions.Ideas(bot, i.guild, manages=True)
    await pages.show(i, pages.settings)


# --- The rules ---------------------------------------------------------------
rules_group = app_commands.Group(name="rules", description="The rules panel and its texts", guild_only=True)
bot.tree.add_command(rules_group)


@rules_group.command(name="post", description="Put the rules panel in a channel, or move it")
@admin()
async def rules_post(i: discord.Interaction):
    await RulesPages(bot, i.guild).show(i)


@rules_group.command(name="edit", description="Read and change the rules")
@admin()
async def rules_edit(i: discord.Interaction):
    pages = RulesPages(bot, i.guild)
    await pages.show(i, pages.look)


@rules_group.command(name="preview", description="See the rules panel the way players do")
@admin()
async def rules_preview(i: discord.Interaction):
    await kit.answer(i, rules_panel(bot.rules, i.guild))
