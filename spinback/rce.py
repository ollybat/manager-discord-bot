"""Link to the SpinBack RCE bot: who is this Discord member in game?

Both bots run in the same Railway project. The RCE bot answers a private, read-only lookup
(`GET /internal/player`) with a member's linked gamer tag, platform, clan and whether they are on
the server now, plus their recent store orders, gems and VIP. The ticket AI uses it so players never
have to type their gamer tag or an order number, and staff see it on every new ticket.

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
class StoreOrder:
    id: str
    items: str
    total: float
    currency: str
    status: str
    paid_at: str | None
    delivered: bool

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> StoreOrder:
        try:
            total = float(data.get("total") or 0)
        except (TypeError, ValueError):
            total = 0.0
        return cls(
            id=str(data.get("id") or "")[:64],
            items=str(data.get("items") or "")[:200] or "items not listed",
            total=total,
            currency=str(data.get("currency") or "")[:8],
            status=str(data.get("status") or "")[:16],
            paid_at=(str(data["paidAt"])[:10] if data.get("paidAt") else None),
            delivered=bool(data.get("delivered")),
        )

    def money(self) -> str:
        symbol = {"GBP": "£", "USD": "$", "EUR": "€"}.get(self.currency.upper())
        return f"{symbol}{self.total:.2f}" if symbol else f"{self.total:.2f} {self.currency}".strip()

    def state(self) -> str:
        if self.status == "refunded":
            return "refunded"
        return "delivered" if self.delivered else "paid, not delivered yet"


@dataclass(frozen=True)
class StoreSummary:
    orders: tuple[StoreOrder, ...] = ()
    waiting_for_payment: int = 0
    gems: int = 0
    vip_active: bool = False
    vip_until: str | None = None

    @classmethod
    def from_json(cls, data: Any) -> StoreSummary | None:
        if not isinstance(data, dict):
            return None
        orders = data.get("orders") if isinstance(data.get("orders"), list) else []
        vip = data.get("vip") if isinstance(data.get("vip"), dict) else {}
        try:
            waiting = max(0, int(data.get("waitingForPayment") or 0))
            gems = max(0, int(data.get("gems") or 0))
        except (TypeError, ValueError):
            waiting, gems = 0, 0
        return cls(
            orders=tuple(StoreOrder.from_json(o) for o in orders[:5] if isinstance(o, dict)),
            waiting_for_payment=waiting,
            gems=gems,
            vip_active=bool(vip.get("active")),
            vip_until=(str(vip["until"])[:10] if vip.get("until") else None),
        )

    def vip_text(self) -> str:
        if not self.vip_active:
            return "no"
        if self.vip_until == "lifetime":
            return "yes, lifetime"
        return f"yes, until {self.vip_until}" if self.vip_until else "yes"

    def line(self) -> str:
        """Staff summary: last order, anything undelivered, unpaid checkouts, VIP and gems."""
        parts = []
        if self.orders:
            last = self.orders[0]
            parts.append(
                f"🛒 Last order {last.paid_at or ''} {last.items} ({last.money()}, {last.state()})".replace(
                    "  ", " "
                )
            )
            waiting = sum(1 for o in self.orders if o.status == "paid" and not o.delivered)
            if waiting:
                parts.append(f"📦 {waiting} paid order{'s' if waiting != 1 else ''} not delivered")
        else:
            parts.append("🛒 No store orders")
        if self.waiting_for_payment:
            parts.append(f"⏳ {self.waiting_for_payment} checkout(s) not paid yet")
        if self.vip_active:
            parts.append(f"⭐ VIP {self.vip_text().removeprefix('yes').strip(', ') or 'active'}")
        if self.gems:
            parts.append(f"💎 {self.gems:,} gems")
        return " · ".join(parts)

    def for_ai(self) -> str:
        lines = ["Store record (verified, from the store database):"]
        if self.orders:
            for order in self.orders:
                lines.append(
                    f"- Order {order.id}: {order.items}, {order.money()}, paid {order.paid_at or 'unknown date'}, "
                    f"{order.state()}"
                )
        else:
            lines.append("- No paid or refunded store orders on this Discord account.")
        if self.waiting_for_payment:
            lines.append(
                f"- {self.waiting_for_payment} checkout(s) in the last day that the payment provider has not "
                "confirmed yet."
            )
        lines.append(f"- VIP: {self.vip_text()}")
        lines.append(f"- Gem balance: {self.gems}")
        return "\n".join(lines)


@dataclass(frozen=True)
class PlayerProfile:
    linked: bool
    gamer_tag: str = ""
    platform: str | None = None
    clan_name: str | None = None
    clan_tag: str | None = None
    clan_rank: str | None = None
    online: bool | None = None
    store: StoreSummary | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> PlayerProfile:
        if not isinstance(data, dict):
            return cls(linked=False)
        store = StoreSummary.from_json(data.get("store"))
        if not data.get("linked"):
            return cls(linked=False, store=store)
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
            store=store,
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
        store = f"\n{self.store.for_ai()}" if self.store else ""
        if not self.linked:
            return (
                "The player has not linked a gamer tag with the RCE bot. Ask for their gamer tag if the issue "
                "needs it, and you may suggest they link their account in the server's link panel." + store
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
        return "\n".join(facts) + store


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
