"""/ping, /sync and /backup: one page for the owner of the bot."""

from __future__ import annotations

import asyncio
import platform
from typing import Any

import discord
from discord import app_commands

from spinback.client import bot
from spinback.community.people import pulse
from spinback.core import snapshots
from spinback.ui import kit
from spinback.ui.kit import Refused
from spinback.ui.panel import Panel


class OwnerPages(Panel):
    def __init__(self, bot: Any) -> None:
        self.bot = bot
        super().__init__()

    async def home(self) -> kit.Card:
        store = await asyncio.to_thread(self.bot.database.schema_check)
        kept = snapshots.existing(self.bot.database)
        copies = f"{len(kept)}, the newest is `{kept[0].name}`" if kept else "none yet"
        return self.card(
            "## 🔧 The bot itself",
            f"{pulse(self.bot)}\n**Servers:** {len(self.bot.guilds)}\n"
            f"**Runs on:** Python {platform.python_version()} and discord.py {discord.__version__}",
            kit.divider(),
            "**Saved data:** "
            + ("🟢 healthy" if store["ok"] else f"🔴 something is wrong, {store['integrity']}")
            + f"\n**Nightly copies beside it:** {copies}\n{self.bot.offsite.note()}",
            kit.divider(),
            kit.row(
                kit.button("Get a copy", self.go(self.copy), emoji="📥", style="blue"),
                kit.button("Send the commands again", self.do(self.send_commands), emoji="🔄"),
            ),
            "-# Send them again when a new command doesn't show up in Discord.",
        )

    async def send_commands(self, _interaction: Any) -> str:
        count = await self.bot.sync_commands_on_request()
        return kit.done(
            f"Discord has all {count} commands", "If one is missing, close Discord and open it again."
        )

    async def copy(self) -> kit.Card:
        found = await asyncio.to_thread(snapshots.latest_upload, self.bot.database)
        if found is None:
            raise Refused(
                "It's too big for Discord",
                "It's over 9 MB. The nightly copies in the Railway bucket have it.",
            )
        name, data = found
        return self.card(
            "## 📥 A copy of the data",
            "Keep it somewhere safe and don't share it: it has every ticket, note and setting.",
            kit.file(name),
            self.back(),
            files=[snapshots.as_file(name, data)],
        )


def _pages(i: discord.Interaction) -> OwnerPages:
    """Only for the owner of the bot, who doesn't have to be on staff anywhere."""

    def rule(interaction: Any) -> None:
        if bot.settings_owner_id is None:
            raise Refused(
                "I don't know who owns me", "Put your Discord user ID in `OWNER_ID` in Railway Variables."
            )
        if interaction.user.id != bot.settings_owner_id:
            raise Refused("Only for the owner of the bot")

    rule(i)
    pages = OwnerPages(bot)
    pages.guards = (rule,)
    return pages


@bot.tree.command(name="ping", description="Bot owner: is everything healthy?")
@app_commands.default_permissions(administrator=True)
async def ping(i: discord.Interaction):
    await _pages(i).show(i)


@bot.tree.command(name="sync", description="Bot owner: send the commands to Discord again")
@app_commands.default_permissions(administrator=True)
async def sync(i: discord.Interaction):
    pages = _pages(i)
    await pages.do(pages.send_commands)(i)


@bot.tree.command(name="backup", description="Bot owner: a copy of everything the bot saved")
@app_commands.default_permissions(administrator=True)
async def backup(i: discord.Interaction):
    pages = _pages(i)
    await pages.show(i, pages.copy)
