"""A pretend Discord server for tests: channels that keep what is posted in them, members, roles and a set-up bot.

server = Server(database)
await server.support.send(view=card)
server.support.words()        # everything posted there
server.player, server.moderator, server.owner
"""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import discord

import cards
from spinback.core.utils import parse_ticket_topic, ticket_topic, utcnow

ALL = discord.Permissions.all()


class Role(SimpleNamespace):
    """A role with an id, a name and the place it has in the list."""

    def __init__(self, role_id: int, name: str, position: int = 1, **more: Any) -> None:
        super().__init__(id=role_id, name=name, position=position, managed=False, **more)

    mention = property(lambda self: f"<@&{self.id}>")
    __hash__ = object.__hash__
    __eq__ = object.__eq__

    def is_default(self) -> bool:
        return self.position == 0

    def __ge__(self, other: Any) -> bool:
        return self.position >= other.position

    def __gt__(self, other: Any) -> bool:
        return self.position > other.position

    def __lt__(self, other: Any) -> bool:
        return self.position < other.position

    def __le__(self, other: Any) -> bool:
        return self.position <= other.position


class Member(discord.Member):
    """A member of the server; `.dms` has every private message they got."""

    def __init__(self, guild: Any, user_id: int, name: str, *roles: Role, bot: bool = False) -> None:
        self.guild = guild
        self._user = SimpleNamespace(
            id=user_id,
            name=name.lower(),
            global_name=name,
            bot=bot,
            created_at=utcnow(),
            display_avatar=SimpleNamespace(url="https://cdn.example/avatar.png"),
            mutual_guilds=[guild],
        )
        self.nick = None
        self.joined_at = utcnow()
        self.timed_out_until = None
        self.own_roles = list(roles)
        self.dms: list[Any] = []
        self.dms_closed = False
        self.may_everything = False  # an Administrator

    __hash__ = object.__hash__
    __eq__ = object.__eq__
    __repr__ = object.__repr__

    roles = property(lambda self: self.own_roles)
    top_role = property(
        lambda self: max(self.own_roles, key=lambda r: r.position, default=self.guild.default_role)
    )
    display_avatar = property(lambda self: self._user.display_avatar)
    guild_permissions = property(
        lambda self: (
            ALL if self.may_everything or self.id == self.guild.owner_id else discord.Permissions.none()
        )
    )

    def __str__(self) -> str:
        return self.name

    async def send(self, content: Any = None, **more: Any) -> Any:
        if self.dms_closed:
            raise discord.Forbidden(SimpleNamespace(status=403, reason="Forbidden"), "DMs closed")
        message = _message(content, more, self.guild.me, self)
        self.dms.append(message)
        return message

    async def add_roles(self, *roles: Role, reason: str | None = None) -> None:
        self.own_roles.extend(role for role in roles if role not in self.own_roles)

    async def remove_roles(self, *roles: Role, reason: str | None = None) -> None:
        self.own_roles = [role for role in self.own_roles if role not in roles]

    async def edit(self, *, reason: str | None = None, **changes: Any) -> Any:
        self._refused()
        for key, value in changes.items():
            setattr(self, key, value)
        self.guild.log.append(("edit", self.id, reason))
        return self

    async def kick(self, *, reason: str | None = None) -> None:
        self._refused()
        self.guild.members.remove(self)
        self.guild.log.append(("kick", self.id, reason))

    def _refused(self) -> None:
        if self.guild.refuse is not None:
            raise self.guild.refuse

    def words(self) -> str:
        """Everything they were told in private."""
        return "\n".join(cards.words(message.sent) for message in self.dms)


_ids = iter(range(5000, 10**9))


