"""The bounty board: clans with a price on their head.

Players see one live board with the most wanted clan on top; whoever raided one picks it there and gets the ticket form
for their clips. Staff run it all from one panel (/bounty).
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from datetime import datetime
from typing import Any

import discord

from spinback.brand.theme import SUCCESS
from spinback.community import posted
from spinback.core import background
from spinback.core.utils import utcnow
from spinback.ui import kit, posting
from spinback.ui.kit import Refused

CURRENCIES = {"GBP": "£", "EUR": "€", "USD": "$"}
MONEY_NAMES = {"GBP": "Pounds", "EUR": "Euros", "USD": "Dollars"}
MOST = 25
"""Clans on the board: as many as fit in the menu under it."""
WIPES = 3
RAIDED_ID = "spinback:bounty:raided"
OVER = ("That bounty is over", "Somebody took it off the board.")


# ---------------------------------------------------------------- what is kept


def ensure_table(database: Any) -> None:
    with database.connect() as db:
        db.execute(
            """CREATE TABLE IF NOT EXISTS bounties (
                bounty_id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                clan_tag TEXT NOT NULL,
                clan_name TEXT NOT NULL,
                grid TEXT NOT NULL DEFAULT '',
                role_id INTEGER,
                reward INTEGER NOT NULL,
                wipes_total INTEGER NOT NULL DEFAULT 3,
                wipes_done INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'active',
                claimed_by INTEGER,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )"""
        )
        db.execute("CREATE INDEX IF NOT EXISTS idx_bounties_guild ON bounties(guild_id, status)")


def clean_tag(tag: str) -> str:
    """'[kos]' and ' KOS ' are the same clan."""
    return tag.strip().strip("[]").strip().upper()[:12]


def active(database: Any, guild_id: int) -> list[Any]:
    """Every clan with a bounty, the biggest reward first."""
    with database.connect() as db:
        return db.execute(
            "SELECT * FROM bounties WHERE guild_id=? AND status='active' ORDER BY reward DESC, bounty_id",
            (guild_id,),
        ).fetchall()


def find(database: Any, guild_id: int, tag: str) -> Any:
    return next((row for row in active(database, guild_id) if row["clan_tag"] == clean_tag(tag)), None)


def paid_out(database: Any, guild_id: int, most: int = 10) -> list[Any]:
    """The last bounties somebody got the reward of."""
    with database.connect() as db:
        return db.execute(
            "SELECT * FROM bounties WHERE guild_id=? AND status='claimed' ORDER BY updated_at DESC LIMIT ?",
            (guild_id, most),
        ).fetchall()


def change(database: Any, bounty_id: int, **values: Any) -> None:
    """Changes one bounty: tag, name, grid, role_id, reward, wipes or wipes_done."""
    names = {"tag": "clan_tag", "name": "clan_name", "wipes": "wipes_total"}
    tidy = {
        "tag": clean_tag,
        "name": lambda name: name.strip()[:60],
        "grid": lambda grid: grid.strip().upper()[:6],
    }
    columns = {names.get(key, key): tidy.get(key, lambda v: v)(value) for key, value in values.items()}
    columns["updated_at"] = utcnow().isoformat()
    with database.connect() as db:
        db.execute(
            f"UPDATE bounties SET {', '.join(f'{column}=?' for column in columns)} WHERE bounty_id=?",
            (*columns.values(), bounty_id),
        )


def add(
    database: Any,
    guild_id: int,
    *,
    tag: str,
    name: str,
    reward: int,
    wipes: int = WIPES,
    grid: str = "",
    role_id: int | None = None,
) -> tuple[Any, bool]:
    """Puts a bounty on a clan, or changes the one it has. Gives back the row and whether it is new."""
    now = utcnow().isoformat()
    there = find(database, guild_id, tag)
    if there:
        role = {"role_id": role_id} if role_id else {}
        change(database, there["bounty_id"], name=name, reward=reward, wipes=wipes, grid=grid, **role)
        return find(database, guild_id, tag), False
    if len(active(database, guild_id)) >= MOST:
        raise Refused("The board is full", f"It holds {MOST} clans. Take one off first.")
    with database.connect() as db:
        db.execute(
            """INSERT INTO bounties(guild_id, clan_tag, clan_name, grid, role_id, reward, wipes_total,
               created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)""",
            (
                guild_id,
                clean_tag(tag),
                name.strip()[:60],
                grid.strip().upper()[:6],
                role_id,
                reward,
                wipes,
                now,
                now,
            ),
        )
    return find(database, guild_id, tag), True


def close(database: Any, bounty_id: int, status: str, claimed_by: int | None = None) -> None:
    """Ends a bounty: 'claimed', 'expired' (they got through every wipe) or 'removed'."""
    change(database, bounty_id, status=status, claimed_by=claimed_by)


def count_wipe(database: Any, rows: Sequence[Any]) -> list[Any]:
    """These clans got through a wipe. Gives back the ones whose bounty ended with it."""
    over = []
    for row in rows:
        change(database, row["bounty_id"], wipes_done=row["wipes_done"] + 1)
        if row["wipes_done"] + 1 >= row["wipes_total"]:
            close(database, row["bounty_id"], "expired")
            over.append(row)
    return over


# ---------------------------------------------------------------- the words


def symbol(currency: Any) -> str:
    return CURRENCIES.get(str(currency), "£")


def money(amount: int, currency: Any) -> str:
    return f"{symbol(currency)}{int(amount):,}"


def clan(row: Any) -> str:
    """[KOS] King of Swords, or the clan's Discord role in place of the name."""
    name = f"<@&{row['role_id']}>" if row["role_id"] else kit.escape(row["clan_name"])
    return f"[{kit.escape(row['clan_tag'])}] {name}"


