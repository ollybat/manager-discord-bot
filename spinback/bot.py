"""Start-up and events: loads every command module, answers messages (anti-links, the tickets-only
hint), handles command errors and runs the bot."""

from __future__ import annotations

import datetime
import logging
import time

import discord
from discord import app_commands
from discord.ext import commands

from spinback.brand import emblem, icons
from spinback.client import bot, settings
from spinback.commands import ai, community, info, moderation, player_hub, prefix, setup, staff, tickets
from spinback.commands.access import StaffAccessError, _access_notice
from spinback.commands.general import (
    OwnerConfigurationError,
    OwnerOnlyError,
)
from spinback.community.welcomer import send_welcome
from spinback.core import snapshots
from spinback.core.utils import (
    ANTI_LINK_STRIKE_WINDOW_SECONDS,
    ANTI_LINK_STRIKES,
    anti_link_strike,
    detected_external_links,
    safe_json_list,
)
from spinback.tickets.service import bot_was_tagged
from spinback.ui import kit
from spinback.ui.embeds import embed

log = logging.getLogger("spinback-manager")

# Importing a command module registers its commands on the bot; this is the full list.
COMMAND_MODULES = (setup, tickets, moderation, staff, info, ai, community, player_hub, prefix)


@bot.event
async def on_command_error(ctx, error):
    """Answer a failed prefix command once, in plain language."""
    if isinstance(error, commands.CommandNotFound):
        return
    prefix = settings.prefix
    if isinstance(error, commands.MissingRequiredArgument):
        await ctx.send(
            f"❌ {prefix}{ctx.command.qualified_name} still needs **{error.param.name}**. Try {prefix}help."
        )
        return
    if isinstance(error, (commands.MemberNotFound, commands.UserNotFound)):
        await ctx.send("❌ I could not find that member. Mention them, or paste their user ID.")
        return
    if isinstance(error, commands.BadArgument):
        await ctx.send(
            f"❌ That argument did not fit {prefix}{ctx.command.qualified_name}. Try {prefix}help."
        )
        return
    if isinstance(error, (commands.MissingPermissions, commands.CheckFailure)):
        await ctx.send(_access_notice(ctx.guild if ctx.guild else None))
        return
    if isinstance(error, commands.NoPrivateMessage):
        await ctx.send("❌ This only works inside a server.")
        return
    if isinstance(error, commands.CommandOnCooldown):
        await ctx.send(f"⏳ Slow down a moment — try again in {error.retry_after:.0f}s.")
        return
    log.exception("Prefix command failed", exc_info=error)
    await ctx.send("❌ That command failed. The details are in my logs.")


_ready_once: set[str] = set()


@bot.event
async def on_ready():
    await bot.clear_stale_guild_command_copies()
    if "rules" not in _ready_once:
        # Once per start: the bot's own icons (only the first start ever puts them on Discord), newly written rules,
        # then every posted rules panel again.
        _ready_once.add("rules")
        await emblem.ensure(bot)
        await icons.ensure(bot)
        for guild in bot.guilds:
            bot.rules.apply_updates(guild.id)
            await bot.rules.refresh_panel(guild)


@bot.event
async def on_interaction(interaction: discord.Interaction):
    """Cards and buttons answer by themselves; this one is for a button that nothing listens to any more."""
    await kit.out_of_date(interaction)


_anti_link_warning_cooldown = {}
_ANTI_LINK_COOLDOWN_SECONDS = 30


def _prune_anti_link_cooldown(now):
    cutoff = now - _ANTI_LINK_COOLDOWN_SECONDS
    for key, seen in list(_anti_link_warning_cooldown.items()):
        if seen < cutoff:
            _anti_link_warning_cooldown.pop(key, None)


# Where anti-links looks: text channels, their threads and forum posts, and the chat in voice channels.
_LINK_CHANNELS = (discord.TextChannel, discord.Thread, discord.VoiceChannel, discord.StageChannel)


