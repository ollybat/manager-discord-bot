"""Helpers for tests that read the bot's cards: every word on one, its buttons, and pressing them."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import discord
from discord.components import _component_factory
from discord.ui.select import BaseSelect

from spinback.ui import kit


def _payload(sent: Any) -> list[dict]:
    """The components of a card, or of the keyword arguments a message was sent with."""
    view = sent.get("view") if isinstance(sent, dict) else sent
    return view.to_components() if view is not None else []


def walk(sent: Any) -> list[dict]:
    """Every component on a card, the ones inside others too."""
    found: list[dict] = []

    def visit(part: dict) -> None:
        found.append(part)
        for child in part.get("components") or []:
            visit(child)
        for key in ("accessory", "component"):
            if part.get(key):
                visit(part[key])

    for part in _payload(sent):
        visit(part)
    return found


def words(sent: Any) -> str:
    """All the text on a card, one block under the other (banners give their description)."""
    out = []
    if isinstance(sent, dict) and sent.get("content"):
        out.append(str(sent["content"]))
    for part in walk(sent):
        if part["type"] == 10:
            out.append(part["content"])
        if part["type"] == 12:
            out += [f"[{item.get('description') or 'picture'}]" for item in part["items"]]
    return "\n".join(out)


def items(card: discord.ui.LayoutView, kind: type = discord.ui.Button) -> list[Any]:
    return [item for item in card.walk_children() if isinstance(item, kind)]


def labels(card: discord.ui.LayoutView) -> list[str]:
    """The words on every button, from top to bottom."""
    return [str(item.label) for item in items(card)]


def button(card: discord.ui.LayoutView, label: str, number: int | None = None) -> discord.ui.Button:
    """The one button with these words on it, or the `number`th of several, counted from the top."""
    found = [item for item in items(card) if item.label == label]
    if number is not None:
        return found[number]
    assert len(found) == 1, f"{len(found)} buttons say {label!r}; there are {labels(card)}"
    return found[0]


def menu(card: discord.ui.LayoutView, number: int = 0) -> Any:
    """A select menu on the card, counted from the top."""
    return items(card, BaseSelect)[number]


async def run(owner: Any, item: Any, interaction: Any, work: Any) -> Any:
    """What a press or a sent form does. What it refuses goes to the card's or form's `on_error`, as in discord.py;
    anything else that goes wrong fails the test."""
    try:
        if await owner.interaction_check(interaction):
            await work(interaction)
    except kit.Refused as no:
        await (owner.on_error(interaction, no, item) if item else owner.on_error(interaction, no))
    return interaction


async def press(card: discord.ui.LayoutView, label: str, interaction: Any, number: int | None = None) -> Any:
    """Press a button the way Discord does: first the card's own check, then the button."""
    item = button(card, label, number)
    if item.disabled:
        return interaction
    return await run(card, item, interaction, item.callback)


async def pick(card: discord.ui.LayoutView, values: list[Any], interaction: Any, number: int = 0) -> Any:
    """Pick something in a select menu."""
    item = menu(card, number)
    item._values = values
    return await run(card, item, interaction, item.callback)


def fields(form: discord.ui.Modal) -> dict[str, Any]:
    """What a form asks: the words above each box, and the box."""
    return {
        label.text: label.component for label in form.walk_children() if isinstance(label, discord.ui.Label)
    }


async def submit(form: discord.ui.Modal, answers: dict[str, Any], interaction: Any) -> Any:
    """Fill in a form by the words above its boxes and send it."""
    boxes = fields(form)
    for name, answer in answers.items():
        box = boxes[name]
        if isinstance(box, discord.ui.TextInput):
            box._value = answer
        else:
            box._values = answer if isinstance(answer, list) else [answer]
    for box in boxes.values():  # what Discord sends for a box nobody touched
        if isinstance(box, discord.ui.TextInput) and box._value is None:
            box._value = box.default or ""
    return await run(form, None, interaction, form.on_submit)


def posted(card: discord.ui.LayoutView | None = None, **more: Any) -> SimpleNamespace:
    """The card as the message Discord hands back, with every edit made to it in `.edits`."""
    message = SimpleNamespace(
        **{
            "id": 900,
            "content": "",
            "embeds": [],
            "attachments": [],
            "components": [_component_factory(part) for part in card.to_components()] if card else [],
            "flags": SimpleNamespace(components_v2=card is not None),
            "edits": [],
            **more,
        }
    )

    async def edit(**changes: Any) -> SimpleNamespace:
        message.edits.append(changes)
        return message

    message.edit = more.get("edit", edit)
    return message


class Response:
    """What a command or button answered with: `sent`, `edits`, `modal`, and whether it deferred."""

    def __init__(self) -> None:
        self.sent: list[dict] = []
        self.edits: list[dict] = []
        self.modal: Any = None
        self.deferred: dict | None = None

    def is_done(self) -> bool:
        return bool(self.sent or self.edits or self.modal or self.deferred is not None)

    async def send_message(self, content: Any = None, **more: Any) -> None:
        assert not self.is_done(), "answered twice"
        self.sent.append({**({"content": content} if content is not None else {}), **more})

    async def edit_message(self, **more: Any) -> None:
        assert not self.is_done(), "answered twice"
        self.edits.append(more)

    async def send_modal(self, modal: Any) -> None:
        assert not self.is_done(), "a form can't follow another answer"
        self.modal = modal

    async def defer(self, **more: Any) -> None:
        assert not self.is_done(), "answered twice"
        self.deferred = more


class Press:
    """Someone pressing a button, or using a command (`type`): keeps everything the bot answers."""

    def __init__(self, user: Any = None, guild: Any = None, channel: Any = None, client: Any = None, **more):
        self.user = user or SimpleNamespace(id=1, mention="<@1>", display_name="Kestrel", roles=[])
        self.guild, self.channel, self.client = guild, channel, client
        self.guild_id = getattr(guild, "id", None)
        self.message = more.pop("message", None)
        self.type = more.pop("type", discord.InteractionType.component)
        self.response = Response()
        self.followups: list[dict] = []
        self.followup = SimpleNamespace(send=self._follow)
        for key, value in more.items():
            setattr(self, key, value)

    async def _follow(self, content: Any = None, **more: Any) -> Any:
        self.followups.append({**({"content": content} if content is not None else {}), **more})
        return SimpleNamespace(id=len(self.followups))

    async def edit_original_response(self, **more: Any) -> Any:
        self.response.edits.append(more)
        return SimpleNamespace(id=1)

    async def original_response(self) -> Any:
        return SimpleNamespace(id=1)

    @property
    def answers(self) -> list[dict]:
        """Everything they got to see, in order."""
        return [*self.response.sent, *self.response.edits, *self.followups]

    @property
    def card(self) -> Any:
        """The card they see now."""
        return self.answers[-1]["view"]

    def words(self) -> str:
        return "\n".join(words(answer) for answer in self.answers)
