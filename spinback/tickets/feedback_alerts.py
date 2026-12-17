"""What players say after a ticket closes, brought to staff.

- After rating, the player can press **💬 Tell us more** and write a short comment.
- A low rating (FEEDBACK_ALERT_STARS or fewer, default 2; 0 = off) posts one alert card in the ticket
  logs channel: the stars, who handled the ticket, why it was closed, and the player's comment.
- A comment on any rating is posted there too, so staff hear the good as well as the bad.
"""

from __future__ import annotations

import logging
import os
from typing import Any

import discord

from spinback.brand.theme import BLUE, DANGER
from spinback.core.utils import issue_name, utcnow

log = logging.getLogger(__name__)

COMMENT_CHARS = 500


def alert_stars() -> int:
    try:
        return max(0, min(5, int(os.getenv("FEEDBACK_ALERT_STARS", "2"))))
    except ValueError:
        return 2


def ensure_tables(database: Any) -> None:
    with database.connect() as db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS feedback_comments (ticket_id TEXT PRIMARY KEY, guild_id INTEGER NOT NULL, "
            "comment TEXT NOT NULL, created_at TEXT NOT NULL)"
        )


def save_comment(database: Any, row: Any, comment: str) -> str:
    text = " ".join(comment.split())[:COMMENT_CHARS]
    if not text:
        raise ValueError("Write a few words first.")
    ensure_tables(database)
    with database.connect() as db:
        db.execute(
            "INSERT INTO feedback_comments(ticket_id, guild_id, comment, created_at) VALUES (?,?,?,?) "
            "ON CONFLICT(ticket_id) DO UPDATE SET comment=excluded.comment, created_at=excluded.created_at",
            (row["ticket_id"], row["guild_id"], text, utcnow().isoformat()),
        )
    return text


def get_comment(database: Any, ticket_id: str) -> str:
    ensure_tables(database)
    with database.connect() as db:
        found = db.execute("SELECT comment FROM feedback_comments WHERE ticket_id=?", (ticket_id,)).fetchone()
    return found["comment"] if found else ""


def feedback_card(row: Any, score: int | None, comment: str = "", *, low: bool = False) -> discord.Embed:
    title = (
        f"⚠️ Low rating · ticket {row['ticket_id']}"
        if low
        else f"💬 Player feedback · ticket {row['ticket_id']}"
    )
    card = discord.Embed(title=title, colour=DANGER if low else BLUE, timestamp=utcnow())
    if score:
        card.add_field(name="Rating", value=f"{'⭐' * score} **{score}/5**", inline=True)
    card.add_field(name="Player", value=f"<@{row['owner_id']}>", inline=True)
    handler = row["claimed_by"] or row["closed_by"]
    card.add_field(name="Handled by", value=f"<@{handler}>" if handler else "Nobody claimed it", inline=True)
    card.add_field(name="Type", value=issue_name(row["issue"]), inline=True)
    if row["close_reason"]:
        card.add_field(name="Closed because", value=str(row["close_reason"])[:1024], inline=False)
    if comment:
        card.add_field(name="What they said", value=f">>> {comment[:1000]}", inline=False)
    if low:
        card.set_footer(text="Worth a look: the transcript is in this channel under the ticket ID")
    return card


async def post(client: Any, database: Any, row: Any, card: discord.Embed) -> bool:
    """Send a feedback card to the server's ticket logs channel."""
    guild = client.get_guild(int(row["guild_id"])) if client is not None else None
    config = database.config(int(row["guild_id"])) if guild is not None else None
    channel = guild.get_channel(config["logs_channel"]) if config and config["logs_channel"] else None
    if not isinstance(channel, discord.TextChannel):
        return False
    try:
        await channel.send(embed=card, allowed_mentions=discord.AllowedMentions.none())
    except discord.DiscordException:
        log.info("Could not post feedback for ticket %s", row["ticket_id"])
        return False
    return True


async def on_rating(client: Any, database: Any, row: Any, score: int) -> bool:
    """Alert staff once per ticket when the rating is low."""
    threshold = alert_stars()
    if threshold <= 0 or score > threshold or database.has_audit(row["ticket_id"], "feedback_alert"):
        return False
    database.audit(int(row["guild_id"]), row["ticket_id"], int(row["owner_id"]), "feedback_alert")
    card = feedback_card(row, score, get_comment(database, row["ticket_id"]), low=True)
    return await post(client, database, row, card)


class FeedbackCommentModal(discord.ui.Modal, title="Tell us more"):
    comment = discord.ui.TextInput(
        label="How did we do? (staff will read this)",
        style=discord.TextStyle.paragraph,
        max_length=COMMENT_CHARS,
        placeholder="What went well, or what we could do better.",
    )

    def __init__(self, database: Any, ticket_id: str):
        super().__init__()
        self.database = database
        self.ticket_id = ticket_id

    async def on_submit(self, interaction: discord.Interaction) -> None:
        row = self.database.ticket(self.ticket_id)
        if not row or int(row["owner_id"]) != interaction.user.id:
            return await interaction.response.send_message(
                "🔒 Only the ticket owner can do that.", ephemeral=True
            )
        try:
            text = save_comment(self.database, row, str(self.comment.value))
        except ValueError as error:
            return await interaction.response.send_message(f"❌ {error}", ephemeral=True)
        await interaction.response.send_message("💙 Thanks, staff will read it.", ephemeral=True)
        feedback = self.database.feedback_for(self.ticket_id)
        score = int(feedback["score"]) if feedback else None
        low = bool(score and score <= alert_stars())
        await post(interaction.client, self.database, row, feedback_card(row, score, text, low=low))


class FeedbackCommentView(discord.ui.View):
    """Shown under the "thanks for rating" message."""

    def __init__(self, database: Any, ticket_id: str):
        super().__init__(timeout=900)
        self.database = database
        self.ticket_id = ticket_id

    @discord.ui.button(label="Tell us more", emoji="💬", style=discord.ButtonStyle.secondary)
    async def more(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_modal(FeedbackCommentModal(self.database, self.ticket_id))
