"""Welcome messages: the welcome card for new members and the check for which welcome channels are set."""

from __future__ import annotations

import logging
import os

import discord

from spinback.brand import logo
from spinback.brand.identity import BRAND_SHORT
from spinback.core.database import Database
from spinback.ui.embeds import embed

log = logging.getLogger(__name__)


def ordinal(number: int) -> str:
    suffix = "th" if 10 <= number % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(number % 10, "th")
    return f"{number}{suffix}"


WEBSITE_URL = (os.getenv("SPINBACK_WEBSITE_URL", "").strip() or "https://spinback.up.railway.app").rstrip("/")
"""The SpinBack website the welcome card links to; set SPINBACK_WEBSITE_URL in Railway to change it."""


def _channel(config, key: str) -> int | None:
    try:
        return int(config[key]) if config and config[key] else None
    except (IndexError, KeyError, TypeError, ValueError):
        return None


def missing(guild: discord.Guild, config: discord.Row | None) -> list[str]:
    """What stops the welcome card from posting. Only the welcome channel is needed; the rest are extras."""
    channel_id = _channel(config, "welcome_channel")
    if not channel_id:
        return ["No welcome channel yet. Run `/setup welcomer` and pick one."]
    if not isinstance(guild.get_channel(channel_id), discord.TextChannel):
        return [
            "The welcome channel was deleted or isn't a text channel. Pick another with `/setup welcomer`."
        ]
    return []


def welcome_text(member_mention: str, count: int, config, website: str = WEBSITE_URL) -> str:
    """The card's body: who joined, then the three first steps (plus account linking when it is set up)."""
    rules = _channel(config, "rules_channel") or _channel(config, "verify_channel")
    link = _channel(config, "link_channel")
    panel = _channel(config, "panel_channel")
    lines = [
        f"Hey {member_mention}, you are the **{ordinal(count)}** member to join our server!",
        "",
        "📋 **Read the Rules**",
        f"Make sure to check out our server rules{f' in <#{rules}>' if rules else ''} to get started.",
        "🌐 **Get Started**",
        f"[Visit the {BRAND_SHORT} website]({website})",
        "💎 **Earn Gems**",
        f"Earn gems just by playing and spend them in the [Gem Shop]({website}/store).",
    ]
    if link:
        lines += ["🔗 **Link Your Account**", f"Link your gamer tag in <#{link}> to get your gems and perks."]
    if panel:
        lines += ["🎫 **Need Help?**", f"Open a ticket in <#{panel}> and staff will help you."]
    return "\n".join(lines)


def welcome_embed(
    bot: discord.Client, guild: discord.Guild, member: discord.Member, config: discord.Row
) -> discord.Embed:
    count = guild.member_count or len(getattr(guild, "members", ()) or ())
    result = embed(f"Welcome to {BRAND_SHORT}!", welcome_text(member.mention, count, config))
    logo.attach_logo(result, guild.id, getattr(bot, "database", None), thumbnail=True)
    return result


async def send_welcome(bot: discord.Client, database: Database, member: discord.Member) -> None:
    config = database.config(member.guild.id)
    if missing(member.guild, config):
        return
    channel = member.guild.get_channel(int(config["welcome_channel"]))
    if isinstance(channel, discord.TextChannel):
        try:
            await channel.send(
                content=member.mention,
                embed=welcome_embed(bot, member.guild, member, config),
                file=logo.logo_file(member.guild.id, database),
                allowed_mentions=discord.AllowedMentions(users=[member], roles=False, everyone=False),
            )
        except discord.DiscordException:
            log.warning("Could not post the welcome for %s in #%s", member.id, channel.name)
