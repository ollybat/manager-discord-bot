"""The player hub: one private panel with somebody's tickets, their account, the game server and the rules.

/hub opens its first page, /mytickets and /status go straight to theirs. Everything on it is only about the player who
asked.
"""

from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import Any

from spinback.brand.identity import RULES_SECTIONS, WEBSITE_URL
from spinback.community import account, rules, suggestions
from spinback.core import rce
from spinback.core.rce import GameServer, PlayerProfile
from spinback.core.utils import utcnow
from spinback.staff import reports
from spinback.staff.stats import parse_time
from spinback.tickets import cards, panel, rating
from spinback.ui import kit
from spinback.ui.kit import Refused
from spinback.ui.panel import Panel

OPEN = ("open", "close_requested")
CLOSED_SHOWN = 3
RATE_DAYS = 7
"""For how long a closed ticket can be rated from here, the same as from the message about it."""


def players_on(server: GameServer) -> str:
    """'37 of 100 players', as far as the game bot knows."""
    if server.players is None:
        return "players can join"
    if server.slots:
        return f"{server.players} of {server.slots} players"
    return kit.plural(server.players, "player")


def status_parts(server: GameServer) -> list[Any]:
    """The game server as it is now: up or not, how full, the next wipe and how to join."""
    wipe = server.next_wipe
    return [
        "\n".join(
            [
                f"🟢 **Online:** {players_on(server)}"
                if server.up
                else "🔴 **No answer.** It may be restarting or wiping. Look again in a few minutes.",
                *([f"**Queue:** {kit.plural(server.queued, 'player')}"] if server.queued else []),
                *([f"**Next wipe:** {kit.when(wipe, 'F')}, {kit.when(wipe)}"] if wipe else []),
            ]
        ),
        [
            kit.divider(),
            "**How to join**\nIn Rust, open the **Community** server list and search for:\n"
            f"```\n{server.name}\n```",
        ]
        if server.name
        else None,
    ]


