"""The set-up dashboard: the one thing to do next, how every part of the bot is doing, and a page for each.

/dashboard and /setup status open its home page, the other /setup commands one of its pages.
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import discord

from spinback.ai.pages import AiPages
from spinback.brand import logo
from spinback.commands.errors import permission_names
from spinback.community import posted, wipes
from spinback.community.bounties import Bounties
from spinback.community.clan_offers import OfferPages
from spinback.community.giveaways import Giveaways
from spinback.community.links import LinkPanels
from spinback.community.role_list import RoleList
from spinback.community.rules import RulesPages
from spinback.community.suggestions import Ideas
from spinback.community.verification import VerifyPages, role_of
from spinback.community.welcomer import WelcomePages, channel_of
from spinback.core import background, snapshots
from spinback.core.utils import utcnow
from spinback.staff import channels, records
from spinback.staff.link_guard import LinkGuard
from spinback.tickets import panel
from spinback.ui import kit
from spinback.ui.kit import Refused
from spinback.ui.panel import Panel

log = logging.getLogger(__name__)

ROLES = {
    "owner_role": "Owner",
    "co_owner_role": "Co-owner",
    "head_admin_role": "Head admin",
    "admin_role": "Admin",
    "moderator_role": "Moderator",
}
QUIET = {
    6: "6 hours",
    12: "12 hours",
    24: "1 day",
    48: "2 days",
    72: "3 days",
    168: "7 days",
    336: "14 days",
    720: "30 days",
}
NEEDS = {
    "view_channel": "seeing the channels",
    "send_messages": "posting panels and answers",
    "embed_links": "pictures and links on its cards",
    "attach_files": "saved chats and logos",
    "read_message_history": "saving a ticket's chat",
    "manage_channels": "opening and closing tickets",
    "manage_roles": "verification and ticket access",
    "manage_messages": "link protection and clearing channels",
    "moderate_members": "time-outs",
    "kick_members": "kicking",
    "ban_members": "banning and unbanning",
    "create_public_threads": "threads under ideas",
    "mention_everyone": "calling staff to a ticket",
}
"""The permissions the bot uses, and what each one is for."""


PANELS = ("rules", "links", "gems", "store", "bounty", "clanoffers", "ideas", "roles")
"""The posted panels that have a row on the page about them; verification has a page of its own."""


def guess(guild: Any, field: str) -> Any:
    """The role that looks like this one by its name."""

    def plain(words: str) -> str:
        return re.sub(r"[^a-z]", "", words.lower()).rstrip("s")

    wanted = plain(ROLES[field])
    fits = [r for r in guild.roles if not r.is_default() and not r.managed]
    return next((role for role in fits if plain(role.name) == wanted), None)


def missing_permissions(guild: Any) -> list[str]:
    has = guild.me.guild_permissions
    return [name for name in NEEDS if not has.administrator and not getattr(has, name)]


@dataclass(frozen=True)
class Area:
    """A part of the bot: its state on the home page, and what opens it."""

    key: str
    name: str
    icon: str
    mark: str
    now: str
    press: Callable[..., Any]

    @property
    def line(self) -> str:
        return f"{self.mark} **{self.name}:** {self.now}"


class Dashboard(Panel):
    def __init__(self, bot: Any, guild: Any, member: Any) -> None:
        self.bot, self.guild, self.member = bot, guild, member
        super().__init__()

    # ---------------------------------------------------------------- who it is for

    @property
    def owns(self) -> bool:
        return self.member.id == self.guild.owner_id

    @property
    def leads(self) -> bool:
        """The owner of the server, or the Owner and Co-owner roles."""
        config = self.config
        theirs = {role.id for role in self.member.roles}
        return self.owns or bool(theirs & {config.get("owner_role"), config.get("co_owner_role")})

    @property
    def config(self) -> dict[str, Any]:
        row = self.bot.database.config(self.guild.id)
        return dict(row) if row else {}

    def _save(self, **changes: Any) -> None:
        self.bot.database.upsert_config(self.guild.id, **changes)

    def _there(self, field: str) -> Any:
        """The channel saved under this name, when it still exists."""
        return self.guild.get_channel(self.config.get(field) or 0)

    # ---------------------------------------------------------------- how everything is doing

    def _missing_roles(self) -> list[str]:
        """The staff roles nobody picked, or that somebody deleted."""
        config = self.config
        return [field for field in ROLES if not self.guild.get_role(config.get(field) or 0)]

    def _ticket_trouble(self) -> str:
        """What tickets still need, in words; nothing when they work."""
        for field, name in (
            ("ticket_category", "category"),
            ("panel_channel", "support channel"),
            ("logs_channel", "log channel"),
        ):
            if self._there(field) is None:
                return f"The {name} is gone" if self.config.get(field) else f"There is no {name} yet"
        return ""

    def areas(self) -> list[Area]:
        database, guild, bot = self.bot.database, self.guild, self.bot
        config, roles, trouble = self.config, self._missing_roles(), self._ticket_trouble()
        welcome, reports = channel_of(bot, guild), self._there("report_channel")
        verify = posted.get(database, guild.id, "verify")
        up = [name for name in PANELS if posted.get(database, guild.id, name).up]
        helper = AiPages(bot, guild).state().split(":**")[0].split(" **")
        lacking = missing_permissions(guild)
        found = [
            Area(
                "tickets",
                "Tickets",
                "🎫",
                "🔴" if trouble else "🟢",
                trouble or f"<#{config['panel_channel']}>",
                self.go(self.tickets),
            ),
            Area(
                "welcome",
                "Welcome",
                "👋",
                "🟢" if welcome else "⚫",
                f"<#{welcome.id}>" if welcome else "off",
                self.opens(lambda: WelcomePages(bot, guild)),
            ),
            Area(
                "verify",
                "Verification",
                "✅",
                "🟡" if verify.up and not role_of(database, guild) else "🟢" if verify.up else "⚫",
                "the role is gone"
                if verify.up and not role_of(database, guild)
                else f"<#{verify.channel_id}>"
                if verify.up
                else "off",
                self.opens(lambda: VerifyPages(bot, guild)),
            ),
            Area(
                "links",
                "Link protection",
                "🔗",
                "⚫"
                if not config.get("anti_links_enabled")
                else "🟡"
                if LinkGuard(bot, guild).missing()
                else "🟢",
                "on" if config.get("anti_links_enabled") else "off",
                self.opens(lambda: LinkGuard(bot, guild)),
            ),
            Area(
                "ai", "AI helper", "🤖", helper[0], helper[1].lower(), self.opens(lambda: AiPages(bot, guild))
            ),
            Area(
                "panels",
                "Panels for players",
                "📌",
                "🟢" if up else "⚫",
                f"{len(up)} of {len(PANELS)} posted",
                self.go(self.panels),
            ),
            Area(
                "logo",
                "Logo",
                "🎨",
                "🟢",
                "your own" if logo.stored_logo(guild.id, database) else "SpinBack's",
                self.go(self.logo),
            ),
            Area(
                "health",
                "Permissions and health",
                "❤️",
                "🟡" if lacking else "🟢",
                f"{kit.plural(len(lacking), 'permission')} missing" if lacking else "all good",
                self.go(self.health),
            ),
        ]
        if self.leads:
            found[:0] = [
                Area(
                    "roles",
                    "Staff roles",
                    "👮",
                    "🔴" if roles else "🟢",
                    f"{len(roles)} {'is' if len(roles) == 1 else 'are'} missing"
                    if roles
                    else "all five picked",
                    self.go(self.roles),
                )
            ]
            found.insert(
                2,
                Area(
                    "reports",
                    "Reports",
                    "🚨",
                    "🟢" if reports else "🔴" if config.get("report_channel") else "⚫",
                    f"<#{reports.id}>"
                    if reports
                    else "the channel is gone"
                    if config.get("report_channel")
                    else "off",
                    self.go(self.reports),
                ),
            )
        if wipes.planned(database, guild.id):
            found.append(
                Area(
                    "wipes",
                    "Wipes planned here",
                    "📅",
                    "🟡",
                    "/wipe is in the game bot now",
                    self.go(self.wipes),
                )
            )
        return found

    def _next(self, areas: list[Area]) -> Any:
        """The one thing to do now, with its button."""
        states = {area.key: area for area in areas}
        guild, bot = self.guild, self.bot

        def step(what: str, why: str, label: str, press: Any) -> Any:
            return kit.section(f"**Next: {what}**\n{why}", kit.button(label, press, style="blue"))

        if self._missing_roles():
            why = "Until then only the owner of the server can use the staff commands."
            if self.owns:
                return step("pick your staff roles", why, "Pick them", self.go(self.roles))
            return kit.text(f"**Next: the owner of this server picks the staff roles**\n{why}")
        if self._ticket_trouble():
            return step("set up tickets", f"{self._ticket_trouble()}.", "Set up", self.go(self.tickets))
        if missing_permissions(guild):
            names = permission_names(missing_permissions(guild)[:3])
            return step("give me my permissions", f"I'm missing {names}.", "Look", self.go(self.health))
        if "reports" in states and self._there("report_channel") is None:
            return step(
                "a channel for reports", "Then players can use `/report`.", "Set up", self.go(self.reports)
            )
        if not posted.get(bot.database, guild.id, "rules").up:
            return step(
                "post your rules",
                "Players read them with one press.",
                "Open",
                self.opens(lambda: RulesPages(bot, guild)),
            )
        return kit.text(kit.done("Everything is set up", "Pick a page below to change something."))

    def home(self) -> kit.Card:
        areas = self.areas()

        async def picked(interaction: Any, values: list[str]) -> None:
            await next(area for area in areas if area.key == values[0]).press(interaction)

        return self.card(
            "## ⚙️ Bot setup",
            self._next(areas),
            kit.divider(),
            "\n".join(area.line for area in areas),
            kit.menu("Open a page", [(area.name, area.key, "", area.icon) for area in areas], picked),
            banner="botsetup",
            moving=True,
        )

    # ---------------------------------------------------------------- staff roles

    def _only_the_owner(self) -> None:
        if not self.owns:
            raise Refused("Only the owner of this server", "They pick who is staff.")

    def roles(self) -> kit.Card:
        config, missing = self.config, self._missing_roles()
        lines = [
            f"{'🔴' if field in missing else '🟢'} **{name}:** "
            + ("not picked" if field in missing else f"<@&{config[field]}>")
            for field, name in ROLES.items()
        ]
        extra = [r for r in self.bot.database.staff_role_ids(self.guild.id) if self.guild.get_role(r)]
        return self.card(
            "## 👮 Staff roles",
            "Moderators answer tickets and look after members. The four above them can also change settings.",
            "\n".join(lines),
            kit.row(
                kit.button("Change them", self.ask(self._roles_form), style="blue", emoji="✏️"),
                kit.button("Make the missing ones", self.do(self._make_roles), emoji="➕")
                if missing
                else None,
            )
            if self.owns
            else "Only the owner of this server can change them.",
            kit.divider(),
            [
                "**Roles that can read along in tickets**\nThey see every ticket, but get no pings and no staff commands.",
                kit.pick_role(
                    "Pick up to 10 roles",
                    self.do(self._extra),
                    now=extra,
                    least=0,
                    most=min(10, len(self.guild.roles)),
                ),
                kit.divider(),
            ]
            if self.owns
            else None,
            self.back(),
        )

    def _roles_form(self) -> kit.Form:
        config = self.config

        def now(field: str) -> list[int]:
            role = self.guild.get_role(config.get(field) or 0) or guess(self.guild, field)
            return [role.id] if role else []

        return kit.Form(
            "Staff roles",
            self.do(self._save_roles),
            **{
                field: kit.pick(name, kit.pick_role("Pick a role", now=now(field)), needed=True)
                for field, name in ROLES.items()
            },
        )

    async def _save_roles(self, _interaction: Any, given: dict[str, Any]) -> str:
        self._only_the_owner()
        roles = {field: self.guild.get_role(picked[0].id) for field, picked in given.items() if picked}
        for role in roles.values():
            if role is None:
                raise Refused("That role is gone", "Pick another one.")
            if role.is_default():
                raise Refused("Everyone has that one", "Pick a role that only staff have.")
            if role.managed:
                raise Refused(f"<@&{role.id}> belongs to a bot", "Pick another role.")
        if len({role.id for role in roles.values()}) != len(ROLES):
            raise Refused("Nothing was saved", "Pick a different role for each of the five.")
        self._save(**{field: role.id for field, role in roles.items()})
        return kit.done("Saved")

    async def _make_roles(self, _interaction: Any) -> str:
        self._only_the_owner()
        made, have = [], []
        for field in self._missing_roles():
            role = guess(self.guild, field)
            if role is not None:  # somebody may have it who isn't staff: the owner says yes to it in the form
                have.append(f"<@&{role.id}>")
                continue
            try:
                role = await self.guild.create_role(name=ROLES[field], reason="Staff role (/setup roles)")
            except discord.HTTPException:
                raise Refused(
                    "I can't make roles", "Give my role **Manage Roles**, then try again."
                ) from None
            self._save(**{field: role.id})
            made.append(f"<@&{role.id}>")
        if have:
            return kit.problem(
                f"You have {kit.in_words(have)} already",
                "Press **Change them** and send the form to use them.",
            )
        return kit.done("Done", f"{kit.in_words(made)}. Give them to your staff in the member list.")

    async def _extra(self, _interaction: Any, picked: list[Any]) -> str:
        self._only_the_owner()
        database, wanted = self.bot.database, {role.id for role in picked}
        if self.guild.default_role.id in wanted:
            raise Refused("Everyone has that one", "Tickets are private. Pick another role.")
        now = set(database.staff_role_ids(self.guild.id))
        for role_id in now - wanted:
            database.remove_staff_role(self.guild.id, role_id)
        for role_id in wanted - now:
            database.add_staff_role(self.guild.id, role_id)
        return kit.done("Saved", "It counts for new tickets.")

    # ---------------------------------------------------------------- tickets

    def tickets(self) -> kit.Card:
        trouble, hours = self._ticket_trouble(), int(self.config.get("inactivity_hours") or 24)
        category, support, logs = map(self._there, ("ticket_category", "panel_channel", "logs_channel"))
        return self.card(
            "## 🎫 Tickets",
            [
                kit.section(
                    f"**{trouble}**\nI can make what is missing. What you have already stays.",
                    kit.button(
                        "Make them for me", self.do(self._make_tickets, busy="Making them"), style="blue"
                    ),
                ),
                kit.divider(),
            ]
            if trouble
            else None,
            "**Category**\nNew tickets go here.",
            kit.pick_channel(
                "Pick a category",
                self.do(self._category),
                now=[category.id] if category else (),
                kinds=(discord.ChannelType.category,),
            ),
            "**Support channel**\nPlayers open a ticket from the panel in it.",
            kit.pick_channel("Pick a channel", self.do(self._support), now=[support.id] if support else ()),
            "**Log channel**\nClosed tickets are saved here. Only staff should see it.",
            kit.pick_channel("Pick a channel", self.do(self._logs), now=[logs.id] if logs else ()),
            f"**A ticket is quiet after:** {QUIET.get(hours, kit.lasting(hours * 60))}\nThen the player is asked whether it can close.",
            kit.menu(
                "Change when a ticket is quiet",
                [(name, value, "", None, value == hours) for value, name in QUIET.items()],
                self.do(self._quiet),
            ),
            self.back(),
        )

    async def _make_tickets(self, _interaction: Any) -> str:
        guild, database = self.guild, self.bot.database
        category = self._there("ticket_category")
        if category is None:
            try:
                category = await guild.create_category("Tickets", reason="Ticket set-up")
            except discord.HTTPException:
                raise Refused(
                    "I can't make a category", "Give my role **Manage Channels**, then try again."
                ) from None
            self._save(ticket_category=category.id)
        if self._there("logs_channel") is None:
            logs = await channels.make(guild, database, "ticket-logs", "Closed tickets", category=category)
            self._save(logs_channel=logs.id)
        if self._there("panel_channel") is None:
            try:
                support = await guild.create_text_channel(
                    "support", topic="Open a ticket here", reason="Ticket set-up"
                )
            except discord.HTTPException:
                raise Refused("I can't make #support", "Pick a channel for it below.") from None
            await panel.place(self.bot.tickets, guild, support)
        return kit.done("Tickets are ready", f"Players open one in <#{self.config['panel_channel']}>.")

    async def _category(self, _interaction: Any, picked: list[Any]) -> str:
        self._save(ticket_category=picked[0].id)
        return kit.done("Saved")

    async def _support(self, _interaction: Any, picked: list[Any]) -> str:
        channel = self.guild.get_channel(picked[0].id)
        await panel.place(self.bot.tickets, self.guild, channel)
        return kit.done("Posted", f"The support panel is in <#{channel.id}>.")

    async def _logs(self, _interaction: Any, picked: list[Any]) -> str:
        channel = self.guild.get_channel(picked[0].id)
        channels.must_be_private(self.guild, channel)
        self._save(logs_channel=channel.id)
        return kit.done("Saved")

    async def _quiet(self, _interaction: Any, picked: list[str]) -> str:
        self._save(inactivity_hours=int(picked[0]))
        return kit.done("Saved")

    # ---------------------------------------------------------------- reports

    def reports(self) -> kit.Card:
        there, log_to = self._there("report_channel"), records.log_channel(self.bot, self.guild)
        return self.card(
            "## 🚨 Reports and moderation",
            "Players tell staff about somebody with `/report`. Only staff read it.",
            f"**Reports go to:** <#{there.id}>" if there else "**Off.** Pick a channel, or let me make one.",
            kit.pick_channel(
                "Pick a channel for reports", self.do(self._reports), now=[there.id] if there else (), least=0
            ),
            kit.row(
                None if there else kit.button("Make one for me", self.do(self._make_reports), style="blue")
            ),
            kit.divider(),
            "**Moderation log**\nEvery warning, time-out, kick and ban staff give with this bot.",
            kit.pick_channel(
                "Pick a channel for the log",
                self.do(self._mod_log),
                now=[log_to.id] if log_to else (),
                least=0,
            ),
            self.back(),
        )

    async def _mod_log(self, _interaction: Any, picked: list[Any]) -> str:
        channel = self.guild.get_channel(picked[0].id) if picked else None
        if channel is not None:
            channels.must_be_private(self.guild, channel)
        kept = {"log_channel": channel.id if channel else None}
        posted.save(self.bot.database, self.guild.id, "moderation", settings=kept)
        return kit.done("Saved" if channel else "The log is off")

    async def _reports(self, _interaction: Any, picked: list[Any]) -> str:
        if not picked:
            self._save(report_channel=None)
            return kit.done("Reports are off")
        channel = self.guild.get_channel(picked[0].id)
        channels.must_be_private(self.guild, channel)
        self._save(report_channel=channel.id)
        return kit.done("Saved")

    async def _make_reports(self, _interaction: Any) -> str:
        category = getattr(self._there("logs_channel"), "category", None)
        channel = await channels.make(
            self.guild, self.bot.database, "reports", "What players report with /report", category=category
        )
        self._save(report_channel=channel.id)
        return kit.done("Reports are on", f"They go to <#{channel.id}>.")

    # ---------------------------------------------------------------- the logo

    def logo(self) -> kit.Card:
        own = logo.stored_logo(self.guild.id, self.bot.database)
        return self.card(
            "## 🎨 Logo",
            "The picture on every ticket card.",
            kit.picture(logo.logo_url(own[1]), "Your logo") if own else "You use SpinBack's own logo.",
            kit.row(
                kit.button("Upload a logo", self.ask(self._logo_form), style="blue", emoji="📤"),
                kit.button("Take it off", self.do(self._no_logo)) if own else None,
                self.back_button(),
            ),
            files=[logo.logo_file(self.guild.id, self.bot.database)] if own else (),
        )

    def _logo_form(self) -> kit.Form:
        async def save(interaction: Any, given: dict[str, Any]) -> str:
            (file,) = given["file"]
            if file.size > logo.MAX_LOGO_BYTES:
                raise Refused("That picture is too big", f"It can be up to {logo.MAX_LOGO_KB} KB.")
            try:
                found = logo.validate_upload(await file.read())
            except logo.LogoRejected as error:
                raise Refused("That didn't work", str(error)) from None
            except discord.DiscordException:
                raise Refused("Discord didn't hand over the picture", "Try it again.") from None
            self.bot.database.set_guild_logo(self.guild.id, *found, interaction.user.id)
            self._draw_support()
            return kit.done("Saved", "New tickets have it.")

        return kit.Form(
            "Your logo",
            self.do(save),
            file=kit.upload(
                "Your logo",
                needed=True,
                about=f"PNG, JPEG, GIF or WebP, up to {logo.MAX_LOGO_KB} KB. A GIF moves.",
            ),
        )

    async def _no_logo(self, _interaction: Any) -> str:
        self.bot.database.clear_guild_logo(self.guild.id)
        self._draw_support()
        return kit.done("Taken off", "Tickets have SpinBack's logo again.")

    def _draw_support(self) -> None:
        background.later(panel.keep_fresh(self.bot.tickets, self.guild), "drawing the support panel")

    # ---------------------------------------------------------------- panels

    def panels(self) -> kit.Card:
        bot, guild = self.bot, self.guild
        pages = (
            ("📜 Rules", "rules", lambda: RulesPages(bot, guild), "home"),
            ("🔗 Links", "links", lambda: LinkPanels(bot, guild), "our_links"),
            ("💎 Gems", "gems", lambda: LinkPanels(bot, guild), "gems"),
            ("🛒 Store", "store", lambda: LinkPanels(bot, guild), "store"),
            ("🎯 Bounty board", "bounty", lambda: Bounties(bot, guild, True), "where"),
            ("🛡️ Clan offers", "clanoffers", lambda: OfferPages(bot, guild, True), "panel"),
            ("💡 Suggestions", "ideas", lambda: Ideas(bot, guild, True), "settings"),
            ("🏷️ Role list", "roles", lambda: RoleList(bot, guild), "home"),
        )

        def where(name: str) -> str:
            now = posted.get(bot.database, guild.id, name)
            return f"<#{now.channel_id}>" if now.up else "Not posted"

        return self.card(
            "## 📌 Panels for players",
            [
                kit.setting(title, where(name), kit.button("Open", self.opens(build, page)))
                for title, name, build, page in pages
            ],
            kit.row(
                kit.button("Giveaways", self.opens(lambda: Giveaways(bot, guild)), emoji="🎉"),
                self.back_button(),
            ),
        )

    # ---------------------------------------------------------------- health

    def health(self) -> kit.Card:
        bot, lacking = self.bot, missing_permissions(self.guild)
        copies = snapshots.existing(bot.database)
        started = int(getattr(bot, "started_at", time.time()))
        return self.card(
            "## ❤️ Permissions and health",
            [
                kit.problem(
                    "I'm missing permissions", "Switch these on in **Server Settings**, **Roles**, my role."
                ),
                "\n".join(
                    f"- {permission_names([name])}: {NEEDS[name]}".replace("**:", ":**") for name in lacking
                ),
            ]
            if lacking
            else "🟢 **Permissions:** I have everything I need",
            kit.divider(),
            f"**Answers in:** {round(bot.latency * 1000)} ms\n"
            f"**Online since:** <t:{started}:R>\n"
            f"**Last copy of my data:** {copies[0].name.split('manager-')[-1].split('.')[0] if copies else 'none yet'}",
            self.back(),
        )

    # ---------------------------------------------------------------- wipes from before

    def wipes(self) -> kit.Card:
        rows = wipes.planned(self.bot.database, self.guild.id)

        async def drop(interaction: Any) -> str:
            self.bot.database.drop_wipes(self.guild.id, interaction.user.id, utcnow().isoformat())
            return kit.done("Cleared")

        return self.card(
            "## 📅 Wipes planned here",
            f"{kit.plural(len(rows), 'wipe')} from before `/wipe` moved to the game bot. They are still announced here.",
            kit.row(
                kit.button(
                    "Clear them",
                    self.sure(
                        "Clear these wipes?",
                        "They won't be announced here any more.",
                        "Clear them",
                        drop,
                        self.home,
                    ),
                    style="red",
                ),
                self.back_button(),
            ),
        )