def _message(content: Any, more: dict, author: Any, channel: Any, **extra: Any) -> Any:
    """What Discord hands back after posting; an edit changes `.view` and is kept in `.edits`."""
    view = more.get("view")
    layout = isinstance(view, discord.ui.LayoutView)
    if layout:
        assert not (content or more.get("embed") or more.get("embeds")), (
            "a card can't go with other text or embeds"
        )
    files = [f for f in [more.get("file"), *(more.get("files") or [])] if f]
    message = cards.posted(
        view if layout else None,
        id=next(_ids),
        content=content or "",
        embeds=[e for e in [more.get("embed"), *(more.get("embeds") or [])] if e],
        attachments=[
            SimpleNamespace(filename=f.filename, url=f"https://cdn.example/{f.filename}") for f in files
        ],
        author=author,
        channel=channel,
        guild=getattr(channel, "guild", None),
        created_at=utcnow(),
        mentions=[],
        role_mentions=[],
        sent={**({"content": content} if content else {}), **more},
        view=view,
        deleted=False,
        threads=[],
        **extra,
    )

    async def edit(**changes: Any) -> Any:
        if message.deleted:
            raise discord.NotFound(SimpleNamespace(status=404, reason="Not Found"), "Unknown Message")
        message.edits.append(changes)
        if "view" in changes:
            message.view = changes["view"]
            if isinstance(message.view, discord.ui.LayoutView):
                message.components = cards.posted(message.view).components
                message.flags.components_v2 = True
        message.embeds = changes.get("embeds", message.embeds) or []
        message.content = changes.get("content", message.content) or ""
        return message

    async def delete(**_more: Any) -> None:
        message.deleted = True
        if channel is not None and message in getattr(channel, "messages", ()):
            channel.messages.remove(message)

    async def create_thread(*, name: str, **_more: Any) -> None:
        message.threads.append(name)

    message.edit, message.delete, message.create_thread = edit, delete, create_thread
    return message


class Channel(discord.TextChannel):
    """A text channel; `.messages` has what was posted, `.refuse` makes Discord refuse the next posts."""

    def __init__(self, guild: Any, channel_id: int, name: str, topic: str | None = None) -> None:
        self.guild, self.id, self.name, self.topic = guild, channel_id, name, topic
        self.category_id = None
        self.messages: list[Any] = []
        self.refuse: Exception | None = None
        self.deleted = False
        self.can: dict[int, Any] = {}
        self.slowmode_delay = 0
        self.permissions = ALL

    last_message_id = property(lambda self: self.messages[-1].id if self.messages else None)
    jump_url = property(lambda self: f"https://discord.com/channels/{self.guild.id}/{self.id}")
    created_at = property(lambda self: utcnow())

    async def send(self, content: Any = None, **more: Any) -> Any:
        if self.refuse is not None:
            raise self.refuse
        message = _message(content, more, self.guild.me, self)
        self.messages.append(message)
        return message

    def row(self) -> Any:
        """The ticket this channel belongs to, open or closed."""
        ticket_id = parse_ticket_topic(self).get("id")
        return self.guild.database.ticket(ticket_id) if ticket_id else None

    def said(self, author: Any, content: str, **more: Any) -> Any:
        """Somebody writes something here."""
        message = _message(content, {}, author, self)
        for key, value in more.items():
            setattr(message, key, value)
        message.replies = []

        async def reply(words: Any = None, **answer: Any) -> Any:
            return await self.send(words, **{k: v for k, v in answer.items() if k != "mention_author"})

        message.reply = reply
        self.messages.append(message)
        return message

    def history(self, limit: int | None = 100, oldest_first: bool = False, **_more: Any) -> Any:
        found = list(self.messages) if oldest_first else list(reversed(self.messages))

        async def every() -> Any:
            for message in found[:limit]:
                yield message

        return every()

    def _find(self, message_id: int) -> Any:
        found = next((m for m in self.messages if m.id == message_id), None)
        if found is None:
            raise discord.NotFound(SimpleNamespace(status=404, reason="Not Found"), "Unknown Message")
        return found

    async def fetch_message(self, message_id: int) -> Any:
        return self._find(message_id)

    def get_partial_message(self, message_id: int) -> Any:
        async def edit(**changes: Any) -> Any:
            return await self._find(message_id).edit(**changes)

        async def delete(**more: Any) -> Any:
            return await self._find(message_id).delete(**more)

        return SimpleNamespace(id=message_id, channel=self, edit=edit, delete=delete)

    @property
    def overwrites(self) -> dict[Any, discord.PermissionOverwrite]:
        """Who was let in, or taken out."""
        people = {self.guild.get_member(user_id): sees for user_id, sees in self.can.items()}
        return {who: discord.PermissionOverwrite(view_channel=sees) for who, sees in people.items() if who}

    def permissions_for(self, who: Any) -> Any:
        if who is self.guild.me or self.can.get(who.id):
            return self.permissions if who is self.guild.me else ALL
        return discord.Permissions.none()

    async def set_permissions(self, who: Any, *, overwrite: Any = None, reason: str | None = None) -> None:
        if self.refuse is not None:
            raise self.refuse
        self.can[who.id] = bool(overwrite and overwrite.view_channel)

    async def edit(self, *, reason: str | None = None, **changes: Any) -> Any:
        for key, value in changes.items():
            setattr(self, key, value)
        return self

    async def delete(self, *, reason: str | None = None) -> None:
        self.deleted = True
        self.guild.channels = [channel for channel in self.guild.channels if channel is not self]

    async def purge(self, *, limit: int, check: Any = None, reason: str | None = None) -> list[Any]:
        if self.refuse is not None:
            raise self.refuse
        gone = [m for m in list(reversed(self.messages))[:limit] if check is None or check(m)]
        self.messages = [m for m in self.messages if m not in gone]
        return gone

    def typing(self) -> Any:
        class Typing:
            async def __aenter__(self) -> None:
                return None

            async def __aexit__(self, *_error: Any) -> bool:
                return False

        return Typing()

    def words(self) -> str:
        """Everything in the channel as it reads now, one message under the other."""
        return "\n".join(
            cards.words({"content": m.content, "view": m.view if m.flags.components_v2 else None})
            for m in self.messages
        )


