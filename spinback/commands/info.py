"""/info: server, member and bot info."""

from __future__ import annotations

import discord
from discord import app_commands

from spinback.brand.identity import BRAND_SHORT
from spinback.brand.theme import BLUE
from spinback.client import bot
from spinback.commands.general import (
    register_info_commands,
)
from spinback.ui.embeds import embed

info_group = app_commands.Group(name="info", description="Server, member and bot info")
bot.tree.add_command(info_group)
register_info_commands(bot, info_group)


@info_group.command(name="server", description="Show this server's members, channels and roles")
@app_commands.checks.cooldown(5, 60.0, key=lambda i: (i.guild_id, i.user.id))
async def info_server(i: discord.Interaction):
    g = i.guild
    if not g:
        return await i.response.send_message(
            "❌ This command can only be used inside a server.", ephemeral=True
        )
    owner = g.owner.mention if g.owner else f"<@{g.owner_id}>"
    created = discord.utils.format_dt(g.created_at, style="F")
    member_count = g.member_count or len(g.members)
    bots = sum(1 for member in g.members if member.bot)
    humans = max(0, member_count - bots)
    text_channels = len(g.text_channels)
    voice_channels = len(g.voice_channels)
    categories = len(g.categories)
    role_count = max(0, len(g.roles) - 1)
    icon = g.icon.url if g.icon else None
    e = embed(
        f"💙 {g.name} • Server information",
        "✨ A detailed overview of this Discord server.",
        BLUE,
    )
    if icon:
        e.set_thumbnail(url=icon)
    e.add_field(name="👑 Owner", value=owner, inline=True)
    e.add_field(name="🆔 Server ID", value=f"`{g.id}`", inline=True)
    e.add_field(name="📅 Created", value=created, inline=True)
    e.add_field(
        name="👥 Members",
        value=f"`{member_count:,}` total\n`{humans:,}` humans • `{bots:,}` bots",
        inline=True,
    )
    e.add_field(
        name="💬 Channels",
        value=f"`{text_channels}` text\n`{voice_channels}` voice\n`{categories}` categories",
        inline=True,
    )
    e.add_field(name="🎭 Roles", value=f"`{role_count}` custom roles", inline=True)
    e.add_field(
        name="🚀 Boosts",
        value=f"Level `{g.premium_tier}`\n`{g.premium_subscription_count or 0}` boosts",
        inline=True,
    )
    mfa_status = "Enabled" if g.mfa_level else "Not required"
    e.add_field(
        name="🛡️ Security",
        value=f"Verification: `{g.verification_level.name.title()}`\n2FA moderation: `{mfa_status}`",
        inline=True,
    )
    e.add_field(name="🧩 Server features", value=f"`{len(g.features)}` enabled Discord features", inline=True)
    e.set_footer(text=f"{BRAND_SHORT} • Server information")
    await i.response.send_message(embed=e)
