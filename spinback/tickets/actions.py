"""What can be done with a ticket. The buttons under it, the staff tools and the /ticket commands all come here.

Everything takes the ticket's channel, says in the chat what everybody there should know, and gives back the line for
whoever did it. What can't be done raises kit.Refused with the reason.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import discord

from spinback.ai.assistant import auto_close_enabled
from spinback.core import background
from spinback.core.utils import (
    PRIORITY_LABELS,
    active_ticket_owner,
    is_ticket,
    sanitize_channel_name,
    staff_member,
    utcnow,
)
from spinback.staff.stats import parse_time, row_value
from spinback.tickets import cards, reply_tracker
from spinback.ui import kit
from spinback.ui.kit import Refused, done

log = logging.getLogger(__name__)

CALL_AGAIN = timedelta(minutes=10)
"""How long the player waits before they can call staff another time."""

RENAME_PATIENCE = 3
"""Seconds to wait for Discord to rename a channel before the answer says that it follows."""

NOBODY = discord.AllowedMentions.none()
CLOSED = ("This ticket is closed", "Nothing can be changed here any more.")
NOT_YOURS = ("Only for the player and staff", "Ask one of them to close it.")
STAFF_KNOW = ("Staff know already", "They'll close it soon.")
PLAYER_KNOWS = ("That was asked already", "Nobody has answered yet. Use **Close** if you're sure.")


# ---------------------------------------------------------------- who and where


def ticket(service: Any, channel: Any) -> Any:
    """The open ticket this channel belongs to."""
    if not isinstance(channel, discord.TextChannel) or not is_ticket(channel):
        raise Refused("Not a ticket", "Use this in the channel of a ticket.")
    row = service.db.ticket_by_channel(channel.id)
    if row is None:
        raise Refused(*CLOSED)
    return row


def is_staff(service: Any, member: Any) -> bool:
    return isinstance(member, discord.Member) and staff_member(member, service.db)


def staff_only(service: Any, member: Any) -> None:
    if not is_staff(service, member):
        raise Refused("Only for staff", "Need a person? Press **Add staff**.")


def owner_only(row: Any, member: Any) -> None:
    if not active_ticket_owner(row, member.id):
        raise Refused("Only for the player", "Whoever opened this ticket can use this.")


async def tell(channel: Any, words: str, *people: Any) -> None:
    """A small note in the ticket. Only `people` get a ping."""
    allowed = discord.AllowedMentions(everyone=False, roles=False, users=list(people)) if people else NOBODY
    try:
        await channel.send(view=cards.note(words), allowed_mentions=allowed)
    except discord.DiscordException:
        log.info("Could not post a note in channel %s", getattr(channel, "id", "?"))


def _owner(channel: Any, row: Any) -> Any:
    find = getattr(getattr(channel, "guild", None), "get_member", None)
    return find(int(row["owner_id"])) if callable(find) else None


def _redraw(service: Any, channel: Any) -> None:
    background.later(service.live.refresh(channel), "drawing a ticket card again")


# ---------------------------------------------------------------- who handles it


async def announce_claim(service: Any, channel: Any, member: Any) -> None:
    """Tells everybody in the ticket who handles it now."""
    await tell(channel, f"✋ {member.mention} is handling this ticket.")
    _redraw(service, channel)


async def take(service: Any, channel: Any, member: Any, *, by: Any = None, over: bool = False) -> str:
    """`member` handles this ticket from now on. `by` is who gives it to them, `over` takes it from somebody else."""
    row = ticket(service, channel)
    given = by is not None and by.id != member.id
    if given and not is_staff(service, member):
        raise Refused("Pick someone from staff", "Only staff can handle a ticket.")
    state, before = service.db.assign_ticket(
        row["ticket_id"], member.id, actor_id=(by or member).id, allow_reassign=given or over
    )
    if state == "inactive":
        raise Refused(*CLOSED)
    if state == "already_assigned":
        raise Refused(
            f"{member.display_name} has this ticket already" if given else "You have this ticket already",
            kind="info",
        )
    if state == "already_claimed":
        raise Refused(
            "Someone else has this ticket",
            f"<@{before}> is handling it. Open **Staff tools** and press **Take over** if you need to.",
        )
    background.later(
        service.updates.claimed(_owner(channel, row), member, channel),
        "telling a player who has their ticket",
    )
    if not given:
        await announce_claim(service, channel, member)
        return done("This ticket is yours now")
    await tell(channel, f"🔁 {by.mention} gave this ticket to {member.mention}.", member)
    _redraw(service, channel)
    return done("Given away", f"{member.mention} has this ticket now.")


async def hand_back(service: Any, channel: Any, member: Any) -> str:
    row = ticket(service, channel)
    if row["claimed_by"] != member.id:
        raise Refused("You don't have this ticket", "Only whoever handles it can hand it back.")
    service.db.set_claim(row["ticket_id"], None)
    service.db.audit(row["guild_id"], row["ticket_id"], member.id, "ticket_unclaimed")
    await tell(channel, f"↩️ {member.mention} handed this ticket back. Someone else will take over.")
    _redraw(service, channel)
    return done("Handed back", "Other staff can take it now.")


async def set_priority(service: Any, channel: Any, value: str, member: Any) -> str:
    row = ticket(service, channel)
    label = PRIORITY_LABELS[value]
    if row["priority"] == value:
        raise Refused("Nothing to change", f"The priority is {label} already.", kind="info")
    if not service.db.set_priority(row["ticket_id"], value, member.id):
        raise Refused(*CLOSED)
    background.later(service.sync_channel_name(channel), "renaming a ticket's channel")
    _redraw(service, channel)
    return done("Priority changed", f"It's {label} now. The channel's name follows in a moment.")


async def rename(service: Any, channel: Any, words: str, member: Any) -> str:
    """Gives the ticket's channel a name of its own; without words it gets its usual name back. The colour of the
    priority stays in front."""
    row = ticket(service, channel)
    name = sanitize_channel_name(words, limit=84) if re.search(r"[a-z0-9]", words.lower()) else ""
    if words.strip() and not name:
        raise Refused("That name can't be used", "A channel's name needs letters or numbers.")
    if name == (row_value(row, "channel_name") or ""):
        raise Refused("Nothing to change", "The ticket has that name already.", kind="info")
    service.db.update_ticket(row["ticket_id"], channel_name=name)
    service.db.audit(
        row["guild_id"], row["ticket_id"], member.id, "ticket_renamed", json.dumps({"name": name})
    )
    work = background.later(service.sync_channel_name(channel), "renaming a ticket's channel")
    if work is not None:
        await asyncio.wait({work}, timeout=RENAME_PATIENCE)
    if work is None or work.done():
        return done("Renamed" if name else "It has its usual name again")
    return done(
        "Name saved", "Discord changes a name twice in ten minutes at most, so it follows a bit later."
    )


# ---------------------------------------------------------------- the player in the game


def _game_bot(service: Any) -> Any:
    rce = getattr(service.assistant, "rce", None)
    if rce is None or not rce.configured:
        raise Refused("The RCE bot isn't linked", "Set `RCE_API_URL` and `RCE_API_KEY` in Railway Variables.")
    return rce


async def purchases(service: Any, channel: Any, member: Any) -> kit.Card:
    """What the player bought. Staff can look, and so can the player."""
    row = ticket(service, channel)
    if not (active_ticket_owner(row, member.id) or is_staff(service, member)):
        raise Refused("Only for the player and staff")
    profile = await _game_bot(service).player(row["guild_id"], row["owner_id"])
    if profile is None or profile.store is None:
        raise Refused("The store didn't answer", "Try again in a minute.")
    return cards.purchases_card(f"<@{row['owner_id']}>", profile.store)


NOT_MOVED = {
    "staff_not_linked": ("Link your own gamer tag first", "The bot has to know who you are in the game."),
    "player_not_linked": ("The player has no gamer tag linked", "Ask them to link it first."),
    "staff_offline": ("You're not in the game", "Join the server, then try again."),
    "player_offline": ("The player isn't in the game", "Ask them to join the server first."),
    "event": ("Not during an event", "Whoever is in a KOTH or a match stays there until it's over."),
    "stuck": ("Nobody moved", "Whoever is teleported has to be alive and out of any vehicle."),
    "server": ("The Rust server doesn't answer", "Try again in a minute."),
}


async def teleport(service: Any, channel: Any, member: Any, *, bring: bool) -> str:
    """Moves the staff member to the player in the game, or with `bring` the player to them."""
    row = ticket(service, channel)
    staff_only(service, member)
    if member.id == row["owner_id"]:
        raise Refused("This is your own ticket", "There's nobody to teleport to.")
    said = await _game_bot(service).teleport(row["guild_id"], member.id, row["owner_id"], bring=bring)
    if said is None:
        raise Refused("The RCE bot didn't answer", "Look in the game whether it worked before you try again.")
    if not said.get("moved"):
        raise Refused(*NOT_MOVED.get(said.get("reason"), NOT_MOVED["server"]))
    service.db.audit(
        row["guild_id"], row["ticket_id"], member.id, "staff_teleport", json.dumps({"bring": bring})
    )
    return done("The player is with you" if bring else "You're with the player")


# ---------------------------------------------------------------- who can see it


async def _allow(channel: Any, member: Any, by: Any, inside: bool) -> None:
    sees = dict.fromkeys(("view_channel", "send_messages", "read_message_history", "attach_files"), inside)
    try:
        await channel.set_permissions(
            member,
            overwrite=discord.PermissionOverwrite(**sees),
            reason=f"{'Added to' if inside else 'Removed from'} the ticket by {by}",
        )
    except discord.Forbidden:
        raise Refused(
            "I may not do that",
            "Give me **Manage Channels** and **Manage Permissions** in the ticket category.",
        ) from None


def guests(channel: Any, row: Any) -> list[Any]:
    """Everybody who was let in by hand: not the player, not the bot, and nobody who sees it through a role."""
    ours = {row["owner_id"], getattr(channel.guild.me, "id", None)}
    return [
        who
        for who, sees in channel.overwrites.items()
        if isinstance(who, discord.Member) and sees.view_channel and who.id not in ours
    ]


async def let_in(service: Any, channel: Any, member: Any, by: Any) -> str:
    row = ticket(service, channel)
    if member.bot:
        raise Refused("Bots can't be added", "Pick a person.")
    if channel.permissions_for(member).view_channel:
        raise Refused(f"{member.display_name} can see this ticket already", kind="info")
    await _allow(channel, member, by, True)
    service.db.audit(
        row["guild_id"], row["ticket_id"], by.id, "member_added", json.dumps({"member_id": member.id})
    )
    await tell(channel, f"➕ {by.mention} added {member.mention} to this ticket.", member)
    return done("Added", f"{member.mention} can see this ticket and write in it now.")


async def add_staff(service: Any, channel: Any, member: Any, by: Any) -> str:
    """Asks somebody else from staff to help here: they get a ping, and see the ticket if they couldn't yet."""
    row = ticket(service, channel)
    if member.id == by.id:
        raise Refused("That's you", "Pick somebody else.", kind="info")
    if member.bot or not is_staff(service, member):
        raise Refused("Pick someone from staff", "**People** in the staff tools lets a friend in.")
    if not channel.permissions_for(member).view_channel:
        await _allow(channel, member, by, True)
    service.db.audit(
        row["guild_id"], row["ticket_id"], by.id, "staff_added", json.dumps({"member_id": member.id})
    )
    await tell(channel, f"➕ {by.mention} asked {member.mention} to help in this ticket.", member)
    return done("Asked", f"{member.mention} got a ping.")


