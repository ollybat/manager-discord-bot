"""Asking for help: the support panel, the one form behind it (also behind /reimburse), and posting the panel."""

from __future__ import annotations

from typing import Any

import discord

from spinback.community import posted
from spinback.core import background, rce
from spinback.core.utils import TICKET_REGIONS, issue_name
from spinback.tickets import cards
from spinback.ui import kit, posting
from spinback.ui.kit import Refused

NAME = "In-game name"
REIMBURSE = "reimburse"

QUESTIONS = {
    "ingame": (
        ("What is it about?", "A raid, a player, a bug, a teleport"),
        ("What happened?", "When and where it was, and who was there"),
    ),
    "billing": (
        ("Which purchase is it about?", "For example 1,000 Gems, VIP or a starter pack"),
        ("What's wrong?", "When you paid, what you got and what is missing"),
    ),
    "bounty": (
        ("Which clan did you raid, and when?", "The clan's name or tag, and the day"),
        ("What happened in the raid?", "Who was with you and how it ended. Add your clips below"),
    ),
    "general": (
        ("What do you need help with?", "Clans, linking your account, an appeal"),
        ("Tell us more", "Anything that helps us sort it in one go"),
    ),
    REIMBURSE: (
        ("Where did it happen?", "The grid square or the monument, for example F12"),
        ("What did you lose, and how?", "The items with numbers, and when it went wrong"),
    ),
}


# ---------------------------------------------------------------- the form


def _filled(ticket: Any, question: str) -> str:
    """What the player answered to this question on an earlier ticket."""
    if ticket is None:
        return ""
    return next((answer for asked, answer in cards.answers(ticket["details"]) if asked == question), "")


async def _tag(service: Any, guild: Any, user: Any) -> str:
    """The gamer tag they linked with the game bot; nothing when that bot is slow or can't be reached."""
    profile = await rce.soon(getattr(service.assistant, "rce", None), guild.id, user.id)
    return profile.gamer_tag if profile and profile.linked else ""


def saved(question: str, answer: str) -> str:
    """One answer as it is kept with the ticket: "What's wrong? Nothing came.", further lines moved in a bit."""
    first, *rest = [" ".join(line.split()) for line in answer.splitlines() if line.strip()] or [
        "not filled in"
    ]
    asked = question if question.endswith(("?", ":")) else f"{question}:"
    return "\n".join([f"{asked} {first}", *(f"  {line}" for line in rest)])


def form(service: Any, issue: str, tag: str = "", region: str = "", about: str = "") -> kit.Form:
    """Everything staff need to start on it, in one go: who, where, what, and the clips. `about` is a start for the
    answer to the first question."""
    (short, short_hint), (long, long_hint) = QUESTIONS.get(issue, QUESTIONS["general"])

    async def sent(interaction: discord.Interaction, given: dict[str, Any]) -> None:
        details = "\n".join(
            saved(question, given[key])
            for question, key in ((NAME, "name"), (short, "short"), (long, "long"))
        )
        await service.create(interaction, issue, given["region"], details, given["files"])

    return kit.Form(
        f"Open a ticket: {issue_name(issue)}",
        sent,
        name=kit.field(NAME, "Your PlayStation or Xbox name", value=tag, most=32),
        region=kit.choice(
            "Your region",
            [(code, code, hint, flag, code == region) for code, flag, hint in TICKET_REGIONS],
            hint="Pick the server you play on",
        ),
        short=kit.field(short, short_hint, value=about, most=120),
        long=kit.field(long, long_hint, long=True, most=1000),
        files=kit.upload("Screenshots or clips", most=5, about="Up to 5. You can add more in the ticket."),
    )


async def start(interaction: discord.Interaction, service: Any, issue: str, about: str = "") -> None:
    """Someone wants help: show them their open ticket, or the form (see `form` for `about`)."""
    guild, user = interaction.guild, interaction.user
    if guild is None:
        raise Refused("Only on the server", "Open a ticket from the server itself.")
    row = service.db.open_ticket_for_owner(guild.id, user.id)
    channel = guild.get_channel(row["channel_id"]) if row else None
    if channel is not None:
        raise already_open(channel)
    config = service.db.config(guild.id)
    if not config or not config["ticket_category"] or not config["logs_channel"]:
        raise not_set_up()
    last = next(iter(service.db.owner_tickets(guild.id, user.id, 1)), None)
    tag = await _tag(service, guild, user) or _filled(last, f"{NAME}:")
    await interaction.response.send_modal(form(service, issue, tag, last["region"] if last else "", about))


def already_open(channel: Any) -> Refused:
    return Refused(
        "You already have a ticket open",
        "Write there and staff will see it.",
        kit.row(cards.open_ticket(channel.jump_url, "Go to your ticket")),
        kind="info",
    )


def not_set_up() -> Refused:
    return Refused("Tickets aren't set up yet", "Tell an admin. They can fix it with `/setup tickets`.")


# ---------------------------------------------------------------- the panel


def _invite(database: Any, guild: Any) -> str:
    """The Discord invite staff put on the links panel."""
    if database is None or guild is None:
        return ""
    try:
        return str(posted.get(database, guild.id, "links").settings.get("discord") or "")
    except Exception:  # an old database may not have the table yet
        return ""


def support_panel(service: Any, guild: Any = None, database: Any = None) -> kit.Card:
    """The panel for one server. Without a server it is the one that listens for presses after a restart."""

    async def picked(interaction: discord.Interaction, values: list[str]) -> None:
        try:
            await start(interaction, service, values[0])
        finally:
            if interaction.message is not None:
                # A menu keeps showing what was picked, and the same line can't be picked again, until it is edited.
                fresh = support_panel(service, interaction.guild, service.db)
                nobody = discord.AllowedMentions.none()
                background.later(
                    interaction.message.edit(view=fresh, allowed_mentions=nobody), "resetting a menu"
                )

    return cards.support_panel(_invite(database, guild), picked)


def support_channel(database: Any, guild: Any) -> Any:
    """Where the support panel is, for a button that leads to a ticket; None without one."""
    config = database.config(guild.id)
    return guild.get_channel(config["panel_channel"]) if config and config["panel_channel"] else None


async def place(service: Any, guild: Any, channel: Any) -> Any:
    """Posts the support panel in this channel, or changes the one that is there, and remembers it. A panel in another
    channel goes away."""
    config = service.db.config(guild.id)
    was = (config["panel_channel"], config["panel_message"]) if config else (None, None)
    card = support_panel(service, guild, service.db)
    message = await posting.place(guild, channel, card, was, "the support panel")
    service.db.upsert_config(
        guild.id, panel_channel=channel.id, panel_message=message.id, panel_fingerprint=card.fingerprint()
    )
    return message


async def keep_fresh(service: Any, guild: Any) -> None:
    """Draws the panel again when it should look different now, for example because the Discord invite changed."""
    config = service.db.config(guild.id)
    if not config or not config["panel_channel"] or not config["panel_message"]:
        return
    channel = guild.get_channel(config["panel_channel"])
    if not isinstance(channel, discord.TextChannel):
        return
    if config["panel_fingerprint"] != support_panel(service, guild, service.db).fingerprint():
        await place(service, guild, channel)
