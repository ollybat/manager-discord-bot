"""The stars a player gives after their ticket closed, and what they want to say about it.

Staff hear about a low rating once (FEEDBACK_ALERT_STARS or fewer: 2 unless set, 0 turns it off), and about every
comment. Both go to the ticket log channel.
"""

from __future__ import annotations

import logging
import os
from functools import partial
from typing import Any

import discord

from spinback.core import background
from spinback.core.utils import FEEDBACK_SCORES, feedback_custom_id, utcnow
from spinback.tickets import cards
from spinback.ui import kit
from spinback.ui.kit import Refused

log = logging.getLogger(__name__)

COMMENT_CHARS = 500


def alert_stars() -> int:
    try:
        return max(0, min(5, int(os.getenv("FEEDBACK_ALERT_STARS", "2"))))
    except ValueError:
        return 2


# ---------------------------------------------------------------- what is kept


def ensure_tables(database: Any) -> None:
    with database.connect() as db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS feedback_comments (ticket_id TEXT PRIMARY KEY, guild_id INTEGER NOT NULL, "
            "comment TEXT NOT NULL, created_at TEXT NOT NULL)"
        )


def save_comment(database: Any, row: Any, words: str) -> str:
    ensure_tables(database)
    words = " ".join(words.split())[:COMMENT_CHARS]
    with database.connect() as db:
        db.execute(
            "INSERT INTO feedback_comments(ticket_id, guild_id, comment, created_at) VALUES (?,?,?,?) "
            "ON CONFLICT(ticket_id) DO UPDATE SET comment=excluded.comment, created_at=excluded.created_at",
            (row["ticket_id"], row["guild_id"], words, utcnow().isoformat()),
        )
    return words


def comment(database: Any, ticket_id: str) -> str:
    """What the player wrote about their ticket, or nothing."""
    ensure_tables(database)
    with database.connect() as db:
        found = db.execute("SELECT comment FROM feedback_comments WHERE ticket_id=?", (ticket_id,)).fetchone()
    return found["comment"] if found else ""


def _own(database: Any, ticket_id: str, user: Any) -> Any:
    row = database.ticket(ticket_id)
    if row is None or int(row["owner_id"]) != user.id:
        raise Refused("Only for the player", "Whoever opened the ticket can rate it.")
    return row


# ---------------------------------------------------------------- the stars


def stars(database: Any, ticket_id: str) -> list[kit.Button]:
    """Five buttons, 1 to 5. They work for as long as the message is there, also after a restart."""
    return [
        kit.button(
            str(score),
            partial(_rate, database, ticket_id, score),
            emoji="⭐",
            id=feedback_custom_id(score, ticket_id),
        )
        for score in FEEDBACK_SCORES
    ]


async def _rate(database: Any, ticket_id: str, score: int, interaction: discord.Interaction) -> None:
    row = _own(database, ticket_id, interaction.user)
    try:
        database.save_feedback(ticket_id, int(row["guild_id"]), interaction.user.id, score)
    except Exception:
        log.exception("Could not save the rating of ticket %s", ticket_id)
        raise Refused("Your rating wasn't saved", "Try again in a moment.") from None

    async def more(pressed: discord.Interaction) -> None:
        await pressed.response.send_modal(_form(database, ticket_id))

    await kit.answer(interaction, cards.thanks_card(score, kit.button("Tell us more", more, emoji="💬")))
    if score <= alert_stars() and not database.has_audit(ticket_id, "feedback_alert"):
        database.audit(int(row["guild_id"]), ticket_id, interaction.user.id, "feedback_alert")
        card = cards.rated_card(row, score, comment(database, ticket_id), low=True)
        background.later(_tell_staff(interaction.client, database, row, card), "telling staff about a rating")


def _form(database: Any, ticket_id: str) -> kit.Form:
    async def sent(interaction: discord.Interaction, given: dict[str, Any]) -> None:
        row = _own(database, ticket_id, interaction.user)
        if not given["words"]:
            raise Refused("That was empty", "Write a few words.")
        words = save_comment(database, row, given["words"])
        await kit.answer(interaction, kit.notice("ok", "Thank you!", "Staff will read it."))
        rated = database.feedback_for(ticket_id)
        card = cards.rated_card(row, int(rated["score"]) if rated else None, words)
        background.later(_tell_staff(interaction.client, database, row, card), "telling staff about a rating")

    return kit.Form(
        "Tell us more",
        sent,
        words=kit.field(
            "How did we do?",
            "What went well, or what we could do better",
            long=True,
            least=1,
            most=COMMENT_CHARS,
            about="Staff will read this.",
        ),
    )


async def _tell_staff(client: Any, database: Any, row: Any, card: kit.Card) -> None:
    guild = client.get_guild(int(row["guild_id"])) if client is not None else None
    config = database.config(int(row["guild_id"]))
    logs = guild.get_channel(config["logs_channel"]) if guild and config and config["logs_channel"] else None
    if isinstance(logs, discord.TextChannel):
        await logs.send(view=card, allowed_mentions=discord.AllowedMentions.none())
