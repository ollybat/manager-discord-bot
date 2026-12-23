"""The rules: a panel with a button for every set, the set it opens in private, and the staff page behind /rules.

A server starts with the texts that come with the bot (spinback/brand/identity.py) and can write its own. The AI helper
reads the same texts.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable
from typing import Any

from spinback.brand import emblem
from spinback.brand.identity import (
    RULES_DEFAULTS,
    RULES_EMBLEM_NAMES,
    RULES_EMOJI_NAMES,
    RULES_FOOTER,
    RULES_INTRO,
    RULES_SECTIONS,
    RULES_UPDATES,
    STORE_LINKS,
    WEBSITE_URL,
)
from spinback.brand.theme import SKY
from spinback.community import posted
from spinback.core.utils import rules_custom_id, server_emoji, utcnow
from spinback.staff.stats import parse_time
from spinback.ui import kit
from spinback.ui.kit import Refused
from spinback.ui.panel import Panel

log = logging.getLogger(__name__)

SECTION_APP_EMOJIS = {"discord": "spinback_discord"}
"""Rule sets with one of the bot's own emojis (spinback/brand/emblem.py) as their icon."""
MAX_RULE_CHARS = 4000
MIN_RULE_CHARS = 20
PAGE_CHARS = 3600
"""How much of a set fits on one card, which holds 4,000 letters in all."""

Turn = Callable[[str, int], Any]
"""Gives what a button does that opens this set at this page."""


def section_of(name: str) -> tuple[str, str, str, str]:
    """One set of rules: key, name, usual icon and the line about it. An unknown one is the Discord set."""
    return next((entry for entry in RULES_SECTIONS if entry[0] == name), RULES_SECTIONS[0])


_DECORATED_CHANNEL = re.compile(r"[^\s┃│︱・|]+[┃│︱・|]\S*\w")
"""A channel name as servers decorate them: "🎫┃ticket-support"."""


def link_channels(text: str, guild: Any) -> str:
    """Decorated channel names in the rules as links members can press, for every channel that exists."""
    channels = {channel.name: channel.id for channel in getattr(guild, "text_channels", None) or ()}
    return _DECORATED_CHANNEL.sub(
        lambda found: f"<#{channels[found[0]]}>" if found[0] in channels else found[0], text or ""
    )


def pages(text: str, room: int = PAGE_CHARS) -> list[str]:
    """The text in pieces that fit on a card, broken between two rules where that's possible."""
    found = [""]

    def add(piece: str, glue: str) -> bool:
        if found[-1] and len(found[-1]) + len(glue) + len(piece) <= room:
            found[-1] += glue + piece
        elif len(piece) <= room:
            found.append(piece)
        else:
            return False
        return True

    for rule in text.strip().split("\n\n"):
        if add(rule, "\n\n"):
            continue
        for number, line in enumerate(rule.split("\n")):
            if not add(line, "\n" if number else "\n\n"):
                found += [line[start : start + room] for start in range(0, len(line), room)]
    return [page for page in found if page] or [""]


# ---------------------------------------------------------------- what is kept


class RulesService:
    """The text of every set of rules, and the icons on the panel."""

    def __init__(self, database: Any) -> None:
        self.database = database

    def text(self, guild_id: int, section: str) -> str:
        return self.text_with_meta(guild_id, section)[0]

    def text_with_meta(self, guild_id: int, section: str) -> tuple[str, str | None]:
        """The text and when staff changed it last; None for the text that comes with the bot."""
        key = section_of(section)[0]
        row = self.database.rule_row(guild_id, key) if guild_id else None
        return (str(row["body"]), str(row["updated_at"])) if row else (RULES_DEFAULTS.get(key, ""), None)

    def write(self, guild_id: int, section: str, body: str | None, actor_id: int) -> str | None:
        """Changes a set; None brings back the text that comes with the bot. Gives back what the server had before (None
        for the bot's text), for Undo. The old text is kept in the audit log too."""
        key = section_of(section)[0]
        old = self.database.rule_text(guild_id, key)
        if body is None:
            self.database.forget_rule_text(guild_id, key)
        else:
            self.database.set_rule_text(guild_id, key, body[:MAX_RULE_CHARS], actor_id, utcnow().isoformat())
        before = json.dumps({"section": key, "old": old or RULES_DEFAULTS.get(key, "")})
        self.database.audit(guild_id, None, actor_id, "rules_changed", before)
        return old

    def apply_updates(self, guild_id: int) -> list[str]:
        """Switch one server to newly written built-in rules, once each. Returns the sections replaced."""
        replaced = [
            section
            for update, section in RULES_UPDATES
            if self.database.replace_rule_text_once(guild_id, section, update)
        ]
        if replaced:
            log.info(
                "New rules in guild %s: %s (the old text is in the audit log)", guild_id, ", ".join(replaced)
            )
        return replaced

    def icons(self, guild: Any = None) -> dict[str, str]:
        """The icons on the panel: what staff picked, then the server's own emoji, then the bot's."""
        own = self.database.rules_emojis(guild.id) if guild is not None else {}
        found = {
            key: own.get(key)
            or server_emoji(guild, RULES_EMOJI_NAMES.get(key, ()))
            or emblem.current(SECTION_APP_EMOJIS.get(key, ""))
            or usual
            for key, _name, usual, _about in RULES_SECTIONS
        }
        found["emblem"] = own.get("emblem") or server_emoji(guild, RULES_EMBLEM_NAMES) or emblem.current()
        return found


