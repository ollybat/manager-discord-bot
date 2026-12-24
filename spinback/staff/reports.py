"""Reports: a player tells staff about somebody, staff get a card with buttons, and whoever wrote it hears back."""

from __future__ import annotations

import json
import logging
from datetime import timedelta
from typing import Any

import discord

from spinback.brand.theme import DANGER, SUCCESS
from spinback.core import background
from spinback.core.utils import is_http_url, utcnow
from spinback.staff.channels import everybody_reads
from spinback.staff.members import MemberPages, for_staff
from spinback.staff.stats import timestamp_marker
from spinback.ui import kit, posting
from spinback.ui.kit import Refused

log = logging.getLogger(__name__)

REMEMBERED = timedelta(days=30)
"""How long the buttons on a report keep working."""
AT_ONCE = 3
"""Reports one player can send in ten minutes."""


def ensure_table(database: Any) -> None:
    with database.connect() as db:
        db.execute(
            """CREATE TABLE IF NOT EXISTS reports (
                report_id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                target_id INTEGER NOT NULL,
                reporter_id INTEGER NOT NULL,
                words TEXT NOT NULL,
                proof TEXT NOT NULL DEFAULT '',
                said TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                handled_by INTEGER,
                answer TEXT NOT NULL DEFAULT '',
                channel_id INTEGER,
                message_id INTEGER
            )"""
        )


def _row(database: Any, report_id: int) -> Any:
    with database.connect() as db:
        return db.execute("SELECT * FROM reports WHERE report_id=?", (int(report_id),)).fetchone()


def _write(database: Any, report_id: int, **values: Any) -> None:
    with database.connect() as db:
        db.execute(
            f"UPDATE reports SET {', '.join(f'{name}=?' for name in values)} WHERE report_id=?",
            (*values.values(), int(report_id)),
        )


def waiting(database: Any, guild_id: int) -> list[Any]:
    """The reports nobody handled yet, the oldest first."""
    since = (utcnow() - REMEMBERED).isoformat()
    with database.connect() as db:
        return db.execute(
            "SELECT * FROM reports WHERE guild_id=? AND handled_by IS NULL AND message_id IS NOT NULL "
            "AND created_at>=? ORDER BY report_id",
            (guild_id, since),
        ).fetchall()


def channel_of(bot: Any, guild: Any) -> Any:
    """Where reports go; nothing when they're off, or when everybody could read them there."""
    config = bot.database.config(guild.id)
    channel = (
        guild.get_channel(int(config["report_channel"])) if config and config["report_channel"] else None
    )
    return None if channel is None or everybody_reads(guild, channel) else channel


# ---------------------------------------------------------------- the player


async def start(interaction: Any, bot: Any, about: Any = None, message: Any = None) -> None:
    """Opens the form. `about` and `message` are known already when somebody right-clicked a message."""
    guild = interaction.guild
    if channel_of(bot, guild) is None:
        raise Refused("Reports are off", "Open a ticket and tell staff there.")
    if about is not None:
        _may_report(interaction.user, about)

    async def sent(press: Any, given: dict[str, Any]) -> None:
        who = about or (given.get("who") or [None])[0]
        await _submit(press, bot, who, given, message)

    boxes: dict[str, Any] = {}
    if about is None:
        boxes["who"] = kit.pick("Who is it about?", kit.pick_member("Pick somebody"))
    boxes["words"] = kit.field("What happened?", "What did they do, and when?", long=True, most=1000)
    if message is None:
        boxes["link"] = kit.field("A link to proof", "https://", most=500, needed=False)
    boxes["files"] = kit.upload("Screenshots or clips", most=5, about="Up to 5. Only staff see them.")
    title = f"Report {about.display_name}" if about is not None else "Report somebody"
    await interaction.response.send_modal(kit.Form(title, sent, **boxes))


def _may_report(player: Any, who: Any) -> None:
    if who is None:
        raise Refused("Pick who it's about")
    if who.id == player.id:
        raise Refused("You can't report yourself")


async def _submit(interaction: Any, bot: Any, who: Any, given: dict[str, Any], message: Any) -> None:
    guild, player, database = interaction.guild, interaction.user, bot.database
    _may_report(player, who)
    link = getattr(message, "jump_url", "") or given.get("link") or ""
    if link and not is_http_url(link):
        raise Refused("That isn't a web address", "A link starts with https://. Send the report again.")
    ten = (utcnow() - timedelta(minutes=10)).isoformat()
    with database.connect() as db:
        lately = db.execute(
            "SELECT COUNT(*) FROM reports WHERE guild_id=? AND reporter_id=? AND created_at>=?",
            (guild.id, player.id, ten),
        ).fetchone()[0]
    if lately >= AT_ONCE:
        raise Refused(
            "Give staff a moment", f"You sent {AT_ONCE} reports in 10 minutes. Is it urgent? Open a ticket."
        )
    channel = channel_of(bot, guild)
    if channel is None:
        raise Refused("Reports are off", "Open a ticket and tell staff there.")
    await interaction.response.defer(ephemeral=True, thinking=True)
    with database.connect() as db:
        number = db.execute(
            "INSERT INTO reports(guild_id, target_id, reporter_id, words, proof, said, created_at) "
            "VALUES (?,?,?,?,?,?,?)",
            (
                guild.id,
                who.id,
                player.id,
                given["words"],
                link,
                str(getattr(message, "content", "") or "")[:500],
                utcnow().isoformat(),
            ),
        ).lastrowid
    try:
        there = await posting.publish(channel, staff_card(bot, _row(database, number), guild))
    except discord.HTTPException as error:
        log.warning("A report on server %s could not be posted: %s", guild.id, error)
        with database.connect() as db:
            db.execute("DELETE FROM reports WHERE report_id=?", (number,))
        raise Refused(
            "Staff didn't get it", "Something is wrong with their channel. Open a ticket instead."
        ) from None
    _write(database, number, channel_id=channel.id, message_id=there.id)
    files = given.get("files") or []
    if files:
        await bot.tickets.live.put_files(channel, player.id, files)
    about = {
        "target_id": who.id,
        "reason": given["words"][:1000],
        "proof_link": link or None,
        "files": [one.filename for one in files],
        "channel_id": channel.id,
    }
    database.audit(guild.id, None, player.id, "report_submitted", json.dumps(about))
    await kit.answer(
        interaction,
        kit.notice("ok", "Staff have it", "Only they can read it. You hear from me when they looked at it."),
    )


