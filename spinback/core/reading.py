"""Reads what a message says, whatever it is made of: its own words, embeds, and the text on a card.

The AI helper reads tickets and info channels through this, and so does the transcript.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

import discord

from spinback.brand import icons
from spinback.ui.kit import BRAND_LINE, unescape


def embed_words(box: Any) -> str:
    """An embed's title, description and fields."""
    parts = [getattr(box, "title", None) or "", getattr(box, "description", None) or ""]
    parts += [
        f"{getattr(f, 'name', '')}: {getattr(f, 'value', '')}" for f in getattr(box, "fields", None) or []
    ]
    return "\n".join(part for part in parts if part).strip()


def card_words(message: Any) -> str:
    """The text on a card, one block per line, without "Powered by SpinBack"."""
    out: list[str] = []

    def visit(part: Any) -> None:
        words = getattr(part, "content", None)
        if isinstance(words, str) and words.strip() and words.strip() != BRAND_LINE:
            out.append(words.strip())
        for key in ("children", "components"):
            for child in getattr(part, key, None) or []:
                visit(child)

    for part in getattr(message, "components", None) or []:
        visit(part)
    return "\n".join(out)


def said(message: Any) -> str:
    """Everything a message says, with ordinary emoji in place of the bots' own icons."""
    parts = [str(getattr(message, "content", None) or "").strip()]
    parts += [embed_words(box) for box in getattr(message, "embeds", None) or []]
    parts.append(card_words(message))
    return icons.plain("\n".join(part for part in parts if part))


def staff_words(message: Any) -> tuple[str, str] | None:
    """Who and what, for an answer staff sent with a button: the bot posts those under their name, beside their
    picture (`staff_answer` in tickets/cards.py). None for every other message."""
    for box in getattr(message, "components", None) or []:
        first = next(iter(getattr(box, "children", None) or []), None)
        beside = getattr(first, "accessory", None)
        if getattr(beside, "type", None) is not discord.ComponentType.thumbnail:
            continue
        words = "\n".join(str(getattr(part, "content", "")) for part in first.children)
        name, _, rest = words.partition("\n")
        if rest and (bold := re.fullmatch(r"\*\*(.+)\*\*", name)):
            return unescape(bold[1]), icons.plain(rest)
    return None


@dataclass(frozen=True)
class Upload:
    """A file on a card. Discord doesn't say there how big it is."""

    filename: str
    url: str
    content_type: str = ""
    size: int = 1


def uploads(message: Any) -> list[Any]:
    """The files on a message, also the ones shown on a card. A picture from a website, like a banner, isn't one."""
    found = list(getattr(message, "attachments", None) or [])
    names = {getattr(one, "filename", "") for one in found}

    def visit(part: Any) -> None:
        for item in [part, *(getattr(part, "items", None) or [])]:
            media = getattr(item, "media", None)
            url = str(getattr(media, "url", "") or "")
            name = url.split("?")[0].rsplit("/", 1)[-1]
            if "/attachments/" in url and name not in names:
                names.add(name)
                found.append(Upload(name, url, str(getattr(media, "content_type", "") or "")))
        for child in getattr(part, "children", None) or []:
            visit(child)

    for part in getattr(message, "components", None) or []:
        visit(part)
    return found
