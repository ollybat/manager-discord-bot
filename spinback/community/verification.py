"""The verification panel: a new member says yes to the rules and gets the role that opens the server.

Staff pick the role, the channel and how old an account must be (/verifypanel).
"""

from __future__ import annotations

import logging
from typing import Any

import discord

from spinback.brand.theme import SUCCESS
from spinback.community import posted
from spinback.core.utils import utcnow
from spinback.tickets.panel import support_channel
from spinback.ui import kit
from spinback.ui.kit import Refused

log = logging.getLogger(__name__)

START_ID = "spinback:verify:start"
DAYS = 7
"""How old a Discord account must be, until staff pick something else."""
AGES = {0: "Any age", 1: "1 day", 3: "3 days", 7: "7 days", 14: "14 days", 30: "30 days"}


def adopt(database: Any) -> None:
    """Panels from before the bot kept all of them in one place (community/posted.py)."""
    with database.connect() as db:
        db.execute(
            "INSERT OR IGNORE INTO community_panels(guild_id, panel, channel_id, message_id) "
            "SELECT guild_id, 'verify', verify_panel_channel, verify_panel_message FROM guild_config "
            "WHERE verify_panel_channel IS NOT NULL AND verify_panel_message IS NOT NULL"
        )


def role_of(database: Any, guild: Any) -> Any:
    config = database.config(guild.id)
    return guild.get_role(int(config["verify_role"])) if config and config["verify_role"] else None


def why_not(guild: Any, role: Any) -> Refused | None:
    """What stops the bot from giving this role; None when it can."""
    if role.is_default():
        return Refused("Everyone has that one", "Pick another role.")
    if role.managed:
        return Refused(f"<@&{role.id}> belongs to a bot", "Pick another role.")
    if role >= guild.me.top_role:
        return Refused(
            f"<@&{role.id}> is above my own role",
            "In **Server Settings** and **Roles**, drag my role above it.",
        )
    return None


def days_needed(settings: dict[str, Any]) -> int:
    return int(settings.get("days", DAYS))


# ---------------------------------------------------------------- what players see


def start_button(bot: Any) -> kit.Button:
    async def pressed(interaction: Any) -> None:
        await start(bot, interaction)

    return kit.button("Verify me", pressed, style="blue", emoji="✅", id=START_ID)


def panel(bot: Any, guild: Any = None) -> kit.Card:
    """The panel in its channel. Without a guild it only listens to the button."""
    settings = posted.get(bot.database, guild.id, "verify").settings if guild else {}
    rules = posted.link_to(guild, posted.get(bot.database, guild.id, "rules")) if guild else None
    days = days_needed(settings)
    return kit.Card(
        kit.banner("verify", "## ✅ Verification", plain=True),
        "Press the button, say yes to the rules, and the server opens up for you.",
        posted.own_line(settings),
        kit.row(start_button(bot), kit.link("The rules", rules, "📋") if rules else None),
        f"-# Discord accounts younger than {kit.plural(days, 'day')} are let in by staff. Open a ticket for that."
        if days
        else None,
        timeout=None,
    )


async def start(bot: Any, interaction: Any) -> None:
    guild, member = interaction.guild, interaction.user
    role = role_of(bot.database, guild)
    if role is None:
        raise Refused("Verification isn't set up yet", "Staff still have to pick the role.", kind="info")
    if role in member.roles:
        raise Refused("You're verified already", "The whole server is open to you.", kind="ok")
    if why_not(guild, role):
        raise _cannot_give(bot, guild)
    age = max(0, (utcnow() - member.created_at).days)
    days = days_needed(posted.get(bot.database, guild.id, "verify").settings)
    if age < days:
        raise Refused(
            "Your Discord account is too new",
            f"It's {kit.plural(age, 'day')} old. Here it has to be at least {days}. Open a ticket and staff have a "
            "look.",
            *_ticket(bot, guild),
            kind="info",
        )

    async def agreed(answer: Any) -> None:
        try:
            await member.add_roles(role, reason="Verified: said yes to the rules")
        except discord.HTTPException as error:
            log.warning("Could not give the verified role on server %s: %s", guild.id, error)
            raise _cannot_give(bot, guild) from None
        await kit.redraw(
            answer,
            kit.Card(
                "### 🎉 You're in",
                f"You have <@&{role.id}> now. `/hub` shows your tickets, your account and the game server.",
                colour=SUCCESS,
                signed=False,
            ),
        )

    await kit.answer(
        interaction,
        kit.Card(
            "### ✅ Two things first",
            "- I've read the rules and I'll stick to them.\n- This is my own account.",
            kit.row(kit.button("I agree", agreed, style="blue", emoji="✅")),
            signed=False,
        ),
    )


def _ticket(bot: Any, guild: Any) -> list[Any]:
    support = support_channel(bot.database, guild)
    return [kit.row(kit.link("Open a ticket", support.jump_url, "🎫"))] if support else []


def _cannot_give(bot: Any, guild: Any) -> Refused:
    return Refused(
        "I can't give you the role right now",
        "That's not your fault. Tell staff in a ticket and they let you in.",
        *_ticket(bot, guild),
    )


# ---------------------------------------------------------------- the staff side


class VerifyPages(posted.PostedPages):
    """/verifypanel: the role, the channel and how old an account must be."""

    def __init__(self, bot: Any, guild: Any) -> None:
        self.bot, self.guild = bot, guild
        super().__init__()

    def drawn(self, _name: str) -> kit.Card:
        return panel(self.bot, self.guild)

    def home(self) -> kit.Card:
        role = role_of(self.bot.database, self.guild)
        no = why_not(self.guild, role) if role else None
        days = days_needed(self.kept("verify").settings)
        return self.card(
            "## ✅ Verification",
            "New members press a button, say yes to the rules and get a role. Give that role access to your channels.",
            kit.problem(no.title, no.more) if no else None,
            kit.pick_role("The role people get", self.do(self._role), now=[role.id] if role else ()),
            [
                self.where_it_is("verify"),
                f"**How old an account must be:** {AGES.get(days, kit.plural(days, 'day')).lower()}",
                kit.menu(
                    "Change how old an account must be",
                    [(name, age, "", None, age == days) for age, name in AGES.items()],
                    self.do(self._age),
                ),
                kit.divider(),
                kit.row(
                    kit.button(
                        "Your line", self.write_line("verify", self.home, "Welcome to the island"), emoji="✏️"
                    ),
                    self.down_button("verify", self.home),
                    self.way_out(),
                ),
            ]
            if role
            else ["Pick the role people get first. Then you can post the panel.", kit.row(self.way_out())],
        )

    async def _role(self, _interaction: Any, roles: list[Any]) -> str:
        role = self.guild.get_role(roles[0].id) or roles[0]
        no = why_not(self.guild, role)
        if no:
            raise no
        self.bot.database.upsert_config(self.guild.id, verify_role=role.id)
        return kit.done("Saved", f"People get <@&{role.id}>.")

    async def _age(self, _interaction: Any, picked: list[str]) -> str:
        self.keep("verify", days=int(picked[0]))
        return kit.done("Saved")