def plain(row: Any) -> str:
    """The same for a menu or a form, where Discord shows words as they are."""
    return f"[{row['clan_tag']}] {row['clan_name']}"


def _left(row: Any) -> str:
    left = max(1, row["wipes_total"] - row["wipes_done"])
    return "last wipe" if left == 1 else f"{left} wipes left"


def _about(row: Any, currency: Any, bold: str = "") -> str:
    base = f"base at {bold}{kit.escape(row['grid'])}{bold}" if row["grid"] else ""
    return ", ".join(filter(None, (f"{bold}{money(row['reward'], currency)}{bold}", base, _left(row))))


def line(row: Any, currency: Any) -> str:
    who = clan(row)
    return f"{who if row['role_id'] else f'**{who}**'}: {_about(row, currency)}"


def in_all(rows: Sequence[Any], currency: Any) -> str:
    total = money(sum(int(row["reward"]) for row in rows), currency)
    return f"{kit.plural(len(rows), 'clan')}, **{total}** in all"


def _clans(placeholder: str, rows: Sequence[Any], currency: Any, picked: Any, **more: Any) -> Any:
    """A menu of the clans with a bounty."""
    lines = [
        (plain(row), row["bounty_id"], _about(row, currency), "🎯", bool(more.get("least"))) for row in rows
    ]
    return kit.menu(placeholder, lines, picked, **more)


# ---------------------------------------------------------------- what everybody sees


def board(rows: Sequence[Any], *, currency: Any = "GBP", note: str = "", raided: Any = None) -> kit.Card:
    """The live board: the most wanted clan on top, the others under it, and the menu for whoever raided one."""
    heading = kit.banner("wanted", "## 🎯 Wanted", plain=True)
    words = kit.quote(note) if note else None
    if not rows:
        return kit.Card(
            heading,
            "Nobody is wanted right now. New bounties show up here by themselves.",
            words,
            timeout=None,
        )
    top, *others = rows
    return kit.Card(
        heading,
        "Raid one of these clans and the reward is yours.",
        kit.divider(),
        f"### Most wanted: {clan(top)}\n{_about(top, currency, '**')}",
        "\n".join(line(row, currency) for row in others) or None,
        kit.divider(),
        [in_all(rows, currency) if others else None, words],
        "Raided one of them? Pick the clan and add your clips. Staff check them and pay you.",
        _clans("Which clan did you raid?", rows, currency, raided, id=RAIDED_ID),
        timeout=None,
    )


