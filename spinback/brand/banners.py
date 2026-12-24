"""The banners on top of the bot's cards.

They are drawn by the SpinBack RCE bot and served by its website, which also dresses them up for a holiday. The website
says which ones there are (GET /api/banners); until it has answered, and whenever it can't be reached, cards show their
heading in words.
"""

from __future__ import annotations

import logging
import re
from typing import Any

import aiohttp

from spinback.brand.identity import WEBSITE_URL

log = logging.getLogger(__name__)

NAME = re.compile(r"[a-z0-9-]{1,40}")
MOVING = re.compile(r"/[a-z0-9-]{1,40}\.gif")
_found: dict[str, Any] = {}


def use(found: Any) -> bool:
    """Takes the website's list: {"set": 1, "look": "christmas", "names": {"tickets": "Support: …"},
    "moving": "/spinback-1.gif"}."""
    _found.clear()
    if not isinstance(found, dict):
        return False
    number, names, look = found.get("set"), found.get("names"), found.get("look")
    if not isinstance(number, int) or not isinstance(names, dict):
        return False
    moving = found.get("moving")
    _found.update(
        moving=moving if isinstance(moving, str) and MOVING.fullmatch(moving) else None,
        set=number,
        look=look if isinstance(look, str) and NAME.fullmatch(look) else None,
        names={n: str(alt) for n, alt in names.items() if isinstance(n, str) and NAME.fullmatch(n)},
    )
    return bool(_found["names"])


def url(name: str, *, plain: bool = False) -> str | None:
    """Where a banner is, or None when there's no such one. `plain`: without the look of a holiday."""
    if name not in _found.get("names", {}):
        return None
    look = "" if plain or not _found["look"] else _found["look"] + "/"
    return f"{WEBSITE_URL}/banners/{_found['set']}/{look}{name}.jpg"


def moving() -> str | None:
    """The SpinBack name over a lake at sunset, as a GIF. For the few cards that are about SpinBack itself."""
    path = _found.get("moving")
    return f"{WEBSITE_URL}{path}" if path else None


def alt(name: str) -> str:
    """What is on it, for people who can't see it."""
    return _found.get("names", {}).get(name, "")


async def refresh(session: aiohttp.ClientSession | None = None) -> bool:
    """Asks the website again. When it doesn't answer, what we knew stays as it was."""
    own = session is None
    session = session or aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=8))
    try:
        async with session.get(f"{WEBSITE_URL}/api/banners") as answer:
            if answer.status != 200:
                log.info(
                    "No banners from the website (HTTP %s): cards show their headings in words", answer.status
                )
                return False
            return use(await answer.json())
    except (aiohttp.ClientError, TimeoutError, ValueError) as error:
        log.info("No banners from the website (%s): cards show their headings in words", type(error).__name__)
        return False
    finally:
        if own:
            await session.close()
