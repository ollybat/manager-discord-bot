"""/info and /avatar: a page about somebody, about the server and about the bot."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import discord

from spinback.brand.identity import WEBSITE_URL
from spinback.commands import guides
from spinback.community.hub import PlayerHub
from spinback.core.utils import staff_member
from spinback.staff import records
from spinback.staff.members import MemberPages
from spinback.ui import kit
from spinback.ui.panel import Panel


def facts(member: Any) -> str:
    """What everybody on the server can see about a member."""
    lines = []
    if getattr(member, "joined_at", None):
        lines.append(f"**Joined:** {kit.when(member.joined_at)}")
    lines.append(f"**Discord account:** made {kit.when(member.created_at)}")
    if getattr(member, "premium_since", None):
        lines.append(f"**Boosts the server:** since {kit.when(member.premium_since, 'D')}")
    roles = [role.mention for role in reversed(getattr(member, "roles", ())) if not role.is_default()]
    more = f" and {len(roles) - 15} more" if len(roles) > 15 else ""
    lines.append(f"**Roles:** {', '.join(roles[:15]) or 'none'}{more}")
    return "\n".join(lines)


class People(Panel):
    """Somebody's page and their picture. What staff noted is for staff, and for whoever it is about."""

    def __init__(self, bot: Any, guild: Any, viewer: Any, who: Any = None) -> None:
        self.bot, self.guild, self.viewer, self.who = bot, guild, viewer, who or viewer
        super().__init__()

    async def _picked(self, interaction: Any, picked: list[Any]) -> None:
        self.who = self.guild.get_member(picked[0].id) or picked[0]
        await self.show(interaction)

    def home(self) -> kit.Card:
        who = self.who
        mine, staff = who.id == self.viewer.id, staff_member(self.viewer, self.bot.database)
        noted = None
        if mine or staff:
            rows = self.bot.database.member_history(self.guild.id, who.id, 25)
            noted = f"**What staff noted{' about you' if mine else ''}:** {records.totals(rows)}"
        return self.card(
            f"## {kit.escape(who.display_name)}",
            kit.section(f"<@{who.id}>\n**Name:** {kit.escape(who.name)}", who.display_avatar.url),
            facts(who),
            noted,
            kit.row(
                kit.button("Picture", self.go(self.picture), emoji="🎨"),
                kit.button(
                    "Moderation",
                    self.opens(
                        lambda: MemberPages(self.bot, self.guild, self.viewer, who=who), page="member"
                    ),
                    emoji="🛡️",
                )
                if staff and not mine
                else None,
            ),
            kit.divider(),
            kit.pick_member("Look at somebody else", self._picked),
        )

    async def picture(self) -> kit.Card:
        who = self.who
        full = _big(who.display_avatar)
        everywhere = _big(getattr(who, "avatar", None)) if getattr(who, "guild_avatar", None) else None
        behind = await self._banner()
        return self.card(
            f"## {kit.escape(who.display_name)}",
            kit.pictures(*filter(None, (full, everywhere, behind))),
            kit.row(
                kit.link("Open it", full),
                kit.link("Their other picture", everywhere) if everywhere else None,
                kit.link("Their banner", behind) if behind else None,
                kit.button("About them", self.go(self.home), emoji="👤"),
            ),
            kit.pick_member("Look at somebody else", self._picked),
        )

    async def _banner(self) -> str | None:
        """Discord only tells about the picture behind a profile when asked for that one person."""
        fetch = getattr(self.bot, "fetch_user", None)
        if fetch is None:
            return None
        try:
            found = (await fetch(self.who.id)).banner
        except discord.HTTPException:
            return None
        return _big(found) if found else None


def _big(asset: Any) -> str | None:
    if asset is None:
        return None
    return asset.with_size(1024).url if isinstance(asset, discord.Asset) else asset.url


def server_card(bot: Any, guild: Any) -> kit.Card:
    """The server in numbers, for everybody in the channel."""
    icon = getattr(getattr(guild, "icon", None), "url", None)
    made = getattr(guild, "created_at", None)
    count = guild.member_count or len(guild.members)
    rooms = len(guild.text_channels), len(getattr(guild, "voice_channels", ()))
    boosts = getattr(guild, "premium_subscription_count", 0) or 0
    about = "\n".join(
        filter(
            None,
            (
                f"**Members:** {count:,}",
                f"**Owner:** <@{guild.owner_id}>",
                f"**Made:** {kit.when(made, 'D')}" if made else "",
                f"**Boosts:** {boosts}, level {guild.premium_tier}" if boosts else "",
                f"**Channels:** {rooms[0]} to write in, {rooms[1]} to talk in",
                f"**Roles:** {max(0, len(guild.roles) - 1)}",
            ),
        )
    )

    async def hub(interaction: Any) -> None:
        await PlayerHub(bot, interaction.guild, interaction.user).show(interaction)

    words = getattr(guild, "description", None)
    return kit.Card(
        f"## {kit.escape(guild.name)}" + (f"\n{kit.escape(words)}" if words else ""),
        kit.section(about, icon) if icon else about,
        kit.row(
            kit.button("Your hub", hub, emoji="👤"),
            kit.link("Website", WEBSITE_URL, "🌐"),
            kit.link("Leaderboards", f"{WEBSITE_URL}/leaderboard", "🏆"),
        ),
    )


def pulse(bot: Any) -> str:
    """Whether the bot is quick, and since when it runs."""
    quick = f"{round(bot.latency * 1000)} ms" if bot.latency >= 0 else "no answer from Discord yet"
    since = kit.when(datetime.fromtimestamp(bot.started_at, UTC))
    return f"**Answers in:** {quick}\n**Started:** {since}"


def bot_card(bot: Any) -> kit.Card:
    commands = len(guides.catalog(bot.tree))
    return kit.Card(
        kit.banner("help", "## 💙 SpinBack Manager", moving=True),
        "I answer your tickets, look after the rules and the giveaways, and help staff run the server.",
        kit.divider(),
        f"{pulse(bot)}\n**Commands:** {commands}, all of them in {guides.mention('help')}",
        kit.row(kit.link("Website", WEBSITE_URL, "🌐"), kit.link("Store", f"{WEBSITE_URL}/store", "🛒")),
    )