def card(bot: Any, guild: Any = None) -> kit.Card:
    """The board of one server. Without a server it is the one that listens for presses after a restart."""
    from spinback.tickets import panel

    async def raided(interaction: discord.Interaction, values: list[str]) -> None:
        here = interaction.guild
        row = next((r for r in active(bot.database, here.id) if str(r["bounty_id"]) == values[0]), None)
        try:
            if row is None:
                raise Refused(*OVER)
            await panel.start(interaction, bot.tickets, "bounty", about=f"{plain(row)}, ")
        finally:
            if interaction.message is not None:  # or the same clan couldn't be picked again
                background.later(kit.replace(interaction.message, card(bot, here)), "resetting a menu")

    if guild is None:
        return kit.Card(kit.menu("…", [("…", "0")], raided, id=RAIDED_ID), timeout=None)
    settings = posted.get(bot.database, guild.id, "bounty").settings
    return board(
        active(bot.database, guild.id),
        currency=settings.get("currency"),
        note=str(settings.get("note") or ""),
        raided=raided,
    )


def claimed_card(row: Any, raider: Any, currency: Any) -> kit.Card:
    return kit.Card(
        kit.section(
            f"### 🏆 Bounty claimed\n{raider.mention} raided {clan(row)} and gets "
            f"**{money(row['reward'], currency)}**.",
            raider.display_avatar.url,
        ),
        colour=SUCCESS,
        timeout=None,
    )


# ---------------------------------------------------------------- the staff panel


def _number(typed: str, what: str, most: int) -> int:
    """'£1,200' as 1200."""
    digits = re.sub(r"[\s,£€$]", "", typed)
    if not digits.isdigit():
        raise Refused(f"{what} has to be a whole number", f"You wrote {kit.code(typed[:40])}.")
    if not 1 <= int(digits) <= most:
        raise Refused(f"{what} has to be between 1 and {most:,}")
    return int(digits)