async def let_out(service: Any, channel: Any, member: Any, by: Any) -> str:
    row = ticket(service, channel)
    if member.id == row["owner_id"]:
        raise Refused("That's the player's own ticket", "Close it instead.")
    if channel.guild.me is not None and member.id == channel.guild.me.id:
        raise Refused("I have to stay", "Without me this ticket can't be closed or saved.")
    await _allow(channel, member, by, False)
    service.db.audit(
        row["guild_id"], row["ticket_id"], by.id, "member_removed", json.dumps({"member_id": member.id})
    )
    return done("Removed", f"{member.mention} can't see this ticket any more.")


# ---------------------------------------------------------------- notes, answers and the AI


def write_note(service: Any, channel: Any, words: str, member: Any) -> str:
    """Only staff can read notes, so nothing is said in the ticket."""
    row = ticket(service, channel)
    try:
        service.db.add_ticket_note(row["ticket_id"], row["guild_id"], member.id, words)
    except ValueError:
        raise Refused("The note is empty", "Write a few words.") from None
    return done("Note saved", "Only staff can read it.")


async def say(service: Any, channel: Any, member: Any, words: str, small: str = "") -> str:
    """Posts an answer under the staff member's name, as if they had typed it: it takes a ticket nobody has, the AI
    steps back, and a player who isn't around gets a private message."""
    row = ticket(service, channel)
    try:
        await channel.send(view=cards.staff_answer(member, words, small), allowed_mentions=NOBODY)
    except discord.DiscordException as error:
        log.info("Could not post an answer in channel %s: %s", channel.id, error)
        raise Refused("It couldn't be sent", "Discord didn't take it. Try again in a moment.") from None
    service.db.mark_activity(row["ticket_id"])
    reply_tracker.staff_wrote(service.db, row)
    if not row["claimed_by"]:
        service.db.assign_ticket(row["ticket_id"], member.id, actor_id=member.id, allow_reassign=False)
    assistant = service.assistant
    if assistant is not None and assistant.can_reply(row):
        service.db.set_ticket_ai_paused(row["ticket_id"], True)
    sent = SimpleNamespace(content=words, author=member, channel=channel)
    background.later(
        service.updates.staff_replied(_owner(channel, row), sent, row["ticket_id"]),
        "telling a player about an answer",
    )
    _redraw(service, channel)
    return done("Sent", "It's in the ticket under your name.")


