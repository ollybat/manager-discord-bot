"""The AI log: one private channel where staff see everything the AI helper does in tickets.

`/ai setup` makes #spinback-ai-logs, or uses the one that is there, and only staff and the bot can see it. As long as
there is none, the cards go to the ticket log. When the AI didn't know an answer, "Teach it" on its card saves one.
"""

from __future__ import annotations

import logging
import re
import secrets
from functools import partial
from typing import Any

import discord

from spinback.brand.theme import CYAN, ICE, NAVY, SKY, STEEL
from spinback.core.reading import said
from spinback.core.utils import staff_member
from spinback.tickets import saved_replies
from spinback.ui import kit
from spinback.ui.kit import Refused

log = logging.getLogger("spinback-ai")

CHANNEL_NAME = "spinback-ai-logs"
CHANNEL_TOPIC = (
    "What the AI helper does in tickets: its answers, calls for staff, closed tickets and warnings."
)
TEACH_ID = "spinback:ai:teach"

# kind -> (emoji, colour)
KINDS: dict[str, tuple[str, discord.Colour]] = {
    "ai_reply": ("💬", CYAN),
    "ai_handover": ("📣", SKY),
    "ai_warning": ("⚠️", SKY),
    "ai_timeout": ("⏳", NAVY),
    "ai_timeout_failed": ("❌", NAVY),
    "ai_closed": ("🔒", STEEL),
    "ai_knowledge_gap": ("❓", ICE),
    "ai_unavailable": ("❌", NAVY),
    "ai_setup": ("⚙️", STEEL),
}


def log_id() -> str:
    """A short number staff can quote ("AI-7F3K2Q") to find one card again."""
    return "AI-" + secrets.token_hex(3).upper()


def clip(text: Any, limit: int = 300) -> str:
    """Somebody's words on one line, at most this long."""
    return kit.clip(kit.escape(" ".join(str(text or "").split())), limit)


def log_card(
    kind: str,
    *,
    title: str,
    lines: list[str] | None = None,
    ticket_id: str | None = None,
    member: Any = None,
    channel: Any = None,
) -> kit.Card:
    """What happened, the facts as lines, the player and the ticket."""
    emoji, colour = KINDS.get(kind, ("🤖", CYAN))
    facts = [line for line in (lines or []) if line]
    if member is not None:
        facts.append(f"**Player:** {getattr(member, 'mention', member)}")
    if channel is not None or ticket_id:
        where = getattr(channel, "mention", "") if channel is not None else ""
        facts.append(
            f"**Ticket:** {' '.join(part for part in (where, f'`{ticket_id}`' if ticket_id else '') if part)}"
        )
    teach = kit.button("Teach it", id=TEACH_ID, style="blue", emoji="🧠")
    return kit.Card(
        f"### {emoji} {title}",
        "\n".join(facts) or None,
        kit.row(teach) if kind == "ai_knowledge_gap" else None,
        f"-# {log_id()}",
        colour=colour,
        timeout=None,
        signed=False,
    )


def log_channel(guild: Any, database: Any) -> Any:
    """Where the cards go: the AI log, else the ticket log, else nowhere."""
    if guild is None:
        return None
    guild_id = getattr(guild, "id", 0)
    try:
        chosen = database.ai_settings(guild_id).get("log_channel")
    except Exception:  # writing a log must never stop an answer
        chosen = None
    channel = guild.get_channel(chosen) if chosen else None
    if channel is not None:
        return channel
    try:
        config = database.config(guild_id)
    except Exception:
        config = None
    if config and config["logs_channel"]:
        return guild.get_channel(config["logs_channel"])
    return None


async def post(guild: Any, database: Any, kind: str, **card: Any) -> bool:
    """Puts one card in the AI log. False when it couldn't: that never stops anything else."""
    channel = log_channel(guild, database)
    if channel is None:
        return False
    try:
        await channel.send(view=log_card(kind, **card), allowed_mentions=discord.AllowedMentions.none())
    except (discord.DiscordException, AttributeError, TypeError):
        log.warning("Could not post a card (%s) in the AI log of server %s", kind, getattr(guild, "id", "?"))
        return False
    return True


