"""Link to the SpinBack RCE bot: who is this Discord member in game?

Both bots run in the same Railway project. The RCE bot answers a private, read-only lookup
(`GET /internal/player`) with a member's linked gamer tag, platform, clan and whether they are on
the server now, plus their recent store orders, gems and VIP. The ticket AI uses it so players never
have to type their gamer tag or an order number, and staff see it on every new ticket. A second
lookup (`GET /internal/rules`) shares every rule set from /send rules and the website's Terms page,
so the AI answers rule, ban and refund questions in the server's own words.

Set RCE_API_URL (for example http://rust-console-discord-bot.railway.internal:8080) and RCE_API_KEY
(the same value as the RCE bot's PARTNER_API_KEY). Without both, lookups are simply skipped.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from dataclasses import dataclass
from datetime import date
from typing import Any

import aiohttp
from discord.utils import escape_markdown

log = logging.getLogger("spinback-rce")

TIMEOUT_SECONDS = 6.0
PATIENCE = 1.5
"""Seconds to wait before a form: Discord wants it within three."""
CACHE_SECONDS = 60.0
RULES_CACHE_SECONDS = 15 * 60.0
RULES_RETRY_SECONDS = 2 * 60.0  # after a failed rules lookup, try again sooner
RULE_SET_CHARS = 2500
RULES_TOTAL_CHARS = 7000
TERMS_CHARS = 3500
PLATFORM_NAMES = {"xbox": "Xbox", "playstation": "PlayStation"}


def day(stamp: str) -> str:
    """'2026-12-14' as '14 Dec 2026'."""
    try:
        found = date.fromisoformat(stamp)
    except ValueError:
        return stamp
    return f"{found.day} {found:%b %Y}"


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
        """For staff: the last order, anything not delivered or not paid, VIP and Gems."""
        parts = ["no orders"]
        if self.orders:
            last = self.orders[0]
            paid = f" on {day(last.paid_at)}" if last.paid_at else ""
            parts = [f"last order {last.items} for {last.money()}{paid}, {last.state()}"]
            waiting = sum(1 for o in self.orders if o.status == "paid" and not o.delivered)
            if waiting:
                parts.append(f"⚠️ {waiting} paid order{'s' if waiting != 1 else ''} not delivered")
        if self.waiting_for_payment:
            checkouts = "checkout" if self.waiting_for_payment == 1 else "checkouts"
            parts.append(f"{self.waiting_for_payment} {checkouts} not paid yet")
        if self.vip_active:
            until = f" until {day(self.vip_until)}" if self.vip_until else ""
            parts.append("VIP for life" if self.vip_until == "lifetime" else f"VIP{until}")
        if self.gems:
            parts.append(f"{self.gems:,} Gems")
        return ". ".join(parts) + "."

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
        """One line for staff: "**Kestrel** (Xbox), Leader of Alpha [ALP], 🟢 on the server now"."""
        if not self.linked:
            return "no gamer tag linked yet"
        parts = [
            f"**{escape_markdown(self.gamer_tag)}**" + (f" ({self.platform_name()})" if self.platform else "")
        ]
        if self.clan_name:
            parts.append(
                (f"{self.clan_rank} of " if self.clan_rank else "in ")
                + escape_markdown(self.clan_name)
                + (f" [{escape_markdown(self.clan_tag)}]" if self.clan_tag else "")
            )
        if self.online is not None:
            parts.append("🟢 on the server now" if self.online else "not on the server")
        return ", ".join(parts)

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


def format_rules(data: Any) -> str:
    """The RCE bot's rule sets and website terms, as the AI reads them. Empty when there is nothing."""
    if not isinstance(data, dict):
        return ""
    blocks: list[str] = []
    used = 0
    for rule_set in data.get("sets") or []:
        if not isinstance(rule_set, dict) or rule_set.get("builtin") == "server":
            continue  # the Server Rules are this bot's own Discord rules: the AI already has them
        head = " ".join(
            part for part in (str(rule_set.get("emoji") or ""), str(rule_set.get("name") or "Rules")) if part
        )
        title = str(rule_set.get("title") or "").strip()
        lines = [f"Rule set: {head}" + (f" ({title})" if title else "")]
        if rule_set.get("intro"):
            lines.append(str(rule_set["intro"]).strip())
        group = ""
        for section in rule_set.get("sections") or []:
            if not isinstance(section, dict):
                continue
            if section.get("group") and section["group"] != group:
                group = str(section["group"])
                lines.append(f"[{group}]")
            if section.get("title"):
                lines.append(f"{section['title']}:")
            if section.get("body"):
                lines.append(str(section["body"]).strip())
        if rule_set.get("outro"):
            lines.append(str(rule_set["outro"]).strip())
        block = "\n".join(lines)
        if len(block) > RULE_SET_CHARS:
            block = block[:RULE_SET_CHARS].rsplit("\n", 1)[0] + "\n(more rules in the rules channel)"
        if used + len(block) > RULES_TOTAL_CHARS:
            break
        blocks.append(block)
        used += len(block)
    terms = str(data.get("terms") or "").strip()
    if terms:
        if len(terms) > TERMS_CHARS:
            terms = terms[:TERMS_CHARS].rsplit("\n", 1)[0]
        blocks.append("Website terms (store, refunds, bans):\n" + terms)
    return "\n\n".join(blocks)


