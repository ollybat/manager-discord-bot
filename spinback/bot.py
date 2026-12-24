"""Start-up and events: loads every command module, answers messages (anti-links, the tickets-only
hint), handles command errors and runs the bot."""

from __future__ import annotations

import datetime
import logging
import time

import discord
from discord.ext import commands

from spinback.brand import emblem, icons
from spinback.client import bot, settings
from spinback.commands import (
    ai,
    community,
    errors,
    help,
    info,
    moderation,
    owner,
    player_hub,
    posts,
    prefix,
    setup,
    staff,
    tickets,
)
from spinback.commands.guides import TYPED
from spinback.community import start as community_panels
from spinback.community import welcomer
from spinback.core import snapshots
from spinback.core.utils import (
    ANTI_LINK_STRIKE_WINDOW_SECONDS,
    ANTI_LINK_STRIKES,
    anti_link_strike,
    detected_external_links,
    safe_json_list,
)
from spinback.tickets.cards import note
from spinback.tickets.panel import support_channel
from spinback.tickets.service import bot_was_tagged
from spinback.ui import kit

log = logging.getLogger("spinback-manager")

# Importing a command module registers its commands on the bot; this is the full list.
COMMAND_MODULES = (
    setup,
    tickets,
    moderation,
    staff,
    info,
    help,
    owner,
    posts,
    ai,
    community,
    player_hub,
    prefix,
)


@bot.event
async def on_command_error(ctx, error):
    """Answers a text command that was refused or went wrong."""
    if isinstance(error, commands.CommandNotFound):
        return
    name = getattr(ctx.command, "name", "")
    usage = next((typed.usage for typed in TYPED if typed.name == name), f"!{name}")
    card = errors.explain(error, usage.replace("!", settings.prefix, 1))
    if card is None:
        log.exception("The text command %s failed", name, exc_info=error)
        card = kit.our_fault()
    await ctx.send(view=card, allowed_mentions=discord.AllowedMentions.none())


_ready_once: set[str] = set()


@bot.event
async def on_ready():
    await bot.clear_stale_guild_command_copies()
    if "rules" not in _ready_once:
        # Once per start: the bot's own icons (only the first start ever puts them on Discord), newly written rules,
        # then the posted panels again, so that they show both.
        _ready_once.add("rules")
        await emblem.ensure(bot)
        await icons.ensure(bot)
        for guild in bot.guilds:
            bot.rules.apply_updates(guild.id)
        await community_panels.refresh(bot)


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
            if timed_out:
                more = f"You can't write for {kit.lasting(timed_out)}, after {strikes} links."
            else:
                more = "Post more and you get a time-out." if _timeout_minutes(config) else ""
            await message.channel.send(
                view=note(
                    f"🔗 {member.mention}, **links to other places aren't allowed here.** {more}".strip()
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
    text = kit.quote(kit.escape(kit.clip(message.content or "", 900)))
    card = kit.Card(
        "### 🔗 A link was removed" + (", and they got a time-out" if timed_out else ""),
        f"**Who:** {message.author.mention}\n**Where:** {message.channel.mention}\n"
        f"**Links in 10 minutes:** {strikes}"
        + (f"\n**Time-out:** {kit.lasting(timed_out)}" if timed_out else ""),
        text or None,
        f"-# {kit.escape(kit.clip(', '.join(links), 500))}",
        signed=False,
    )
    try:
        await log_channel.send(view=card, allowed_mentions=discord.AllowedMentions.none())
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
    support = support_channel(bot.database, message.guild) if message.guild is not None else None
    card = note(
        f"**Hi {kit.escape(message.author.display_name)}!** I only answer in tickets. Open one and I help you there "
        "straight away.",
        kit.row(kit.link("Open a ticket", support.jump_url, "🎫")) if support else None,
    )
    try:
        if message.guild is None:
            await message.channel.send(view=card)
        else:
            await message.reply(view=card, mention_author=False, delete_after=30)
    except discord.DiscordException:
        log.debug("Could not send the tickets-only hint to %s", message.author.id)


@bot.event
async def on_message_edit(before, after):
    if after.content != before.content:
        await _scan_link_message(after)


@bot.event
async def on_member_join(member):
    await welcomer.welcome(bot, member)


@bot.event
async def on_member_remove(member):
    ticket_ids = bot.database.mark_owner_left(member.guild.id, member.id)
    for ticket_id in ticket_ids:
        bot.database.audit(member.guild.id, ticket_id, 0, "owner_left")


@bot.tree.error
async def on_app_command_error(i, error):
    """Answers a slash command that was refused or went wrong, only for whoever used it."""
    if errors.too_late(error):
        log.warning("A command took too long, and Discord stopped waiting for its answer")
        return
    card = errors.explain(error)
    if card is None:
        log.exception("A command failed", exc_info=error)
        card = kit.our_fault()
    else:
        log.info("A command was refused: %s", error)
    try:
        await kit.answer(i, card)
    except discord.HTTPException:
        log.warning("Could not tell somebody that their command didn't work", exc_info=True)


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
