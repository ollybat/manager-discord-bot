"""The bot's own small pictures for panel text, uploaded once as application emojis.

Discord shows a picture inside panel text only as an emoji. These belong to the bot rather than a
server, so they show in every server without needing an emoji slot or Manage Expressions:
  - spinback_emblem: the animated SpinBack mark (emblem.gif, 96x96) before "Powered by SpinBack" at the end of every card.
  - spinback_discord: the Discord logo (discord_icon.png, 128x128) on the rules panel's Discord line.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

HERE = Path(__file__).parent
EMOJI_NAME = "spinback_emblem"
EMBLEM_PATH = HERE / "emblem.gif"
EMOJIS: dict[str, Path] = {
    EMOJI_NAME: EMBLEM_PATH,
    "spinback_discord": HERE / "discord_icon.png",
}
"""Application emoji name → the picture it is uploaded from."""

_current: dict[str, str] = {}


def current(name: str = EMOJI_NAME) -> str:
    """One of the bot's emojis as message text (like <a:spinback_emblem:123>), or "" before it is ready."""
    return _current.get(name, "")


def set_current(value: str, name: str = EMOJI_NAME) -> None:
    if value:
        _current[name] = value
    else:
        _current.pop(name, None)


async def ensure(client: Any) -> str:
    """Find the bot's emojis, uploading any that are missing. Never raises; returns the emblem ("" if none)."""
    try:
        existing = {emoji.name: emoji for emoji in await client.fetch_application_emojis()}
    except Exception:  # Discord being down or slow must never stop the bot starting.
        log.warning("Could not read the bot's emojis", exc_info=True)
        return current()
    for name, path in EMOJIS.items():
        try:
            emoji = existing.get(name)
            if emoji is None:
                emoji = await client.create_application_emoji(name=name, image=path.read_bytes())
                log.info("Uploaded the %s emoji", name)
            set_current(str(emoji), name)
        except Exception:
            log.warning("Could not set up the %s emoji", name, exc_info=True)
    return current()