# ---------------------------------------------------------------- teaching it


def listeners(database: Any) -> kit.Card:
    """Listens for "Teach it" on every card in the log, also after a restart."""
    return kit.Card(kit.row(kit.button("Teach it", partial(teach, database), id=TEACH_ID)), timeout=None)


async def teach(database: Any, interaction: discord.Interaction) -> None:
    if not staff_member(interaction.user, database):
        raise Refused("Only for staff")
    asked = re.search(r"\*\*Question:\*\* (.+)", said(interaction.message))
    question = kit.unescape(asked[1]).strip() if asked else ""
    await interaction.response.send_modal(teach_form(database, question, interaction.message))


def teach_form(database: Any, question: str, message: Any = None) -> kit.Form:
    """Asks staff for the answer to a question the AI didn't know."""

    async def sent(interaction: discord.Interaction, given: dict[str, str]) -> None:
        try:
            saved_replies.save_reply(
                database, interaction.guild.id, given["question"], given["answer"], interaction.user.id
            )
        except ValueError as error:
            raise Refused("It wasn't saved", str(error)) from None
        await kit.answer(
            interaction,
            kit.notice("ok", "It knows that now", "The answer is in your saved replies too, ready to send."),
        )
        words = kit.clip(given["answer"], 1000)
        await kit.take_buttons_off(
            message, f"✅ **{interaction.user.mention} taught it the answer:** {words}"
        )

    return kit.Form(
        "Teach the AI helper",
        sent,
        question=kit.field(
            "The question",
            "When is the next wipe?",
            value=question,
            least=1,
            most=saved_replies.NAME_CHARS,
        ),
        answer=kit.field(
            "The answer",
            "Every Friday at 8 pm UK time",
            long=True,
            least=1,
            most=saved_replies.BODY_CHARS,
            about="It answers with this from now on, in its own words.",
        ),
    )


# ---------------------------------------------------------------- the channel


def private_overwrites(guild: Any, database: Any) -> dict[Any, discord.PermissionOverwrite]:
    """Nobody but the bot and the staff roles (from /setup roles) can read it."""
    overwrites: dict[Any, discord.PermissionOverwrite] = {
        guild.default_role: discord.PermissionOverwrite(view_channel=False),
        guild.me: discord.PermissionOverwrite(
            view_channel=True, send_messages=True, embed_links=True, read_message_history=True
        ),
    }
    try:
        role_ids = list(database.configured_permission_role_ids(guild.id))
    except Exception:
        role_ids = []
    for role_id in role_ids:
        role = guild.get_role(int(role_id))
        if role is not None:
            overwrites[role] = discord.PermissionOverwrite(view_channel=True, read_message_history=True)
    return overwrites


async def ensure_channel(guild: Any, database: Any, actor_id: int = 0) -> Any:
    """The AI log's channel: the saved one, else the one that is called #spinback-ai-logs, else a new private one
    beside the ticket log. None when the bot may not make one."""
    saved = database.ai_settings(guild.id).get("log_channel")
    channel = guild.get_channel(saved) if saved else None
    if channel is None:
        channel = discord.utils.get(getattr(guild, "text_channels", []), name=CHANNEL_NAME)
    if channel is None:
        config = database.config(guild.id)
        logs = guild.get_channel(config["logs_channel"]) if config and config["logs_channel"] else None
        try:
            channel = await guild.create_text_channel(
                CHANNEL_NAME,
                category=getattr(logs, "category", None),
                topic=CHANNEL_TOPIC,
                overwrites=private_overwrites(guild, database),
                reason="The log of the AI helper (/ai setup)",
            )
        except discord.DiscordException:
            log.warning("Could not make the AI log channel on server %s", guild.id)
            return None
    if saved != channel.id:
        database.set_ai_settings(guild.id, log_channel=channel.id, actor_id=actor_id)
    return channel