async def switch_ai(service: Any, channel: Any, on: bool, member: Any) -> str:
    row = ticket(service, channel)
    if on:
        service.db.resume_ticket_ai(row["ticket_id"])
    else:
        service.db.set_ticket_ai_paused(row["ticket_id"], True)
    service.db.audit(
        row["guild_id"], row["ticket_id"], member.id, "ai_ticket_toggle", json.dumps({"enabled": on})
    )
    _redraw(service, channel)
    if not on:
        return done("The AI helper is off here", "Tag the bot to ask it something anyway.")
    if row["claimed_by"]:
        return done("The AI helper is on again", "It stays quiet as long as somebody handles this ticket.")
    return done("The AI helper is on again", "It answers the next thing the player writes.")


# ---------------------------------------------------------------- what the player can do


async def call_staff(service: Any, channel: Any, member: Any) -> kit.Card:
    """The player wants a person. The AI steps back for good, and they hear how long it may take."""
    row = ticket(service, channel)
    owner_only(row, member)
    before = parse_time(row_value(row, "urgent_at"))
    if before is not None and utcnow() - before < CALL_AGAIN:
        raise Refused(
            "Staff were called already",
            f"They come as soon as they can. You can call again {kit.when(before + CALL_AGAIN)}.",
            kind="info",
        )
    service.db.mark_ticket_ai_handed_off(row["ticket_id"])
    service.db.audit(row["guild_id"], row["ticket_id"], member.id, "staff_requested")
    holder = row["claimed_by"]
    called = await service.notify_staff(
        channel.guild,
        channel,
        row["ticket_id"],
        "The player is waiting for you" if holder else "The player asks for a person",
        only=holder,
    )
    if not called:
        raise Refused("I couldn't call staff", "Write to somebody from staff yourself, please.")
    service.db.update_ticket(row["ticket_id"], urgent_at=utcnow().isoformat(), urgent_by=member.id)
    _redraw(service, channel)
    place = service.queue_position(service.db.ticket(row["ticket_id"]))
    line = "" if place is None else f"{cards.place_in_line(place[0])}. "
    return kit.notice("ok", "Staff were called", f"{line}Add details or screenshots here while you wait.")


