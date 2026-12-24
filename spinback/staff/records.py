"""What staff did to a member: warnings, time-outs, kicks and bans. Doing it, telling them, and reading it back."""

from __future__ import annotations

import logging
import re
from collections import Counter
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

import discord

from spinback.brand.theme import DANGER, SUCCESS
from spinback.commands.errors import permission_names
from spinback.community import posted
from spinback.core import background
from spinback.core.utils import utcnow
from spinback.staff.stats import row_value, timestamp_marker
from spinback.tickets.panel import support_channel
from spinback.ui import kit
from spinback.ui.kit import Refused

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Action:
    name: str
    """In a list of records, for example "Time-out"."""
    icon: str
    label: str
    """On its button."""
    done: str
    told: str
    """The heading of the private message to them."""
    needs: str = ""
    """The permission the bot has to have in Discord."""


ACTIONS = {
    "warn": Action("Warning", "⚠️", "Warn", "Warned", "You got a warning"),
    "timeout": Action("Time-out", "⏳", "Time out", "Timed out", "You're timed out", "moderate_members"),
    "untimeout": Action(
        "Time-out ended",
        "🔓",
        "End the time-out",
        "They can talk again",
        "You can talk again",
        "moderate_members",
    ),
    "kick": Action("Kick", "👢", "Kick", "Kicked", "You were kicked", "kick_members"),
    "ban": Action("Ban", "🔨", "Ban", "Banned", "You were banned", "ban_members"),
    "unban": Action("Ban lifted", "✅", "Lift the ban", "They can join again", "", "ban_members"),
}
COUNTED = {"warn": "warning", "timeout": "time-out", "kick": "kick", "ban": "ban"}
_KEPT = re.compile(r"^member=(\d+);?\s*(?:minutes=(\d+);?\s*)?(.*)$", re.S)


# ---------------------------------------------------------------- reading it back


def line(row: Any, *, named: bool = False) -> str:
    """One record: what, when, by whom and why. `named` also says who it was about."""
    found = _KEPT.match(str(row_value(row, "metadata") or ""))
    member, minutes, why = found.groups() if found else (None, None, "")
    action = ACTIONS.get(str(row_value(row, "action")))
    name, icon = (action.name, action.icon) if action else (str(row_value(row, "action")), "📋")
    if minutes:
        name += f" of {kit.lasting(int(minutes))}"
    about = f" for <@{member}>" if named and member else ""
    by = f" by <@{row_value(row, 'actor_id')}>" if row_value(row, "actor_id") else ""
    words = f"{icon} **{name}**{about} {timestamp_marker(row_value(row, 'created_at'))}{by}"
    return words + (f"\n{kit.quote(kit.clip(' '.join(why.split()), 200))}" if why.strip() else "")


def totals(rows: Any) -> str:
    """'2 warnings and 1 time-out'; 'none' when they never did anything wrong."""
    counts = Counter(str(row_value(row, "action")) for row in rows)
    return (
        kit.in_words([kit.plural(counts[key], word) for key, word in COUNTED.items() if counts[key]])
        or "none"
    )


# ---------------------------------------------------------------- may they


def why_not(guild: Any, actor: Any, who: Any, key: str) -> Refused | None:
    """What stands in the way of doing this to them."""
    action = ACTIONS[key]
    if who.id == actor.id:
        return Refused("That's you", "Ask somebody else on staff.")
    if who.id == guild.owner_id:
        return Refused("They own this server", "Nobody can do that to them.")
    if who.id == guild.me.id:
        return Refused("That's me", "Pick somebody else.")
    if key == "warn":
        return None
    here = isinstance(who, discord.Member)
    if (
        here
        and key in {"timeout", "kick", "ban"}
        and actor.id != guild.owner_id
        and who.top_role >= actor.top_role
    ):
        return Refused("Their role is as high as yours", "Ask somebody above them.")
    if here and key != "unban" and who.top_role >= guild.me.top_role:
        return Refused("My role isn't above theirs", "Drag it up in **Server Settings**, **Roles**.")
    if action.needs and not getattr(guild.me.guild_permissions, action.needs):
        return Refused("I may not do that", f"Give my role {permission_names([action.needs])}.")
    return None


