"""Every command the bot has, who may use it and where /help lists it.

The names and descriptions come from the commands themselves; this file adds the access and the section. A test fails
when a command is missing here.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable
from dataclasses import dataclass
from typing import Any

import discord
from discord import app_commands

EVERYONE = "everyone"
TICKET_PARTICIPANT = "ticket_participant"
STAFF = "staff"
ADMIN = "admin"
DASHBOARD = "dashboard"
SERVER_OWNER = "server_owner"
BOT_OWNER = "bot_owner"

PLAYERS = frozenset({EVERYONE, TICKET_PARTICIPANT})
"""What anybody may use. The command for the player of a ticket looks by itself whether it is their ticket."""

ids: dict[str, int] = {}
"""The ids Discord gave the commands; with one, a name in a message can be pressed."""


def learn(commands: Iterable[Any]) -> None:
    """Keeps the ids of the commands that were just sent to Discord."""
    ids.update(
        {
            command.name: command.id
            for command in commands
            if command.type is discord.AppCommandType.chat_input
        }
    )


def mention(path: str) -> str:
    """A command by its name, for example "ticket claim". People can press it once Discord gave it an id."""
    found = ids.get(path.split(" ")[0])
    return f"</{path}:{found}>" if found else f"`/{path}`"


@dataclass(frozen=True)
class CommandEntry:
    path: str
    description: str
    access: str
    menu: str = ""
    """What to press on for one that isn't typed: "a message" or "somebody"."""


@dataclass(frozen=True)
class Section:
    key: str
    icon: str
    name: str
    about: str
    """One line about it on the page where staff pick an area. Without one it's a part of the page players get."""
    paths: tuple[str, ...]

    def of(self, entries: Iterable[CommandEntry]) -> list[CommandEntry]:
        """Its commands among these, in the order of the section."""
        found = {entry.path: entry for entry in entries}
        return [found[path] for path in self.paths if path in found]


SECTIONS = (
    Section(
        "help",
        "🎫",
        "Get help",
        "",
        ("hub", "mytickets", "reimburse", "ticket requestclose", "report", "Report message", "help"),
    ),
    Section(
        "server",
        "🎮",
        "You and the server",
        "",
        (
            "account",
            "status",
            "suggestion send",
            "info server",
            "info user",
            "avatar",
            "info bot",
        ),
    ),
    Section(
        "tickets",
        "🎫",
        "Tickets",
        "Take them, answer and close them",
        (
            "ticket list",
            "ticket claim",
            "ticket tools",
            "reply",
            "ticket close",
            "ticket transfer",
            "ticket add",
            "ticket remove",
            "ticket priority",
            "ticket note",
            "ticket notes",
            "ticket summary",
            "ticket draft",
            "ticket assistant",
            "ticket transcript",
            "ticket stats",
        ),
    ),
    Section(
        "team",
        "👥",
        "Your team",
        "Who is on duty, the staff hub and the numbers",
        ("staffhub", "duty", "staffboard"),
    ),
    Section(
        "moderation",
        "🛡️",
        "Moderation",
        "Look somebody up, warn, time out, ban, and clear a channel",
        (
            "modlog",
            "Look up",
            "warn",
            "timeout",
            "untimeout",
            "kick",
            "ban",
            "unban",
            "purge",
            "slowmode",
            "modstats",
            "anti-links",
        ),
    ),
    Section(
        "community",
        "🎁",
        "For your players",
        "Giveaways, suggestions, bounties and clan offers",
        (
            "giveaway start",
            "giveaway list",
            "giveaway end",
            "giveaway config",
            "suggestion list",
            "suggestion config",
            "bounty list",
            "bounty add",
            "bounty wipe",
            "bounty claim",
            "bounty remove",
            "bounty board",
            "clanoffers requests",
            "clanoffers post",
            "clanoffers offers",
            "clanoffers schedule",
        ),
    ),
    Section(
        "panels",
        "📌",
        "Panels and messages",
        "What stands in your channels: the rules, the links, the store and your own posts",
        (
            "embed",
            "embed-edit",
            "rules post",
            "rules edit",
            "rules preview",
            "panel links",
            "panel gems",
            "panel store",
            "roles setchannel",
        ),
    ),
    Section(
        "setup",
        "⚙️",
        "Set-up",
        "The dashboard, who is staff, where tickets go, and new members",
        (
            "dashboard",
            "setup status",
            "setup roles",
            "setup tickets",
            "setup logo",
            "setup welcomer",
            "welcomer preview",
            "welcomer test",
            "verifypanel",
            "ai setup",
            "ai info",
            "ai status",
        ),
    ),
    Section(
        "owner",
        "🔧",
        "The bot itself",
        "Its health, its commands and a copy of its data",
        ("ping", "sync", "backup"),
    ),
)