class Category(discord.CategoryChannel):
    def __init__(self, guild: Any, channel_id: int, name: str) -> None:
        self.guild, self.id, self.name = guild, channel_id, name


class Server(SimpleNamespace):
    """The server "SpinBack 6X" with staff roles, a ticket set-up, one player, one moderator and its owner."""

    def __init__(self, database: Any = None, guild_id: int = 1) -> None:
        super().__init__(id=guild_id, name="SpinBack 6X", owner_id=100, filesize_limit=10_000_000, emojis=())
        self.database = database
        self.default_role = Role(guild_id, "@everyone", 0)
        names = {"owner": 15, "co_owner": 14, "head_admin": 13, "admin": 12, "moderator": 11}
        self.roles_by_key = {key: Role(role_id, key, role_id) for key, role_id in names.items()}
        self.roles = [self.default_role, *self.roles_by_key.values()]
        self.me = Member(self, 999, "SpinBack Manager", Role(20, "SpinBack Manager", 20), bot=True)
        self.owner = Member(self, 100, "Bramble", self.roles_by_key["owner"])
        self.moderator = Member(self, 50, "Fennick", self.roles_by_key["moderator"])
        self.player = Member(self, 7, "Kestrel")
        self.members = [self.me, self.owner, self.moderator, self.player]
        self.member_count = len(self.members)
        self.support, self.logs = Channel(self, 200, "support"), Channel(self, 201, "ticket-logs")
        self.category = Category(self, 300, "Tickets")
        self.channels: list[Any] = [self.support, self.logs, self.category]
        self.refuse: Exception | None = None
        self.banned: dict[int, Any] = {}
        self.log: list[tuple] = []  # kicks, bans and time-outs: what, who, and the reason given to Discord
        if database is not None:
            database.upsert_config(
                guild_id,
                panel_channel=self.support.id,
                logs_channel=self.logs.id,
                ticket_category=self.category.id,
                **{f"{key}_role": role.id for key, role in self.roles_by_key.items()},
            )

    __hash__ = object.__hash__
    __eq__ = object.__eq__

    @property
    def text_channels(self) -> list[Any]:
        return [channel for channel in self.channels if isinstance(channel, Channel)]

    def join(self, user_id: int, name: str, *roles: Role) -> Member:
        """Somebody joins the server. `roles` can also be keys such as "moderator"."""
        member = Member(self, user_id, name, *(self.roles_by_key.get(role, role) for role in roles))
        self.members.append(member)
        return member

    def get_role(self, role_id: int) -> Any:
        return next((role for role in self.roles if role.id == role_id), None)

    def get_member(self, user_id: int) -> Any:
        return next((member for member in self.members if member.id == user_id), None)

    def get_channel(self, channel_id: int) -> Any:
        return next((channel for channel in self.channels if channel.id == channel_id), None)

    get_channel_or_thread = get_channel

    async def fetch_channel(self, channel_id: int) -> Any:
        if self.refuse is not None:
            raise self.refuse
        raise discord.NotFound(SimpleNamespace(status=404, reason="Not Found"), "Unknown Channel")

    async def fetch_member(self, user_id: int) -> Any:
        raise discord.NotFound(SimpleNamespace(status=404, reason="Not Found"), "Unknown Member")

    def ticket_of(self, user_id: int, name: str, ticket_id: str, **more: Any) -> Any:
        """A ticket of somebody else, who joins the server for it."""
        kestrel, self.player = self.player, self.get_member(user_id) or self.join(user_id, name)
        try:
            return self.ticket(ticket_id, **more)
        finally:
            self.player = kestrel

    async def create_text_channel(
        self,
        name: str,
        *,
        category: Any = None,
        overwrites: Any = None,
        topic: Any = None,
        reason: str | None = None,
    ):
        if self.refuse is not None:
            raise self.refuse
        channel = Channel(self, next(_ids), name, topic)
        channel.overwrites_given = overwrites
        self.channels.append(channel)
        return channel

    async def ban(self, who: Any, *, reason: str | None = None, delete_message_seconds: int = 0) -> None:
        if self.refuse is not None:
            raise self.refuse
        self.members = [member for member in self.members if member.id != who.id]
        self.banned[who.id] = SimpleNamespace(user=who, reason=reason)
        self.log.append(("ban", who.id, reason, delete_message_seconds))

    async def unban(self, who: Any, *, reason: str | None = None) -> None:
        if self.refuse is not None:
            raise self.refuse
        del self.banned[who.id]
        self.log.append(("unban", who.id, reason))

    async def fetch_ban(self, who: Any) -> Any:
        if self.refuse is not None:
            raise self.refuse
        if who.id not in self.banned:
            raise discord.NotFound(SimpleNamespace(status=404, reason="Not Found"), "Unknown Ban")
        return self.banned[who.id]

    async def bans(self, limit: int | None = 1000) -> Any:
        if self.refuse is not None:
            raise self.refuse
        for entry in list(self.banned.values())[:limit]:
            yield entry

    async def create_category(self, name: str, *, overwrites: Any = None, reason: str | None = None) -> Any:
        if self.refuse is not None:
            raise self.refuse
        category = Category(self, next(_ids), name)
        self.channels.append(category)
        return category

    async def create_role(self, *, name: str, reason: str | None = None, **_more: Any) -> Any:
        if self.refuse is not None:
            raise self.refuse
        role = Role(next(_ids), name, 1)
        self.roles.append(role)
        return role

    def client(self, **more: Any) -> Any:
        return SimpleNamespace(
            get_guild=lambda guild_id: self if guild_id == self.id else None,
            guilds=[self],
            user=self.me,
            **more,
        )

    def ticket(
        self,
        ticket_id: str = "AB12CD34",
        *,
        issue: str = "billing",
        region: str = "EU",
        details: str = "",
        opened: float = 0,
        **changes: Any,
    ) -> Any:
        """A ticket of the player, open unless told otherwise, with its channel; the row is `.row()`. `opened` is how
        many minutes ago that was."""
        other = self.database.open_ticket_for_owner(self.id, self.player.id)
        if other and changes.get("status") == "closed":  # one open ticket each: that one steps aside
            self.database.update_ticket(other["ticket_id"], status="closed")
        channel = Channel(
            self, next(_ids), f"eu-{issue}-kestrel", ticket_topic(ticket_id, self.player.id, issue, "EU")
        )
        self.channels.append(channel)
        now = (utcnow() - timedelta(minutes=opened)).isoformat()
        self.database.create_ticket(
            ticket_id=ticket_id,
            guild_id=self.id,
            channel_id=channel.id,
            owner_id=self.player.id,
            issue=issue,
            region=region,
            opened_at=now,
            last_activity_at=now,
            details=details,
        )
        if changes:
            self.database.update_ticket(ticket_id, **changes)
        if other and changes.get("status") == "closed":
            self.database.update_ticket(other["ticket_id"], status=other["status"])
        return channel

    def press(self, user: Any = None, channel: Any = None, **more: Any) -> cards.Press:
        """Someone (the player, unless told otherwise) uses a command or a button here."""
        return cards.Press(user or self.player, self, channel or self.support, self.client(), **more)