# ---------------------------------------------------------------- doing it


async def carry_out(
    bot: Any,
    guild: Any,
    actor: Any,
    who: Any,
    key: str,
    why: str,
    *,
    minutes: int = 0,
    tell: bool = True,
    forget: int = 0,
) -> str:
    """Does it, tells them in a private message, and writes it down. `forget` is how many seconds of their messages go
    along with a ban. Gives back the line for the panel."""
    refused = why_not(guild, actor, who, key)
    if refused:
        raise refused
    action, reason = ACTIONS[key], kit.clip(f"{why} (by {actor.name})", 500)
    can_tell = tell and isinstance(who, discord.Member) and not who.bot and bool(action.told)
    early = key in {"kick", "ban"}  # once they're gone the bot can't write to them
    note = await _tell(bot, guild, who, key, why, minutes) if can_tell and early else None
    try:
        if key in {"timeout", "untimeout"}:
            until = utcnow() + timedelta(minutes=minutes) if key == "timeout" else None
            await who.edit(timed_out_until=until, reason=reason)
            who.timed_out_until = until  # Discord's own word on it comes a moment later
        elif key == "kick":
            await who.kick(reason=reason)
        elif key == "ban":
            await guild.ban(who, reason=reason, delete_message_seconds=forget)
        elif key == "unban":
            await guild.unban(who, reason=reason)
    except discord.HTTPException as error:
        if note is not None:
            await _take_back(note)
        if isinstance(error, discord.NotFound):
            raise Refused("Nothing to do", "They're gone, or somebody did it already.", kind="info") from None
        if isinstance(error, discord.Forbidden):
            more = f"Give my role {permission_names([action.needs])}, and drag it above theirs."
            raise Refused("Discord said no", more) from None
        log.warning("Discord didn't %s a member of server %s: %s", key, guild.id, error)
        raise Refused("Discord didn't answer", "Try again in a moment.") from None
    if can_tell and not early:
        note = await _tell(bot, guild, who, key, why, minutes)
    kept = f"member={who.id}; " + (f"minutes={minutes}; " if key == "timeout" else "")
    bot.database.audit(guild.id, None, actor.id, key, kept + kit.escape(why)[:400])
    background.later(_to_the_log(bot, guild), "writing in the moderation log")
    if key == "unban":
        return kit.done(action.done)
    heard = "They got a private message." if note else "They weren't told."
    if can_tell and note is None:
        heard = "They don't know yet: their account doesn't take private messages from here."
    return kit.done(action.done, heard)


async def _tell(bot: Any, guild: Any, who: Any, key: str, why: str, minutes: int) -> Any:
    action = ACTIONS[key]
    support = support_channel(bot.database, guild) if key in {"warn", "timeout"} else None
    news = kit.Card(
        f"### {action.icon} {action.told}\non {kit.escape(guild.name)}"
        + (f" for {kit.lasting(minutes)}" if minutes else ""),
        kit.quote(kit.escape(why)) if why else None,
        kit.row(kit.link("Talk to staff", support.jump_url, "🎫")) if support else None,
        colour=SUCCESS if key == "untimeout" else DANGER,
    )
    try:
        return await who.send(view=news)
    except discord.HTTPException:
        return None


async def _take_back(note: Any) -> None:
    try:
        await note.delete()
    except discord.HTTPException:
        log.info("A private message about something that didn't happen could not be deleted")


# ---------------------------------------------------------------- the log


def log_channel(bot: Any, guild: Any) -> Any:
    """Where every action is posted, when staff picked a channel for it."""
    kept = posted.get(bot.database, guild.id, "moderation").settings.get("log_channel")
    return guild.get_channel(int(kept)) if kept else None


async def _to_the_log(bot: Any, guild: Any) -> None:
    channel = log_channel(bot, guild)
    rows = bot.database.moderation_activity(guild.id, (utcnow() - timedelta(minutes=5)).isoformat(), 1)
    if channel is None or not rows:
        return
    row = rows[0]
    head, *why = line({**dict(row), "actor_id": None}, named=True).split("\n", 1)
    await channel.send(
        view=kit.Card(head, *why, f"By <@{row['actor_id']}>", signed=False),
        allowed_mentions=discord.AllowedMentions.none(),
    )