async def _scan_link_message(message):
    """Delete a message with an outside link, then warn or log as /anti-links says.

    Staff (the owner, admins, anyone with Manage Messages) and the bypass/allowed roles are never checked.
    """
    if (
        message.author.bot
        or not message.guild
        or not isinstance(message.channel, _LINK_CHANNELS)
        or not isinstance(message.author, discord.Member)
    ):
        return
    config = bot.database.config(message.guild.id)
    if not config or not config["anti_links_enabled"]:
        return
    member = message.author
    perms = member.guild_permissions
    bypass = set(safe_json_list(config["anti_links_bypass_roles"], int))
    allowed = set(safe_json_list(config["anti_links_allowed_roles"], int))
    if (
        member.id in {message.guild.owner_id, settings.owner_id}
        or perms.administrator
        or perms.manage_messages
        or any(r.id in bypass for r in member.roles)
    ):
        return
    if any(r.id in allowed for r in member.roles):
        return
    links = detected_external_links(
        message.content or "", tuple(safe_json_list(config["anti_links_whitelist_domains"], str))
    )
    if not links:
        return
    # Message.delete() takes no reason: passing one raised TypeError and nothing was ever deleted.
    try:
        await message.delete()
    except discord.NotFound:
        pass
    except discord.Forbidden:
        log.warning(
            "Anti-links: missing Manage Messages in #%s, so message %s stayed up",
            getattr(message.channel, "name", "?"),
            message.id,
        )
    except discord.HTTPException:
        log.warning("Could not delete anti-link message %s", message.id)
    mode = (
        config["anti_links_action"]
        if config["anti_links_action"] in {"delete", "delete_warn", "delete_log"}
        else "delete_warn"
    )
    key = (message.guild.id, message.channel.id, member.id)
    now = time.monotonic()
    _prune_anti_link_cooldown(now)
    strikes = anti_link_strike(_anti_link_strikes, (message.guild.id, member.id), now)
    timed_out = await _anti_link_timeout(message, config, strikes)
    if mode == "delete_log" or timed_out:
        await _anti_link_log(message, config, links, strikes, timed_out)
    if mode == "delete_warn" and now - _anti_link_warning_cooldown.get(key, 0) > _ANTI_LINK_COOLDOWN_SECONDS:
        _anti_link_warning_cooldown[key] = now
        try:
            await message.channel.send(
                f"{member.mention}, outside links aren't allowed here."
                + (
                    f" You were timed out for {timed_out} minute(s) after {strikes} links."
                    if timed_out
                    else (" Keep posting them and you'll be timed out." if _timeout_minutes(config) else "")
                ),
                delete_after=10,
                allowed_mentions=discord.AllowedMentions(users=[member]),
            )
        except discord.DiscordException:
            pass


_anti_link_strikes: dict[tuple[int, int], list[float]] = {}


def _timeout_minutes(config) -> int:
    try:
        return max(0, int(config["anti_links_timeout_minutes"] or 0))
    except (IndexError, KeyError, TypeError, ValueError):
        return 0


async def _anti_link_timeout(message, config, strikes: int) -> int:
    """Time a member out once they hit the strike limit, when /anti-links has a repeat timeout set.

    Returns the minutes applied, or 0 when nothing was done.
    """
    minutes = _timeout_minutes(config)
    if not minutes or strikes < ANTI_LINK_STRIKES:
        return 0
    member = message.author
    me = message.guild.me
    if not me or not me.guild_permissions.moderate_members or member.top_role >= me.top_role:
        log.warning("Anti-links: can't time out %s (needs Moderate Members and a higher role)", member.id)
        return 0
    try:
        await member.timeout(
            datetime.timedelta(minutes=minutes),
            reason=f"Anti-links: {strikes} outside links in {int(ANTI_LINK_STRIKE_WINDOW_SECONDS // 60)} minutes",
        )
    except discord.DiscordException:
        log.warning("Anti-links: Discord refused the timeout for %s", member.id)
        return 0
    _anti_link_strikes.pop((message.guild.id, member.id), None)
    actor = bot.user.id if bot.user else 0
    bot.database.audit(
        message.guild.id, None, actor, "timeout", f"member={member.id}; minutes={minutes}; anti-links repeat"
    )
    return minutes


