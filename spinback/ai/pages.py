"""The AI helper's staff page (/ai setup, info and status): on or off, what it should know, how it's doing, and the
questions it couldn't answer."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

from spinback.ai import ai_log, channel_knowledge, learning
from spinback.ui import kit
from spinback.ui.panel import Panel

log = logging.getLogger(__name__)

PATIENCE = 1.5
"""Seconds a page waits for something slow. It goes on in the background and is there the next time."""
GAP_DAYS = 30
READING = "reading them now, look again in a moment"


async def _soon(work: Any) -> tuple[bool, Any]:
    """(whether it was there in time, what it gave)."""
    task = asyncio.ensure_future(work)
    done, _ = await asyncio.wait({task}, timeout=PATIENCE)
    if not done:
        task.add_done_callback(lambda late: late.cancelled() or late.exception())
        return False, None
    if task.exception():
        log.warning("The AI page could not read something: %s", task.exception())
        return True, None
    return True, task.result()


class AiPages(Panel):
    def __init__(self, bot: Any, guild: Any) -> None:
        self.bot, self.guild = bot, guild
        super().__init__()

    @property
    def settings(self) -> dict[str, Any]:
        return self.bot.database.ai_settings(self.guild.id)

    def _gaps(self) -> list[tuple[str, int]]:
        return learning.knowledge_gaps(self.bot.database, self.guild.id, days=GAP_DAYS, limit=15)

    def state(self) -> str:
        """How it's doing, in one line."""
        helper = self.bot.assistant
        if not helper.available:
            return "🔴 **No key:** add a free `GROQ_API_KEY` (console.groq.com) to the bot's Variables in Railway"
        if not self.settings["enabled"]:
            return "⚫ **Off:** staff answer every ticket themselves"
        if helper.problem:
            return f"🟡 **Last problem:** {kit.escape(helper.problem)}"
        return "🟢 **Working:** it answers players until staff take the ticket"

    def home(self) -> kit.Card:
        now, gaps = self.settings, self._gaps()
        notes = len(str(now["knowledge"]))
        there = self.guild.get_channel(now["log_channel"] or 0)
        return self.card(
            "## 🤖 AI helper",
            self.state(),
            kit.setting(
                "Answers in tickets",
                "Players get an answer at once and can keep asking until staff take over.",
                kit.toggle(bool(now["enabled"]), self.do(self._switch)),
            ),
            kit.setting(
                "What it should know",
                f"{kit.plural(notes, 'letter')} about your server"
                if notes
                else "Nothing yet. Tell it about your server.",
                kit.button("Write", self.ask(self.notes_form), emoji="✏️"),
            ),
            kit.setting(
                "What it didn't know",
                f"{kit.plural(len(gaps), 'question')} in the last {GAP_DAYS} days"
                if gaps
                else "Nothing lately.",
                kit.button("Teach it", self.go(self.gaps), off=not gaps),
            ),
            kit.setting(
                "How it's doing",
                "What it reads, its limits and its service.",
                kit.button("Look", self.go(self.status)),
            ),
            kit.divider(),
            f"**Everything it does is logged in:** {there.mention if there else 'the ticket log, until you switch it on'}",
            banner="ai",
        )

    async def _switch(self, interaction: Any) -> str:
        database, on = self.bot.database, not self.settings["enabled"]
        by = interaction.user.id
        database.set_ai_settings(self.guild.id, enabled=on, actor_id=by)
        database.audit(self.guild.id, None, by, "ai_settings", json.dumps({"enabled": on}))
        if not on:
            return kit.done("The AI helper is off", "Its log channel stays.")
        channel = await ai_log.ensure_channel(self.guild, database, actor_id=by)
        if channel is None:
            return kit.problem(
                "It's on, without a log channel", "Give me **Manage Channels**, then switch it again."
            )
        return kit.done("The AI helper is on", f"What it does is in <#{channel.id}>.")

    def notes_form(self) -> kit.Form:
        async def save(interaction: Any, given: dict[str, Any]) -> str:
            by = interaction.user.id
            self.bot.database.set_ai_settings(self.guild.id, knowledge=given["notes"], actor_id=by)
            self.bot.database.audit(self.guild.id, None, by, "ai_info_updated")
            return kit.done("Saved", "It uses this from its next answer on.")

        return kit.Form(
            "What the AI helper knows",
            self.do(save, self.home),
            notes=kit.field(
                "What should it know?",
                "Servers, wipe days, group limits, how to link a gamer tag",
                value=str(self.settings["knowledge"]),
                long=True,
                most=4000,
                needed=False,
            ),
        )

    def gaps(self) -> kit.Card:
        found = self._gaps()
        lines = [
            f"- {kit.escape(kit.clip(question, 180))}" + (f" (asked {times} times)" if times > 1 else "")
            for question, times in found
        ]

        async def teach(interaction: Any, picked: list[str]) -> None:
            question = found[int(picked[0])][0]
            await interaction.response.send_modal(ai_log.teach_form(self.bot.database, question))

        return self.card(
            "## 🤖 What it didn't know",
            f"Questions from the last {GAP_DAYS} days. Give it the answer once, and it knows it in the next ticket.",
            "\n".join(lines) or "It knew an answer to everything.",
            kit.menu("Teach it the answer to…", [(q, n) for n, (q, _times) in enumerate(found)], teach),
            self.back(),
        )

    async def status(self) -> kit.Card:
        helper = self.bot.assistant
        service = helper.settings.provider_info
        channels, rules = await asyncio.gather(self._channels(), self._rules())
        return self.card(
            "## 🤖 How the AI helper is doing",
            self.state(),
            "\n".join(
                (
                    f"**Service:** {service.name}{' (free)' if service.free else ''}, {kit.code(helper.model)}",
                    f"**Answers in one ticket:** up to {helper.settings.max_replies}, then staff take over",
                    f"**Game bot:** {'linked, it knows gamer tags and clans' if self.bot.rce.configured else 'not linked'}",
                    f"**Reads your channels:** {channels}",
                    f"**Rules from the game bot:** {rules}",
                    f"**Players who make fun of it:** {self._fun()}",
                )
            ),
            self.back(),
        )

    async def _channels(self) -> str:
        if not channel_knowledge.configured()[0]:
            return "off (`AI_KNOWLEDGE_CHANNELS`)"
        there, _ = await _soon(self.bot.assistant.channels.ensure(self.guild))
        if not there:
            return READING
        names, stamp = self.bot.assistant.channels.status(self.guild.id)
        if not names:
            return "none found. It looks for channels like #rules or #announcements where members can't write"
        return ", ".join(f"#{name}" for name in names) + (f", read <t:{int(stamp)}:R>" if stamp else "")

    async def _rules(self) -> str:
        if not self.bot.rce.configured:
            return "none, the game bot isn't linked"
        there, text = await _soon(self.bot.rce.ensure_rules(self.guild.id))
        if not there:
            return READING
        return kit.plural(text.count("Rule set: "), "set") if text else "none yet"

    def _fun(self) -> str:
        helper = self.bot.assistant
        if helper.mock_timeout_minutes <= 0:
            return f"{kit.plural(helper.mock_warnings, 'warning')}, no time-out"
        length = f"time-out of {kit.lasting(helper.mock_timeout_minutes)}"
        said = (
            f"{kit.plural(helper.mock_warnings, 'warning')}, then a {length}"
            if helper.mock_warnings
            else length
        )
        if not self.guild.me.guild_permissions.moderate_members:
            said += " (I need **Time Out Members** for that)"
        return said
