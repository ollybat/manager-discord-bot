"""/help: what somebody can use, in groups. Players get theirs on one page, staff pick an area."""

from __future__ import annotations

from typing import Any

import discord

from spinback.client import bot, settings
from spinback.commands import access, guides
from spinback.ui import kit
from spinback.ui.panel import Panel


def rights(guild: Any, member: Any) -> frozenset[str]:
    """What this member may use here, by the names in guides.py."""
    found = set(guides.PLAYERS)
    if settings.owner_id and member.id == settings.owner_id:
        found.add(guides.BOT_OWNER)
    if guild is None:
        return frozenset(found)
    if access._role_access(guild, member, True):
        found.add(guides.STAFF)
    if access._role_access(guild, member, False):
        found.add(guides.ADMIN)
    if access._runs_the_server(guild, member):
        found.add(guides.DASHBOARD)
    if member.id == guild.owner_id:
        found.add(guides.SERVER_OWNER)
    return frozenset(found)


class HelpPages(Panel):
    def __init__(self, bot: Any, guild: Any, member: Any) -> None:
        self.bot = bot
        self.rights = rights(guild, member)
        self.entries = guides.usable(guides.catalog(bot.tree), self.rights)
        self.area = guides.SECTIONS[0]
        self.wanted = ""
        super().__init__()

    def _lists(self) -> list[Any]:
        """The commands of everybody, written out."""
        parts: list[Any] = []
        for section in guides.SECTIONS:
            if not section.about:
                lines = "\n".join(map(guides.line, section.of(self.entries)))
                parts += [kit.divider(), f"### {section.icon} {section.name}\n{lines}"]
        return parts

    def home(self) -> kit.Card:
        areas = [s for s in guides.SECTIONS if s.about and s.of(self.entries)]
        buttons = [
            kit.button("Search", self.ask(self._search), emoji="🔎"),
            kit.button("Typed commands", self.go(self.typed), emoji="⌨️"),
        ]
        if not areas:
            return self.card(
                "## 👋 What you can do here",
                "Press a command to use it. You don't have to remember anything: each one opens a page with buttons.",
                self._lists(),
                kit.divider(),
                kit.row(*buttons),
                banner="help",
            )

        async def picked(interaction: Any, values: list[str]) -> None:
            self.area = next(section for section in guides.SECTIONS if section.key == values[0])
            await self.show(interaction, self.section)

        return self.card(
            "## 👋 What you can do here",
            "Pick an area. Every command opens a page with buttons, so there's nothing to type after it.",
            kit.divider(),
            "\n".join(f"{s.icon} **{s.name}:** {s.about}" for s in areas),
            kit.menu("Open an area", [(s.name, s.key, s.about, s.icon) for s in areas], picked),
            kit.divider(),
            kit.row(kit.button("What players can use", self.go(self.players), emoji="👤"), *buttons),
            banner="help",
        )

    def section(self) -> kit.Card:
        return self.card(
            f"## {self.area.icon} {self.area.name}",
            "\n".join(map(guides.line, self.area.of(self.entries))),
            self.back(),
        )

    def players(self) -> kit.Card:
        return self.card("## 👤 What players can use", self._lists(), kit.divider(), self.back())

    def typed(self) -> kit.Card:
        mine = [command for command in guides.TYPED if command.access in self.rights]
        return self.card(
            "## ⌨️ Typed commands",
            "A few quick ones you type in the chat. Everybody in the channel sees the answer.",
            "\n".join(f"- `{c.usage.replace('!', settings.prefix, 1)}`: {c.description}" for c in mine),
            self.back(),
        )

    def _search(self) -> kit.Form:
        async def sent(interaction: Any, given: dict[str, Any]) -> None:
            self.wanted = given["words"]
            await self.show(interaction, self.found)

        return kit.Form(
            "Search the commands",
            sent,
            words=kit.field(
                "What are you looking for?", "For example: ticket, ban, rules", value=self.wanted
            ),
        )

    def found(self) -> kit.Card:
        lines = [guides.line(entry) for entry in guides.search(self.entries, self.wanted)]
        shown, turning = self.paged(lines, 15)
        return self.card(
            f"## 🔎 {kit.escape(kit.clip(self.wanted, 60))}",
            "\n".join(shown) or "**Nothing found.** Try a shorter word.",
            turning,
            kit.row(kit.button("Search again", self.ask(self._search), emoji="🔎"), self.back_button()),
        )


@bot.tree.command(name="help", description="What you can use here")
async def help_command(i: discord.Interaction):
    await HelpPages(bot, i.guild, i.user).show(i)
