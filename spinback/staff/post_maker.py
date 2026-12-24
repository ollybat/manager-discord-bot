"""Posts in the bot's own name: a title, words, a picture and a button with a link. Staff see it as it will look before
anybody else does, and can change it later."""

from __future__ import annotations

import io
import logging
from dataclasses import dataclass, field, replace
from typing import Any

import discord

from spinback.core.utils import is_http_url, utcnow
from spinback.staff.stats import timestamp_marker
from spinback.ui import kit, posting
from spinback.ui.kit import Refused
from spinback.ui.panel import Panel

log = logging.getLogger(__name__)

KINDS = (".jpg", ".jpeg", ".png", ".gif", ".webp")
BIGGEST = 10_000_000
"""What Discord takes from a bot on a server without boosts."""
WORDS = 3500
KEPT = 25
"""Posts on the list to change."""


@dataclass(frozen=True)
class Post:
    title: str = ""
    words: str = ""
    label: str = ""
    url: str = ""
    picture: str = ""
    """The name of its picture."""
    data: bytes = field(default=b"", repr=False)
    """The picture itself, when it isn't on Discord yet."""
    there: Any = None
    """The picture as it is on Discord, when the post has it already."""

    def __bool__(self) -> bool:
        return bool(self.title or self.words or self.picture)

    def parts(self, *, seen_by_staff: bool = False) -> list[Any]:
        """What the post says. Staff look at a picture that is on Discord by its own address."""
        address = (
            self.there.url if self.there is not None and seen_by_staff else f"attachment://{self.picture}"
        )
        return [
            f"## {self.title}\n{self.words}".strip() if self.title else self.words or None,
            kit.picture(address, self.title) if self.picture else None,
            kit.row(kit.link(self.label or "Open", self.url)) if self.url else None,
        ]

    def files(self) -> list[discord.File]:
        return [discord.File(io.BytesIO(self.data), filename=self.picture)] if self.data else []

    def card(self) -> kit.Card:
        return kit.Card(*self.parts(), timeout=None, signed=False)


def ensure_table(database: Any) -> None:
    with database.connect() as db:
        db.execute(
            """CREATE TABLE IF NOT EXISTS own_posts (
                message_id INTEGER PRIMARY KEY,
                guild_id INTEGER NOT NULL,
                channel_id INTEGER NOT NULL,
                author_id INTEGER NOT NULL,
                title TEXT NOT NULL DEFAULT '',
                words TEXT NOT NULL DEFAULT '',
                label TEXT NOT NULL DEFAULT '',
                url TEXT NOT NULL DEFAULT '',
                picture TEXT NOT NULL DEFAULT '',
                posted_at TEXT NOT NULL
            )"""
        )


def _keep(database: Any, guild_id: int, message: Any, author_id: int, post: Post) -> None:
    with database.connect() as db:
        db.execute(
            "INSERT INTO own_posts VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT(message_id) DO UPDATE SET "
            "title=excluded.title, words=excluded.words, label=excluded.label, url=excluded.url, "
            "picture=excluded.picture",
            (
                message.id,
                guild_id,
                message.channel.id,
                author_id,
                post.title,
                post.words,
                post.label,
                post.url,
                post.picture,
                utcnow().isoformat(),
            ),
        )


def _forget(database: Any, message_id: int) -> None:
    with database.connect() as db:
        db.execute("DELETE FROM own_posts WHERE message_id=?", (message_id,))


def _kept(database: Any, guild_id: int) -> list[Any]:
    with database.connect() as db:
        return db.execute(
            "SELECT * FROM own_posts WHERE guild_id=? ORDER BY message_id DESC LIMIT ?", (guild_id, KEPT)
        ).fetchall()


def _fits(file: Any) -> None:
    kind = (file.content_type or "").lower()
    if not kind.startswith("image/") or not file.filename.lower().endswith(KINDS):
        raise Refused("That isn't a picture I can post", "Use a JPG, PNG, GIF or WebP file.")
    if file.size > BIGGEST:
        raise Refused("That picture is too big", "It can be up to 10 MB.")