_BY_ACCESS: dict[str, tuple[str, ...]] = {
    EVERYONE: tuple(
        path
        for section in SECTIONS
        if not section.about
        for path in section.paths
        if path != "ticket requestclose"
    ),
    TICKET_PARTICIPANT: ("ticket requestclose",),
    DASHBOARD: ("dashboard",),
    SERVER_OWNER: ("setup roles",),
    BOT_OWNER: ("ping", "sync", "backup"),
    ADMIN: (
        "ai setup",
        "ai info",
        "ai status",
        "setup status",
        "setup logo",
        "setup tickets",
        "setup welcomer",
        "verifypanel",
        "anti-links",
        "suggestion config",
        "rules post",
        "rules edit",
        "rules preview",
        "roles setchannel",
        "welcomer preview",
        "welcomer test",
        "giveaway start",
        "giveaway config",
        "giveaway list",
        "giveaway end",
        "bounty board",
        "clanoffers post",
        "clanoffers schedule",
        "clanoffers offers",
        "panel links",
        "panel store",
        "panel gems",
    ),
}
_KNOWN = {path: access for access, paths in _BY_ACCESS.items() for path in paths}
COMMAND_ACCESS = {path: _KNOWN.get(path, STAFF) for section in SECTIONS for path in section.paths}


@dataclass(frozen=True)
class Typed:
    """A command that is typed in the chat."""

    name: str
    usage: str
    access: str
    description: str


TYPED = (
    Typed("help", "!help", EVERYONE, "The commands you can use"),
    Typed("serverinfo", "!serverinfo", EVERYONE, "This server in numbers"),
    Typed("mytickets", "!mytickets", STAFF, "Your open tickets"),
    Typed("stats", "!stats", STAFF, "The numbers of support"),
    Typed("weekly", "!weekly", STAFF, "The last 7 days of tickets"),
    Typed("aigaps", "!aigaps", STAFF, "What the AI helper didn't know"),
    Typed("whois", "!whois <member>", STAFF, "Who somebody is"),
    Typed("clear", "!clear [count] [reason]", STAFF, "Delete the newest messages here"),
    Typed("lock", "!lock", STAFF, "Stop members from writing here"),
    Typed("unlock", "!unlock", STAFF, "Let them write again"),
)


def catalog(tree: Any) -> tuple[CommandEntry, ...]:
    """Every command of the bot, also the ones behind a right-click."""
    found = []
    for top in tree.get_commands():
        group = isinstance(top, app_commands.Group)
        for command in top.walk_commands() if group else [top]:
            if isinstance(command, app_commands.Group):
                continue
            path = command.qualified_name
            menu = ""
            if isinstance(command, app_commands.ContextMenu):
                menu = "a message" if command.type is discord.AppCommandType.message else "somebody"
            words = MENUS.get(path, "") if menu else command.description
            found.append(CommandEntry(path, words, COMMAND_ACCESS.get(path, STAFF), menu))
    return tuple(sorted(found, key=lambda entry: entry.path))


MENUS = {
    "Report message": "Tell staff about a message",
    "Look up": "Who somebody is, and what staff did to them before",
}
"""Discord has no descriptions for these."""


def usable(entries: Iterable[CommandEntry], rights: Collection[str]) -> list[CommandEntry]:
    return [entry for entry in entries if entry.access in rights]


def line(entry: CommandEntry) -> str:
    """One command in a list."""
    if entry.menu:
        return f"- **{entry.path}:** {entry.description}. Right-click {entry.menu}, then **Apps**"
    return f"- {mention(entry.path)}: {entry.description}"


def search(entries: Iterable[CommandEntry], words: str) -> list[CommandEntry]:
    """The commands with these words in their name, and then the ones with them in their description."""
    wanted = words.strip().lower().lstrip("/")
    named, about = [], []
    for entry in entries:
        if wanted in entry.path.lower():
            named.append(entry)
        elif wanted in entry.description.lower():
            about.append(entry)
    return named + about
