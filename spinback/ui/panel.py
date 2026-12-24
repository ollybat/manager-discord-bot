"""A private panel with pages: every press changes the same message.

A page is a method that gives back a card (built with `self.card`). Its buttons say what they do:

    self.go(self.settings)                  opens another page
    self.opens(Rules)                       opens another panel in the same message, with a way back to this one
    self.do(self.save)                      runs `save(interaction, …)`, then shows the page again with what it said
    self.ask(self.form)                     opens a form
    self.sure("Sure?", "…", "Delete", work) asks first, then runs `work`
"""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Awaitable, Callable, Sequence
from typing import Any

import discord

from spinback.brand.theme import BLUE
from spinback.ui import kit
from spinback.ui.kit import Card, Refused

PATIENCE = 1.5
"""Seconds a page or a press may take before Discord is told to wait. It gives up after three."""

Page = Callable[[], Card | Awaitable[Card]]
Work = Callable[..., Awaitable[str | None]]
Press = Callable[..., Awaitable[None]]


class Panel:
    """Starts on `home`. Show it with `await panel.show(interaction)`, as the answer to a command or a press."""

    number = 0
    """The page of a long list, counted from 0."""

    def __init__(self) -> None:
        self.page: Page = self.home
        self.flash = ""
        self.shown = False
        self.outer: Panel | None = None
        self.guards: Sequence[Callable[[Any], None]] = ()
        self._pictures = False

    outer: Panel | None
    """The panel this one was opened from; its home page gets a way back to it."""
    guards: Sequence[Callable[[Any], None]]
    """What the command that opened it asks of people (commands/access.py). Asked again at every press."""

    def home(self) -> Card | Awaitable[Card]:
        raise NotImplementedError

    def card(
        self,
        heading: str,
        *parts: Any,
        colour: discord.Colour = BLUE,
        banner: str | None = None,
        moving: bool = False,
        files: Sequence[discord.File] = (),
    ) -> Card:
        """A page: its heading (or the banner that stands for it), what the last press did, and the rest. `files` are
        pictures the page shows by "attachment://name"."""
        said, self.flash = self.flash, ""
        if self.outer is not None and self.page == self.home:
            parts = _with_last(parts, self.way_out())
        picture = kit.banner(banner, None, moving=moving) if banner else None
        if picture is not None:
            card = Card(picture, said or None, *parts, colour=colour)
        else:
            card = Card(f"{heading}\n{said}" if said else heading, *parts, colour=colour)
        card.files = list(files)
        return card

    async def show(self, interaction: Any, page: Page | None = None) -> None:
        """Shows this page, or the present one again. The first time it is a private message of its own."""
        self.page = page or self.page
        if not self.shown:
            self.guards = tuple(getattr(interaction, "extras", {}).get("guards", self.guards))
        try:
            card = self.page()
            card = await self._in_time(interaction, card) if inspect.isawaitable(card) else card
        except Refused as no:
            card = no.card(kit.row(self.way_out()) if self.page == self.home else self.back())
        await self._draw_card(interaction, card)

    async def _in_time(self, interaction: Any, work: Awaitable[Any]) -> Any:
        """Waits for something slow, such as an answer from the game bot, without Discord giving up on the press."""
        task = asyncio.ensure_future(work)
        done, _ = await asyncio.wait({task}, timeout=PATIENCE)
        if not done and not interaction.response.is_done():
            await interaction.response.defer(**({} if self.shown else {"ephemeral": True, "thinking": True}))
        return await task

    async def _draw_card(self, interaction: Any, card: Card) -> None:
        card.guards = self.guards
        files = getattr(card, "files", [])
        if self.shown:
            await kit.redraw(interaction, card, **({"attachments": files} if files or self._pictures else {}))
        else:
            self.shown = True
            await kit.answer(interaction, card, **({"files": files} if files else {}))
        self._pictures = bool(files)

    # ---------------------------------------------------------------- what a button does

    def go(self, page: Page) -> Press:
        async def pressed(interaction: Any, *_values: Any) -> None:
            await self.show(interaction, page)

        return pressed

    def opens(self, build: Callable[[], Panel], page: str = "home") -> Press:
        """Opens another panel in place of this one, on the page with this name."""

        async def pressed(interaction: Any, *_values: Any) -> None:
            inner = build()
            inner.outer, inner.guards = self, self.guards
            inner.shown, inner._pictures = self.shown, self._pictures
            await inner.show(interaction, getattr(inner, page))

        return pressed

    def do(self, work: Work, then: Page | None = None, *, busy: str = "") -> Press:
        """`work` gets the interaction and, from a menu or a form, what was picked or typed. It gives back the line to
        put on the page (kit.done) or raises kit.Refused. `busy` is shown at once when it takes longer than a moment."""

        async def pressed(interaction: Any, *values: Any) -> None:
            if busy:
                await self._draw_card(interaction, Card(f"⏳ {busy}", signed=False))
            page = then
            try:
                self.flash = await self._in_time(interaction, work(interaction, *values)) or ""
            except Refused as no:
                self.flash = no.line()
                page = None
            await self.show(interaction, page)

        return pressed

    def ask(self, build: Callable[[], discord.ui.Modal]) -> Press:
        async def pressed(interaction: Any, *_values: Any) -> None:
            await interaction.response.send_modal(build())

        return pressed

    def sure(self, question: str, words: str, label: str, work: Work, then: Page | None = None) -> Press:
        """For what can't be undone."""

        async def pressed(interaction: Any, *_values: Any) -> None:
            before = self.page

            def page() -> Card:
                return self.card(
                    f"### {question}",
                    words,
                    kit.row(
                        kit.button(label, self.do(work, then or before), style="red"),
                        kit.button("Back", self.go(before), emoji="↩️"),
                    ),
                )

            await self.show(interaction, page)

        return pressed

    # ---------------------------------------------------------------- lists

    def tabs(self, field: str, **labels: str) -> discord.ui.ActionRow:
        """Buttons that switch what a page shows: `self.<field>` becomes the pressed one's name. The present one is
        blue."""

        def tab(name: str, label: str) -> kit.Button:
            async def pressed(interaction: Any) -> None:
                setattr(self, field, name)
                self.number = 0
                await self.show(interaction)

            return kit.button(label, pressed, style="blue" if getattr(self, field) == name else "grey")

        return kit.row(*(tab(name, label) for name, label in labels.items()))

    def paged(self, things: Sequence[Any], size: int) -> tuple[Sequence[Any], list[Any]]:
        """What of a long list is on the present page, and the buttons to turn it; none when everything fits."""
        pages = max(1, -(-len(things) // size))
        self.number = max(0, min(self.number, pages - 1))
        if pages == 1:
            return things, []

        def turn(label: str, step: int, off: bool) -> kit.Button:
            async def pressed(interaction: Any) -> None:
                self.number += step
                await self.show(interaction)

            return kit.button(label, pressed, off=off, emoji="◀️" if step < 0 else "▶️")

        return things[self.number * size : (self.number + 1) * size], [
            kit.row(turn("Previous", -1, self.number == 0), turn("Next", 1, self.number == pages - 1)),
            f"-# Page {self.number + 1} of {pages}",
        ]

    # ---------------------------------------------------------------- the way back

    def back(self, page: Page | None = None) -> discord.ui.ActionRow:
        return kit.row(self.back_button(page))

    def way_out(self) -> kit.Button | None:
        """Back to the panel this one was opened from; nothing when it was opened on its own. `card` puts it on the
        home page by itself."""
        if self.outer is None:
            return None

        async def pressed(interaction: Any) -> None:
            self.outer._pictures = self._pictures
            await self.outer.show(interaction)

        return kit.button("Back", pressed, emoji="↩️")

    def back_button(self, page: Page | None = None) -> kit.Button:
        return kit.button("Back", self.go(page or self.home), emoji="↩️")


def _with_last(parts: Sequence[Any], button: kit.Button) -> list[Any]:
    """The parts of a page with one more button at the end of its last row, or on a row of its own."""
    parts = list(kit.flat(parts))
    row = parts[-1] if parts else None
    buttons = isinstance(row, discord.ui.ActionRow) and isinstance(row.children[0], discord.ui.Button)
    if buttons and len(row.children) < 5:
        row.add_item(button)
        return parts
    return [*parts, kit.row(button)]
