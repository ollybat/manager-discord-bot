"""Link protection (/anti-links): links from outside are taken away, unless staff said the website or the role is fine."""

from __future__ import annotations

import json
import re
from typing import Any

from spinback.commands.errors import permission_names
from spinback.core.utils import (
    ANTI_LINK_LIST_MAX,
    ANTI_LINK_STRIKES,
    anti_link_config_updates,
    anti_link_list_updates,
    safe_json_list,
)
from spinback.staff import channels
from spinback.ui import kit
from spinback.ui.kit import Refused
from spinback.ui.panel import Panel

ACTIONS = {
    "delete_warn": ("Take it away and tell them", "They read why in the channel, for ten seconds"),
    "delete_log": ("Take it away and tell staff", "It goes to the log channel, with who wrote it"),
    "delete": ("Only take it away", "Nobody is told"),
}
TIME_OUTS = {0: "No time-out", 5: "5 minutes", 15: "15 minutes", 60: "1 hour", 360: "6 hours", 1440: "1 day"}


class LinkGuard(Panel):
    def __init__(self, bot: Any, guild: Any) -> None:
        self.bot, self.guild = bot, guild
        super().__init__()

    def _now(self, name: str) -> Any:
        config = self.bot.database.config(self.guild.id)
        return config[f"anti_links_{name}"] if config else None

    def _list(self, name: str, kind: type) -> list[Any]:
        return safe_json_list(self._now(name) or "[]", kind)

    def _fine_roles(self) -> list[int]:
        """The roles that may post links; an old setting kept some of them in a second list."""
        return list(dict.fromkeys(self._list("bypass_roles", int) + self._list("allowed_roles", int)))

    def _save(self, **changes: Any) -> None:
        self.bot.database.upsert_config(self.guild.id, **changes)

    def missing(self) -> str | None:
        """The line about a permission it can't work without."""
        has = self.guild.me.guild_permissions
        needed = ["manage_messages"] if not has.manage_messages else []
        if self._now("timeout_minutes") and not has.moderate_members:
            needed.append("moderate_members")
        if not needed or not self._now("enabled"):
            return None
        return kit.problem("I'm missing a permission", f"Give my role {permission_names(needed)}.")

    def home(self) -> kit.Card:
        on, minutes = bool(self._now("enabled")), int(self._now("timeout_minutes") or 0)
        action = self._now("action") if self._now("action") in ACTIONS else "delete_warn"
        there = self.guild.get_channel(self._now("log_channel") or 0)
        sites, roles = len(self._list("whitelist_domains", str)), len(self._fine_roles())
        length = TIME_OUTS.get(minutes, kit.lasting(minutes))
        return self.card(
            "## 🔗 Link protection",
            self.missing(),
            kit.setting(
                "Protection",
                "Links to other websites and Discord invites are taken away. Staff can always post them.",
                kit.toggle(on, self.do(self._switch)),
            ),
            kit.setting(
                "What is still allowed",
                f"{kit.plural(sites, 'website')} and {kit.plural(roles, 'role')}"
                if sites or roles
                else "Nothing yet.",
                kit.button("Websites and roles", self.go(self.allowed)),
            ),
            kit.divider(),
            "**When somebody posts a link**",
            kit.menu(
                "What happens",
                [(label, key, about, None, key == action) for key, (label, about) in ACTIONS.items()],
                self.do(self._action),
            ),
            f"**After {ANTI_LINK_STRIKES} links in 10 minutes:** "
            + (f"timed out for {length.lower()}" if minutes else "nothing more"),
            kit.menu(
                "Time-out for people who keep going",
                [(label, value, "", None, value == minutes) for value, label in TIME_OUTS.items()],
                self.do(self._time_out),
            ),
            kit.problem("Pick a log channel", "Without one, staff aren't told.")
            if action == "delete_log" and there is None
            else None,
            kit.pick_channel("Log channel", self.do(self._log), now=[there.id] if there else (), least=0),
        )

    async def _switch(self, _interaction: Any) -> str:
        on = not self._now("enabled")
        self._save(**anti_link_config_updates(enabled=on))
        return kit.done("Link protection is on" if on else "Link protection is off")

    async def _action(self, _interaction: Any, picked: list[str]) -> str:
        self._save(**anti_link_config_updates(action=picked[0]))
        return kit.done("Saved")

    async def _time_out(self, _interaction: Any, picked: list[str]) -> str:
        self._save(**anti_link_config_updates(timeout_minutes=int(picked[0])))
        return kit.done("Saved")

    async def _log(self, _interaction: Any, picked: list[Any]) -> str:
        if not picked:
            self._save(**anti_link_config_updates(clear_log_channel=True))
            return kit.done("The log is off")
        channel = self.guild.get_channel(picked[0].id)
        channels.must_be_private(self.guild, channel)
        self._save(**anti_link_config_updates(log_channel_id=channel.id))
        return kit.done("Saved", f"Removed links are logged in <#{channel.id}>.")

    def allowed(self) -> kit.Card:
        sites = self._list("whitelist_domains", str)
        roles = [role for role in self._fine_roles() if self.guild.get_role(role)]
        return self.card(
            "## 🔗 What is still allowed",
            kit.setting(
                "Websites",
                ", ".join(kit.code(site) for site in sites[:40]) or "None yet.",
                kit.button("Change the websites", self.ask(self._sites_form)),
            ),
            kit.divider(),
            "**Roles that may post any link**\nStaff may already.",
            kit.pick_role(
                "Pick roles", self.do(self._roles), now=roles, least=0, most=min(25, len(self.guild.roles))
            ),
            self.back(),
        )

    def _sites_form(self) -> kit.Form:
        async def save(_interaction: Any, given: dict[str, Any]) -> str:
            typed = [line.strip() for line in re.split(r"[\n,]", given["sites"]) if line.strip()]
            if len(typed) > ANTI_LINK_LIST_MAX:
                raise Refused("That's too many", f"Up to {ANTI_LINK_LIST_MAX} websites fit.")
            kept: list[str] = []
            for site in typed:
                try:
                    updates, _notes = anti_link_list_updates(None, allow_domain=site)
                except ValueError:
                    raise Refused(
                        f"{kit.code(kit.clip(site, 60))} isn't a website", "Write it like `youtube.com`."
                    ) from None
                kept += json.loads(updates["anti_links_whitelist_domains"])
            self._save(anti_links_whitelist_domains=json.dumps(sorted(set(kept))))
            return kit.done("Saved")

        return kit.Form(
            "Websites that are fine",
            self.do(save),
            sites=kit.field(
                "Websites",
                "youtube.com",
                value="\n".join(self._list("whitelist_domains", str)),
                long=True,
                most=4000,
                needed=False,
                about="One on each line. Everything under it counts too, such as m.youtube.com.",
            ),
        )

    async def _roles(self, _interaction: Any, picked: list[Any]) -> str:
        self._save(
            anti_links_bypass_roles=json.dumps([role.id for role in picked]), anti_links_allowed_roles="[]"
        )
        return kit.done("Saved")
