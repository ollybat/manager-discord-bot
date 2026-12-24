"""The blocks every message of the bot is made of.

A message is a Card: one box with a banner or a heading on top, short lines, buttons beside what they change, and at
the end a line with the moving SpinBack logo and "Powered by SpinBack" under it. docs/LOOK.md explains the style. The code writes ordinary emoji; when the card is
sent the bot's own icons take their place (spinback/brand/icons.py).
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import weakref
from collections.abc import Awaitable, Callable, Iterable, Sequence
from typing import Any

import discord

from spinback.brand import banners, emblem, icons
from spinback.brand.theme import BLUE

log = logging.getLogger(__name__)

MAX_TEXT = 4000  # letters in one message, all blocks together
MAX_PARTS = 40  # blocks in one message, a box and what is in it counted together
STAY = 1800.0
"""How long a private panel keeps working after the last press, in seconds."""

STYLES = {
    "grey": discord.ButtonStyle.secondary,
    "blue": discord.ButtonStyle.primary,
    "green": discord.ButtonStyle.success,
    "red": discord.ButtonStyle.danger,
}

Pressed = Callable[[discord.Interaction], Awaitable[Any]]
Picked = Callable[[discord.Interaction, list[Any]], Awaitable[Any]]


def clip(words: Any, most: int) -> str:
    """At most this many letters, with "…" when something is cut off."""
    words = str(words)
    return words if len(words) <= most else words[: most - 1] + "…"


# ---------------------------------------------------------------- the parts of a card


def text(words: Any) -> discord.ui.TextDisplay:
    return discord.ui.TextDisplay(clip(words, MAX_TEXT))


def divider(big: bool = False) -> discord.ui.Separator:
    """A line across the card."""
    size = discord.SeparatorSpacing.large if big else discord.SeparatorSpacing.small
    return discord.ui.Separator(visible=True, spacing=size)


def gap() -> discord.ui.Separator:
    """A bit of room without a line."""
    return discord.ui.Separator(visible=False)


class Button(discord.ui.Button):
    """A button that runs `press(interaction)`."""

    def __init__(self, press: Pressed | None = None, **more: Any) -> None:
        super().__init__(**more)
        self.press = press

    async def callback(self, interaction: discord.Interaction) -> None:
        if self.press is not None:
            await self.press(interaction)


def button(
    label: str,
    press: Pressed | None = None,
    *,
    style: str = "grey",
    emoji: str | None = None,
    id: str | None = None,
    off: bool = False,
) -> Button:
    """A button; `id` is its fixed name, for one that has to keep working after a restart."""
    return Button(press, label=clip(label, 80), style=STYLES[style], emoji=emoji, custom_id=id, disabled=off)


def link(label: str, url: str, emoji: str | None = None) -> discord.ui.Button:
    """A button that opens a web page."""
    return discord.ui.Button(label=clip(label, 80), url=url, emoji=emoji)


def toggle(on: bool, press: Pressed | None = None, *, id: str | None = None, off: bool = False) -> Button:
    """The button of something that is on or off."""
    return button("On" if on else "Off", press, style="green" if on else "grey", id=id, off=off)


def row(*items: discord.ui.Item | None) -> discord.ui.ActionRow | None:
    """Up to five buttons beside each other; without any it is nothing."""
    kept = [item for item in items if item is not None]
    return discord.ui.ActionRow(*kept) if kept else None


def rows(*items: discord.ui.Item | None) -> list[discord.ui.ActionRow]:
    """Any number of buttons, five on a row."""
    kept = [item for item in items if item is not None]
    return [discord.ui.ActionRow(*kept[n : n + 5]) for n in range(0, len(kept), 5)]


def section(words: str, beside: discord.ui.Item | str) -> discord.ui.Section:
    """Words with a button beside them, or a small picture (its web address)."""
    if isinstance(beside, str):
        beside = discord.ui.Thumbnail(beside)
    return discord.ui.Section(text(words), accessory=beside)


def setting(name: str, now: str, control: discord.ui.Item | None = None) -> discord.ui.Item:
    """One setting on a panel: its name, what it is now, and the button that changes it beside it."""
    words = f"**{name}**\n{now}"
    return section(words, control) if control is not None else text(words)


class Menu(discord.ui.Select):
    """A list to pick from that runs `picked(interaction, values)`."""

    picked: Picked | None = None

    async def callback(self, interaction: discord.Interaction) -> None:
        if self.picked is not None:
            await self.picked(interaction, list(self.values))


Option = discord.SelectOption | Sequence[Any]


def option(label: Any, value: Any = None, description: str = "", emoji: str | None = None, on: bool = False):
    """One line of a menu, within what Discord takes."""
    label = clip(label, 100) or "?"
    return discord.SelectOption(
        label=label,
        value=str(label if value is None else value)[:100],
        description=clip(description, 100) or None,
        emoji=emoji or None,
        default=on,
    )


def menu(
    placeholder: str,
    options: Iterable[Option],
    picked: Picked | None = None,
    *,
    id: str | None = None,
    least: int = 1,
    most: int = 1,
) -> discord.ui.ActionRow | None:
    """A menu with up to 25 lines: (label, value, description, emoji, already picked). Nothing without lines."""
    lines = [o if isinstance(o, discord.SelectOption) else option(*o) for o in options][:25]
    if not lines:
        return None
    more = {"custom_id": id} if id else {}
    pick = Menu(
        placeholder=clip(placeholder, 150),
        options=lines,
        min_values=min(least, len(lines)),
        max_values=min(most, len(lines)),
        **more,
    )
    pick.picked = picked
    return discord.ui.ActionRow(pick)


def _picker(kind: type) -> type:
    """A menu of members, roles or channels that runs `picked(interaction, values)` like Menu does."""

    class Picker(kind):  # type: ignore[misc, valid-type]
        picked: Picked | None = None

        async def callback(self, interaction: discord.Interaction) -> None:
            if self.picked is not None:
                await self.picked(interaction, list(self.values))

    Picker.__name__ = Picker.__qualname__ = kind.__name__
    return Picker


_Members, _Roles, _Channels = (
    _picker(kind) for kind in (discord.ui.UserSelect, discord.ui.RoleSelect, discord.ui.ChannelSelect)
)


def _pick(kind: type, placeholder: str, picked: Picked | None, now: Iterable[int], **more: Any) -> Any:
    kinds = {_Roles: discord.SelectDefaultValueType.role, _Channels: discord.SelectDefaultValueType.channel}
    default = (
        [discord.SelectDefaultValue(id=int(i), type=kinds[kind]) for i in now if i] if kind in kinds else []
    )
    if more.get("custom_id", "") is None:
        more.pop("custom_id")
    chosen = kind(
        placeholder=clip(placeholder, 150), default_values=default[: more.get("max_values", 1)], **more
    )
    chosen.picked = picked
    return discord.ui.ActionRow(chosen)


def pick_member(placeholder: str, picked: Picked | None = None, *, id: str | None = None):
    return _pick(_Members, placeholder, picked, (), custom_id=id)


def pick_role(
    placeholder: str,
    picked: Picked | None = None,
    *,
    now: Iterable[int] = (),
    least: int = 1,
    most: int = 1,
    id: str | None = None,
):
    return _pick(_Roles, placeholder, picked, now, min_values=least, max_values=most, custom_id=id)


def pick_channel(
    placeholder: str,
    picked: Picked | None = None,
    *,
    now: Iterable[int] = (),
    least: int = 1,
    kinds: Sequence[discord.ChannelType] = (discord.ChannelType.text,),
    id: str | None = None,
):
    return _pick(
        _Channels, placeholder, picked, now, min_values=least, channel_types=list(kinds), custom_id=id
    )


def picture(url: str, description: str = "") -> discord.ui.MediaGallery:
    """A picture across the whole card, with words for people who can't see it."""
    return discord.ui.MediaGallery(discord.MediaGalleryItem(url, description=clip(description, 1024) or None))


