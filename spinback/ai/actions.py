"""The buttons under what the AI helper says. It only offers something: nothing happens until somebody presses.

`buttons(service, kind)` is the row for one message. `listeners(service)` keeps them all working after a restart.
"""

from __future__ import annotations

import io
import json
import logging
from functools import partial
from typing import Any

import discord

from spinback.ai.assistant import player_can_close
from spinback.core import background
from spinback.core.utils import active_ticket_owner
from spinback.tickets import actions, cards
from spinback.tickets.closing import transcript_file, upload_limit
from spinback.ui import kit
from spinback.ui.kit import Refused
from spinback.ui.panel import Panel

log = logging.getLogger(__name__)

SOLVED_REASON = "Solved with the AI helper"

OFFERS = {
    "answer": (("That fixed it", "solved", "green", "✅"), ("Get staff", "staff", "grey", "📣")),
    "check_in": (("Yes, close it", "close", "green", "✅"), ("Not yet", "keep", "grey", None)),
    "close_ticket": (("Close ticket", "close", "green", "✅"), ("Keep it open", "keep", "grey", "🔓")),
    "unlink_account": (
        ("Unlink my gamer tag", "unlink", "red", "🔓"),
        ("Leave it linked", "leave", "grey", None),
    ),
    "add_teammate": (("Add a teammate", "add", "blue", "➕"),),
    "send_transcript": (("Send me a copy", "copy", "blue", "📄"),),
}
"""The buttons for each kind of message: the words, what it does, its colour and an emoji. The last four kinds are
what the AI can pick itself (`ACTIONS` in assistant.py)."""


def buttons(service: Any, kind: str = "answer") -> discord.ui.ActionRow:
    return kit.row(
        *(
            kit.button(
                label, partial(PRESSED[name], service), style=style, emoji=emoji, id=f"spinback:ai:{name}"
            )
            for label, name, style, emoji in OFFERS[kind]
        )
    )


def listeners(service: Any) -> kit.Card:
    """Listens for presses on every answer, also after a restart."""
    return kit.Card(
        *kit.rows(
            *(
                kit.button(name, partial(press, service), id=f"spinback:ai:{name}")
                for name, press in PRESSED.items()
            )
        ),
        timeout=None,
    )


# ---------------------------------------------------------------- did it help?


async def solved(service: Any, interaction: discord.Interaction) -> None:
    channel, member = interaction.channel, interaction.user
    row = actions.ticket(service, channel)
    actions.owner_only(row, member)
    await interaction.response.defer()
    service.db.audit(row["guild_id"], row["ticket_id"], member.id, "ai_solved")
    await kit.take_buttons_off(interaction.message)
    if player_can_close():
        background.later(
            service.close_on_request(channel, reason=SOLVED_REASON), "closing a ticket that is solved"
        )
    else:
        await kit.answer(interaction, await actions.ask_to_close(service, channel, member))


async def staff(service: Any, interaction: discord.Interaction) -> None:
    channel, member = interaction.channel, interaction.user
    row = actions.ticket(service, channel)
    actions.owner_only(row, member)
    await interaction.response.defer()
    said = await actions.call_staff(service, channel, member)
    service.db.audit(row["guild_id"], row["ticket_id"], member.id, "ai_staff_requested")
    await kit.take_buttons_off(interaction.message)
    await kit.answer(interaction, said)


def _player_or_staff(service: Any, interaction: discord.Interaction) -> tuple[Any, bool]:
    """The ticket, and whether it's the player's own press."""
    row = actions.ticket(service, interaction.channel)
    own = active_ticket_owner(row, interaction.user.id)
    if not own and not actions.is_staff(service, interaction.user):
        raise Refused("Only for the player and staff", "Ask one of them.")
    return row, own


async def close(service: Any, interaction: discord.Interaction) -> None:
    row, own = _player_or_staff(service, interaction)
    await interaction.response.defer()
    await kit.take_buttons_off(interaction.message)
    if own:
        service.db.audit(row["guild_id"], row["ticket_id"], interaction.user.id, "ai_closed")
        work = service.close_on_request(interaction.channel, reason=SOLVED_REASON)
    else:
        work = service.close_on_request(interaction.channel, by_staff=interaction.user.id)
    background.later(work, "closing a ticket after an answer of the AI")