async def close_or_ask(service: Any, channel: Any, member: Any) -> kit.Card | None:
    """The player is done: their ticket closes after the countdown, or staff are asked when that's switched off."""
    row = ticket(service, channel)
    if not active_ticket_owner(row, member.id):
        raise Refused(*NOT_YOURS)
    if auto_close_enabled():
        background.later(service.close_on_request(channel), "closing a ticket the player is done with")
        return None
    return await ask_to_close(service, channel, member)


def may_ask(service: Any, channel: Any, member: Any) -> Any:
    """The ticket, for its player and for staff. Raises Refused for anybody else."""
    row = ticket(service, channel)
    if not (active_ticket_owner(row, member.id) or is_staff(service, member)):
        raise Refused(*NOT_YOURS)
    return row


async def ask_to_close(service: Any, channel: Any, member: Any, why: str = "") -> kit.Card:
    """The player is done, and staff get a ping to close their ticket."""
    row = ticket(service, channel)
    owner_only(row, member)
    if not service.db.request_ticket_close(row["ticket_id"], member.id):
        raise Refused(*STAFF_KNOW, kind="info")
    told = json.dumps({"reason": why[:500]} if why else {})
    service.db.audit(row["guild_id"], row["ticket_id"], member.id, "owner_close_requested", told)
    more = "This ticket can be closed."
    if why:
        more += f"\n**Why:** {kit.escape(kit.clip(why, 500))}"
    await service.notify_staff(channel.guild, channel, row["ticket_id"], "The player is done", more)
    _redraw(service, channel)
    return kit.notice("ok", "Staff will close it", "Thanks for letting us know.")