class PlayerHub(Panel):
    """Everything a player can look up about themselves."""

    def __init__(self, bot: Any, guild: Any, member: Any) -> None:
        self.bot, self.guild, self.member = bot, guild, member
        self.section, self.number = RULES_SECTIONS[0][0], 0  # the rules they're reading
        self.rated = ""  # the ticket they're rating
        super().__init__()

    @property
    def _asks_the_game(self) -> bool:
        link = getattr(self.bot, "rce", None)
        return link is not None and bool(link.configured)

    # ---------------------------------------------------------------- the first page

    async def home(self) -> kit.Card:
        profile, server = await asyncio.gather(
            rce.soon(self.bot.rce, self.guild.id, self.member.id),
            rce.server_soon(self.bot.rce, self.guild.id),
        )
        rows = [("🎫 Tickets", self._tickets_now(), "Open", self.tickets)]
        if self._asks_the_game:
            rows += [
                ("🎮 Account", _account_now(profile), "Open", self.account),
                ("🖥️ Game server", _server_now(server), "Open", self.status),
            ]
        *names, last = (name for _key, name, _icon, _about in RULES_SECTIONS)
        rows.append(("📜 Rules", f"{', '.join(names)} and {last}", "Read", self.rules))

        async def suggest(interaction: Any) -> None:
            await suggestions.start(interaction, self.bot)

        async def report(interaction: Any) -> None:
            await reports.start(interaction, self.bot)

        ideas = suggestions.channel_of(self.bot, self.guild)
        return self.card(
            "## 🧭 Player hub",
            kit.section(
                f"## {kit.escape(self.member.display_name)}\nEverything of yours in one place. Only you can see this.",
                self.member.display_avatar.url,
            ),
            kit.divider(),
            [kit.setting(name, now, kit.button(label, self.go(page))) for name, now, label, page in rows],
            kit.setting("💡 Suggestions", f"Vote on ideas in <#{ideas.id}>", kit.button("Suggest", suggest))
            if ideas
            else None,
            kit.setting(
                "🚨 Reports", "Somebody broke the rules? Only staff read it.", kit.button("Report", report)
            )
            if reports.channel_of(self.bot, self.guild)
            else None,
            kit.divider(),
            kit.row(
                kit.link("Website", WEBSITE_URL, "🌐"),
                kit.link("Store", f"{WEBSITE_URL}/store", "🛒"),
                kit.link("Leaderboards", f"{WEBSITE_URL}/leaderboard", "🏆"),
            ),
            banner="hub",
            moving=True,
        )

    def _tickets(self) -> tuple[list[tuple[Any, Any]], list[Any]]:
        """The open ones with their channel, and the ones closed last."""
        rows = self.bot.database.owner_tickets(self.guild.id, self.member.id, 10)
        here = [(row, self.guild.get_channel(row["channel_id"])) for row in rows if row["status"] in OPEN]
        closed = [row for row in rows if row["status"] not in OPEN]
        return [(row, channel) for row, channel in here if channel is not None], closed[:CLOSED_SHOWN]

    def _tickets_now(self) -> str:
        there, _closed = self._tickets()
        if not there:
            return "Nothing is open. Need a hand? Open one here."
        holder = there[0][0]["claimed_by"]
        return f"{len(there)} open" + (f", <@{holder}> is helping you" if holder else "")

    # ---------------------------------------------------------------- tickets

    def _state(self, row: Any) -> str:
        service = self.bot.tickets
        if row["claimed_by"]:
            return f"<@{row['claimed_by']}> is helping you."
        since = service.waiting_since(row)
        if since is None:
            return "The AI helper is on it. Write there if you want a person."
        place = service.queue_position(row)
        line = f" You're number {place[0]} in line." if place and place[0] > 1 else ""
        return f"Waiting for staff since {kit.when(since)}.{line}"

    def _stars(self, row: Any) -> int:
        given = self.bot.database.feedback_for(row["ticket_id"])
        return int(given["score"]) if given else 0

    def _closed(self, row: Any) -> Any:
        closed, stars = parse_time(row["closed_at"]), self._stars(row)
        words = f"**{cards.heading(row['issue'])}**, closed {kit.when(closed) if closed else 'earlier'}"
        words += f"\n{kit.escape(kit.clip(row['close_reason'], 120))}" if row["close_reason"] else ""
        if stars:
            return kit.text(f"{words}\nYou gave it {'⭐' * stars}")
        if closed is None or closed < utcnow() - timedelta(days=RATE_DAYS):
            return kit.text(words)

        async def rate(interaction: Any) -> None:
            self.rated = row["ticket_id"]
            await self.show(interaction, self.rate)

        return kit.section(words, kit.button("Rate it", rate, emoji="⭐"))

    def tickets(self) -> kit.Card:
        there, closed = self._tickets()

        async def picked(interaction: Any, values: list[str]) -> None:
            await panel.start(interaction, self.bot.tickets, values[0])

        return self.card(
            "## 🎫 Your tickets",
            [
                kit.section(
                    f"**{cards.heading(row['issue'])}**\n{self._state(row)}",
                    kit.link("Go to it", channel.jump_url),
                )
                for row, channel in there
            ]
            or [
                "Nothing is open. Need a hand? Pick what it's about and fill in the short form.",
                kit.menu(
                    "What's it about?",
                    [(name, key, about, emoji) for key, emoji, name, about in cards.TOPICS],
                    picked,
                ),
            ],
            [kit.divider(), "### Closed lately", *(self._closed(row) for row in closed)] if closed else None,
            kit.divider(),
            self.back(),
        )

    def rate(self) -> kit.Card:
        return self.card(
            "## ⭐ How did we do?",
            "Press a star: 1 is poor, 5 is great. Staff can see your rating.",
            kit.row(*rating.stars(self.bot.database, self.rated)),
            self.back(self.tickets),
        )

    # ---------------------------------------------------------------- the other pages

    async def account(self) -> kit.Card:
        profile = await account.look_up(self.bot, self.guild, self.member)
        parts = account.account_parts(self.bot, self.guild, self.member, profile)
        return self.card("## 🎮 Your account", *parts, kit.divider(), self.back(), banner="account")

    async def status(self) -> kit.Card:
        if not self._asks_the_game:
            raise Refused("Not here yet", "This server isn't connected to the game bot.", kind="info")
        server = await self.bot.rce.server(self.guild.id)
        if server is None:
            raise Refused("The game bot doesn't answer", "Try again in a minute.")
        return self.card(
            f"## 🖥️ {kit.escape(server.name) or 'The game server'}",
            status_parts(server),
            kit.divider(),
            kit.row(kit.button("Look again", self.go(self.status), emoji="🔄"), self.back_button()),
        )

    def _turn(self, section: str, number: int) -> Any:
        async def pressed(interaction: Any) -> None:
            self.section, self.number = section, number
            await self.show(interaction, self.rules)

        return pressed

    def rules(self) -> kit.Card:
        return self.card(
            rules.heading(self.section),
            rules.reading(self.bot.rules, self.guild, self.section, self.number, self._turn),
            kit.row(*rules.tabs(self.section, self._turn), self.back_button()),
        )


def _account_now(profile: PlayerProfile | None) -> str:
    if profile is None:
        return "Your gamer tag, clan, Gems, VIP and orders"
    if not profile.linked:
        return "No gamer tag linked yet"
    platform = f" ({profile.platform_name()})" if profile.platform else ""
    clan = (
        f", {profile.clan_rank or 'Member'} of {kit.escape(profile.clan_name)}" if profile.clan_name else ""
    )
    return f"{kit.escape(profile.gamer_tag)}{platform}{clan}"


def _server_now(server: GameServer | None) -> str:
    if server is None:
        return "Is it up, and how many are on"
    return f"🟢 {players_on(server)} on" if server.up else "🔴 It doesn't answer right now"