def pictures(*urls: str) -> discord.ui.MediaGallery | None:
    """Up to ten pictures or clips beside each other."""
    return discord.ui.MediaGallery(*map(discord.MediaGalleryItem, urls[:10])) if urls else None


def file(name: str) -> discord.ui.File:
    """A file that is sent along with the card, by its name."""
    return discord.ui.File(f"attachment://{name}")


def banner(
    name: str, heading: str | None, *, plain: bool = False, moving: bool = False
) -> discord.ui.Item | None:
    """The banner called `name`, or the heading in words when the website doesn't have it.

    `plain` is for a panel that stays in a channel for months: it doesn't wear the lights of a holiday.
    `moving` puts the moving SpinBack logo there instead, when the website has it.
    """
    logo = banners.moving() if moving else None
    if logo:
        return picture(logo, "SpinBack, over a lake at sunset")
    url = banners.url(name, plain=plain)
    if url:
        return picture(url, banners.alt(name))
    return text(heading) if heading else None


def _and_more(title: str, more: str) -> str:
    """The title in bold, with a full stop when a new sentence follows."""
    ends = more.lstrip("*_")[:1].isupper() and title[-1:] not in ".!?"
    return f"**{title}**" + ("." if ends else "") + (f" {more}" if more else "")


def done(title: str, more: str = "") -> str:
    """The line on top after a press that worked."""
    return f"✅ {_and_more(title, more)}"


