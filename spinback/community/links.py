"""The three panels that show players the way: our links, Gems and the store.

Everything on them is filled in from the website. Staff can change or hide each link, add a line of their own and pick
the channel (/panel). The panels that are posted follow every change.
"""

from __future__ import annotations

import re
from typing import Any, NamedTuple
from urllib.parse import urlsplit

import discord

from spinback.brand.identity import WEBSITE_URL
from spinback.community import posted
from spinback.community.account import account_button
from spinback.ui import kit
from spinback.ui.kit import Refused


class Link(NamedTuple):
    name: str
    words: str
    button: str
    emoji: str
    page: str | None
    """Where it is on the website; None when the website doesn't know."""


LINKS = {
    "discord": Link("Discord", "Bring your friends along.", "Join", "💬", None),
    "website": Link("Website", "Your stats, your clan and everything you bought.", "Open", "🌐", ""),
    "store": Link("Store", "VIP, ranks and packs for the game.", "Open", "🛒", "/store"),
    "leaderboards": Link("Leaderboards", "Who is on top this wipe.", "Open", "🏆", "/leaderboard"),
    "clans": Link("Clans", "Every clan on the server.", "Open", "🛡️", "/clans"),
    "events": Link("Clan events", "KOTH, Nuketown, Maze and Shipment.", "Open", "⚔️", "/clan-events"),
    "map": Link("Server map", "Live, with every event on it.", "Open", "🗺️", "/map"),
}
GEMS = {"link": Link("The Gems page", "", "Open the Gems page", "💎", "/gems")}
STORE = {
    "store": Link("The store", "", "Open the store", "🛒", "/store"),
    "terms": Link("Terms", "", "Terms", "📜", "/terms"),
    "privacy": Link("Privacy", "", "Privacy", "🔒", "/privacy"),
}
MADE_OF = {"links": LINKS, "gems": GEMS, "store": STORE}


def home_page(link: Link) -> str:
    """Where a link goes when staff haven't changed it."""
    return "" if link.page is None else WEBSITE_URL + link.page


def goes_to(settings: dict[str, Any], links: dict[str, Link], key: str) -> str:
    """The address of a link; nothing when staff hid it."""
    return str(settings.get(key, home_page(links[key])) or "")


def address(typed: str) -> str:
    """A web address as somebody types it, with https in front. Nothing stays nothing."""
    typed = typed.strip()
    if not typed:
        return ""
    if not re.match(r"[a-z][a-z0-9+.-]*:", typed, re.IGNORECASE):
        typed = f"https://{typed}"
    parts = urlsplit(typed)
    if parts.scheme not in ("http", "https") or not re.fullmatch(r"[^\s.]+(\.[^\s.]+)+", parts.netloc):
        raise Refused("That isn't a web address", "It looks like `https://example.com/page`.")
    return typed[:512]


def _own_words(settings: dict[str, Any]) -> str | None:
    note = str(settings.get("note") or "")
    return kit.quote(note) if note else None


# ---------------------------------------------------------------- what players see


def links_card(settings: dict[str, Any]) -> kit.Card:
    rows = []
    for key, link in LINKS.items():
        url = goes_to(settings, LINKS, key)
        if url:
            rows.append(kit.section(f"**{link.name}**\n{link.words}", kit.link(link.button, url, link.emoji)))
    return kit.Card(
        kit.banner("links", "## 🔗 Our links", plain=True),
        "Everything SpinBack in one place." if rows else "Staff haven't added any links yet.",
        _own_words(settings),
        kit.divider(),
        rows,
        timeout=None,
    )


def gems_card(settings: dict[str, Any], account: bool = False) -> kit.Card:
    """`account`: whether the bot can look up somebody's Gems."""
    url = goes_to(settings, GEMS, "link")
    return kit.Card(
        kit.banner("gems", "## 💎 Gems", plain=True),
        "Gems are SpinBack's own money. You buy them on the website and spend them on things for the game.",
        _own_words(settings),
        kit.divider(),
        "**Get Gems**\n"
        "- Pick a pack and pay by card, Apple Pay or Google Pay.\n"
        "- They're on your account as soon as you've paid.",
        "**Spend them**\n"
        "- **Gem Store:** weapons, ammo and more, given to you in game straight away.\n"
        "- **Prize Spin:** swap Gems for spins on Lucky Dip and Clan Crate. The page shows the chance of every "
        "prize.\n"
        "- **Gem games:** Blackjack, Plinko, Crash and more.",
        kit.divider(),
        "-# Buying something for the game? Be online, with room in your inventory. If it can't be given to you, your "
        "Gems come back by themselves.",
        kit.row(
            account_button("My Gems") if account else None,
            kit.link(GEMS["link"].button, url, "💎") if url else None,
        ),
        timeout=None,
    )


def store_card(settings: dict[str, Any], account: bool = False) -> kit.Card:
    urls = {key: goes_to(settings, STORE, key) for key in STORE}
    return kit.Card(
        kit.banner("store", "## 🛒 Store", plain=True),
        "Support the server and get a head start.",
        _own_words(settings),
        kit.divider(),
        "**VIP and Queue Skip**\nSkip the wait and get your perks in game.",
        "**Ranks and packs**\nFor you or your whole clan. They go to your Inventory on the website: claim them when "
        "you're online.",
        "**Gems and spins**\nOn your account as soon as you've paid.",
        kit.divider(),
        "-# Something didn't arrive, or you were charged twice? Open a ticket within 14 days and we fix it or give you "
        "your money back." + (" By buying you agree to our terms." if urls["terms"] else ""),
        kit.row(
            kit.link(STORE["store"].button, urls["store"], "🛒") if urls["store"] else None,
            account_button("My orders") if account else None,
            *(
                kit.link(STORE[key].button, urls[key], STORE[key].emoji)
                for key in ("terms", "privacy")
                if urls[key]
            ),
        ),
        timeout=None,
    )


