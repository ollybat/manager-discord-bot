"""The card on top of every ticket. It is drawn again when something about the ticket changes, and only then.

The table `ticket_cards` remembers for each ticket which message it is, how it looked the last time and what the game
bot said about the player, so a restart changes nothing.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import weakref
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, replace
from typing import Any

import discord

from spinback.brand import logo
from spinback.tickets import cards, tools
from spinback.ui import kit

log = logging.getLogger(__name__)

GONE = -1  # the card was deleted, or the ticket never had one
STORE_TOPICS = {"billing", "shop", "reimburse"}
NOBODY = discord.AllowedMentions.none()


def pings(called: Iterable[Any], *people: Any) -> discord.AllowedMentions:
    """Lets a message ping the members and roles that are called, and `people`; nobody else."""
    members = [one for one in called if isinstance(one, discord.Member)]
    roles = [one for one in called if not isinstance(one, discord.Member)]
    return discord.AllowedMentions(everyone=False, users=[*people, *members], roles=roles)


@dataclass(frozen=True)
class Posted:
    """What is remembered about a ticket's card."""

    message_id: int = 0
    looks: str = ""
    about: str = ""
    asked: str = ""


def ensure_tables(database: Any) -> None:
    with database.connect() as db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS ticket_cards (ticket_id TEXT PRIMARY KEY, message_id INTEGER NOT NULL DEFAULT 0, "
            "looks TEXT NOT NULL DEFAULT '', about TEXT NOT NULL DEFAULT '', asked TEXT NOT NULL DEFAULT '')"
        )


def posted(database: Any, ticket_id: str) -> Posted:
    ensure_tables(database)
    with database.connect() as db:
        found = db.execute(
            "SELECT message_id, looks, about, asked FROM ticket_cards WHERE ticket_id=?", (ticket_id,)
        ).fetchone()
    return Posted(*found) if found else Posted()


def remember(database: Any, ticket_id: str, now: Posted) -> None:
    ensure_tables(database)
    with database.connect() as db:
        db.execute(
            "INSERT OR REPLACE INTO ticket_cards(ticket_id, message_id, looks, about, asked) VALUES (?,?,?,?,?)",
            (ticket_id, now.message_id, now.looks, now.about, now.asked),
        )


def _together(files: Iterable[Any], limit: int) -> Iterator[list[Any]]:
    """The files in groups that Discord takes in one message."""
    group: list[Any] = []
    for one in files:
        if group and sum(f.size for f in group) + one.size > limit:
            yield group
            group = []
        group.append(one)
    if group:
        yield group


