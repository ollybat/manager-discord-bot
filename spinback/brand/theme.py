"""SpinBack's blue theme: every embed colour in the bot comes from here.

The shades match the RCE bot's palette (src/ui/kit.js BLUE: main #2f7cf6, light #5aa9ff,
sky #38bdf8, deep #1d4ed8, navy #1e3a8a), so both bots look like one product. Shades are picked
by role, so a panel, a success note and a warning stay on-brand but still look different.
"""

from __future__ import annotations

import discord

from spinback.brand.identity import BRAND_ACCENT, BRAND_PRIMARY

BLUE = discord.Colour.from_rgb(*BRAND_ACCENT)  # main brand blue: most embeds
SKY = discord.Colour.from_rgb(*BRAND_PRIMARY)  # bright sky blue: public panels
ICE = discord.Colour.from_rgb(147, 197, 253)  # pale ice blue: store, giveaways, highlights
CYAN = discord.Colour.from_rgb(56, 189, 248)  # cyan: success, AI helper, reimbursements
AZURE = discord.Colour.from_rgb(37, 99, 235)  # azure: bases, polls
STEEL = discord.Colour.from_rgb(29, 78, 216)  # steel blue: clans, staff-only notes
NAVY = discord.Colour.from_rgb(30, 58, 138)  # deep navy: raids, bans, errors
MIDNIGHT = discord.Colour.from_rgb(71, 85, 105)  # muted blue-grey: closed or ended things
NEON_CYAN = discord.Colour.from_rgb(0, 255, 255)  # the support panel's stripe, as in the approved design

SUCCESS = CYAN
WARNING = SKY
DANGER = NAVY
MUTED = MIDNIGHT
