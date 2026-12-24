"""The role list: every role with how many people have it, highest first, posted with /roles setchannel."""

from __future__ import annotations

from collections import Counter
from typing import Any

from spinback.community import posted
from spinback.ui import kit

ROOM = 3500
"""Letters for the roles; a card holds 4,000 in all."""


def roles_of(guild: Any) -> list[Any]:
    """The roles people can have, the highest first. A bot's own role isn't one of them."""
    found = [role for role in guild.roles if not role.is_default() and not role.managed]
    return sorted(found, key=lambda role: role.position, reverse=True)


def card(bot: Any, guild: Any) -> kit.Card:
    settings = posted.get(bot.database, guild.id, "roles").settings
    hidden = set(settings.get("hidden") or ())
    having = Counter(role.id for member in guild.members for role in member.roles)
    shown = [role for role in roles_of(guild) if role.id not in hidden]
    lines: list[str] = []
    room = ROOM
    for role in shown:
        line = f"- **{role.mention}:** {kit.plural(having[role.id], 'member')}"
        room -= len(line) + 1
        if room < 0:
            break
        lines.append(line)
    left = len(shown) - len(lines)
    return kit.Card(
        "## 🏷️ Our roles",
        posted.own_line(settings),
        "\n".join(lines) or "There are no roles yet.",
        f"And {left} more." if left else None,
        timeout=None,
    )


class RoleList(posted.PostedPages):
    """/roles setchannel: where the list is and which roles it leaves out."""

    def __init__(self, bot: Any, guild: Any) -> None:
        self.bot, self.guild = bot, guild
        super().__init__()

    def drawn(self, _name: str) -> kit.Card:
        return card(self.bot, self.guild)

    def home(self) -> kit.Card:
        hidden = [r for r in self.kept("roles").settings.get("hidden") or () if self.guild.get_role(r)]
        return self.card(
            "## 🏷️ Role list",
            "Every role and how many people have it, the highest first. It keeps itself up to date.",
            self.where_it_is("roles"),
            kit.pick_role(
                "Roles to leave out",
                self.do(self._hide),
                now=hidden,
                least=0,
                most=min(25, len(self.guild.roles)),
            ),
            kit.row(
                kit.button(
                    "Your line", self.write_line("roles", self.home, "Ask staff for a role"), emoji="✏️"
                ),
                self.down_button("roles", self.home),
            ),
        )

    async def _hide(self, _interaction: Any, picked: list[Any]) -> str:
        self.keep("roles", hidden=[role.id for role in picked])
        return kit.done("Saved")