KNOWLEDGE_CHARS = 3500
KNOWLEDGE_ITEMS = 50


def _when(value: Any) -> str:
    """An ISO time from the RCE bot as "Thu 19 Dec 19:00 UTC", or "" when there is none."""
    if not value:
        return ""
    try:
        from datetime import datetime

        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return ""
    return f"{moment:%a %d %b %H:%M} UTC"


def format_knowledge(data: Any) -> str:
    """The store catalogue and clan events from the RCE bot, as the AI reads them."""
    if not isinstance(data, dict):
        return ""
    blocks: list[str] = []
    store = [item for item in data.get("store") or [] if isinstance(item, dict) and item.get("name")]
    if store:
        lines = []
        for item in store[:KNOWLEDGE_ITEMS]:
            price = item.get("price")
            money = f" £{float(price):.2f}" if isinstance(price, (int, float)) else ""
            billing = f" {item['billing']}" if item.get("billing") else ""
            about = f": {item['description']}" if item.get("description") else ""
            lines.append(f"- {item['name']} ({item.get('category') or 'Store'}){money}{billing}{about}")
        blocks.append(
            "Store (prices in GBP; players buy on the website store or with /viewstore on the RCE bot):\n"
            + "\n".join(lines)
        )
    events = [e for e in data.get("events") or [] if isinstance(e, dict) and e.get("name")]
    if events:
        lines = []
        for event in events[:KNOWLEDGE_ITEMS]:
            bits = [str(event.get("state") or "")]
            when = _when(event.get("nextAt"))
            if when:
                bits.append(f"next {when}")
            if event.get("format"):
                bits.append(str(event["format"]))
            if event.get("prize"):
                bits.append(f"prize: {event['prize']}")
            lines.append(f"- {event['name']}: " + ", ".join(b for b in bits if b))
        blocks.append("Clan events (players join on the website's Clan Events page):\n" + "\n".join(lines))
    text = "\n\n".join(blocks)
    return text if len(text) <= KNOWLEDGE_CHARS else text[:KNOWLEDGE_CHARS].rsplit("\n", 1)[0]


STATUS_CACHE_SECONDS = 60


def format_status(data: Any) -> str:
    """The game server's live state from the RCE bot, as one line for the AI."""
    if not isinstance(data, dict) or data.get("reachable") is None:
        return ""  # the RCE bot has no game server set up for this Discord server
    if not data.get("reachable"):
        return (
            "Game server: the RCE bot could not reach it just now, so it may be restarting, wiping or down. "
            "Staff can confirm."
        )
    players = data.get("playersOnline")
    count = (
        f", {int(players)} player{'s' if int(players) != 1 else ''} on" if isinstance(players, int) else ""
    )
    return f"Game server: online right now{count} (checked a moment ago)."


async def soon(rce: Any, guild_id: int, user_id: int) -> PlayerProfile | None:
    """The player when the game bot says so at once, to fill in a form. None when it is slow, away or not set up."""
    if rce is None or not rce.configured:
        return None
    try:
        return await asyncio.wait_for(rce.player(guild_id, user_id), PATIENCE)
    except TimeoutError:
        return None