async def _anti_link_log(message, config, links, strikes: int, timed_out: int) -> None:
    """Post what was removed, who posted it and where, to the /anti-links log channel."""
    channel_id = config["anti_links_log_channel"]
    if not channel_id:
        return
    log_channel = message.guild.get_channel_or_thread(channel_id)
    if not isinstance(log_channel, discord.abc.Messageable):
        return
    member = message.author
    card = embed(
        "🛡️ Link removed" + (" · member timed out" if timed_out else ""),
        f"{member.mention} posted an outside link in {message.channel.mention}.",
    )
    card.add_field(name="Member", value=f"{member} · `{member.id}`", inline=True)
    card.add_field(name="Strikes (10 min)", value=str(strikes), inline=True)
    if timed_out:
        card.add_field(name="Timeout", value=f"{timed_out} minute(s)", inline=True)
    card.add_field(
        name="Links",
        value=discord.utils.escape_markdown(", ".join(links))[:1000] or "?",
        inline=False,
    )
    text = discord.utils.escape_markdown(message.content or "")[:900]
    if text:
        card.add_field(name="Message", value=text, inline=False)
    card.set_footer(text=f"Message ID {message.id} · Channel ID {message.channel.id}")
    card.timestamp = discord.utils.utcnow()
    try:
        await log_channel.send(embed=card, allowed_mentions=discord.AllowedMentions.none())
    except discord.DiscordException:
        log.warning("Could not write anti-link log for %s", message.id)


@bot.event
async def on_message(message: discord.Message):
    if not message.author.bot and message.guild:
        # Never let a link check stop tickets and commands from working.
        try:
            await _scan_link_message(message)
        except Exception:
            log.exception("Anti-links check failed for message %s", message.id)
    if not message.author.bot and isinstance(message.channel, discord.TextChannel):
        row = bot.database.ticket_by_channel(message.channel.id)
        if row:
            bot.database.mark_activity(row["ticket_id"])
            if not message.content.startswith(settings.prefix):
                bot.tickets.on_ticket_message(message, row)
        elif bot_was_tagged(message):
            await _tickets_only_hint(message)
    elif (
        not message.author.bot
        and isinstance(message.channel, discord.DMChannel)
        and not message.content.startswith(settings.prefix)
    ):
        await _tickets_only_hint(message)
    await bot.process_commands(message)


_HINT_COOLDOWN_SECONDS = 120.0
_hinted_at: dict[int, float] = {}


async def _tickets_only_hint(message: discord.Message) -> None:
    """Someone tagged or DMed the bot outside a ticket: point them to the ticket panel (rate limited)."""
    now = time.monotonic()
    if now - _hinted_at.get(message.author.id, -_HINT_COOLDOWN_SECONDS) < _HINT_COOLDOWN_SECONDS:
        return
    _hinted_at[message.author.id] = now
    where = "the support panel"
    if message.guild is not None:
        config = bot.database.config(message.guild.id)
        if config and config["panel_channel"]:
            where = f"<#{config['panel_channel']}>"
    text = (
        f"🎟️ Hi {message.author.display_name}! I only answer inside tickets. "
        f"Open one from {where} and I'll help you there straight away."
    )
    try:
        if message.guild is None:
            await message.channel.send(text)
        else:
            await message.reply(text, mention_author=False, delete_after=30)
    except discord.DiscordException:
        log.debug("Could not send the tickets-only hint to %s", message.author.id)


@bot.event
async def on_message_edit(before, after):
    if after.content != before.content:
        await _scan_link_message(after)


@bot.event
async def on_member_join(member):
    await send_welcome(bot, bot.database, member)


@bot.event
async def on_member_remove(member):
    ticket_ids = bot.database.mark_owner_left(member.guild.id, member.id)
    for ticket_id in ticket_ids:
        bot.database.audit(member.guild.id, ticket_id, 0, "owner_left")


