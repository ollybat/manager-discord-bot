"""Who may run what: the five staff roles, the staff lock on every non-player command, and the checks
commands use."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable
from typing import Any

import discord
from discord import app_commands

from spinback.client import bot, settings
from spinback.ui.kit import Refused

Rule = Callable[[Any], None]
"""Raises NotAllowed for whoever a command isn't for."""


def _has_role(guild: Any, member: Any, role_ids: Iterable[int]) -> bool:
    """The server's owner and the bot's owner always get in; everyone else needs one of these roles."""
    if not guild or not isinstance(member, discord.Member):
        return False
    if member.id in (guild.owner_id, settings.owner_id):
        return True
    return bool({role.id for role in member.roles} & set(role_ids))


def _role_access(guild: Any, member: Any, require_staff: bool) -> bool:
    """Staff access comes only from the roles saved by /setup roles, never from Discord's own permissions."""
    if not guild:
        return False
    database = bot.database
    picked = database.configured_permission_role_ids if require_staff else database.configured_admin_role_ids
    return _has_role(guild, member, picked(guild.id))


def _privileged(interaction: Any, require_staff: bool = False) -> bool:
    return _role_access(interaction.guild, interaction.user, require_staff)


def _prefix_privileged(ctx: Any, require_staff: bool = False) -> bool:
    return _role_access(ctx.guild, ctx.author, require_staff)


class NotAllowed(Refused, app_commands.CheckFailure):
    """Refused before a command starts. People get to read it like every other Refused."""


def no_access(guild: Any) -> NotAllowed:
    """Why somebody can't use a staff command, and what the server owner has to do when the roles aren't set up."""
    if guild is None:
        return NotAllowed("Only on the server", "Use this command on the server itself.")
    if bot.database.missing_permission_roles(guild.id):
        return NotAllowed(
            "The staff roles aren't set up yet",
            "The server owner picks them with `/setup roles`. Staff commands work after that.",
        )
    return NotAllowed("Only for staff", "`/help` shows what you can use.")


def _staff_rule(interaction: Any) -> None:
    if not _privileged(interaction, True):
        raise no_access(interaction.guild)


def _admin_rule(interaction: Any) -> None:
    _staff_rule(interaction)
    if not _privileged(interaction):
        raise NotAllowed("Only for admins", "Moderators can't change settings. Ask an admin.")


def _runs_the_server(guild: Any, member: Any) -> bool:
    if not guild or not isinstance(member, discord.Member):
        return False
    if member.id == guild.owner_id:  # also before any role is picked: somebody has to be able to start
        return True
    config = bot.database.config(guild.id)
    if not config or not config["owner_role"] or not config["co_owner_role"]:
        return False
    return bool(
        {role.id for role in member.roles} & {int(config["owner_role"]), int(config["co_owner_role"])}
    )


def _dashboard_access(interaction: Any) -> bool:
    return _runs_the_server(interaction.guild, interaction.user)


def _dashboard_rule(interaction: Any) -> None:
    if not _dashboard_access(interaction):
        raise NotAllowed(
            "Only for owners and co-owners", "The server owner picks those roles with `/setup roles`."
        )


def _server_owner_rule(interaction: Any) -> None:
    if not interaction.guild or interaction.user.id != interaction.guild.owner_id:
        raise NotAllowed("Only for the owner of this server", "They pick who is staff.")


def _asks(rule: Rule) -> Callable[[Any], Awaitable[bool]]:
    """A check that remembers its rule: the panel the command opens asks it again at every press (ui/panel.py)."""

    async def predicate(interaction: Any) -> bool:
        rule(interaction)
        interaction.extras.setdefault("guards", []).append(rule)
        return True

    return predicate


PLAYER_COMMANDS = frozenset(
    {
        "help",
        "avatar",
        "account",
        "report",
        "Report message",
        "reimburse",
        "suggestion send",
        "ticket requestclose",
        "info user",
        "info bot",
        "info server",
        "hub",
        "mytickets",
        "status",
    }
)
"""The only slash commands players may use; every other one is for the staff roles saved by /setup roles."""

