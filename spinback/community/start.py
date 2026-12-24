"""What the community panels need from the moment the bot is online: their tables, their buttons, and a look every few
minutes at whether a posted panel should be drawn again."""

from __future__ import annotations

import logging
from typing import Any

from spinback.community import (
    account,
    bounties,
    clan_offers,
    giveaways,
    links,
    posted,
    role_list,
    rules,
    suggestions,
    verification,
)
from spinback.staff import reports
from spinback.ui import kit

log = logging.getLogger(__name__)

DRAWN = {
    "links": lambda bot, guild: links.card(bot, guild, "links"),
    "gems": lambda bot, guild: links.card(bot, guild, "gems"),
    "store": lambda bot, guild: links.card(bot, guild, "store"),
    "bounty": bounties.card,
    "clanoffers": clan_offers.card,
    "rules": lambda bot, guild: rules.panel(bot.rules, guild),
    "ideas": lambda bot, _guild: suggestions.invite(bot),
    "verify": verification.panel,
    "roles": role_list.card,
}
"""How each panel looks now on a server."""


def listen(bot: Any) -> None:
    """Makes the buttons on panels from before this start work again."""
    for ensure in (posted.ensure_table, bounties.ensure_table, clan_offers.ensure_table):
        ensure(bot.database)
    rules.adopt(bot.database)
    verification.adopt(bot.database)
    bot.add_view(kit.Card(kit.row(account.account_button()), timeout=None))
    bot.add_view(bounties.card(bot))
    bot.add_view(rules.panel(bot.rules))
    bot.add_view(verification.panel(bot))
    for made in (clan_offers, suggestions, giveaways, reports):
        for card in made.listeners(bot):
            bot.add_view(card)


async def refresh(bot: Any) -> None:
    """Draws every posted panel again that should look different by now: the clan offers opened, the website moved, or
    the bot learned a new look."""
    for name, draw in DRAWN.items():
        for guild_id, panel in posted.everywhere(bot.database, name):
            guild = bot.get_guild(guild_id)
            if guild is None or not panel.up:
                continue
            try:
                await posted.redraw(bot.database, guild, name, draw(bot, guild))
            except Exception:  # one panel must not stop the others
                log.exception("Could not draw %s on server %s", posted.NAMES[name], guild_id)
    await suggestions.refresh(bot)
    await giveaways.refresh(bot)
