"""The buttons under a ticket, and the staff tools: one private panel with everything staff can do with it.

Under every ticket there are two rows:

    Not claimed   Close ticket   Rename ticket   🛒 View purchases
    📍 Teleport   ➕ Add staff   🛠️ Staff tools

The player can use Close ticket, View purchases and Add staff (it calls staff); the others are for staff.

What the buttons do is in actions.py. The /ticket commands open the same panel.
"""

from __future__ import annotations

import logging
from functools import partial
from typing import Any

import discord

from spinback.core.utils import PRIORITIES, PRIORITY_LABELS
from spinback.staff.stats import row_value
from spinback.tickets import actions, cards, saved_replies
from spinback.tickets.closing import KEEP_OPEN_ID
from spinback.ui import kit
from spinback.ui.kit import Refused, done
from spinback.ui.panel import Panel

log = logging.getLogger(__name__)

NO_AI = ("The AI helper isn't set up", "Add a free `GROQ_API_KEY` in Railway Variables.")

REASONS = (
    ("Solved", "solved", "", "✅"),
    ("Question answered", "answered", "", "💬"),
    ("No answer from the player", "silent", "", "🕒"),
    ("Opened by mistake", "mistake", "", "↩️"),
    ("Wrong place", "place", "It belongs somewhere else", "📍"),
    ("Something else", "other", "Write it below", "✏️"),
)


# ---------------------------------------------------------------- the buttons under a ticket


async def get_staff(service: Any, interaction: discord.Interaction) -> None:
    actions.ticket(service, interaction.channel)
    await interaction.response.defer(ephemeral=True)
    await kit.answer(interaction, await actions.call_staff(service, interaction.channel, interaction.user))


async def close(service: Any, interaction: discord.Interaction) -> None:
    """Staff say how it ended. For the player it closes by itself after a few seconds."""
    row = actions.ticket(service, interaction.channel)
    if interaction.user.id != row["owner_id"] and actions.is_staff(service, interaction.user):
        await interaction.response.send_modal(close_form(service))
        return
    await interaction.response.defer(ephemeral=True)
    said = await actions.close_or_ask(service, interaction.channel, interaction.user)
    if said is not None:
        await kit.answer(interaction, said)


async def claim(service: Any, interaction: discord.Interaction) -> None:
    """Take the ticket. The new handler also gets to read what it is about, if there is an AI to sum it up."""
    panel = for_staff(service, interaction)
    pressed = interaction.type is discord.InteractionType.component
    await interaction.response.defer(**({} if pressed else {"ephemeral": True}))
    said = await actions.take(service, interaction.channel, interaction.user)
    if not pressed:  # everybody sees who has it now; a command wants an answer of its own
        await kit.answer(interaction, said)
    await panel.catch_up(interaction)


def for_staff(service: Any, interaction: discord.Interaction) -> StaffTools:
    """The staff tools of the ticket somebody is in. Raises Refused for players, and outside a ticket."""
    actions.ticket(service, interaction.channel)
    actions.staff_only(service, interaction.user)
    return StaffTools(service, interaction.channel, interaction.user)


async def open_tools(service: Any, interaction: discord.Interaction) -> None:
    await for_staff(service, interaction).show(interaction)


async def add_staff(service: Any, interaction: discord.Interaction) -> None:
    """Staff pick a colleague. For the player it calls staff."""
    row = actions.ticket(service, interaction.channel)
    if interaction.user.id != row["owner_id"] and actions.is_staff(service, interaction.user):
        panel = for_staff(service, interaction)
        await panel.show(interaction, panel.helper)
        return
    await get_staff(service, interaction)


async def rename(service: Any, interaction: discord.Interaction) -> None:
    panel = for_staff(service, interaction)
    await interaction.response.send_modal(panel.name_form())


async def purchases(service: Any, interaction: discord.Interaction) -> None:
    actions.ticket(service, interaction.channel)
    await interaction.response.defer(ephemeral=True)
    await kit.answer(interaction, await actions.purchases(service, interaction.channel, interaction.user))


async def teleport(service: Any, interaction: discord.Interaction) -> None:
    panel = for_staff(service, interaction)
    await panel.show(interaction, panel.teleport)