OWN_ACCESS = frozenset({"ping", "sync", "backup"})
"""Bot-owner commands keep their own check: the bot owner may not hold a staff role in every server."""


_staff_gate = _asks(_staff_rule)


def _player_paths(command) -> list[str]:
    if isinstance(command, app_commands.Group):
        return [
            child.qualified_name
            for child in command.walk_commands()
            if child.qualified_name in PLAYER_COMMANDS
        ]
    return [command.qualified_name] if command.qualified_name in PLAYER_COMMANDS else []


def _visibility(command) -> discord.Permissions:
    """The Discord permission that shows a command, matching the access the /help guide lists for it.

    For a group it is the easiest of its parts, so nobody loses sight of a part they may use.
    """
    from spinback.commands import guides

    paths = (
        [child.qualified_name for child in command.walk_commands()]
        if isinstance(command, app_commands.Group)
        else [command.qualified_name]
    )
    tiers = {guides.COMMAND_ACCESS.get(path, guides.STAFF) for path in paths}
    if tiers & {guides.STAFF}:
        return discord.Permissions(manage_messages=True)
    if tiers & {guides.ADMIN, guides.DASHBOARD}:
        return discord.Permissions(manage_guild=True)
    if tiers & {guides.SERVER_OWNER, guides.BOT_OWNER}:
        return discord.Permissions(administrator=True)
    return discord.Permissions(manage_messages=True)


def hide_from_players(tree: app_commands.CommandTree) -> list[str]:
    """Hide every top-level command or group with no player command in it from Discord's list for members
    without the staff permission, so players only see what they may use. Returns the names hidden here.

    Discord can only hide a whole top-level command, so /ticket, /info and /suggestion stay listed for their
    player parts; their staff parts are still refused by the staff lock. Server owners can change who sees
    what in Server Settings, Integrations.
    """
    hidden = []
    for command in tree.get_commands():
        if command.default_permissions is not None or _player_paths(command) or command.name in OWN_ACCESS:
            continue
        command.default_permissions = _visibility(command)
        hidden.append(command.name)
    return hidden


def lock_to_staff(tree: app_commands.CommandTree) -> int:
    """Make every slash command staff-only except the player ones. Returns how many were locked."""
    locked = 0

    def walk(command) -> None:
        nonlocal locked
        if isinstance(command, app_commands.Group):
            for child in command.commands:
                walk(child)
            return
        path = command.qualified_name
        if path in PLAYER_COMMANDS or path in OWN_ACCESS or _staff_gate in command.checks:
            return
        command.add_check(_staff_gate)
        locked += 1

    for command in tree.get_commands():
        walk(command)
    return locked


def is_admin(interaction: discord.Interaction) -> bool:
    """Whether they may change settings, on a panel that all of staff can open."""
    return _privileged(interaction)


def is_owner(interaction: discord.Interaction) -> bool:
    """Whether they run the server: its owner, or the Owner and Co-owner roles."""
    return _dashboard_access(interaction)


def _only(rule: Rule, **seen_with: bool) -> Callable[[Any], Any]:
    """The check, and the Discord permission somebody needs to be shown the command at all."""
    check, shown = app_commands.check(_asks(rule)), app_commands.default_permissions(**seen_with)
    return lambda command: shown(check(command))


def staff() -> Callable[[Any], Any]:
    """For a command that everyone on staff may use."""
    return _only(_staff_rule, manage_messages=True)


def admin() -> Callable[[Any], Any]:
    """For a command that changes settings."""
    return _only(_admin_rule, manage_guild=True)


def dashboard_access() -> Callable[[Any], Any]:
    """For a command of the people who run the server."""
    return _only(_dashboard_rule, manage_guild=True)


def server_owner_only() -> Callable[[Any], Any]:
    return _only(_server_owner_rule, administrator=True)
