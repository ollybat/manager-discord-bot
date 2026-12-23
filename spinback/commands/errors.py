"""What people read when a command is refused or goes wrong. The handlers in bot.py send it."""

from __future__ import annotations

import math
from collections.abc import Sequence

import discord
from discord import app_commands
from discord.ext import commands

from spinback.ui import kit
from spinback.ui.kit import Refused, notice

# Discord's own names for permissions that the library calls something else.
_NAMES = {
    "manage_guild": "Manage Server",
    "moderate_members": "Time Out Members",
    "manage_emojis_and_stickers": "Manage Expressions",
    "send_tts_messages": "Send Text-to-Speech Messages",
}


def permission_names(names: Sequence[str]) -> str:
    """'**Manage Messages** and **Ban Members**', as they stand in Discord's role settings."""
    return kit.in_words([f"**{_NAMES.get(name) or name.replace('_', ' ').title()}**" for name in names])


def _wait(seconds: float) -> str:
    seconds = max(1, math.ceil(seconds))
    return kit.plural(seconds, "second") if seconds < 60 else kit.lasting(math.ceil(seconds / 60))


def too_late(error: Exception) -> bool:
    """Discord has already told them that the command didn't answer, and takes no answer any more."""
    original = getattr(error, "original", error)
    return isinstance(original, discord.NotFound) and original.code == 10062


def explain(error: Exception, usage: str = "") -> kit.Card | None:
    """The card for an error people can do something about. None when it is a mistake of ours, which belongs in the
    log. `usage` is how to write the text command they tried."""
    original = getattr(error, "original", error)
    if isinstance(original, Refused):
        return original.card()
    if isinstance(error, (app_commands.CommandOnCooldown, commands.CommandOnCooldown)):
        return notice("info", "Not so fast", f"You can use this again in {_wait(error.retry_after)}.")
    if isinstance(error, (app_commands.BotMissingPermissions, commands.BotMissingPermissions)):
        needed = permission_names(error.missing_permissions)
        return notice("error", "I'm missing a permission", f"Give me {needed}, then try again.")
    if isinstance(error, (app_commands.MissingPermissions, commands.MissingPermissions)):
        needed = permission_names(error.missing_permissions)
        return notice("error", "You can't use this command", f"It needs {needed}.")
    if isinstance(error, (app_commands.NoPrivateMessage, commands.NoPrivateMessage)):
        return notice("error", "Only on the server", "Use this command on the server itself.")
    if isinstance(error, commands.MissingRequiredArgument):
        return notice("error", "Something is missing", f"Write it like this: `{usage}`.")
    if isinstance(error, (commands.MemberNotFound, commands.UserNotFound)):
        return notice("error", "I can't find that member", "Mention them, or paste their user ID.")
    if isinstance(error, commands.BadArgument):
        return notice("error", "I don't understand that", f"Write it like this: `{usage}`.")
    if isinstance(error, (app_commands.CheckFailure, commands.CheckFailure)):
        return notice("error", "You can't use this command", "`/help` shows what you can use.")
    if isinstance(original, discord.Forbidden):
        return notice(
            "error",
            "I'm not allowed to do that",
            "I'm missing a permission, or my role is below theirs. Look at my role in **Server Settings**.",
        )
    if isinstance(original, discord.HTTPException) and original.status == 429:
        return notice("info", "Discord is busy", "Wait a moment, then try again.")
    return None