class PostMaker(Panel):
    def __init__(self, bot: Any, guild: Any, member: Any, channel: Any) -> None:
        self.bot, self.guild, self.member, self.channel = bot, guild, member, channel
        self.post = Post()
        self.message: Any = None  # the one that is being changed
        self.found: dict[str, Any] = {}
        ensure_table(bot.database)
        super().__init__()

    # ---------------------------------------------------------------- writing it

    def home(self) -> kit.Card:
        if self.message is not None:
            return self.changing()

        async def other(_interaction: Any, picked: list[Any]) -> str:
            self.channel = self.guild.get_channel(picked[0].id) or self.channel
            return ""

        return self.card(
            "## 📣 A post by the bot",
            self._preview() if self.post else "Write it first. You see it here before anybody else does.",
            kit.pick_channel(
                "Where does it go?",
                self.do(other),
                now=[self.channel.id],
                kinds=(discord.ChannelType.text, discord.ChannelType.news),
            ),
            kit.row(
                kit.button(
                    "Change the words" if self.post else "Write it",
                    self.ask(self._form),
                    emoji="✏️",
                    style="grey" if self.post else "blue",
                ),
                self._no_picture(),
                kit.button("Post it", self.do(self._send), emoji="📤", style="green", off=not self.post),
            ),
            kit.row(kit.button("Posts from before", self.go(self.old_ones), emoji="📋")),
            files=self.post.files(),
        )

    def _preview(self) -> list[Any]:
        return [kit.divider(), *self.post.parts(seen_by_staff=True), kit.divider()]

    def _no_picture(self) -> kit.Button | None:
        async def off(_interaction: Any) -> str:
            self.post = replace(self.post, picture="", data=b"", there=None)
            return ""

        return kit.button("Without the picture", self.do(off)) if self.post.picture else None

    def _form(self) -> kit.Form:
        post = self.post
        return kit.Form(
            "Your post",
            self.do(self._written),
            heading=kit.field(
                "Title", "For example: Wipe tonight at 20:00", value=post.title, most=200, needed=False
            ),
            words=kit.field(
                "What it says",
                "**Bold**, *slanted* and - lists work like in a message",
                value=post.words,
                long=True,
                most=WORDS,
                needed=False,
            ),
            picture=kit.upload("A picture", about="Leave it empty to keep the one it has. Up to 10 MB."),
            url=kit.field("A link for a button", "https://", value=post.url, most=500, needed=False),
            label=kit.field(
                "What the button says", "For example: Read more", value=post.label, most=40, needed=False
            ),
        )

    async def _written(self, _interaction: Any, given: dict[str, Any]) -> str:
        if given["url"] and not is_http_url(given["url"]):
            raise Refused("That link isn't a web address", "It starts with `https://`.")
        post = replace(
            self.post, title=given["heading"], words=given["words"], url=given["url"], label=given["label"]
        )
        if given["picture"]:
            file = given["picture"][0]
            _fits(file)
            name = "picture." + file.filename.lower().rsplit(".", 1)[-1]
            post = replace(post, picture=name, data=await file.read(), there=None)
        if not post:
            raise Refused("There's nothing in it", "Give it a title, some words or a picture.")
        self.post = post
        return ""

    def _may_post(self) -> None:
        if not self.channel.permissions_for(self.member).send_messages:
            raise Refused(
                f"You can't write in #{self.channel.name}", "Pick a channel you may write in yourself."
            )
        if not self.channel.permissions_for(self.guild.me).send_messages:
            raise posting.cant_post(self.channel)

    async def _send(self, interaction: Any) -> str:
        self._may_post()
        post = self.post
        try:
            message = await self.channel.send(
                view=post.card(), files=post.files(), allowed_mentions=discord.AllowedMentions.none()
            )
        except discord.Forbidden:
            raise posting.cant_post(self.channel) from None
        except discord.HTTPException as error:
            log.warning("Could not post in channel %s: %s", self.channel.id, error)
            raise Refused("Discord didn't take it", "Try it with fewer words or a smaller picture.") from None
        _keep(self.bot.database, self.guild.id, message, interaction.user.id, post)
        self._write_down(interaction, "post_sent", message)
        self.post = Post()
        return kit.done("It's posted", f"Look at it in <#{self.channel.id}>.")

    def _write_down(self, interaction: Any, what: str, message: Any) -> None:
        self.bot.database.audit(
            self.guild.id,
            None,
            interaction.user.id,
            what,
            f"channel={message.channel.id}; message={message.id}",
        )

    # ---------------------------------------------------------------- changing one that is up

    async def old_ones(self) -> kit.Card:
        """The posts it remembers, and what it posted as an embed in this channel before it remembered them."""
        self.message, self.post = None, Post()
        self.found = {str(row["message_id"]): row for row in _kept(self.bot.database, self.guild.id)}
        lines = [
            (row["title"] or row["words"] or "A picture", number, f"In #{self._name_of(row['channel_id'])}")
            for number, row in self.found.items()
        ]
        for message in await self._embeds():
            box = message.embeds[0]
            self.found[str(message.id)] = message
            lines.append(
                (box.title or box.description or "An old embed", message.id, "An old one, in this channel")
            )
        new = kit.row(kit.button("Write a new one", self.go(self.home), emoji="✏️"))
        if not lines:
            return self.card(
                "## 📋 Posts by the bot",
                "**There's nothing to change yet.** Posts you make with the bot stand here.",
                new,
            )
        return self.card(
            "## 📋 Posts by the bot",
            "\n".join(
                f"- **{kit.escape(kit.clip(row['title'] or row['words'] or 'A picture', 80))}** in "
                f"<#{row['channel_id']}>, {timestamp_marker(row['posted_at'])}"
                for row in list(self.found.values())[:10]
                if not hasattr(row, "embeds")
            )
            or "Old embeds in this channel:",
            kit.menu("Which one do you want to change?", lines, self._open),
            new,
        )

    def _name_of(self, channel_id: int) -> str:
        channel = self.guild.get_channel(channel_id)
        return channel.name if channel else "a channel that is gone"

    async def _embeds(self) -> list[Any]:
        if not hasattr(self.channel, "history"):
            return []
        try:
            return [
                message
                async for message in self.channel.history(limit=100)
                if message.author.id == self.guild.me.id
                and message.embeds
                and str(message.id) not in self.found
            ][:10]
        except discord.HTTPException:
            return []

    async def _open(self, interaction: Any, picked: list[str]) -> None:
        async def work(_interaction: Any) -> str:
            found = self.found[picked[0]]
            await (self._read_embed(found) if hasattr(found, "embeds") else self._read(found))
            return ""

        await self.do(work, self.changing)(interaction)

    async def _read(self, row: Any) -> None:
        channel = self.guild.get_channel(row["channel_id"])
        try:
            message = await channel.fetch_message(row["message_id"]) if channel else None
        except discord.NotFound:
            message = None
        except discord.HTTPException:
            raise Refused("I can't read that channel", "Give me **Read Message History** there.") from None
        if message is None:
            _forget(self.bot.database, row["message_id"])
            raise Refused("That post is gone", "Somebody deleted it.", kind="info")
        there = message.attachments[0] if message.attachments else None
        self.post = Post(
            row["title"], row["words"], row["label"], row["url"], row["picture"] if there else "", there=there
        )
        self.channel, self.message = channel, message

    async def _read_embed(self, message: Any) -> None:
        box = message.embeds[0]
        words = "\n\n".join(
            filter(None, (box.description, *(f"**{f.name}**\n{f.value}" for f in box.fields)))
        )
        post = Post(box.title or "", kit.clip(words, WORDS), url=box.url or "")
        if box.image and box.image.url:
            try:
                data = await self.bot.http.get_from_cdn(box.image.proxy_url or box.image.url)
                kind = (box.image.url.split("?")[0].lower().rsplit(".", 1) + ["png"])[1]
                post = replace(post, picture=f"picture.{kind if '.' + kind in KINDS else 'png'}", data=data)
            except (discord.HTTPException, AttributeError):
                log.info("Could not fetch the picture of the old embed %s", message.id)
        self.post, self.message = post, message

    def changing(self) -> kit.Card:
        return self.card(
            "## ✏️ Change a post",
            f"**Where:** <#{self.channel.id}>",
            self._preview(),
            kit.row(
                kit.button("Save it", self.do(self._save, self.old_ones), emoji="💾", style="green"),
                kit.button("Change the words", self.ask(self._form), emoji="✏️"),
                self._no_picture(),
                kit.button(
                    "Delete it",
                    self.sure(
                        "Delete this post?",
                        "It goes from the channel and can't come back.",
                        "Delete it",
                        self._delete,
                        self.old_ones,
                    ),
                    emoji="🗑️",
                    style="red",
                ),
                self.back_button(self.old_ones),
            ),
            files=self.post.files(),
        )

    async def _save(self, interaction: Any) -> str:
        self._may_post()
        post, message = self.post, self.message
        pictures = post.files() or ([post.there] if post.there is not None else [])
        try:
            await kit.replace(message, post.card(), attachments=pictures)
        except discord.HTTPException as error:
            log.warning("Could not change message %s: %s", message.id, error)
            raise Refused("Discord didn't take it", "Try it with fewer words or a smaller picture.") from None
        _keep(self.bot.database, self.guild.id, message, interaction.user.id, post)
        self._write_down(interaction, "post_changed", message)
        return kit.done("It's changed", f"Look at it in <#{message.channel.id}>.")

    async def _delete(self, interaction: Any) -> str:
        self._may_post()
        try:
            await self.message.delete()
        except discord.NotFound:
            pass
        except discord.HTTPException:
            raise Refused("Discord didn't take that", "Try again in a moment.") from None
        _forget(self.bot.database, self.message.id)
        self._write_down(interaction, "post_deleted", self.message)
        return kit.done("It's deleted")