def card(bot: Any, guild: Any, name: str) -> kit.Card:
    """One of the three as it is now on this server."""
    settings = posted.get(bot.database, guild.id, name).settings
    if name == "links":
        return links_card(settings)
    return {"gems": gems_card, "store": store_card}[name](settings, account=bot.rce.configured)


# ---------------------------------------------------------------- the staff side


class LinkPanels(posted.PostedPages):
    """/panel: the three panels, each with its links, its own line and its channel."""

    def __init__(self, bot: Any, guild: Any) -> None:
        self.bot, self.guild = bot, guild
        super().__init__()

    def drawn(self, name: str) -> kit.Card:
        return card(self.bot, self.guild, name)

    def home(self) -> kit.Card:
        rows = []
        for name, title, page in (
            ("links", "Our links", self.our_links),
            ("gems", "Gems", self.gems),
            ("store", "Store", self.store),
        ):
            now = self.kept(name)
            where = f"In <#{now.channel_id}>" if now.up else "Not posted yet"
            rows.append(kit.setting(title, where, kit.button("Open", self.go(page))))
        return self.card(
            "## 📌 Panels for players",
            "They're filled in already. Pick a channel for each and they go up.",
            kit.divider(),
            rows,
        )

    def our_links(self) -> kit.Card:
        settings = self.kept("links").settings
        invite = goes_to(settings, LINKS, "discord")
        return self._page(
            "links",
            "## 🔗 The links panel",
            "The website's pages are on it already. A link you leave empty doesn't show.",
            self.our_links,
            None if invite else kit.button("Make an invite", self.do(self._invite), style="blue", emoji="💬"),
        )

    def gems(self) -> kit.Card:
        return self._page(
            "gems",
            "## 💎 The Gems panel",
            "It tells players what Gems are, how to get them and what they're for.",
            self.gems,
        )

    def store(self) -> kit.Card:
        return self._page(
            "store",
            "## 🛒 The store panel",
            "It shows players what's in the store and what happens when something goes wrong.",
            self.store,
        )

    def _page(
        self, name: str, heading: str, about: str, page: Any, more: kit.Button | None = None
    ) -> kit.Card:
        settings, links = self.kept(name).settings, MADE_OF[name]
        note = str(settings.get("note") or "")
        lines = []
        for key, link in links.items():
            url = goes_to(settings, links, key)
            missing = "no invite yet" if link.page is None and key not in settings else "hidden"
            lines.append(f"**{link.name}:** {url or missing}")

        async def picked(interaction: Any, keys: list[str]) -> None:
            await interaction.response.send_modal(self._link_form(name, keys[0], page))

        return self.card(
            heading,
            about,
            kit.divider(),
            self.where_it_is(name),
            kit.divider(),
            "\n".join(lines),
            kit.menu(
                "Change a link", [(link.name, key, "", link.emoji) for key, link in links.items()], picked
            ),
            kit.quote(kit.escape(note)) if note else None,
            kit.row(
                more,
                kit.button("Your line", self.ask(lambda: self._line_form(name, page)), emoji="✏️"),
                self.down_button(name, page),
                self.back_button(),
            ),
        )

    def _link_form(self, name: str, key: str, page: Any) -> kit.Form:
        link = MADE_OF[name][key]
        now = goes_to(self.kept(name).settings, MADE_OF[name], key) or home_page(link)

        async def save(_interaction: Any, given: dict[str, Any]) -> str:
            self.keep(name, **{key: address(given["url"])})
            return kit.done("Saved")

        return kit.Form(
            f"The link to {link.name}",
            self.do(save, page),
            url=kit.field(
                "Address",
                "https://",
                value=now,
                most=500,
                needed=False,
                about="Leave it empty and players don't see this link.",
            ),
        )

    def _line_form(self, name: str, page: Any) -> kit.Form:
        async def save(_interaction: Any, given: dict[str, Any]) -> str:
            self.keep(name, note=given["note"])
            return kit.done("Saved")

        return kit.Form(
            "A line of your own",
            self.do(save, page),
            note=kit.field(
                "Your line",
                "For example: 25% off until Sunday",
                value=str(self.kept(name).settings.get("note") or ""),
                long=True,
                most=300,
                needed=False,
                about="Players see it at the top of the panel.",
            ),
        )

    async def _invite(self, interaction: Any) -> str:
        """The server's own address, or an invite that never runs out."""
        code = getattr(self.guild, "vanity_url_code", None)
        url = f"https://discord.gg/{code}" if code else ""
        if not url:
            guild = self.guild
            channel = guild.rules_channel or guild.system_channel or interaction.channel
            try:
                invite = await channel.create_invite(max_age=0, unique=False, reason="For the links panel")
            except discord.HTTPException:
                raise Refused(
                    "I can't make an invite",
                    f"Give me **Create Invite** in <#{channel.id}>, or put your own in with **Change a link**.",
                ) from None
            url = invite.url
        self.keep("links", discord=url)
        return kit.done("Saved", "Anyone can join with this invite. It doesn't run out.")
