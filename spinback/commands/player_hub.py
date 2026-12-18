"""The Player Hub: /hub, /mytickets and /status, the player side of SpinBack Manager.

Everything here is private to the player who asked, read-only, and shows only their own things.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

import discord
from discord import app_commands

from spinback.brand.identity import BRAND_FOOTER, BRAND_NAME
from spinback.brand.theme import BLUE
from spinback.client import bot
from spinback.ui.embeds import embed

log = logging.getLogger(__name__)

HUB_TIMEOUT = 600
STATUS_WORDS = {
    "open": "🟢 Open",
    "close_requested": "🟡 Closing soon",
    "closed": "⚪ Closed",
}


def _when(value: Any) -> str:
    """A Discord relative time (\"3 hours ago\") from a stored ISO time, or '?'."""
    try:
        moment = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return "?"
    return f"<t:{int(moment.timestamp())}:R>"


def _field(row: Any, name: str) -> Any:
    try:
        return row[name]
    except (IndexError, KeyError):
        return None


def ticket_lines(rows: list[Any]) -> tuple[list[str], list[str]]:
    """Open and closed ticket lines for a player's own tickets."""
    open_lines, closed_lines = [], []
    for row in rows:
        status = str(_field(row, "status") or "open")
        issue = discord.utils.escape_markdown(str(_field(row, "issue") or "Ticket"))[:60]
        ticket_id = _field(row, "ticket_id")
        if status in ("open", "close_requested"):
            helper = _field(row, "claimed_by")
            who = f"<@{helper}> is helping you" if helper else "waiting for staff"
            open_lines.append(
                f"{STATUS_WORDS.get(status, status)} · <#{_field(row, 'channel_id')}> · **{issue}**\n"
                f"└ `{ticket_id}` · {who} · last activity {_when(_field(row, 'last_activity_at'))}"
            )
        else:
            reason = discord.utils.escape_markdown(str(_field(row, "close_reason") or ""))[:60]
            closed_lines.append(
                f"⚪ **{issue}** · `{ticket_id}` · closed {_when(_field(row, 'closed_at'))}"
                + (f" · {reason}" if reason else "")
            )
    return open_lines, closed_lines


def tickets_embed(guild: Any, member: Any, rows: list[Any], panel_channel: int | None) -> discord.Embed:
    open_lines, closed_lines = ticket_lines(rows)
    where = f"<#{panel_channel}>" if panel_channel else "the support panel"
    box = embed(
        "🎫 Your tickets",
        (
            f"You have **{len(open_lines)}** open ticket(s). Reply inside it and staff see it straight away."
            if open_lines
            else f"No open tickets. Need help? Open one from {where}."
        ),
        BLUE,
    )
    if open_lines:
        box.add_field(name="Open", value="\n".join(open_lines)[:1024], inline=False)
    if closed_lines:
        box.add_field(name="Recently closed", value="\n".join(closed_lines[:5])[:1024], inline=False)
    box.set_footer(text=f"{BRAND_FOOTER} · only you can see this")
    return box


async def status_embed(guild: Any) -> discord.Embed:
    rce = getattr(bot, "rce", None)
    line = ""
    if rce is not None and getattr(rce, "configured", False):
        try:
            line = await rce.ensure_status(guild.id)
        except Exception:
            log.exception("Server status lookup failed")
    box = embed("🟢 Server status", line or "➖ The game server's status isn't available right now.", BLUE)
    box.set_footer(text=f"{BRAND_FOOTER} · refreshed at most once a minute")
    return box


async def rules_embed(guild: Any) -> discord.Embed:
    config = bot.database.config(guild.id)
    channel = _field(config, "rules_channel") if config else None
    text = ""
    rce = getattr(bot, "rce", None)
    if rce is not None and getattr(rce, "configured", False):
        try:
            text = await rce.ensure_rules(guild.id)
        except Exception:
            log.exception("Rules lookup failed")
    if text:
        body = text[:3900]
    elif channel:
        body = f"Read the full rules in <#{channel}>."
    else:
        body = "The rules aren't posted yet. Ask staff in a ticket."
    box = embed("📜 Server rules", body, BLUE)
    if text and channel:
        box.add_field(name="Full rules", value=f"<#{channel}>", inline=False)
    return box


def hub_embed(guild: Any, member: Any, rows: list[Any], panel_channel: int | None) -> discord.Embed:
    open_count = sum(1 for row in rows if _field(row, "status") in ("open", "close_requested"))
    joined = getattr(member, "joined_at", None)
    box = embed(
        f"🏠 {member.display_name}'s hub",
        "Everything you need in one place. Pick a button below. Only you can see this.",
        BLUE,
    )
    box.set_author(name=BRAND_NAME)
    avatar = getattr(member, "display_avatar", None)
    if avatar is not None:
        box.set_thumbnail(url=avatar.url)
    box.add_field(name="🎫 Open tickets", value=str(open_count), inline=True)
    box.add_field(name="🗂️ All tickets", value=str(len(rows)), inline=True)
    if joined:
        box.add_field(name="📅 Joined", value=discord.utils.format_dt(joined, "R"), inline=True)
    where = f"<#{panel_channel}>" if panel_channel else "the support panel"
    box.add_field(
        name="Need help?",
        value=f"Open a ticket from {where}. Report a player with `/report`, suggest an idea with `/suggestion send`.",
        inline=False,
    )
    box.set_footer(text=BRAND_FOOTER)
    return box


class PlayerHub(discord.ui.View):
    """Buttons on the /hub card; each answers privately with the player's own info."""

    def __init__(self, owner_id: int) -> None:
        super().__init__(timeout=HUB_TIMEOUT)
        self.owner_id = owner_id

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.owner_id:
            return True
        await interaction.response.send_message("🔒 Run /hub to open your own.", ephemeral=True)
        return False

    @discord.ui.button(label="My tickets", emoji="🎫", style=discord.ButtonStyle.primary)
    async def tickets(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await interaction.response.send_message(embed=_my_tickets(interaction), ephemeral=True)

    @discord.ui.button(label="My account", emoji="🎮", style=discord.ButtonStyle.primary)
    async def account(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        from spinback.community.boards import show_account

        await show_account(interaction, getattr(bot, "rce", None))

    @discord.ui.button(label="Server status", emoji="🟢", style=discord.ButtonStyle.secondary)
    async def status(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        await interaction.followup.send(embed=await status_embed(interaction.guild), ephemeral=True)

    @discord.ui.button(label="Rules", emoji="📜", style=discord.ButtonStyle.secondary)
    async def rules(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        await interaction.followup.send(embed=await rules_embed(interaction.guild), ephemeral=True)


def _panel_channel(guild_id: int) -> int | None:
    config = bot.database.config(guild_id)
    return _field(config, "panel_channel") if config else None


def _my_tickets(interaction: discord.Interaction) -> discord.Embed:
    rows = bot.database.owner_tickets(interaction.guild.id, interaction.user.id)
    return tickets_embed(interaction.guild, interaction.user, rows, _panel_channel(interaction.guild.id))


@bot.tree.command(name="hub", description="Your player hub: tickets, account, server status and rules")
@app_commands.guild_only()
@app_commands.checks.cooldown(3, 30.0, key=lambda i: (i.guild_id, i.user.id))
async def hub(interaction: discord.Interaction) -> None:
    rows = bot.database.owner_tickets(interaction.guild.id, interaction.user.id, limit=25)
    await interaction.response.send_message(
        embed=hub_embed(interaction.guild, interaction.user, rows, _panel_channel(interaction.guild.id)),
        view=PlayerHub(interaction.user.id),
        ephemeral=True,
    )


@bot.tree.command(name="mytickets", description="See your open tickets and the ones closed lately")
@app_commands.guild_only()
@app_commands.checks.cooldown(3, 30.0, key=lambda i: (i.guild_id, i.user.id))
async def mytickets(interaction: discord.Interaction) -> None:
    await interaction.response.send_message(embed=_my_tickets(interaction), ephemeral=True)


@bot.tree.command(name="status", description="Is the game server up, and how many are on?")
@app_commands.guild_only()
@app_commands.checks.cooldown(3, 30.0, key=lambda i: (i.guild_id, i.user.id))
async def status(interaction: discord.Interaction) -> None:
    await interaction.response.defer(ephemeral=True, thinking=True)
    await interaction.followup.send(embed=await status_embed(interaction.guild), ephemeral=True)
