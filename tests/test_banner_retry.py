"""The ticket bot often starts while the website is restarting too: it asks for the banners again soon."""

import asyncio
from datetime import datetime, timezone

import pytest

from spinback.brand import banners
from spinback.client import SpinBackBot


class Bot:
    banner_loop = SpinBackBot.banner_loop


@pytest.mark.parametrize(("answered", "minutes"), [(False, 1), (True, 60)])
def test_the_next_try_is_soon_until_the_website_answers(monkeypatch, answered, minutes):
    async def refresh():
        return answered

    monkeypatch.setattr(banners, "refresh", refresh)

    async def wait_after_one_round():
        loop = Bot().banner_loop
        loop.start()
        await asyncio.sleep(0.05)
        wait = loop.next_iteration - datetime.now(timezone.utc)
        loop.cancel()
        return wait.total_seconds()

    assert asyncio.run(wait_after_one_round()) == pytest.approx(minutes * 60, abs=5)