# ---------------------------------------------------------------- what players see


def panel(service: RulesService, guild: Any = None) -> kit.Card:
    """The panel for everyone. Without a server it is the one that listens for presses after a restart."""
    icons = service.icons(guild)

    def opens(section: str) -> Any:
        async def pressed(interaction: Any) -> None:
            if interaction.guild is None:
                raise Refused("Only on the server", "The rules open on the server itself.")
            await RuleBook(service, interaction.guild, section).show(interaction)

        return pressed

    return kit.Card(
        kit.banner("rules", "## 📜 SpinBack rules", plain=True),
        RULES_INTRO,
        kit.divider(),
        [
            kit.setting(f"{name} {icons[key]}", about, kit.button(name, opens(key), id=rules_custom_id(key)))
            for key, name, _usual, about in RULES_SECTIONS
        ],
        kit.divider(),
        # The small SpinBack mark sits inside the last line as an emoji, not as a big picture beside it.
        f"***{icons['emblem']} {RULES_FOOTER}***".replace("*** ", "***", 1),
        colour=SKY,
        timeout=None,
        signed=False,
    )


def reading(service: RulesService, guild: Any, section: str, number: int, turn: Turn) -> list[Any]:
    """One page of one set. `turn` makes the buttons to the next page and to the other sets."""
    key = section_of(section)[0]
    body, changed = service.text_with_meta(guild.id, key)
    found = pages(link_channels(body, guild))
    number = max(0, min(number, len(found) - 1))
    when = parse_time(changed)
    return [
        found[number],
        kit.divider(),
        [
            kit.row(
                kit.button("Previous", turn(key, number - 1), off=number == 0, emoji="◀️"),
                kit.button("Next", turn(key, number + 1), off=number == len(found) - 1, emoji="▶️"),
            ),
            f"-# Page {number + 1} of {len(found)}",
        ]
        if len(found) > 1
        else None,
        kit.row(*(kit.link(name, WEBSITE_URL + path, icon) for name, icon, path in STORE_LINKS))
        if key == "store"
        else None,
        f"-# Changed {kit.when(when)}" if when else None,
    ]


def tabs(section: str, turn: Turn) -> list[kit.Button]:
    """A button for every set; the open one is blue."""
    return [
        kit.button(name, turn(key, 0), style="blue" if key == section else "grey")
        for key, name, _usual, _about in RULES_SECTIONS
    ]


def heading(section: str) -> str:
    _key, name, usual, _about = section_of(section)
    return f"## {usual} {name} rules"


class RuleBook(Panel):
    """What a press on the panel opens: one set, with the others a press away."""

    def __init__(self, service: RulesService, guild: Any, section: str) -> None:
        self.service, self.guild, self.section, self.number = service, guild, section, 0
        super().__init__()

    def _turn(self, section: str, number: int) -> Any:
        async def pressed(interaction: Any) -> None:
            self.section, self.number = section, number
            await self.show(interaction)

        return pressed

    def home(self) -> kit.Card:
        return self.card(
            heading(self.section),
            reading(self.service, self.guild, self.section, self.number, self._turn),
            kit.row(*tabs(self.section, self._turn)),
            colour=SKY,
        )


# ---------------------------------------------------------------- the staff side


def adopt(database: Any) -> None:
    """Panels from before the bot kept all of them in one place (community/posted.py)."""
    with database.connect() as db:
        db.execute(
            "INSERT OR IGNORE INTO community_panels(guild_id, panel, channel_id, message_id) "
            "SELECT guild_id, 'rules', rules_channel, rules_message FROM guild_config "
            "WHERE rules_channel IS NOT NULL AND rules_message IS NOT NULL"
        )


_EMOJI = re.compile(r"<a?:\w{2,32}:\d{15,21}>|[^\w\s<>]{1,12}")


def _icon(typed: str) -> str:
    typed = typed.strip()
    if typed and not _EMOJI.fullmatch(typed):
        raise Refused(
            f"{kit.code(kit.clip(typed, 40))} isn't an emoji",
            "Type `\\` and then the emoji in any channel, send it, and copy what comes out: `<:name:123>`.",
        )
    return typed


