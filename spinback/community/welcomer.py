"""The card for new members: who joined, and the few places to go first. Staff set it up with /setup welcomer."""

from __future__ import annotations

import logging
from typing import Any

import discord

from spinback.brand.identity import WEBSITE_URL
from spinback.community import posted
from spinback.tickets.panel import support_channel
from spinback.ui import kit, posting
from spinback.ui.kit import Refused

log = logging.getLogger(__name__)

NOBODY = discord.AllowedMentions.none()


def ordinal(number: int) -> str:
    suffix = "th" if 10 <= number % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(number % 10, "th")
    return f"{number:,}{suffix}"


def channel_of(bot: Any, guild: Any, key: str = "welcome_channel") -> Any:
    config = bot.database.config(guild.id)
    return guild.get_channel(int(config[key])) if config and config[key] else None


def card(bot: Any, guild: Any, member: Any) -> kit.Card:
    rules = posted.link_to(guild, posted.get(bot.database, guild.id, "rules"))
    link, support = channel_of(bot, guild, "link_channel"), support_channel(bot.database, guild)
    places = (
        ("📋 Read the rules", "Short and clear. Everyone plays by them.", "Rules", rules),
        (
            "🔗 Link your gamer tag",
            "For your stats, your clan and everything you buy.",
            "Link",
            link and link.jump_url,
        ),
        (
            "🌐 Look around the website",
            "Leaderboards, clans, the map and the store.",
            "Website",
            WEBSITE_URL,
        ),
        ("🎫 Need a hand?", "Open a ticket and staff help you.", "Support", support and support.jump_url),
    )
    return kit.Card(
        kit.banner("join", None),
        kit.section(
            f"### Hey {member.mention}, welcome to {kit.escape(guild.name)}!\n"
            f"You're the **{ordinal(guild.member_count or len(guild.members))}** member.",
            member.display_avatar.url,
        ),
        posted.own_line(posted.get(bot.database, guild.id, "welcome").settings),
        kit.divider(),
        [kit.setting(name, words, kit.link(label, url)) for name, words, label, url in places if url],
        timeout=None,
    )


async def welcome(bot: Any, member: Any) -> None:
    """Somebody joined. Nothing happens without a welcome channel, or for a bot."""
    channel = channel_of(bot, member.guild)
    if channel is None or member.bot:
        return
    pings = discord.AllowedMentions(users=[member], roles=False, everyone=False)
    try:
        await channel.send(view=card(bot, member.guild, member), allowed_mentions=pings)
    except discord.HTTPException as error:
        log.warning("Could not welcome member %s in channel %s: %s", member.id, channel.id, error)


async def try_out(bot: Any, member: Any) -> Any:
    """Posts the card as if this member just joined, without the ping. Gives back the channel."""
    channel = channel_of(bot, member.guild)
    if channel is None:
        raise Refused("No welcome channel yet", "Pick one with `/setup welcomer`.")
    try:
        await channel.send(view=card(bot, member.guild, member), allowed_mentions=NOBODY)
    except discord.Forbidden:
        raise posting.cant_post(channel) from None
    except discord.HTTPException:
        raise Refused("Discord didn't take it", "Try again in a moment.") from None
    return channel


class WelcomePages(posted.PostedPages):
    """/setup welcomer: where new members are welcomed and what they read."""

    def __init__(self, bot: Any, guild: Any) -> None:
        self.bot, self.guild = bot, guild
        super().__init__()

    def home(self) -> kit.Card:
        channel, link = (channel_of(self.bot, self.guild, key) for key in ("welcome_channel", "link_channel"))

        async def show_me(interaction: Any) -> None:
            await kit.answer(interaction, card(self.bot, self.guild, interaction.user))

        async def test(interaction: Any) -> str:
            there = await try_out(self.bot, interaction.user)
            return kit.done("Posted", f"in <#{there.id}>. A test pings nobody.")

        return self.card(
            "## 👋 Welcome messages",
            f"**On.** New members are welcomed in <#{channel.id}>."
            if channel
            else "**Off.** Pick a channel, and everyone who joins is welcomed there.",
            kit.pick_channel(
                "Where new members are welcomed",
                self.do(self._save("welcome_channel")),
                now=[channel.id] if channel else (),
                least=0,
            ),
            "**Where players link their gamer tag**\nThe card gets a button that leads there.",
            kit.pick_channel(
                "Pick the channel, or leave it out",
                self.do(self._save("link_channel")),
                now=[link.id] if link else (),
                least=0,
            ),
            kit.setting(
                "Your own line",
                posted.own_line(self.kept("welcome").settings) or "None yet. It goes under the greeting.",
                kit.button(
                    "Change",
                    self.write_line(
                        "welcome", self.home, "The next wipe is on Friday", "It goes under the greeting."
                    ),
                    emoji="✏️",
                ),
            ),
            "-# The buttons to the rules and to support follow your posted panels by themselves.",
            kit.divider(),
            kit.row(
                kit.button("Show me", show_me, emoji="👀"),
                kit.button("Post a test", self.do(test), off=channel is None, emoji="🧪"),
                self.way_out(),
            ),
        )

    def _save(self, key: str) -> Any:
        async def picked(_interaction: Any, channels: list[Any]) -> str:
            self.bot.database.upsert_config(self.guild.id, **{key: channels[0].id if channels else None})
            if key == "welcome_channel":
                return kit.done("On" if channels else "Off")
            return kit.done("Saved")

        return picked