def problem(title: str, more: str = "") -> str:
    """The line on top when something didn't work: what, and what to do about it."""
    return f"⚠️ {_and_more(title, more)}"


# ---------------------------------------------------------------- the card


def flat(parts: Iterable[Any]) -> Iterable[discord.ui.Item]:
    """The blocks out of words, blocks and lists of those; what is None is left out."""
    for part in parts:
        if part is None:
            continue
        if isinstance(part, str):
            yield text(part)
        elif isinstance(part, discord.ui.Item):
            yield part
        else:
            yield from flat(part)


def _fit(parts: list[discord.ui.Item]) -> None:
    """Discord takes 4000 letters in one message: the longest blocks are shortened first."""
    texts = [t for part in parts for t in _texts(part)]
    over = sum(len(t.content) for t in texts) - MAX_TEXT
    for t in sorted(texts, key=lambda t: -len(t.content)):
        if over <= 0:
            return
        size = len(t.content)
        t.content = clip(t.content, max(1, size - over))
        over -= size - len(t.content)


def _texts(part: discord.ui.Item) -> list[discord.ui.TextDisplay]:
    if isinstance(part, discord.ui.TextDisplay):
        return [part]
    if isinstance(part, discord.ui.Section):
        return [child for child in part.children if isinstance(child, discord.ui.TextDisplay)]
    return []


_BRAND = re.compile(r"(-# )?\*{3}(<a?:\w+:\d+> )?Powered by SpinBack\*{3}")


def is_brand(words: str) -> bool:
    """Is this the line every card of the two SpinBack bots ends with, now or before it had the logo?"""
    return _BRAND.fullmatch(words.strip()) is not None


def _size(part: discord.ui.Item) -> int:
    return 1 + len(getattr(part, "children", ())) + (getattr(part, "accessory", None) is not None)


def _signed(parts: list[discord.ui.Item], logo: str) -> list[discord.ui.Item]:
    """The parts with the ending of every card: a line across it, the moving logo and "Powered by SpinBack"."""
    room = MAX_PARTS - 1 - sum(map(_size, parts))
    line = [divider()] if room >= 2 and parts and not isinstance(parts[-1], discord.ui.Separator) else []
    brand = [text(f"***{logo + ' ' if logo else ''}Powered by SpinBack***")] if room >= 1 else []
    return [*parts, *line, *brand]


_open: weakref.WeakSet[Card] = weakref.WeakSet()


