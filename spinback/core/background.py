"""Work that goes on after somebody got their answer, such as a private message or renaming a channel."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Coroutine
from typing import Any

import discord

log = logging.getLogger(__name__)

_running: set[asyncio.Task] = set()  # Python forgets a task that nobody holds on to


def later(work: Coroutine[Any, Any, Any], what: str = "") -> asyncio.Task | None:
    """Runs this in the background. `what` names it in the log when it goes wrong."""

    async def run() -> None:
        try:
            await work
        except discord.DiscordException as error:
            log.info("Discord refused %s: %s", what or getattr(work, "__qualname__", "something"), error)
        except Exception:
            log.exception("%s failed", what or getattr(work, "__qualname__", "Work in the background"))

    try:
        task = asyncio.get_running_loop().create_task(run())
    except RuntimeError:  # the bot isn't running, as in a script
        work.close()
        return None
    _running.add(task)
    task.add_done_callback(_running.discard)
    return task


async def settled() -> None:
    """Waits until everything in the background is done, also what that starts."""
    while _running:
        await asyncio.gather(*_running)
