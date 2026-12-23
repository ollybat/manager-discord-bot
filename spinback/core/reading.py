"""Reads what a message says, whatever it is made of: its own words, embeds, and the text on a card.

The AI helper reads tickets and info channels through this, and so does the transcript.
"""

from __future__ import annotations

from typing import Any

from spinback.brand import icons
from spinback.ui.kit import BRAND_LINE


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