class RulesPages(posted.PostedPages):
    """/rules: where the panel is, and every set with its text."""

    def __init__(self, bot: Any, guild: Any) -> None:
        self.bot, self.guild = bot, guild
        self.section, self.number = RULES_SECTIONS[0][0], 0
        self.before: tuple[str, str | None] | None = None  # the set changed last, and what it said
        super().__init__()

    def drawn(self, _name: str) -> kit.Card:
        return panel(self.bot.rules, self.guild)

    def home(self) -> kit.Card:
        return self.card(
            "## 📜 The rules panel",
            "It has a button for every set of rules. Whoever presses one reads it in private.",
            kit.divider(),
            self.where_it_is("rules"),
            kit.divider(),
            [
                kit.setting(name, self._about(key), kit.button("Open", self._turn(key, 0)))
                for key, name, _usual, _about in RULES_SECTIONS
            ],
            kit.divider(),
            kit.row(
                kit.button("Icons", self.ask(self._icon_form), emoji="🎨"),
                self.down_button("rules", self.home),
            ),
        )

    def _about(self, section: str) -> str:
        body, changed = self.bot.rules.text_with_meta(self.guild.id, section)
        rules = len(re.findall(r"^\W*\d+[.)]", body, re.M))
        when = parse_time(changed)
        return f"{kit.plural(rules, 'rule') if rules else 'Your own text'}, " + (
            f"changed {kit.when(when)}" if when else "the text that came with the bot"
        )

    def _turn(self, section: str, number: int) -> Any:
        async def pressed(interaction: Any) -> None:
            self.section, self.number = section, number
            await self.show(interaction, self.look)

        return pressed

    def look(self) -> kit.Card:
        """One set as players read it, and the buttons to change it."""
        service, key = self.bot.rules, self.section
        own = service.text_with_meta(self.guild.id, key)[1] is not None
        return self.card(
            heading(key),
            reading(service, self.guild, key, self.number, self._turn),
            kit.row(
                kit.button("Edit", self.ask(self._text_form), style="blue", emoji="✏️"),
                kit.button("Undo", self.do(self._undo), emoji="↩️")
                if self.before and self.before[0] == key
                else None,
                kit.button(
                    "Use the bot's text",
                    self.sure(
                        "Use the text that came with the bot?",
                        "Your own text goes. You can still press **Undo** right after.",
                        "Use the bot's text",
                        self._usual,
                    ),
                )
                if own
                else None,
                self.back_button(),
            ),
        )

    def _text_form(self) -> kit.Form:
        name = section_of(self.section)[1]

        async def save(interaction: Any, given: dict[str, Any]) -> str:
            text = given["text"].strip()
            if len(text) < MIN_RULE_CHARS:
                raise Refused("That's too short", f"Write at least {MIN_RULE_CHARS} letters.")
            self._write(interaction, text)
            return kit.done("Saved", "Players read the new text from now on.")

        return kit.Form(
            f"{name} rules",
            self.do(save),
            timeout=1800,
            text=kit.field(
                "The rules",
                "**1. Respect others**",
                value=self.bot.rules.text(self.guild.id, self.section),
                long=True,
                most=MAX_RULE_CHARS,
                about="**two stars** make a heading, a line that starts with - is a point.",
            ),
        )

    def _write(self, interaction: Any, text: str | None) -> None:
        old = self.bot.rules.write(self.guild.id, self.section, text, interaction.user.id)
        self.before, self.number = (self.section, old), 0

    async def _usual(self, interaction: Any) -> str:
        self._write(interaction, None)
        return kit.done("Changed back", "This is the text that came with the bot.")

    async def _undo(self, interaction: Any) -> str:
        section, text = self.before or (self.section, None)
        self.bot.rules.write(self.guild.id, section, text, interaction.user.id)
        self.before = None
        return kit.done("Undone")

    def _icon_form(self) -> kit.Form:
        own = self.bot.database.rules_emojis(self.guild.id)
        names = {key: name for key, name, _usual, _about in RULES_SECTIONS} | {"emblem": "Small logo"}

        async def save(_interaction: Any, given: dict[str, Any]) -> str:
            self.bot.database.set_rules_emojis(
                self.guild.id, **{key: _icon(typed) for key, typed in given.items()}
            )
            self.fresh("rules")
            return kit.done("Saved", "The posted panel follows in a moment.")

        return kit.Form(
            "Icons on the rules panel",
            self.do(save, self.home),
            **{
                key: kit.field(
                    name,
                    "An emoji, for example <:name:1234567890>",
                    value=own.get(key, ""),
                    needed=False,
                    most=120,
                    about="Leave it empty for the usual one.",
                )
                for key, name in names.items()
            },
        )
