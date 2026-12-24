"""The panels staff post for everyone: the links, Gems and store panels, the bounty board and the clan offers.

A server has one of each. It is changed where it is, moves when staff pick another channel, and is drawn again by itself
when it should look different: a changed bounty, another day of the week, a new look.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Any

import discord

from spinback.core import background
from spinback.ui import kit, posting
from spinback.ui.kit import Refused
from spinback.ui.panel import Page, Panel

log = logging.getLogger(__name__)

NAMES = {
    "links": "the links panel",
    "gems": "the Gems panel",
    "store": "the store panel",
    "bounty": "the bounty board",
    "clanoffers": "the clan offers",
    "rules": "the rules panel",
    "ideas": "the suggestions panel",
    "verify": "the verification panel",
    "roles": "the role list",
}


def ensure_table(database: Any) -> None:
    with database.connect() as db:
        db.execute(
            """CREATE TABLE IF NOT EXISTS community_panels (
                guild_id INTEGER NOT NULL,
                panel TEXT NOT NULL,
                channel_id INTEGER,
                message_id INTEGER,
                settings TEXT NOT NULL DEFAULT '{}',
                state TEXT NOT NULL DEFAULT '',
                PRIMARY KEY (guild_id, panel)
            )"""
        )


def own_line(settings: dict[str, Any]) -> str | None:
    """The line staff wrote for a panel, the way it stands on it."""
    note = str(settings.get("note") or "")
    return kit.quote(note) if note else None


def link_to(guild: Any, panel: Posted) -> str | None:
    """The address of a posted panel, for a button that leads to it."""
    return (
        f"https://discord.com/channels/{guild.id}/{panel.channel_id}/{panel.message_id}" if panel.up else None
    )


@dataclass(frozen=True)
class Posted:
    """Where a panel is, what staff set for it, and how it looked when it was drawn last (`state`)."""

    channel_id: int | None = None
    message_id: int | None = None
    settings: dict[str, Any] = field(default_factory=dict)
    state: str = ""

    @property
    def up(self) -> bool:
        return bool(self.channel_id and self.message_id)


def _posted(row: Any) -> Posted:
    try:
        settings = json.loads(row["settings"] or "{}")
    except ValueError:
        settings = {}
    settings = settings if isinstance(settings, dict) else {}
    return Posted(row["channel_id"], row["message_id"], settings, row["state"])


def get(database: Any, guild_id: int, name: str) -> Posted:
    with database.connect() as db:
        row = db.execute(
            "SELECT * FROM community_panels WHERE guild_id=? AND panel=?", (guild_id, name)
        ).fetchone()
    return _posted(row) if row else Posted()


def everywhere(database: Any, name: str) -> list[tuple[int, Posted]]:
    """This panel on every server that has one, or settings for one."""
    with database.connect() as db:
        rows = db.execute("SELECT * FROM community_panels WHERE panel=?", (name,)).fetchall()
    return [(int(row["guild_id"]), _posted(row)) for row in rows]


def save(database: Any, guild_id: int, name: str, **changes: Any) -> Posted:
    """Changes only what is given; of `settings` too only the ones in it."""
    now = get(database, guild_id, name)
    settings = {**now.settings, **changes.get("settings", {})}
    fresh = Posted(
        changes.get("channel_id", now.channel_id),
        changes.get("message_id", now.message_id),
        settings,
        changes.get("state", now.state),
    )
    with database.connect() as db:
        db.execute(
            """INSERT INTO community_panels(guild_id, panel, channel_id, message_id, settings, state)
               VALUES (?,?,?,?,?,?)
               ON CONFLICT(guild_id, panel) DO UPDATE SET channel_id=excluded.channel_id,
               message_id=excluded.message_id, settings=excluded.settings, state=excluded.state""",
            (guild_id, name, fresh.channel_id, fresh.message_id, json.dumps(settings), fresh.state),
        )
    return fresh


async def put(database: Any, guild: Any, name: str, card: kit.Card, channel: Any = None) -> Any:
    """Puts the panel up in this channel, or changes it where it is. Gives back the channel."""
    now = get(database, guild.id, name)
    channel = channel or (guild.get_channel(now.channel_id) if now.channel_id else None)
    if channel is None:
        raise Refused("Pick a channel first", f"Then {NAMES.get(name, 'it')} goes there.")
    message = await posting.place(
        guild, channel, card, (now.channel_id, now.message_id), NAMES.get(name, "the panel")
    )
    save(
        database,
        guild.id,
        name,
        channel_id=channel.id,
        message_id=message.id,
        state=card.fingerprint(),
    )
    return channel


async def redraw(database: Any, guild: Any, name: str, card: kit.Card) -> bool:
    """Draws the posted panel again if it should look different now. Nothing happens when there is none, and one that
    somebody deleted stays away until staff post it again."""
    now = get(database, guild.id, name)
    if not now.up or now.state == card.fingerprint():
        return False
    channel = guild.get_channel(now.channel_id)
    if channel is None:
        return False
    try:
        message = await posting.publish_again(channel, card, now.message_id)
    except discord.HTTPException as error:
        log.warning("Could not draw %s again on server %s: %s", NAMES.get(name, name), guild.id, error)
        return False
    if message is None:
        save(database, guild.id, name, message_id=None)
        return False
    save(database, guild.id, name, message_id=message.id, state=card.fingerprint())
    return True


async def take_down(database: Any, guild: Any, name: str) -> None:
    """Deletes the posted panel. Its settings stay, for the next time."""
    now = get(database, guild.id, name)
    if now.up:
        await posting.remove(guild.get_channel(now.channel_id), now.message_id)
    save(database, guild.id, name, channel_id=None, message_id=None, state="")


# ---------------------------------------------------------------- the staff side


class PostedPages(Panel):
    """Staff pages about posted panels: where one is, moving it to another channel and taking it down. Needs `bot`,
    `guild` and `drawn`."""

    bot: Any
    guild: Any

    def drawn(self, name: str) -> kit.Card:
        """How the panel looks now."""
        raise NotImplementedError

    def kept(self, name: str) -> Posted:
        return get(self.bot.database, self.guild.id, name)

    def keep(self, name: str, **settings: Any) -> None:
        """Changes settings of a panel. The posted one follows in the background."""
        save(self.bot.database, self.guild.id, name, settings=settings)
        self.fresh(name)

    def fresh(self, name: str) -> None:
        """Draws the posted panel again without letting staff wait for it."""
        if not self.kept(name).up:
            return
        background.later(
            redraw(self.bot.database, self.guild, name, self.drawn(name)), f"drawing {NAMES.get(name, name)}"
        )

    def where_it_is(self, name: str) -> list[Any]:
        """The channel it is in, and the menu to put it in one."""
        now = self.kept(name)

        async def picked(_interaction: Any, channels: list[Any]) -> str:
            channel = self.guild.get_channel(channels[0].id)
            await put(self.bot.database, self.guild, name, self.drawn(name), channel)
            return kit.done("Posted", f"in <#{channel.id}>")

        return [
            kit.text(
                f"**Where it is:** <#{now.channel_id}>"
                if now.up
                else "Not posted yet. Pick a channel for it."
            ),
            kit.pick_channel(
                "Move it to another channel" if now.up else "Pick a channel and it goes up there",
                self.do(picked),
                now=[now.channel_id] if now.up else (),
            ),
        ]

    def write_line(self, name: str, page: Page, example: str, about: str = "") -> Any:
        """For a button: the form for a line of staff's own on this panel."""

        async def save(_interaction: Any, given: dict[str, Any]) -> str:
            self.keep(name, note=given["note"])
            return kit.done("Saved")

        def form() -> kit.Form:
            return kit.Form(
                "A line of your own",
                self.do(save, page),
                note=kit.field(
                    "Your line",
                    f"For example: {example}",
                    value=str(self.kept(name).settings.get("note") or ""),
                    long=True,
                    most=300,
                    needed=False,
                    about=about or "Players see it at the top of the panel.",
                ),
            )

        return self.ask(form)

    def down_button(self, name: str, page: Page) -> kit.Button | None:
        """Takes the panel down, after a question. Nothing when it isn't posted."""

        async def down(_interaction: Any) -> str:
            await take_down(self.bot.database, self.guild, name)
            return kit.done("Taken down")

        if not self.kept(name).up:
            return None
        words = "Everything you set for it stays. You can post it again at any time."
        what = NAMES.get(name, "it")
        return kit.button(
            "Take it down", self.sure(f"Take {what} down?", words, "Take it down", down, page), style="red"
        )