class RceLink:
    """Asks the RCE bot about one member at a time, with a short cache."""

    def __init__(self, url: str | None = None, key: str | None = None) -> None:
        self.url = (url if url is not None else os.getenv("RCE_API_URL", "")).strip().rstrip("/")
        self.key = (key if key is not None else os.getenv("RCE_API_KEY", "")).strip()
        self._cache: dict[tuple[int, int], tuple[float, PlayerProfile | None]] = {}
        self._rules: dict[int, tuple[float, str, bool]] = {}  # guild -> (when, text, worked)
        self._status: dict[int, tuple[float, str]] = {}  # guild -> (when, line)
        self._knowledge: dict[int, tuple[float, str]] = {}  # guild -> (when, text)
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

    async def unlink(self, guild_id: int, user_id: int) -> dict[str, Any] | None:
        """Ask the RCE bot to unlink the member's gamer tag. Returns its answer, e.g. {"unlinked": true,
        "gamerTag": "..."} or {"unlinked": false, "reason": "not_linked"}, or None when it cannot be reached."""
        if not self.configured:
            return None
        try:
            if self._session is None or self._session.closed:
                self._session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=TIMEOUT_SECONDS))
            async with self._session.post(
                f"{self.url}/internal/unlink",
                params={"guild": str(guild_id), "user": str(user_id)},
                headers={"Authorization": f"Bearer {self.key}"},
            ) as response:
                if response.status != 200:
                    log.warning("RCE bot unlink answered %s", response.status)
                    return None
                data = await response.json()
        except (aiohttp.ClientError, TimeoutError, ValueError) as error:
            log.warning("Could not reach the RCE bot to unlink: %s", type(error).__name__)
            return None
        self._cache.pop((int(guild_id), int(user_id)), None)
        return data if isinstance(data, dict) else None

    def rules_text(self, guild_id: int) -> str:
        """The last rules fetched for this server (call ensure_rules first to keep it fresh)."""
        return self._rules.get(int(guild_id), (0.0, "", False))[1]

    async def ensure_rules(self, guild_id: int) -> str:
        """The server's rules and website terms from the RCE bot, re-read at most every 15 minutes."""
        if not self.configured:
            return ""
        guild_id = int(guild_id)
        cached = self._rules.get(guild_id)
        if cached:
            age = time.monotonic() - cached[0]
            if age < (RULES_CACHE_SECONDS if cached[2] else RULES_RETRY_SECONDS):
                return cached[1]
        text, worked = (cached[1] if cached else ""), False
        try:
            if self._session is None or self._session.closed:
                self._session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=TIMEOUT_SECONDS))
            async with self._session.get(
                f"{self.url}/internal/rules",
                params={"guild": str(guild_id)},
                headers={"Authorization": f"Bearer {self.key}"},
            ) as response:
                if response.status == 200:
                    text, worked = format_rules(await response.json()), True
                else:
                    # 404 means the RCE bot is older than this feature: keep quiet and retry later.
                    log.info("RCE bot rules lookup answered %s", response.status)
        except (aiohttp.ClientError, TimeoutError, ValueError) as error:
            log.warning("Could not reach the RCE bot for rules: %s", type(error).__name__)
        self._rules[guild_id] = (time.monotonic(), text, worked)
        return text

    def status_text(self, guild_id: int) -> str:
        """The last live server status fetched for this server (call ensure_status first)."""
        return self._status.get(int(guild_id), (0.0, ""))[1]

    async def ensure_status(self, guild_id: int) -> str:
        """Is the game server up, and how many are on? Re-read at most once a minute."""
        if not self.configured:
            return ""
        guild_id = int(guild_id)
        cached = self._status.get(guild_id)
        if cached and time.monotonic() - cached[0] < STATUS_CACHE_SECONDS:
            return cached[1]
        line = ""
        try:
            if self._session is None or self._session.closed:
                self._session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=TIMEOUT_SECONDS))
            async with self._session.get(
                f"{self.url}/internal/server",
                params={"guild": str(guild_id)},
                headers={"Authorization": f"Bearer {self.key}"},
            ) as response:
                if response.status == 200:
                    line = format_status(await response.json())
                else:
                    log.info("RCE bot server status answered %s", response.status)
        except (aiohttp.ClientError, TimeoutError, ValueError) as error:
            log.warning("Could not reach the RCE bot for server status: %s", type(error).__name__)
        self._status[guild_id] = (time.monotonic(), line)
        return line

    def knowledge_text(self, guild_id: int) -> str:
        """The last store and events fetched for this server (call ensure_knowledge first)."""
        return self._knowledge.get(int(guild_id), (0.0, ""))[1]

    async def ensure_knowledge(self, guild_id: int) -> str:
        """The store catalogue and clan events from the RCE bot, re-read at most every 15 minutes.
        An older RCE bot answers 404: the AI then simply has no store section."""
        if not self.configured:
            return ""
        guild_id = int(guild_id)
        cached = self._knowledge.get(guild_id)
        if cached and time.monotonic() - cached[0] < RULES_CACHE_SECONDS:
            return cached[1]
        text = cached[1] if cached else ""
        try:
            if self._session is None or self._session.closed:
                self._session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=TIMEOUT_SECONDS))
            async with self._session.get(
                f"{self.url}/internal/knowledge",
                params={"guild": str(guild_id)},
                headers={"Authorization": f"Bearer {self.key}"},
            ) as response:
                if response.status == 200:
                    text = format_knowledge(await response.json())
                else:
                    log.info("RCE bot knowledge lookup answered %s", response.status)
        except (aiohttp.ClientError, TimeoutError, ValueError) as error:
            log.warning("Could not reach the RCE bot for store and events: %s", type(error).__name__)
        self._knowledge[guild_id] = (time.monotonic(), text)
        return text

    async def close(self) -> None:
        if self._session is not None and not self._session.closed:
            await self._session.close()