class Card(discord.ui.LayoutView):
    """One message: Card("## Heading", "words", kit.row(kit.button("Save", save))).

    A part is words, a block from this file, a list of those, or None (skipped). `only` is the id of the one person who
    may use its buttons. `timeout` is how long the buttons work, in seconds; None is for ever. `logo` is another
    emoji for the last line than the bot's own moving logo.
    """

    guards: Sequence[Callable[[Any], None]] = ()
    """Asked at every press; one that raises Refused stops it."""

    def __init__(
        self,
        *parts: Any,
        colour: discord.Colour = BLUE,
        timeout: float | None = STAY,
        only: int | None = None,
        logo: str = "",
    ) -> None:
        super().__init__(timeout=timeout)
        self.only = only
        inside = _signed(list(flat(parts)), logo or emblem.current())
        _fit(inside)
        self.add_item(discord.ui.Container(*inside, accent_colour=colour))
        _open.add(self)

    def to_components(self) -> list[dict[str, Any]]:
        return icons.dress(super().to_components())

    def fingerprint(self) -> str:
        """Changes whenever anything on the card changes. For cards whose buttons have fixed ids."""
        return hashlib.sha256(json.dumps(self.to_components(), sort_keys=True).encode()).hexdigest()[:16]

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if self.only is not None and interaction.user.id != self.only:
            raise Refused(
                "Not your panel", "Someone else opened this one. Run the command for your own.", kind="info"
            )
        for guard in self.guards:
            guard(interaction)
        return True

    async def on_error(self, interaction: discord.Interaction, error: Exception, item: Any) -> None:
        name = getattr(item, "label", None) or getattr(item, "custom_id", item)
        await _failed(interaction, error, f"The button {name!r}")


class Refused(Exception):
    """Something can't be done: what, and what to do about it. Whoever asked gets to read it, wherever it is raised in
    a command, a button or a form."""

    def __init__(self, title: str, more: str = "", *extra: Any, kind: str = "error") -> None:
        super().__init__(title)
        self.title, self.more, self.extra, self.kind = title, more, extra, kind

    def card(self, *more: Any) -> Card:
        return notice(self.kind, self.title, self.more, *self.extra, *more)

    def line(self) -> str:
        """The same as one line, for on top of a panel."""
        emoji = "ℹ️" if self.kind == "info" else "⚠️"
        return f"{emoji} **{self.title}**" + (f" {self.more}" if self.more else "")


async def _failed(interaction: discord.Interaction, error: Exception, what: str) -> None:
    if isinstance(error, Refused):
        card = error.card()
    else:
        log.error("%s failed", what, exc_info=error)
        card = our_fault()
    try:
        await answer(interaction, card)
    except discord.DiscordException:
        log.debug("Could not say that something failed", exc_info=True)


# ---------------------------------------------------------------- forms


def _labelled(words: str, box: discord.ui.Item, about: str = "") -> discord.ui.Label:
    return discord.ui.Label(text=clip(words, 45), component=box, description=clip(about, 100) or None)


def field(
    label: str,
    hint: str = "",
    *,
    value: str | None = "",
    long: bool = False,
    least: int = 0,
    most: int = 0,
    needed: bool = True,
    about: str = "",
) -> discord.ui.Label:
    """A box to type in: the words above it, a grey example in it, and what is filled in already."""
    most = most or (1000 if long else 100)
    box = discord.ui.TextInput(
        style=discord.TextStyle.paragraph if long else discord.TextStyle.short,
        placeholder=clip(hint, 100) or None,
        default=str(value or "")[:most] or None,
        min_length=least or None,
        max_length=most,
        required=needed,
    )
    return _labelled(label, box, about)


def choice(
    label: str, options: Iterable[Option], *, hint: str = "", needed: bool = True, about: str = ""
) -> discord.ui.Label:
    """A menu in a form to pick one thing from."""
    lines = [o if isinstance(o, discord.SelectOption) else option(*o) for o in options][:25]
    return _labelled(
        label, discord.ui.Select(options=lines, placeholder=clip(hint, 150) or None, required=needed), about
    )


