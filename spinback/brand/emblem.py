"""The small SpinBack logo that sits next to "Powered by SpinBack", as one of the bot's own emojis.

Discord shows a picture inside panel text only as an emoji, so the animated SpinBack mark
(emblem.gif, 96x96) is uploaded once as an application emoji. It belongs to the bot rather than
a server, so it shows in every server without needing an emoji slot or Manage Expressions.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

EMOJI_NAME = "spinback_emblem"
EMBLEM_PATH = Path(__file__).with_name("emblem.gif")

_current = ""


def current() -> str:
    """The emblem emoji as message text (like <a:spinback_emblem:123>), or "" before it is ready."""
    return _current


def set_current(value: str) -> None:
    global _current
    _current = value or ""


async def ensure(client: Any) -> str:
    """Find the bot's emblem emoji, uploading it the first time. Never raises: "" means no emblem."""
    try:
        for emoji in await client.fetch_application_emojis():
            if emoji.name == EMOJI_NAME:
                set_current(str(emoji))
                return _current
        emoji = await client.create_application_emoji(name=EMOJI_NAME, image=EMBLEM_PATH.read_bytes())
        log.info("Uploaded the SpinBack emblem emoji")
        set_current(str(emoji))
    except Exception:  # Discord being down or slow must never stop the bot starting.
        log.warning("Could not set up the SpinBack emblem emoji", exc_info=True)
    return _current