async def keep(service: Any, interaction: discord.Interaction) -> None:
    _player_or_staff(service, interaction)
    await kit.answer(
        interaction,
        kit.notice("ok", "This ticket stays open", "Write what's still wrong, and you get an answer here."),
    )
    await kit.take_buttons_off(interaction.message)


# ---------------------------------------------------------------- the gamer tag


async def unlink(service: Any, interaction: discord.Interaction) -> None:
    channel, member = interaction.channel, interaction.user
    row = actions.ticket(service, channel)
    actions.owner_only(row, member)
    await interaction.response.defer()
    rce = getattr(service.assistant, "rce", None)
    result = await rce.unlink(row["guild_id"], member.id) if rce is not None else None
    if result is None:
        await service.notify_staff(
            channel.guild,
            channel,
            row["ticket_id"],
            "The player wants their gamer tag unlinked",
            "The game bot can't be reached, so please do it by hand.",
        )
        said = kit.notice("info", "The game bot doesn't answer", "I asked staff to do it for you.")
    elif result.get("unlinked"):
        tag = str(result.get("gamerTag") or "your gamer tag")
        told = json.dumps({"gamer_tag": tag})
        service.db.audit(row["guild_id"], row["ticket_id"], member.id, "ai_unlinked", told)
        await actions.tell(channel, f"🔓 {member.mention} isn't linked to **{kit.escape(tag)}** any more.")
        said = kit.notice("ok", "Unlinked", "You can link another gamer tag with `/link` whenever you like.")
    elif result.get("reason") == "not_linked":
        said = kit.notice("info", "There's nothing to unlink", "Your Discord has no gamer tag linked to it.")
    else:
        raise Refused("Your link changed just now", "Press the button again if you still want to unlink it.")
    await kit.take_buttons_off(interaction.message)
    await kit.answer(interaction, said)


async def leave(service: Any, interaction: discord.Interaction) -> None:
    actions.owner_only(actions.ticket(service, interaction.channel), interaction.user)
    await kit.answer(interaction, kit.notice("ok", "Your gamer tag stays linked", "Nothing was changed."))
    await kit.take_buttons_off(interaction.message)


# ---------------------------------------------------------------- a teammate, and a copy


class AddTeammate(Panel):
    def __init__(self, service: Any, channel: Any, member: Any) -> None:
        self.service, self.channel, self.member = service, channel, member
        super().__init__()

    def home(self) -> kit.Card:
        async def picked(_interaction: Any, values: list[Any]) -> str:
            friend = values[0] if values else None
            if not isinstance(friend, discord.Member):
                raise Refused("They aren't on this server", "Pick somebody else.")
            return await actions.let_in(self.service, self.channel, friend, self.member)

        return self.card(
            "### ➕ Who should see this ticket?",
            "They can read everything in it and write here too.",
            kit.pick_member("Pick a teammate", self.do(picked)),
        )


async def add(service: Any, interaction: discord.Interaction) -> None:
    _player_or_staff(service, interaction)
    await AddTeammate(service, interaction.channel, interaction.user).show(interaction)


async def copy(service: Any, interaction: discord.Interaction) -> None:
    """The chat so far, in their private messages, or right here when those are closed."""
    channel, member = interaction.channel, interaction.user
    row = actions.ticket(service, channel)
    actions.owner_only(row, member)
    await interaction.response.defer()
    try:
        words = await service.transcript(channel)
    except discord.DiscordException:
        log.warning("Could not read the chat of ticket %s", row["ticket_id"], exc_info=True)
        raise Refused("The chat couldn't be read", "Try again in a moment.") from None
    limit = upload_limit(channel.guild)
    name, data = transcript_file(channel.name, words, limit)
    if len(data) > limit:
        raise Refused("The chat is too long to send", "Staff can save it for you when the ticket closes.")

    def attached() -> discord.File:
        return discord.File(io.BytesIO(data), filename=name)

    service.db.audit(row["guild_id"], row["ticket_id"], member.id, "ai_transcript_sent")
    try:
        await member.send(view=cards.copy_card(row, name), file=attached())
    except discord.DiscordException:
        await kit.answer(interaction, cards.copy_card(row, name, here=True), file=attached())
        return
    await kit.answer(interaction, kit.notice("ok", "Sent", "It's in your private messages."))


PRESSED = {
    "solved": solved,
    "staff": staff,
    "close": close,
    "keep": keep,
    "unlink": unlink,
    "leave": leave,
    "add": add,
    "copy": copy,
}
"""What each button does. The names are part of the buttons that are posted already, so they don't change."""