def pick(
    label: str, picker: discord.ui.ActionRow, *, needed: bool = True, about: str = ""
) -> discord.ui.Label:
    """A member, role or channel to pick in a form: pick("Channel", pick_channel("Where it goes"))."""
    box = picker.children[0]
    picker.remove_item(box)
    box.required = needed
    return _labelled(label, box, about)


def upload(label: str, *, most: int = 1, needed: bool = False, about: str = "") -> discord.ui.Label:
    """A place in a form for pictures, clips and other files."""
    box = discord.ui.FileUpload(required=needed, min_values=1 if needed else 0, max_values=most)
    return _labelled(label, box, about)


Sent = Callable[[discord.Interaction, dict[str, Any]], Awaitable[Any]]


class Form(discord.ui.Modal):
    """Up to five questions: Form("Staff note", save, words=field("Only staff can read this", long=True)).

    `sent(interaction, answers)` gets each answer by its name: the words typed, the value picked (None without one) or
    the list of files.
    """

    def __init__(self, title: str, sent: Sent | None, *, timeout: float = STAY, **boxes: discord.ui.Label):
        super().__init__(title=clip(title, 45), timeout=timeout)
        self.sent = sent
        self.boxes = boxes
        for box in boxes.values():
            self.add_item(box)

    def answers(self) -> dict[str, Any]:
        found: dict[str, Any] = {}
        for name, label in self.boxes.items():
            box = label.component
            if isinstance(box, discord.ui.TextInput):
                found[name] = str(box.value or "").strip()
            elif isinstance(box, discord.ui.Select):
                found[name] = box.values[0] if box.values else None
            else:
                found[name] = list(box.values)
        return found

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if self.sent is not None:
            await self.sent(interaction, self.answers())

    async def on_error(self, interaction: discord.Interaction, error: Exception) -> None:
        await _failed(interaction, error, f"The form {self.title!r}")


def is_open(custom_id: str) -> bool:
    """Whether a card that is still working has a button or menu with this id."""
    return any(
        getattr(item, "custom_id", None) == custom_id
        for card in list(_open)
        if not card.is_finished()
        for item in card.walk_children()
    )


def our_fault() -> Card:
    return notice("error", "That didn't work", "Something went wrong on our side. Try again in a minute.")


NOTICE = {"ok": "✅", "error": "❌", "warn": "⚠️", "info": "ℹ️"}


def notice(kind: str, title: str, body: str = "", *extra: Any) -> Card:
    """A small answer: what happened, one or two lines about it, and perhaps a button."""
    words = f"### {NOTICE[kind]} {title}" + (f"\n{body}" if body else "")
    return Card(words, *([divider(), *extra] if any(e is not None for e in extra) else []))


# ---------------------------------------------------------------- sending it


async def answer(interaction: Any, card: Card | str, *, private: bool = True, **more: Any) -> Any:
    """Answers a command or a press: as the first answer when there's none yet, and otherwise after it."""
    if isinstance(card, str):
        card = Card(card)
    more.setdefault("allowed_mentions", discord.AllowedMentions.none())
    if interaction.response.is_done():
        return await interaction.followup.send(view=card, ephemeral=private, **more)
    return await interaction.response.send_message(view=card, ephemeral=private, **more)


def _over(message: Any) -> dict[str, Any]:
    """What has to go when an old message, from before the cards, becomes one."""
    flags = getattr(message, "flags", None)
    if message is None or getattr(flags, "components_v2", False):
        return {}
    return {"content": None, "embeds": [], "attachments": []}


async def out_of_date(interaction: Any) -> None:
    """Answers a press on a button that nothing listens to any more, where Discord would say "interaction failed"."""
    if interaction.type is not discord.InteractionType.component:
        return
    pressed = (interaction.data or {}).get("custom_id", "")
    kept = getattr(getattr(interaction, "client", None), "persistent_views", ())
    always = (getattr(item, "custom_id", None) for view in kept for item in view.walk_children())
    if is_open(pressed) or pressed in always or interaction.response.is_done():
        return
    try:
        await answer(
            interaction, notice("info", "Out of date", "This button no longer works. Run the command again.")
        )
    except discord.DiscordException:
        log.debug("Could not say that a button is out of date", exc_info=True)