async def ask_player(service: Any, channel: Any, member: Any, why: str, buttons: Any) -> str:
    """Staff think it's solved. The player gets a ping and closes it with one press, or says that it isn't."""
    row = ticket(service, channel)
    staff_only(service, member)
    if not service.db.request_ticket_close(row["ticket_id"], member.id):
        raise Refused(*PLAYER_KNOWS, kind="info")
    told = json.dumps({"reason": why[:500]})
    service.db.audit(row["guild_id"], row["ticket_id"], member.id, "close_requested", told)
    player = discord.Object(id=int(row["owner_id"]))
    await channel.send(
        view=cards.can_close_card(row["owner_id"], member, why, buttons),
        allowed_mentions=discord.AllowedMentions(everyone=False, roles=False, users=[player]),
    )
    _redraw(service, channel)
    return done("Asked", "The player can close it with one press.")


async def check_in(service: Any, channel: Any, member: Any) -> kit.Card:
    """The player still needs their ticket: whatever was about to close it stops."""
    row = ticket(service, channel)
    owner_only(row, member)
    if not service.db.keep_ticket_open(row["ticket_id"]):
        raise Refused(*CLOSED)
    service.db.audit(row["guild_id"], row["ticket_id"], member.id, "ticket_kept_open")
    _redraw(service, channel)
    return kit.notice("ok", "Your ticket stays open", "Write here whenever you have something new.")
