"""Link to the SpinBack RCE bot: who is this Discord member in game?

Both bots run in the same Railway project. The RCE bot answers a private, read-only lookup
(`GET /internal/player`) with a member's linked gamer tag, platform, clan and whether they are on
the server now. The ticket AI uses it so players never have to type their gamer tag, and staff see
it on every new ticket.

Set RCE_API_URL (for example http://rust-console-discord-bot.railway.internal:8080) and RCE_API_KEY
(the same value as the RCE bot's PARTNER_API_KEY). Without both, lookups are simply skipped.
"""

from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass
from typing import Any

import aiohttp

log = logging.getLogger("spinback-rce")

TIMEOUT_SECONDS = 6.0
CACHE_SECONDS = 60.0
PLATFORM_NAMES = {"xbox": "Xbox", "playstation": "PlayStation"}


@dataclass(frozen=True)
class PlayerProfile:
    linked: bool
    gamer_tag: str = ""
    platform: str | None = None
    clan_name: str | None = None
    clan_tag: str | None = None
    clan_rank: str | None = None
    online: bool | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> PlayerProfile:
        if not isinstance(data, dict) or not data.get("linked"):
            return cls(linked=False)
        clan = data.get("clan") if isinstance(data.get("clan"), dict) else {}
        online = data.get("online")
        return cls(
            linked=True,
            gamer_tag=str(data.get("gamerTag") or "")[:64],
            platform=(str(data["platform"]) if data.get("platform") else None),
            clan_name=(str(clan["name"])[:64] if clan.get("name") else None),
            clan_tag=(str(clan["tag"])[:16] if clan.get("tag") else None),
            clan_rank=(str(clan["rank"])[:32] if clan.get("rank") else None),
            online=online if isinstance(online, bool) else None,
        )

    def platform_name(self) -> str | None:
        return PLATFORM_NAMES.get(self.platform or "", self.platform)

    def line(self) -> str:
        """One line for staff: '🎮 Olly Raider (Xbox) · ⚔️ Alpha [ALP] Leader · 🟢 online now'."""
        if not self.linked:
            return "🎮 Not linked with the RCE bot yet"
        parts = [f"🎮 **{self.gamer_tag}**" + (f" ({self.platform_name()})" if self.platform else "")]
        if self.clan_name:
            parts.append(
                f"⚔️ {self.clan_name}"
                + (f" [{self.clan_tag}]" if self.clan_tag else "")
                + (f" {self.clan_rank}" if self.clan_rank else "")
            )
        if self.online is True:
            parts.append("🟢 online now")
        elif self.online is False:
            parts.append("⚫ offline")
        return " · ".join(parts)

    def for_ai(self) -> str:
        """What the ticket AI is told, as plain facts it can rely on."""
        if not self.linked:
            return (
                "The player has not linked a gamer tag with the RCE bot. Ask for their gamer tag if the issue "
                "needs it, and you may suggest they link their account in the server's link panel."
            )
        facts = [f"Linked gamer tag: {self.gamer_tag} (verified link; do not ask for it again)"]
        if self.platform:
            facts.append(f"Platform: {self.platform_name()}")
        if self.clan_name:
            facts.append(
                f"Clan: {self.clan_name}"
                + (f" [{self.clan_tag}]" if self.clan_tag else "")
                + (f", rank {self.clan_rank}" if self.clan_rank else "")
            )
        else:
            facts.append("Clan: not in a clan on the RCE bot")
        if self.online is not None:
            facts.append("On the server right now: " + ("yes" if self.online else "no"))
        return "\n".join(facts)


class RceLink:
    """Asks the RCE bot about one member at a time, with a short cache."""

    def __init__(self, url: str | None = None, key: str | None = None) -> None:
        self.url = (url if url is not None else os.getenv("RCE_API_URL", "")).strip().rstrip("/")
        self.key = (key if key is not None else os.getenv("RCE_API_KEY", "")).strip()
        self._cache: dict[tuple[int, int], tuple[float, PlayerProfile | None]] = {}
        self._session: aiohttp.ClientSession | None = None

    @property
    def configured(self) -> bool:
        return bool(self.url and self.key)

    async def _fetch(self, guild_id: int, user_id: int) -> PlayerProfile | None:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=TIMEOUT_SECONDS))
        async with self._session.get(
            f"{self.url}/internal/player",
            params={"guild": str(guild_id), "user": str(user_id)},
            headers={"Authorization": f"Bearer {self.key}"},
        ) as response:
            if response.status != 200:
                log.warning("RCE bot lookup answered %s", response.status)
                return None
            return PlayerProfile.from_json(await response.json())

    async def player(self, guild_id: int, user_id: int) -> PlayerProfile | None:
        """The member's in-game profile, or None when the RCE bot is not set up or cannot be reached."""
        if not self.configured:
            return None
        key = (int(guild_id), int(user_id))
        cached = self._cache.get(key)
        if cached and time.monotonic() - cached[0] < CACHE_SECONDS:
            return cached[1]
        try:
            profile = await self._fetch(*key)
        except (aiohttp.ClientError, TimeoutError, ValueError) as error:
            log.warning("Could not reach the RCE bot: %s", type(error).__name__)
            profile = None
        self._cache[key] = (time.monotonic(), profile)
        return profile

    async def close(self) -> None:
        if self._session is not None and not self._session.closed:
            await self._session.close()