async def redraw(interaction: Any, card: Card, **more: Any) -> Any:
    """Shows this card in place of the one the pressed button is on."""
    more = {**_over(getattr(interaction, "message", None)), "view": card, **more}
    if interaction.response.is_done():
        return await interaction.edit_original_response(**more)
    return await interaction.response.edit_message(**more)


async def replace(message: Any, card: Card, **more: Any) -> Any:
    """Turns a posted message into this card, also one from before the cards."""
    return await message.edit(**{**_over(message), "view": card, **more})


class _Posted(discord.ui.LayoutView):
    """A card that is on Discord already, read back to change something small on it."""

    def to_components(self) -> list[dict[str, Any]]:
        return icons.dress(super().to_components())


async def take_buttons_off(message: Any, words: str = "") -> None:
    """The same message without the buttons under it, once they have done their job. `words` come in their place."""
    if message is None:
        return
    view = None
    if getattr(getattr(message, "flags", None), "components_v2", False):
        view = _Posted.from_message(message, timeout=None)
        for box in [part for part in view.children if isinstance(part, discord.ui.Container)]:
            parts = box.children
            box.clear_items()
            for part in parts:
                if not isinstance(part, discord.ui.ActionRow):
                    box.add_item(part)
                elif words:
                    box.add_item(text(words))
                    words = ""
        for item in view.walk_children():
            if isinstance(item, discord.ui.Button):  # one beside words: those need something beside them
                item.disabled = True
    try:
        await message.edit(view=view)
    except discord.DiscordException:
        log.debug("Could not take the buttons off message %s", getattr(message, "id", 0))


# ---------------------------------------------------------------- words


def plural(count: int, one: str, many: str | None = None) -> str:
    """'1 ticket', '2 tickets', '1,200 members'."""
    return f"{count:,} {one if count == 1 else many or one + 's'}"


def in_words(things: Sequence[str], last: str = "and") -> str:
    """'a', 'a and b', 'a, b and c'."""
    things = list(things)
    return (
        things[0] if len(things) == 1 else f"{', '.join(things[:-1])} {last} {things[-1]}" if things else ""
    )


def lasting(minutes: float) -> str:
    """A length of time: '45 minutes', '1 hour', '2 h 30 min', '3 days', '1 day 4 h'."""
    minutes = int(minutes)
    if minutes < 1:
        return "less than a minute"
    days, rest = divmod(minutes, 1440)
    hours, left = divmod(rest, 60)
    if days:
        return plural(days, "day") + (f" {hours} h" if hours else "")
    if hours:
        return f"{hours} h {left} min" if left else plural(hours, "hour")
    return plural(minutes, "minute")


def code(words: Any) -> str:
    """Words in a grey box, whatever is in them."""
    return "`" + str(words).replace("`", "ˋ") + "`"


def quote(words: Any) -> str:
    """Somebody's words with a line in front of them."""
    return "\n".join(f"> {line}" for line in str(words).splitlines())


def escape(words: Any) -> str:
    """Somebody's own words, so that a star or a line in a name doesn't change how it looks."""
    return discord.utils.escape_markdown(str(words))


def unescape(words: Any) -> str:
    """Words from a card as somebody wrote them: the other way round."""
    return re.sub(r"\\([^\w\s])", r"\1", str(words))


def bar(part: float, whole: float, size: int = 12) -> str:
    """A progress bar."""
    full = round(max(0.0, min(1.0, part / whole)) * size) if whole else 0
    return "▰" * full + "▱" * (size - full)


def when(moment: Any, style: str = "R") -> str:
    """A time in everyone's own time zone: 'R' is "2 hours ago", 'F' the whole date, 'd' a short one."""
    return discord.utils.format_dt(moment, style=style)