def _wait_text(seconds: float) -> str:
    """Short human duration used by cooldown feedback."""
    total = max(1, int(round(seconds)))
    minutes, remaining = divmod(total, 60)
    return f"{minutes}m {remaining}s" if minutes else f"{remaining}s"


def command_path(command) -> str:
    """Full slash path of a command object, including its parent groups."""
    names = [getattr(command, "name", "") or ""]
    parent = getattr(command, "parent", None)
    while parent is not None:
        names.append(getattr(parent, "name", "") or "")
        parent = getattr(parent, "parent", None)
    return " ".join(name for name in reversed(names) if name)


def _help_pointer(error) -> str:
    """Link a failed command to its own help entry when the command is known."""
    command = getattr(error, "command", None)
    path = command_path(command) if command is not None else ""
    if path:
        return f" Run `/help` and type `{path}` on its panel for what it needs."
    return " Run `/help` to see what you can use."


@bot.tree.error
async def on_app_command_error(i, error):
    """Answer every failed application command with one clear, ephemeral message."""
    original = getattr(error, "original", error)
    if isinstance(original, discord.NotFound) and getattr(original, "code", None) == 10062:
        log.warning("Application interaction expired or is unknown; response could not be delivered")
        return
    expected = (
        app_commands.CommandOnCooldown,
        app_commands.MissingPermissions,
        app_commands.BotMissingPermissions,
        app_commands.NoPrivateMessage,
        app_commands.CheckFailure,
        OwnerConfigurationError,
        OwnerOnlyError,
    )
    if isinstance(error, expected):
        log.info("Application command declined: %s", error)
    else:
        log.exception("Application command failed", exc_info=error)
    if isinstance(error, app_commands.CommandOnCooldown):
        msg = f"⏳ That command is on cooldown. Try again in {_wait_text(error.retry_after)}."
    elif isinstance(original, discord.HTTPException) and original.status == 429:
        msg = "⏳ Discord rate-limited this request. Please wait a moment and try again."
    elif isinstance(error, app_commands.BotMissingPermissions):
        needed = ", ".join(error.missing_permissions) or "the required permission"
        msg = (
            f"🔒 I am missing **{needed}** here, so I cannot do that. A server administrator can grant it."
            + _help_pointer(error)
        )
    elif isinstance(error, app_commands.NoPrivateMessage):
        msg = "❌ This only works inside a server."
    elif isinstance(error, app_commands.MissingPermissions):
        msg = "🔒 You do not have the Discord permissions required for that command." + _help_pointer(error)
    elif isinstance(error, (OwnerConfigurationError, OwnerOnlyError)):
        msg = f"⚠️ {error}"
    elif (
        isinstance(error, app_commands.CheckFailure)
        and getattr(error, "command", None)
        and error.command.name == "dashboard"
    ):
        msg = "🔒 Dashboard access requires the configured Owner or Co-owner role. The server owner can initialize them with `/setup roles`."
    elif isinstance(error, StaffAccessError):
        msg = f"{error}" + _help_pointer(error)
    elif isinstance(error, app_commands.CheckFailure):
        msg = "🔒 You do not have access to this command." + _help_pointer(error)
    elif isinstance(original, RuntimeError):
        msg = f"⚠️ {error}"
    else:
        msg = (
            "❌ That command could not be completed. Check its setup, your permissions, and the bot's "
            "channel/role permissions; run `/help` for guidance."
        )
    try:
        if i.response.is_done():
            await i.followup.send(msg, ephemeral=True)
        else:
            await i.response.send_message(msg, ephemeral=True)
    except discord.NotFound:
        log.warning("Could not deliver application-command error response; interaction expired")


def run():
    if not settings.token:
        raise RuntimeError("DISCORD_TOKEN is missing. Copy .env.example to .env and set it outside Discord.")
    snapshots.restore_if_needed(bot.database, bot.offsite)
    # Answers the host's health check and public domain. It starts before Discord, so a deploy is judged on whether
    # this version starts, not on whether Discord is having a bad moment. The bot never depends on it.
    bot.health_server.start()
    bot.run(settings.token, log_handler=None)


if __name__ == "__main__":
    run()
