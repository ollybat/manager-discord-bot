"""Who may run what: the five staff roles, the staff lock on every non-player command, and the checks
commands use."""

from __future__ import annotations

import discord
from discord import app_commands

from spinback.client import bot, settings
from spinback.ui.kit import Refused


def guild(i):
    return i.guild


def _member_role_ids(member) -> set[int]:
    return {role.id for role in getattr(member, "roles", ())}


def _elder_of(guild, user) -> bool:
    """The server owner and the bot owner always keep control of their own server."""
    if not guild or not user:
        return False
    return user.id in {guild.owner_id, settings.owner_id}


def _role_access(guild, member, require_staff: bool) -> bool:
    """Staff access comes only from the roles saved by /setup roles."""
    if not guild or not isinstance(member, discord.Member):
        return False
    if _elder_of(guild, member):
        return True
    allowed = set(
        bot.database.configured_admin_role_ids(guild.id)
        if not require_staff
        else bot.database.configured_permission_role_ids(guild.id)
    )
    if not allowed:
        return False
    return bool(_member_role_ids(member) & allowed)


def _privileged(interaction: discord.Interaction, require_staff: bool = False) -> bool:
    return _role_access(interaction.guild, interaction.user, require_staff)


def _prefix_privileged(ctx, require_staff: bool = False) -> bool:
    return _role_access(ctx.guild, ctx.author, require_staff)


class NotAllowed(Refused, app_commands.CheckFailure):
    """Refused before a command starts. People get to read it like every other Refused."""


def no_access(guild) -> NotAllowed:
    """Why somebody can't use a staff command, and what the server owner has to do when the roles aren't set up."""
    if guild is None:
        return NotAllowed("Only on the server", "Use this command on the server itself.")
    if bot.database.missing_permission_roles(guild.id):
        return NotAllowed(
            "The staff roles aren't set up yet",
            "The server owner picks them with `/setup roles`. Staff commands work after that.",
        )
    return NotAllowed("Only for staff", "`/help` shows what you can use.")


def _permission_check(require_staff: bool = False):
    async def predicate(interaction: discord.Interaction) -> bool:
        if _privileged(interaction, require_staff):
            return True
        raise no_access(interaction.guild)

    return app_commands.check(predicate)


PLAYER_COMMANDS = frozenset(
    {
        "help",
        "avatar",
        "account",
        "report",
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


async def _staff_gate(interaction: discord.Interaction) -> bool:
    if _privileged(interaction, True):
        return True
    raise no_access(interaction.guild)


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
    if tiers & {guides.STAFF, guides.MANAGE_MESSAGES}:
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


def _only(check, **seen_with):
    """The check, and the Discord permission somebody needs to be shown the command at all."""
    shown = app_commands.default_permissions(**seen_with)
    return lambda command: shown(check(command))


def admin():
    """For a command that changes settings."""
    return _only(_permission_check(False), manage_guild=True)


def staff():
    """For a command that everyone on staff may use."""
    return _only(_permission_check(True), manage_messages=True)


def _dashboard_access(interaction: discord.Interaction) -> bool:
    if not interaction.guild or not isinstance(interaction.user, discord.Member):
        return False
    if interaction.user.id == interaction.guild.owner_id:
        return True
    config = bot.database.config(interaction.guild.id)
    if not config or not config["owner_role"] or not config["co_owner_role"]:
        return False
    return bool(
        {role.id for role in interaction.user.roles}
        & {int(config["owner_role"]), int(config["co_owner_role"])}
    )


def dashboard_access():
    async def predicate(interaction: discord.Interaction) -> bool:
        if _dashboard_access(interaction):
            return True
        raise NotAllowed(
            "Only for owners and co-owners", "The server owner picks those roles with `/setup roles`."
        )

    return app_commands.check(predicate)


def server_owner_only():
    async def predicate(interaction: discord.Interaction) -> bool:
        return bool(
            interaction.guild and interaction.user and interaction.user.id == interaction.guild.owner_id
        )

    return app_commands.check(predicate)
