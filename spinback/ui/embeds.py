"""An embed with a title and some words, for what doesn't have a card of its own yet."""

from __future__ import annotations

import discord

from spinback.brand.theme import BLUE


def embed(title: str, description: str, colour: discord.Colour = BLUE) -> discord.Embed:
    return discord.Embed(title=title, description=description, colour=colour)