async def keep_open(service: Any, interaction: discord.Interaction) -> None:
    """During the seconds before a ticket closes."""
    await kit.answer(interaction, service.keep_open(interaction.channel.id, interaction.user))


async def check_in(service: Any, interaction: discord.Interaction) -> None:
    await kit.answer(interaction, await actions.check_in(service, interaction.channel, interaction.user))


async def not_yet(service: Any, interaction: discord.Interaction) -> None:
    """The player's answer when staff asked whether their ticket can be closed."""
    await check_in(service, interaction)
    await kit.take_buttons_off(interaction.message)


def can_close_buttons(service: Any) -> discord.ui.ActionRow:
    """Under the question whether a ticket can be closed."""
    return kit.row(
        kit.button(
            "Yes, close it",
            partial(close, service),
            style="green",
            emoji="✅",
            id="spinback:ticket:close-any",
        ),
        kit.button("Not yet", partial(not_yet, service), id="spinback:ticket:not-yet"),
    )


def ticket_buttons(service: Any, row: Any = None) -> list[discord.ui.ActionRow]:
    """The two rows on a ticket's card. The first button takes the ticket, and rests once somebody has it."""

    def one(
        label: str, press: Any, name: str, emoji: str | None = None, style: str = "grey", off: bool = False
    ) -> kit.Button:
        return kit.button(
            label, partial(press, service), style=style, emoji=emoji, id=f"spinback:ticket:{name}", off=off
        )

    taken = row is not None and bool(row_value(row, "claimed_by"))
    return [
        kit.row(
            one("Claimed" if taken else "Not claimed", claim, "claim", off=taken),
            one("Close ticket", close, "close-any", style="red"),
            one("Rename ticket", rename, "rename"),
            one("View purchases", purchases, "purchases", "🛒"),
        ),
        kit.row(
            one("Teleport", teleport, "teleport", "📍"),
            one("Add staff", add_staff, "add-staff", "➕"),
            one("Staff tools", open_tools, "tools", "🛠️"),
        ),
    ]


def listeners(service: Any) -> kit.Card:
    """Listens for presses on every ticket's card and on the questions in a ticket, also after a restart."""
    asked = kit.row(
        kit.button("Not yet", partial(not_yet, service), id="spinback:ticket:not-yet"),
        kit.button("Keep it open", partial(keep_open, service), id=KEEP_OPEN_ID),
    )
    return kit.Card(*ticket_buttons(service), asked, timeout=None)


def old_buttons(service: Any) -> kit.Card:
    """The buttons tickets had before, for messages that couldn't be changed."""
    old = (
        ("Staff claim", "claim", claim),
        ("Urgent help", "urgent", get_staff),
        ("Check in", "keep-open", check_in),
        ("Request staff", "request-staff", get_staff),
        ("Request closure", "request-close", close),
        ("Staff close", "close", close),
        ("Get staff", "get-staff", get_staff),
    )
    return kit.Card(
        *kit.rows(
            *(
                kit.button(label, partial(press, service), id=f"spinback:ticket:{name}")
                for label, name, press in old
            )
        ),
        timeout=None,
    )


# ---------------------------------------------------------------- closing


def _reason(ended: str | None, words: str) -> str:
    """What the player reads: "Solved", "Solved. Your Gems are back." or only the words."""
    picked = next((label for label, value, *_ in REASONS if value == ended), "")
    if ended == "other":
        return words or "Closed by staff"
    return f"{picked}. {words}" if words else picked


def close_form(service: Any) -> kit.Form:
    async def sent(interaction: discord.Interaction, given: dict[str, Any]) -> None:
        actions.ticket(service, interaction.channel)
        actions.staff_only(service, interaction.user)
        await interaction.response.defer(ephemeral=True, thinking=True)
        await service.close(interaction.channel, interaction.user, _reason(**given))

    return kit.Form(
        "Close this ticket",
        sent,
        ended=kit.choice("How did it end?", REASONS, hint="Pick one"),
        words=kit.field(
            "Anything to add?", "The player gets to read this", long=True, needed=False, most=500
        ),
    )