# ---------------------------------------------------------------- staff


def handled_form(guild: Any, row: Any, sent: Any) -> kit.Form:
    reporter = guild.get_member(row["reporter_id"])
    name = kit.clip(reporter.display_name, 20) if reporter else "them"
    return kit.Form(
        "Handled",
        sent,
        words=kit.field(
            f"Tell {name} something",
            "For example: we took care of it, thank you",
            long=True,
            most=500,
            needed=False,
            about="They hear that staff looked at it either way.",
        ),
    )


def staff_card(bot: Any, row: Any, guild: Any = None) -> kit.Card:
    """One report in the staff channel. Its buttons work for a month, also after a restart."""
    number = row["report_id"]
    guild = guild or bot.get_guild(row["guild_id"])

    async def look(interaction: Any) -> None:
        for_staff(bot, interaction.user)
        who = interaction.guild.get_member(row["target_id"])
        if who is None:
            try:
                who = await interaction.client.fetch_user(row["target_id"])
            except discord.HTTPException:
                raise Refused("They're gone", "Discord doesn't know this account any more.") from None
        pages = MemberPages(bot, interaction.guild, interaction.user, who=who)
        pages.guards = (lambda press: for_staff(bot, press.user),)
        await pages.show(interaction, pages.member)

    async def handled(interaction: Any) -> None:
        for_staff(bot, interaction.user)

        async def sent(press: Any, given: dict[str, Any]) -> None:
            for_staff(bot, press.user)
            await press.response.defer()
            await settle(bot, press.guild, press.user, number, given["words"])

        await interaction.response.send_modal(handled_form(guild or interaction.guild, row, sent))

    done = row["handled_by"]
    return kit.Card(
        f"### 🚨 Report {number}",
        f"**About:** <@{row['target_id']}>\n**From:** <@{row['reporter_id']}>, {timestamp_marker(row['created_at'])}",
        kit.quote(kit.escape(row["words"])),
        f"**The message**\n{kit.quote(kit.escape(row['said']))}" if row["said"] else None,
        f"**Proof:** {row['proof']}" if row["proof"] else None,
        kit.divider(),
        f"✅ **Handled** by <@{done}>"
        + (f"\n{kit.quote(kit.escape(row['answer']))}" if row["answer"] else "")
        if done
        else None,
        kit.row(
            None
            if done
            else kit.button(
                "Handled", handled, style="green", emoji="✅", id=f"spinback:report:done:{number}"
            ),
            kit.button("Look them up", look, emoji="🔎", id=f"spinback:report:look:{number}"),
        ),
        colour=SUCCESS if done else DANGER,
        timeout=None,
    )


async def settle(bot: Any, guild: Any, member: Any, number: int, words: str) -> None:
    """Staff are done with it: the card says so, and whoever wrote it hears about it."""
    row = _row(bot.database, number)
    if row is None or row["handled_by"]:
        raise Refused("Somebody was faster", "This report is handled already.", kind="info")
    _write(bot.database, number, handled_by=member.id, answer=words)
    bot.database.audit(
        guild.id, None, member.id, "report_handled", json.dumps({"report": number, "words": words[:200]})
    )
    row = _row(bot.database, number)
    channel = guild.get_channel(row["channel_id"])
    if channel is not None:
        try:
            await posting.publish_again(channel, staff_card(bot, row, guild), row["message_id"])
        except discord.HTTPException as error:
            log.info("Could not change report %s: %s", number, error)
    player = guild.get_member(row["reporter_id"])
    if player is not None:
        news = kit.Card(
            "### ✅ Staff looked at your report",
            f"It was about <@{row['target_id']}> on {kit.escape(guild.name)}. Thank you for telling us.",
            kit.quote(kit.escape(words)) if words else None,
            colour=SUCCESS,
        )
        background.later(player.send(view=news), "telling a player about their report")


def listeners(bot: Any) -> list[kit.Card]:
    """The cards whose buttons have to work after a restart."""
    ensure_table(bot.database)
    since = (utcnow() - REMEMBERED).isoformat()
    with bot.database.connect() as db:
        rows = db.execute("SELECT * FROM reports WHERE created_at>=?", (since,)).fetchall()
    return [staff_card(bot, row) for row in rows]