class Bounties(posted.PostedPages):
    """/bounty: every clan with a price on its head, and what staff can do with it. `manages` is for admins, who also
    look after the board itself."""

    def __init__(self, bot: Any, guild: Any, manages: bool = False) -> None:
        self.bot, self.guild, self.manages = bot, guild, manages
        self.number = 0  # the bounty that is open
        self.raider: Any = None
        super().__init__()

    @property
    def db(self) -> Any:
        return self.bot.database

    @property
    def currency(self) -> str:
        return str(self.kept("bounty").settings.get("currency") or "GBP")

    def rows(self) -> list[Any]:
        return active(self.db, self.guild.id)

    def row(self) -> Any:
        """The bounty that is open."""
        found = next((row for row in self.rows() if row["bounty_id"] == self.number), None)
        if found is None:
            raise Refused(*OVER)
        return found

    def _note(self, interaction: Any, what: str, row: Any, **more: Any) -> None:
        """Who did what, for the owners: this is about real money."""
        about = {"clan": row["clan_tag"], "reward": row["reward"], **more}
        self.db.audit(self.guild.id, None, interaction.user.id, what, json.dumps(about))

    def drawn(self, _name: str) -> kit.Card:
        return card(self.bot, self.guild)

    def _pick(self, placeholder: str, then: Any) -> Any:
        async def picked(interaction: Any, values: list[str]) -> None:
            self.number = int(values[0])
            await self.show(interaction, then)

        return _clans(placeholder, self.rows(), self.currency, picked)

    # ------------------------------------------------ the list

    def home(self) -> kit.Card:
        rows, now = self.rows(), self.kept("bounty")
        if now.up:
            where = f"The board is in <#{now.channel_id}>."
        elif self.manages:
            where = "⚠️ The board isn't posted yet. **The board** puts it up."
        else:
            where = "⚠️ The board isn't posted yet. An admin puts it up with `/bounty board`."
        return self.card(
            "## 🎯 Bounties",
            f"{in_all(rows, self.currency)}. {where}" if rows else where,
            kit.divider(),
            "\n".join(line(row, self.currency) for row in rows)
            or "No clan has a bounty yet. Add the first one and it goes on the board.",
            kit.divider(),
            self._pick("Open one of them", self.look),
            kit.row(
                kit.button("Add a bounty", self.ask(self.form), style="blue", emoji="➕"),
                kit.button("A wipe is over", self.go(self.wipe), emoji="⌛") if rows else None,
                kit.button("Paid out", self.go(self.paid), emoji="💷"),
                kit.button("The board", self.go(self.where), emoji="📌") if self.manages else None,
            ),
            banner="wanted",
        )

    def paid(self) -> kit.Card:
        rows = paid_out(self.db, self.guild.id)
        lines = [
            f"- **{money(row['reward'], self.currency)}** to <@{row['claimed_by']}> for {clan(row)}, "
            f"{kit.when(datetime.fromisoformat(row['updated_at']), 'd')}"
            for row in rows
        ]
        return self.card(
            "## 💷 Paid out",
            "\n".join(lines) or "Nobody has claimed a bounty yet.",
            self.back(),
        )

    # ------------------------------------------------ one bounty

    def look(self) -> kit.Card:
        row = self.row()
        done, total = row["wipes_done"], row["wipes_total"]
        there = row["role_id"]
        return self.card(
            f"## 🎯 {kit.escape(plain(row))}",
            f"**Reward:** {money(row['reward'], self.currency)}\n"
            f"**Base:** {kit.escape(row['grid']) or 'not known'}\n"
            f"**Wipes:** {done} of {total} survived, {max(0, total - done)} left\n"
            f"**Role:** {f'<@&{there}>' if there else 'none'}\n"
            f"**On the board since:** {kit.when(datetime.fromisoformat(row['created_at']), 'd')}",
            kit.divider(),
            kit.pick_role(
                "Show their Discord role in place of the name",
                self.do(self._role),
                now=[there] if there else (),
                least=0,
            ),
            kit.row(
                kit.button("Somebody raided them", self.go(self.claim), style="green", emoji="🏆"),
                kit.button("Change", self.ask(lambda: self.form(row)), emoji="✏️"),
            ),
            kit.row(
                kit.button("Survived a wipe", self.do(self._survived), emoji="⌛"),
                kit.button("One wipe less", self.do(self._one_less), emoji="➖", off=not done),
            ),
            kit.row(
                kit.button("Take it off", self.go(self.off_sure), style="red", emoji="🗑️"),
                self.back_button(),
            ),
        )

    def form(self, row: Any = None) -> kit.Form:
        sign = symbol(self.currency)
        return kit.Form(
            "Change this bounty" if row else "Put a bounty on a clan",
            self.do(self._save if row else self._add, self.look),
            tag=kit.field("Clan tag", "KOS", value=row["clan_tag"] if row else "", most=14),
            name=kit.field("Clan name", "King of Swords", value=row["clan_name"] if row else "", most=60),
            reward=kit.field(f"Reward in {sign}", "20", value=row["reward"] if row else "", most=12),
            grid=kit.field(
                "Where their base is", "W25", value=row["grid"] if row else "", most=6, needed=False
            ),
            wipes=kit.field(
                "How many wipes it runs",
                value=row["wipes_total"] if row else WIPES,
                most=2,
                about="They're off the board when they get through all of them.",
            ),
        )

    def _read(self, given: dict[str, Any]) -> dict[str, Any]:
        """The form, checked."""
        if not clean_tag(given["tag"]):
            raise Refused("The clan needs a tag", "For example KOS.")
        return {
            "tag": given["tag"],
            "name": given["name"] or clean_tag(given["tag"]),
            "reward": _number(given["reward"], "The reward", 100_000),
            "grid": given["grid"],
            "wipes": _number(given["wipes"], "The number of wipes", 20),
        }

    async def _add(self, interaction: Any, given: dict[str, Any]) -> str:
        row, new = add(self.db, self.guild.id, **self._read(given))
        self.number = row["bounty_id"]
        self._note(interaction, "bounty_added" if new else "bounty_changed", row)
        self.fresh("bounty")
        return kit.done(
            "Added" if new else "Changed", f"{clan(row)} for {money(row['reward'], self.currency)}"
        )

    async def _save(self, interaction: Any, given: dict[str, Any]) -> str:
        row, values = self.row(), self._read(given)
        other = find(self.db, self.guild.id, values["tag"])
        if other and other["bounty_id"] != row["bounty_id"]:
            raise Refused(f"[{other['clan_tag']}] has a bounty already", "Change that one, or take it off.")
        change(self.db, row["bounty_id"], **values)
        self._note(interaction, "bounty_changed", self.row(), before=row["reward"])
        self.fresh("bounty")
        return kit.done("Saved")

    async def _role(self, _interaction: Any, roles: list[Any]) -> str:
        change(self.db, self.row()["bounty_id"], role_id=roles[0].id if roles else None)
        self.fresh("bounty")
        return kit.done("Saved")

    async def _survived(self, _interaction: Any) -> str:
        row = self.row()
        over = count_wipe(self.db, [row])
        self.fresh("bounty")
        if over:
            self.page = self.home
        return self._counted([row], over)

    async def _one_less(self, _interaction: Any) -> str:
        row = self.row()
        change(self.db, row["bounty_id"], wipes_done=max(0, row["wipes_done"] - 1))
        self.fresh("bounty")
        return kit.done("Taken back")

    # ------------------------------------------------ somebody raided them

    def raided(self) -> kit.Card:
        """What /bounty claim opens."""
        return self.card(
            "## 🏆 Which clan was raided?",
            None if self.rows() else "No clan has a bounty right now.",
            self._pick("Pick the clan", self.claim),
            self.back(),
        )

    def claim(self) -> kit.Card:
        row = self.row()

        async def picked(interaction: Any, people: list[Any]) -> None:
            self.raider = people[0]
            await self.show(interaction, self.claim_sure)

        return self.card(
            f"## 🏆 Who raided {kit.escape(plain(row))}?",
            f"They get **{money(row['reward'], self.currency)}**.",
            kit.pick_member("Pick who gets the reward", picked),
            self.back(self.look),
        )

    def _news(self, interaction: Any = None) -> int | None:
        """Where a claim is announced: the channel of the last time, or the one staff are in."""
        kept = self.kept("bounty").settings.get("news")
        if kept and self.guild.get_channel(int(kept)):
            return int(kept)
        return getattr(getattr(interaction, "channel", None), "id", None)

    async def show(self, interaction: Any, page: Any = None) -> None:
        self.here = self._news(interaction)
        await super().show(interaction, page)

    def claim_sure(self) -> kit.Card:
        row = self.row()
        return self.card(
            "## 🏆 Announce it?",
            f"{self.raider.mention} gets **{money(row['reward'], self.currency)}** for {clan(row)}.\n"
            f"It's said in <#{self.here}> with a ping, and the bounty comes off the board.",
            kit.pick_channel("Say it in another channel", self.do(self._say_in), now=[self.here]),
            kit.row(
                kit.button("Announce it", self.do(self._claim, self.home), style="green", emoji="📣"),
                self.back_button(self.claim),
            ),
        )

    async def _say_in(self, _interaction: Any, channels: list[Any]) -> str:
        self.keep("bounty", news=channels[0].id)
        return kit.done("Saved", f"It goes to <#{channels[0].id}> from now on.")

    async def _claim(self, interaction: Any) -> str:
        row, raider = self.row(), self.raider
        channel = self.guild.get_channel(self.here)
        try:
            await channel.send(
                view=claimed_card(row, raider, self.currency),
                allowed_mentions=discord.AllowedMentions(users=[raider], roles=False, everyone=False),
            )
        except discord.Forbidden:
            raise posting.cant_post(channel) from None
        close(self.db, row["bounty_id"], "claimed", raider.id)
        self._note(interaction, "bounty_claimed", row, raider=raider.id)
        self.fresh("bounty")
        return kit.done("Announced", f"in <#{channel.id}>. The bounty is off the board.")

    # ------------------------------------------------ after a wipe

    def wipe(self) -> kit.Card:
        """What /bounty wipe opens."""
        rows = self.rows()
        if not rows:
            return self.card("## ⌛ A wipe is over", "No clan has a bounty right now.", self.back())
        lines = []
        for row in rows:
            left = row["wipes_total"] - row["wipes_done"] - 1
            after = f"{kit.plural(left, 'more wipe')} to go" if left > 0 else "this was the last one"
            lines.append(f"{f'**{clan(row)}**' if not row['role_id'] else clan(row)}: {after}")
        return self.card(
            "## ⌛ A wipe is over",
            "Count it for every clan that nobody raided. After the last one a clan is off the board.",
            kit.divider(),
            "\n".join(lines),
            kit.divider(),
            _clans(
                "Or pick only the ones that survived",
                rows,
                self.currency,
                self.do(self._wipe, self.home),
                most=len(rows),
            )
            if len(rows) > 1
            else None,
            kit.row(
                kit.button("They all survived", self.do(self._wipe, self.home), style="blue", emoji="⌛"),
                self.back_button(),
            ),
        )

    async def _wipe(self, _interaction: Any, picked: list[str] | None = None) -> str:
        rows = [row for row in self.rows() if picked is None or str(row["bounty_id"]) in picked]
        over = count_wipe(self.db, rows)
        self.fresh("bounty")
        return self._counted(rows, over)

    def _counted(self, rows: Sequence[Any], over: Sequence[Any]) -> str:
        who = clan(rows[0]) if len(rows) == 1 else kit.plural(len(rows), "clan")
        gone = ""
        if over:
            names = kit.in_words([clan(row) for row in over])
            ends = "is off the board" if len(over) == 1 else "are off the board"
            gone = f" {names} got through all of theirs and {ends}."
        return kit.done("Counted", f"for {who}.{gone}")

    # ------------------------------------------------ taking one off

    def off(self) -> kit.Card:
        """What /bounty remove opens."""
        return self.card(
            "## 🗑️ Which bounty comes off?",
            None if self.rows() else "No clan has a bounty right now.",
            self._pick("Pick the clan", self.off_sure),
            self.back(),
        )

    def off_sure(self) -> kit.Card:
        row = self.row()
        return self.card(
            f"### Take {kit.escape(plain(row))} off the board?",
            "Nobody gets the reward. If somebody raided them, use **Somebody raided them** instead.",
            kit.row(
                kit.button("Take it off", self.do(self._off, self.home), style="red"),
                self.back_button(self.look),
            ),
        )

    async def _off(self, interaction: Any) -> str:
        row = self.row()
        close(self.db, row["bounty_id"], "removed")
        self._note(interaction, "bounty_removed", row)
        self.fresh("bounty")
        return kit.done("Taken off", clan(row))

    # ------------------------------------------------ the board itself

    def where(self) -> kit.Card:
        """What /bounty board opens."""
        note = str(self.kept("bounty").settings.get("note") or "")
        return self.card(
            "## 📌 The board",
            "Players see every clan with a price on its head. It changes by itself.",
            kit.divider(),
            self.where_it_is("bounty"),
            kit.menu(
                "Money on the board",
                [
                    (f"{MONEY_NAMES[code]} ({sign})", code, "", "💷", code == self.currency)
                    for code, sign in CURRENCIES.items()
                ],
                self.do(self._money),
            ),
            kit.setting(
                "Your line on the board",
                kit.quote(kit.escape(note)) if note else "None. For example: Record your raid.",
                kit.button("Change", self.ask(self._note_form), emoji="✏️"),
            ),
            kit.divider(),
            kit.row(self.down_button("bounty", self.where), self.back_button()),
        )

    async def _money(self, _interaction: Any, picked: list[str]) -> str:
        self.keep("bounty", currency=picked[0])
        return kit.done("Saved")

    def _note_form(self) -> kit.Form:
        now = str(self.kept("bounty").settings.get("note") or "")
        return kit.Form(
            "Your line on the board",
            self.do(self._write_note),
            note=kit.field(
                "Your line", "Record your raid from start to end", value=now, most=200, needed=False
            ),
        )

    async def _write_note(self, _interaction: Any, given: dict[str, Any]) -> str:
        self.keep("bounty", note=given["note"])
        return kit.done("Saved")
