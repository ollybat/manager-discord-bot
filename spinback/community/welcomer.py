"""Welcome messages: the welcome card for new members and the check for which welcome channels are set."""

from __future__ import annotations

import discord

from spinback.brand import logo
from spinback.brand.identity import BRAND_SHORT
from spinback.core.database import Database
from spinback.ui.embeds import embed


def ordinal(number: int) -> str:
    suffix = "th" if 10 <= number % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(number % 10, "th")
    return f"{number}{suffix}"


def missing(guild: discord.Guild, config: discord.Row | None) -> list[str]:
    if not config:
        return ["Welcomer is not configured. Run `/setup welcomer` first."]
    labels = {
        "welcome_channel": "Welcome",
        "verify_channel": "Verify",
        "link_channel": "Links",
        "bot_commands_channel": "Bot commands",
        "shop_channel": "Shop",
    }
    return [
        f"{label} channel is missing or not a text channel."
        for key, label in labels.items()
        if not config[key] or not isinstance(guild.get_channel(config[key]), discord.TextChannel)
    ]


def welcome_embed(
    bot: discord.Client, guild: discord.Guild, member: discord.Member, config: discord.Row
) -> discord.Embed:
    count = guild.member_count or len(guild.members)
    result = embed(
        "🌙 Welcome to the community",
        f"Welcome {member.mention} — you are our **{ordinal(count)} member**!\n\nWelcome to the community. Start with verification, connect your account, and explore the useful channels below.",
    )
    if bot.user:
        result.set_author(name=f"{BRAND_SHORT} • Manager", icon_url=bot.user.display_avatar.url)
    else:
        result.set_author(name=f"{BRAND_SHORT} • Manager")
    result.add_field(
        name="🧭 Server navigation",
        value=f"✅ **Verify / Server Selector**\nHead to <#{config['verify_channel']}>.\n\n🔗 **Link Your Account**\nLink your account in <#{config['link_channel']}>.\n\n🤖 **Bot Commands**\nUse <#{config['bot_commands_channel']}>.\n\n🛒 **Visit Our Store**\nCheck <#{config['shop_channel']}>.",
        inline=False,
    )
    result.add_field(
        name="🎫 Support",
        value=f"Open a ticket from the **{BRAND_SHORT} Support Center** panel. EU and NA support are available.",
        inline=False,
    )
    result.set_footer(text=f"💙 {BRAND_SHORT} • Manager • Welcome to the community")
    logo.attach_logo(result, guild.id, getattr(bot, "database", None), thumbnail=True)
    return result


async def send_welcome(bot: discord.Client, database: Database, member: discord.Member) -> None:
    config = database.config(member.guild.id)
    problems = missing(member.guild, config)
    if problems:
        return
    channel = member.guild.get_channel(config["welcome_channel"])
    if isinstance(channel, discord.TextChannel):
        await channel.send(
            embed=welcome_embed(bot, member.guild, member, config),
            file=logo.logo_file(member.guild.id, database),
        )
