"""Who may run what: the five staff roles, the staff lock on every non-player command, and the checks
commands use."""

from __future__ import annotations

import discord
from discord import app_commands

from spinback.client import bot, settings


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


def _access_notice(guild) -> str:
    """Explain a refused staff command, naming the setup step when it is missing."""
    if guild is None:
        return "❌ This only works inside a server."
    missing = bot.database.missing_permission_roles(guild.id)
    if missing:
        return (
            "⚠️ This server has not finished staff setup yet. The server owner must run "
            "/setup roles to choose the staff roles, and only those roles can use staff commands."
        )
    return (
        "🔒 Only members with a configured staff role can use that. Check /help for what each command needs."
    )


class StaffAccessError(app_commands.CheckFailure):
    """Refusal that carries its own reason, so the error handler can explain the setup step."""


def _permission_check(require_staff: bool = False):
    async def predicate(interaction: discord.Interaction) -> bool:
        if _privileged(interaction, require_staff):
            return True
        raise StaffAccessError(_access_notice(interaction.guild))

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
    }
)
"""The only slash commands players may use; every other one is for the staff roles saved by /setup roles."""

OWN_ACCESS = frozenset({"ping", "sync", "backup"})
"""Bot-owner commands keep their own check: the bot owner may not hold a staff role in every server."""


async def _staff_gate(interaction: discord.Interaction) -> bool:
    if _privileged(interaction, True):
        return True
    raise StaffAccessError(_access_notice(interaction.guild))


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


def admin():
    return _permission_check(False)


def staff():
    return _permission_check(True)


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
        return _dashboard_access(interaction)

    return app_commands.check(predicate)


def server_owner_only():
    async def predicate(interaction: discord.Interaction) -> bool:
        return bool(
            interaction.guild and interaction.user and interaction.user.id == interaction.guild.owner_id
        )

    return app_commands.check(predicate)