def ask_form(service: Any, player: bool) -> kit.Form:
    """Asks for the ticket to be closed: the player asks staff, and staff ask the player."""

    async def sent(interaction: discord.Interaction, given: dict[str, Any]) -> None:
        channel, member, why = interaction.channel, interaction.user, given["why"]
        await interaction.response.defer(ephemeral=True, thinking=True)
        if player:
            said = await actions.ask_to_close(service, channel, member, why)
        else:
            said = await actions.ask_player(service, channel, member, why, can_close_buttons(service))
        await kit.answer(interaction, said)

    return kit.Form(
        "Ask to close this ticket",
        sent,
        why=kit.field(
            "Why can it be closed?",
            "It works again, thanks" if player else "Your kit is back in your inventory",
            long=True,
            least=1,
            most=500,
            about="Staff read this." if player else "The player reads this and can close it with one press.",
        ),
    )


# ---------------------------------------------------------------- the staff tools


class StaffTools(Panel):
    """Everything about one ticket for one member of staff."""

    def __init__(self, service: Any, channel: Any, member: Any) -> None:
        self.service, self.channel, self.member = service, channel, member
        self.words = ""  # what the AI said, or the answer that is about to be sent
        self.reply = ""  # the saved reply that is open
        super().__init__()

    @property
    def row(self) -> Any:
        return actions.ticket(self.service, self.channel)

    @property
    def ai(self) -> bool:
        return self.service.assistant is not None and self.service.assistant.available

    def home(self) -> kit.Card:
        row = self.row
        db, holder = self.service.db, row["claimed_by"]
        if holder is None:
            who, change = "Nobody yet", kit.button("Claim", self.do(self._take), style="blue", emoji="✋")
        elif holder == self.member.id:
            who, change = "You", kit.button("Hand it back", self.do(self._hand_back), emoji="↩️")
        else:
            who, change = f"<@{holder}>", kit.button("Take over", self.do(self._take), emoji="✋")
        notes = len(db.ticket_notes(row["guild_id"], row["ticket_id"], 25))
        before = db.player_history(row["guild_id"], row["owner_id"], exclude=row["ticket_id"]).total
        state = db.ticket_ai(row["ticket_id"])
        on = not (state["paused"] or state["handed_off_at"])
        helps = (
            "Off in this ticket"
            if not on
            else "Quiet, somebody has this ticket"
            if holder
            else "Answers the player"
        )
        return self.card(
            f"## 🛠️ Staff tools\n-# Ticket `{row['ticket_id']}` of <@{row['owner_id']}>",
            kit.divider(),
            kit.setting("Handled by", who, change),
            kit.setting(
                "Priority",
                PRIORITY_LABELS.get(row["priority"], row["priority"]),
                kit.button("Change", self.go(self.priority)),
            ),
            kit.setting("AI helper", helps, kit.button("Turn off" if on else "Turn on", self.switch_ai))
            if self.ai
            else None,
            kit.setting(
                "Staff notes",
                kit.plural(notes, "note") if notes else "None yet",
                kit.button("Read", self.go(self.notes), off=not notes),
            ),
            kit.setting(
                "Player",
                kit.plural(before, "earlier ticket") if before else "This is their first ticket",
                kit.button("Look back", self.go(self.history), off=not before),
            ),
            kit.divider(),
            kit.row(
                kit.button("AI summary", self.summarise, emoji="🧠"),
                kit.button("Draft a reply", self.write, emoji="✏️"),
                kit.button("Translate", self._translate, emoji="🌐"),
            )
            if self.ai
            else None,
            kit.row(
                kit.button("Saved replies", self.go(self.saved), emoji="📋"),
                kit.button("Add a note", self.ask(self.note_form), emoji="📝"),
                kit.button("People", self.go(self.people), emoji="👥"),
                kit.button("Transfer", self.go(self.giving), emoji="🔁"),
            ),
            kit.row(
                kit.button(
                    "Close ticket", self.ask(lambda: close_form(self.service)), style="red", emoji="🔒"
                )
            ),
        )

    # ------------------------------------------------------------ who handles it, and how urgent it is

    async def _take(self, _interaction: Any) -> str:
        return await actions.take(self.service, self.channel, self.member, over=True)

    async def _hand_back(self, _interaction: Any) -> str:
        return await actions.hand_back(self.service, self.channel, self.member)

    async def switch_ai(self, interaction: Any) -> None:
        """Off when it's on in this ticket, and the other way round."""

        async def work(_interaction: Any) -> str:
            if not self.ai:
                raise Refused(*NO_AI)
            state = self.service.db.ticket_ai(self.row["ticket_id"])
            on = bool(state["paused"] or state["handed_off_at"])
            return await actions.switch_ai(self.service, self.channel, on, self.member)

        await self.do(work, self.home)(interaction)

    def priority(self) -> kit.Card:
        now = self.row["priority"]

        def one(value: str) -> kit.Button:
            emoji, name = PRIORITY_LABELS[value].split(" ", 1)

            async def picked(_interaction: Any) -> str:
                return await actions.set_priority(self.service, self.channel, value, self.member)

            return kit.button(name, self.do(picked, self.home), emoji=emoji, off=value == now)

        return self.card(
            "## ⏱️ How urgent is it?",
            f"It's {PRIORITY_LABELS.get(now, now)} now. The colour stands in front of the channel's name, and staff see "
            "the most urgent tickets first.",
            kit.row(*map(one, PRIORITIES)),
            self.back(),
        )

    def name_form(self) -> kit.Form:
        async def work(_interaction: Any, given: dict[str, Any]) -> str:
            return await actions.rename(self.service, self.channel, given["name"], self.member)

        async def sent(interaction: Any, given: dict[str, Any]) -> None:
            await interaction.response.defer(ephemeral=True, thinking=True)
            await kit.answer(interaction, await work(interaction, given))

        return kit.Form(
            "Rename this ticket",
            sent,
            name=kit.field(
                "New name",
                "For example missing-gems",
                value=row_value(self.row, "channel_name") or "",
                needed=False,
                most=80,
                about="The colour of the priority stays in front. Empty gives the usual name back.",
            ),
        )

    def teleport(self) -> kit.Card:
        def one(bring: bool) -> Any:
            async def work(_interaction: Any) -> str:
                return await actions.teleport(self.service, self.channel, self.member, bring=bring)

            return self.do(work, self.home, busy="Teleporting")

        return self.card(
            "## 📍 Teleport",
            f"Both you and <@{self.row['owner_id']}> have to be on the Rust server, with your gamer tags linked.",
            kit.row(
                kit.button("Go to the player", one(False), style="blue", emoji="📍"),
                kit.button("Bring them to me", one(True)),
            ),
            self.back(),
        )

    # ------------------------------------------------------------ what the AI can do

    async def _ask_ai(self, what: str, *more: Any) -> str:
        row = self.row
        if not self.ai:
            raise Refused(*NO_AI)
        try:
            words = await getattr(self.service.assistant, what)(self.channel, row, *more)
        except Exception as error:  # whatever the AI's own service says is wrong
            log.warning("The AI could not %s ticket %s: %s", what, row["ticket_id"], error)
            raise Refused("The AI helper couldn't do that", str(error)[:300]) from None
        if not (words or "").strip():
            raise Refused("There's nothing to work with yet", "Nobody has written in this ticket.")
        return kit.clip(words.strip(), 3500)

    async def catch_up(self, interaction: Any) -> None:
        """Right after claiming: what the ticket is about. Without an AI there's nothing to add."""
        assistant = self.service.assistant
        if not self.ai or not assistant.enabled_for(self.row["guild_id"]):
            return
        try:
            self.words = await self._ask_ai("summarise")
        except Refused:
            return
        await self.show(interaction, self.summary)

    async def summarise(self, interaction: Any) -> None:
        async def work(_interaction: Any) -> None:
            self.words = await self._ask_ai("summarise")

        await self.do(work, self.summary, busy="Reading the ticket")(interaction)

    def summary(self) -> kit.Card:
        return self.card(
            "## 🧠 What it's about",
            self.words,
            kit.row(kit.button("Draft a reply", self.write, style="blue", emoji="✏️"), self.back_button()),
        )

    async def write(self, interaction: Any) -> None:
        async def work(_interaction: Any) -> None:
            self.words = await self._ask_ai("draft")

        await self.do(work, self.draft, busy="Writing a draft")(interaction)

    def draft(self) -> kit.Card:
        return self.card(
            "## ✏️ A draft for you",
            kit.quote(self.words),
            "Read it through first. The player gets it under your name.",
            kit.row(
                kit.button("Send it", self.do(self._send, self.home), style="green", emoji="📤"),
                kit.button("Change it first", self.ask(self._answer_form), emoji="✏️"),
                kit.button("Another one", self.write, emoji="🔄"),
                self.back_button(),
            ),
        )

    async def _send(self, _interaction: Any) -> str:
        return await actions.say(self.service, self.channel, self.member, self.words)

    def _answer_form(self) -> kit.Form:
        async def work(_interaction: Any, given: dict[str, Any]) -> str:
            return await actions.say(self.service, self.channel, self.member, given["words"])

        return kit.Form(
            "Your answer",
            self.do(work, self.home),
            words=kit.field("Your answer", value=self.words, long=True, least=1, most=2000),
        )

    async def _translate(self, interaction: Any) -> None:
        async def work(_interaction: Any) -> None:
            words = await self._ask_ai("translate")
            if words.strip(" .").upper() == "ENGLISH":
                raise Refused("The player writes in English", "There's nothing to translate.", kind="info")
            self.words = words

        await self.do(work, self.translation, busy="Translating")(interaction)

    def translation(self) -> kit.Card:
        return self.card(
            "## 🌐 In English",
            kit.quote(self.words),
            kit.row(
                kit.button("Reply in their language", self.ask(self._foreign_form), style="blue", emoji="💬"),
                self.back_button(),
            ),
        )

    def _foreign_form(self) -> kit.Form:
        async def work(_interaction: Any, given: dict[str, Any]) -> str:
            english = given["words"]
            words = await self._ask_ai("translate_reply", english)
            same = " ".join(words.split()).lower() == " ".join(english.split()).lower()
            await actions.say(
                self.service,
                self.channel,
                self.member,
                words,
                "" if same else f"In English: {kit.clip(english, 1500)}",
            )
            return done("Sent", "It's in the ticket in their language.")

        return kit.Form(
            "Reply in their language",
            self.do(work, self.home, busy="Translating your answer"),
            words=kit.field(
                "Your answer, in English",
                "It's translated and sent under your name",
                long=True,
                least=1,
                most=1500,
            ),
        )

    # ------------------------------------------------------------ saved replies

    def saved(self) -> kit.Card:
        found = saved_replies.all_replies(self.service.db, self.channel.guild.id)

        async def picked(interaction: Any, values: list[str]) -> None:
            self.reply = values[0]
            await self.show(interaction, self.preview)

        return self.card(
            "## 📋 Saved replies",
            "Answers for questions that come up a lot. Pick one to read it first."
            if found
            else "There are none yet. Add the first one with **New reply**.",
            kit.menu("Pick a reply", [(name, name, " ".join(body.split())) for name, body in found], picked),
            kit.row(kit.button("New reply", self.ask(self._reply_form), emoji="➕"), self.back_button()),
        )

    def preview(self) -> kit.Card:
        body = saved_replies.get_reply(self.service.db, self.channel.guild.id, self.reply)
        if body is None:
            return self.saved()
        self.words = saved_replies.fill(body, self.row["owner_id"], self.member.display_name)
        return self.card(
            f"## 📋 {kit.escape(self.reply)}",
            kit.quote(self.words),
            kit.row(
                kit.button("Send it", self.do(self._send, self.home), style="green", emoji="📤"),
                kit.button("Change it first", self.ask(self._answer_form), emoji="✏️"),
                kit.button(
                    "Remove",
                    self.sure(
                        "Remove this reply?",
                        f"**{kit.escape(self.reply)}** goes away for everyone on staff.",
                        "Remove it",
                        self._remove_reply,
                        self.saved,
                    ),
                    emoji="🗑️",
                ),
                self.back_button(self.saved),
            ),
        )

    async def _remove_reply(self, _interaction: Any) -> str:
        saved_replies.delete_reply(self.service.db, self.channel.guild.id, self.reply)
        return done("Removed")

    def _reply_form(self) -> kit.Form:
        async def work(_interaction: Any, given: dict[str, Any]) -> str:
            try:
                name = saved_replies.save_reply(
                    self.service.db, self.channel.guild.id, given["name"], given["words"], self.member.id
                )
            except ValueError as error:
                raise Refused("It wasn't saved", str(error)) from None
            return done("Saved", f"**{kit.escape(name)}** is in the list for everyone on staff.")

        return kit.Form(
            "New saved reply",
            self.do(work, self.saved),
            name=kit.field("Name", "What staff pick from the list", least=1, most=saved_replies.NAME_CHARS),
            words=kit.field(
                "Message",
                "Thanks {player}, this is fixed now. {staff}",
                long=True,
                least=1,
                most=saved_replies.BODY_CHARS,
                about="{player} becomes the player's name and {staff} yours.",
            ),
        )

    # ------------------------------------------------------------ notes and earlier tickets

    def notes(self) -> kit.Card:
        row = self.row
        return self.card(
            "## 📝 Staff notes",
            cards.note_lines(self.service.db.ticket_notes(row["guild_id"], row["ticket_id"]))
            or "There are none yet. The player never sees what you write here.",
            kit.row(
                kit.button("Add a note", self.ask(self.note_form), style="blue", emoji="📝"),
                self.back_button(),
            ),
        )

    def note_form(self) -> kit.Form:
        async def work(_interaction: Any, given: dict[str, Any]) -> str:
            return actions.write_note(self.service, self.channel, given["words"], self.member)

        return kit.Form(
            "Staff note",
            self.do(work, self.notes),
            words=kit.field("Only staff can read this", long=True, least=1, most=500),
        )

    def history(self) -> kit.Card:
        row = self.row
        past = self.service.db.player_history(row["guild_id"], row["owner_id"], exclude=row["ticket_id"])
        return self.card(
            f"## 📜 Earlier tickets\nof <@{row['owner_id']}>", cards.history_lines(past), self.back()
        )

    # ------------------------------------------------------------ other people

    def _picked(self, work: Any, then: Any) -> Any:
        async def run(_interaction: Any, values: list[Any]) -> str:
            member = values[0] if values else None
            if not isinstance(member, discord.Member):
                raise Refused("They aren't on this server", "Pick somebody else.")
            return await work(member)

        return self.do(run, then)

    def people(self) -> kit.Card:
        """Who can see the ticket besides the player and staff, with a menu to let somebody in and one to take them
        out again."""

        async def let_in(member: Any) -> str:
            return await actions.let_in(self.service, self.channel, member, self.member)

        async def let_out(_interaction: Any, values: list[str]) -> str:
            member = self.channel.guild.get_member(int(values[0]))
            if member is None:
                raise Refused("They left the server", "They can't see this ticket any more.", kind="info")
            return await actions.let_out(self.service, self.channel, member, self.member)

        guests = actions.guests(self.channel, self.row)
        mentions = [guest.mention for guest in guests[:20]]
        return self.card(
            "## 👥 Who can see this ticket",
            f"The player, staff and {kit.in_words(mentions)} can see this ticket."
            if guests
            else "Only the player and staff can see this ticket.",
            kit.pick_member("Let somebody in", self._picked(let_in, self.people)),
            kit.menu(
                "Take somebody out",
                [(guest.display_name, str(guest.id)) for guest in guests],
                self.do(let_out, self.people),
            ),
            self.back(),
        )

    def helper(self) -> kit.Card:
        async def work(member: Any) -> str:
            return await actions.add_staff(self.service, self.channel, member, self.member)

        return self.card(
            "## ➕ Add staff",
            "Who should help in this ticket? They get a ping here.",
            kit.pick_member("Pick someone from staff", self._picked(work, self.home)),
            self.back(),
        )

    def giving(self) -> kit.Card:
        async def work(member: Any) -> str:
            return await actions.take(self.service, self.channel, member, by=self.member)

        return self.card(
            "## 🔁 Give this ticket to someone else",
            "They get a ping, and the player hears who helps them from now on.",
            kit.pick_member("Who takes it?", self._picked(work, self.home)),
            self.back(),
        )