class LiveCard:
    def __init__(self, service: Any) -> None:
        self.service = service
        self._locks: weakref.WeakValueDictionary[str, asyncio.Lock] = weakref.WeakValueDictionary()

    @property
    def db(self) -> Any:
        return self.service.db

    async def about(self, guild: Any, row: Any) -> str | None:
        """What the game bot knows about the player; None when it can't be asked right now."""
        rce = getattr(self.service.assistant, "rce", None)
        profile = await rce.player(guild.id, row["owner_id"]) if rce is not None and rce.configured else None
        if profile is None:
            return None
        words = f"**In game:** {profile.line()}"
        if profile.store is not None and (row["issue"] in STORE_TOPICS or profile.store.orders):
            words += f"\n**Store:** {profile.store.line()}"
        return words

    def called(self, row: Any) -> str:
        """The pings the card started with. They are off it as soon as somebody takes the ticket."""
        return posted(self.db, row["ticket_id"]).asked

    def draw(self, guild: Any, row: Any, about: str, asked: str) -> tuple[kit.Card, list[discord.File], str]:
        """The card as it should look now, the server's own picture on it, and a mark that changes with either."""
        config = self.db.config(guild.id)
        own = logo.stored_logo(guild.id, self.db)
        assistant = self.service.assistant
        card = cards.ticket_card(
            row,
            hours=int(config["inactivity_hours"]) if config else 24,
            about=about,
            ai=assistant is not None and assistant.enabled_for(guild.id) and assistant.can_reply(row),
            asked=asked,
            logo=logo.logo_url(own[1]) if own else "",
            buttons=tools.ticket_buttons(self.service, row),
        )
        picture = hashlib.sha256(own[0]).hexdigest()[:8] if own else ""
        return card, [logo.logo_file(guild.id, self.db)] if own else [], card.fingerprint() + picture

    async def post(self, channel: Any, row: Any, called: Sequence[Any] = ()) -> bool:
        """The first message in a new ticket: it pings the player and whoever from staff is called."""
        guild = channel.guild
        about = await self.about(guild, row) or ""
        asked = " ".join(one.mention for one in called)
        card, files, looks = self.draw(guild, row, about, asked)
        allowed = pings(called, discord.Object(id=int(row["owner_id"])))
        try:
            message = await channel.send(view=card, files=files, allowed_mentions=allowed)
        except discord.DiscordException:
            log.exception("Ticket %s is open, but its card could not be posted", row["ticket_id"])
            return False
        remember(self.db, row["ticket_id"], Posted(message.id, looks, about, asked))
        return True

    async def _find(self, channel: Any) -> int:
        """The first message of a ticket from before the cards."""
        me = channel.guild.me
        async for message in channel.history(limit=20, oldest_first=True):
            title = message.embeds[0].title if message.embeds else ""
            if message.author.id == me.id and "support ticket" in (title or "").lower():
                return message.id
        return GONE

    async def refresh(self, channel: Any, row: Any = None, *, look_up: bool = False) -> None:
        """Draws the card again when something changed. `look_up` also asks the game bot about the player."""
        row = row or self.db.ticket_by_channel(channel.id)
        if row is None:
            return
        ticket_id = row["ticket_id"]
        lock = self._locks.setdefault(ticket_id, asyncio.Lock())
        async with lock:
            now = posted(self.db, ticket_id)
            if now.message_id == GONE:
                return
            about = (await self.about(channel.guild, row) if look_up else None) or now.about
            row = self.db.ticket_by_channel(channel.id)  # it may have changed while waiting
            if row is None:
                return
            message_id, looks = now.message_id, now.looks
            try:
                message_id = message_id or await self._find(channel)
                card, files, looks = self.draw(channel.guild, row, about, now.asked)
                if message_id != GONE and looks != now.looks:
                    await channel.get_partial_message(message_id).edit(
                        content=None, embeds=[], attachments=files, view=card, allowed_mentions=NOBODY
                    )
            except discord.NotFound:
                message_id = GONE
            except discord.HTTPException as error:
                if error.status != 400:
                    log.info("The card of ticket %s could not be drawn again: %s", ticket_id, error)
                    return
                log.warning("Discord won't change the card of ticket %s: %s", ticket_id, error)
            now = replace(now, message_id=message_id, looks=looks if message_id != GONE else "", about=about)
            remember(self.db, ticket_id, now)

    async def put_files(self, channel: Any, owner_id: int, files: Sequence[Any]) -> None:
        """The pictures and clips from the form, posted in the ticket so that everybody there can see them."""
        limit = int(getattr(channel.guild, "filesize_limit", 0) or 10_000_000)
        numbered = {id(one): number for number, one in enumerate(files, 1)}
        fitting = [one for one in files if one.size <= limit]
        left_out = [
            f"{kit.code(one.filename)} is too big for me to post." for one in files if one.size > limit
        ]
        groups = list(_together(fitting, limit)) or ([[]] if left_out else [])
        for number, group in enumerate(groups, 1):
            shown, others, sending = [], [], []
            for one in group:
                clean = re.sub(r"[^A-Za-z0-9._-]+", "-", one.filename).strip("-")[-80:] or "file"
                name = f"{numbered[id(one)]}-{clean}"
                try:
                    sending.append(await one.to_file(filename=name))
                except discord.DiscordException:
                    log.info("Could not copy a file from the form into channel %s", channel.id, exc_info=True)
                    left_out.append(f"{kit.code(one.filename)} didn't come through.")
                    continue
                kind = (one.content_type or "").split("/")[0]
                (shown if kind in {"image", "video"} else others).append(name)
            missing = left_out if number == len(groups) else []
            if not sending and not missing:
                continue
            try:
                await channel.send(
                    view=cards.files_card(owner_id, shown, others, missing),
                    files=sending,
                    allowed_mentions=NOBODY,
                )
            except discord.DiscordException:
                log.warning("Could not post the files from the form in channel %s", channel.id, exc_info=True)
                left_out += [f"{kit.code(one.filename)} didn't come through." for one in group]
