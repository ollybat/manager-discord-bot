"""The /ticket commands, the list of open tickets and !mytickets (commands/tickets.py and tickets/queue.py)."""

import unittest
from datetime import timedelta
from types import SimpleNamespace
from unittest import mock

import discord

import cards
from spinback.commands import tickets as commands
from spinback.core import background
from spinback.core.utils import utcnow
from spinback.tickets import actions, panel, queue, reply_tracker, tools
from spinback.ui import kit
from test_ticket_live import refuse
from test_ticket_tools import Helper, ToolsCase

COMMAND = discord.InteractionType.application_command


class CommandCase(ToolsCase):
    def setUp(self):
        super().setUp()
        self.bot = SimpleNamespace(tickets=self.service, database=self.db, user=self.server.me)
        patched = mock.patch.object(commands, "bot", self.bot)
        patched.start()
        self.addCleanup(patched.stop)

    async def use(self, command, by=None, channel=None):
        """Somebody from staff uses this command in the ticket. What can't be done shows as a card."""
        press = self.server.press(by or self.server.moderator, channel or self.channel, type=COMMAND)
        try:
            await command.callback(press)
        except kit.Refused as no:
            await kit.answer(press, no.card())
        await background.settled()
        return press


class TicketCommandTests(CommandCase):
    """Every command goes straight to the page of the staff tools it is about."""

    async def page(self, command, by=None):
        """The page a command opens."""
        press = await self.use(command, by=by)
        self.assertTrue(press.answers[-1]["ephemeral"])
        return press.answers[-1]["view"]

    def there(self):
        return self.server.press(self.server.moderator, self.channel)

    async def test_the_tools(self):
        self.assertIn("## 🛠️ Staff tools", cards.words(await self.page(commands.ticket_tools)))

    async def test_letting_somebody_in_and_out(self):
        friend = self.server.join(8, "Wren")
        card = await self.page(commands.ticket_add)
        self.assertIn("Only the player and staff can see this ticket.", cards.words(card))
        press = await cards.pick(card, [friend], self.there())
        self.assertIn("✅ **Added** <@8> can see this ticket", press.words())
        self.assertIn("The player, staff and <@8> can see this ticket.", press.words())
        self.assertIn("➕ <@50> added <@8> to this ticket.", self.channel.words())

        card = await self.page(commands.ticket_remove)
        self.assertEqual([o.label for o in cards.menu(card, 1).options], ["Wren"])
        press = await cards.pick(card, ["8"], self.there(), 1)
        self.assertIn("✅ **Removed** <@8> can't see this ticket any more", press.words())
        self.assertFalse(self.channel.can[8])

    async def test_claiming(self):
        press = await self.use(commands.ticket_claim)
        self.assertIn("This ticket is yours now", press.words())
        self.assertEqual(self.row["claimed_by"], 50)

    async def test_giving_it_away(self):
        card = await self.page(commands.ticket_transfer)
        press = await cards.pick(card, [self.server.owner], self.there())
        self.assertIn("<@100> has this ticket now", press.words())
        self.assertEqual(self.row["claimed_by"], 100)

    async def test_the_priority(self):
        card = await self.page(commands.ticket_priority)
        press = await cards.press(card, "Urgent", self.there())
        self.assertIn("✅ **Priority changed**. It's 🔴 Urgent now", press.words())
        self.assertEqual(self.row["priority"], "urgent")

    async def test_closing(self):
        press = await self.use(commands.ticket_close)
        self.assertEqual(press.response.modal.title, "Close this ticket")
        self.assertFalse(self.channel.deleted)

    async def test_the_player_asks_for_their_ticket_to_be_closed(self):
        press = await self.use(commands.ticket_requestclose, by=self.server.player)
        sent = self.server.press(self.server.player, self.channel)
        await cards.submit(press.response.modal, {"Why can it be closed?": "It *works* now"}, sent)
        self.assertIn("Staff will close it", sent.words())
        self.assertEqual(self.row["status"], "close_requested")
        self.assertIn("### 📣 The player is done\n", self.channel.words())
        self.assertIn("**Why:** It \\*works\\* now", self.channel.words())
        self.assertIn("owner_close_requested", self.audits())
        press = await self.use(commands.ticket_requestclose, by=self.server.player)
        self.assertIn("Staff know already", press.words())

    async def test_staff_ask_the_player_whether_it_can_be_closed(self):
        press = await self.use(commands.ticket_requestclose)
        sent = self.there()
        await cards.submit(press.response.modal, {"Why can it be closed?": "Your kit is back"}, sent)
        self.assertIn("✅ **Asked**. The player can close it with one press.", sent.words())
        self.assertIn(
            "### 🔒 Can this ticket be closed?\n<@7>, <@50> thinks it's solved.", self.channel.words()
        )
        self.assertIn("**Why:** Your kit is back", self.channel.words())
        asked = self.channel.messages[-1]
        self.assertEqual(cards.labels(asked.view), ["Yes, close it", "Not yet"])
        self.assertEqual([one.id for one in asked.sent["allowed_mentions"].users], [7])
        self.assertIn("close_requested", self.audits())

    async def test_the_player_can_say_not_yet(self):
        await actions.ask_player(
            self.service, self.channel, self.server.moderator, "Done", tools.can_close_buttons(self.service)
        )
        asked = self.channel.messages[-1]
        press = self.server.press(self.server.moderator, self.channel, message=asked)
        await cards.press(asked.view, "Not yet", press)
        self.assertIn("Only for the player", press.words())
        self.assertEqual(asked.edits, [])
        press = self.server.press(self.server.player, self.channel, message=asked)
        await cards.press(asked.view, "Not yet", press)
        self.assertIn("Your ticket stays open", press.words())
        self.assertEqual(self.row["status"], "open")
        self.assertNotIn("Not yet", str(asked.edits[-1]["view"].to_components()), "it's answered")

    async def test_only_the_player_and_staff_can_ask(self):
        press = await self.use(commands.ticket_requestclose, by=self.server.join(8, "Wren"))
        self.assertIn("Only for the player and staff", press.words())
        self.assertIsNone(press.response.modal)

    async def test_notes(self):
        press = await self.use(commands.ticket_note)
        sent = self.there()
        await cards.submit(press.response.modal, {"Only staff can read this": "Checked the logs"}, sent)
        self.assertIn("✅ **Note saved**. Only staff can read it.", sent.words())
        self.assertIn("Checked the logs", sent.words())
        words = cards.words(await self.page(commands.ticket_notes))
        self.assertIn("Checked the logs", words)
        self.assertEqual(self.channel.words(), "", "the player hears nothing about it")

    async def test_what_the_ai_can_do(self):
        self.service.assistant = Helper(summary="**Problem:** VIP missing", draft="Hi, sent it again!")
        press = await self.use(commands.ticket_summary)
        self.assertIn("## 🧠 What it's about\n**Problem:** VIP missing", press.words())
        press = await self.use(commands.ticket_draft)
        self.assertIn("> Hi, sent it again!", press.words())
        self.assertIn("Send it", cards.labels(press.answers[-1]["view"]))

    async def test_switching_the_ai_off_and_on(self):
        press = await self.use(commands.ticket_assistant)
        self.assertIn("The AI helper isn't set up", press.words())
        self.service.assistant = Helper()
        press = await self.use(commands.ticket_assistant)
        self.assertIn("The AI helper is off here", press.words())
        self.assertTrue(self.db.ticket_ai("AB12CD34")["paused"])
        press = await self.use(commands.ticket_assistant)
        self.assertIn("The AI helper is on again", press.words())
        self.assertFalse(self.db.ticket_ai("AB12CD34")["paused"])

    async def test_a_copy_of_the_chat(self):
        self.channel.said(self.server.player, "my kit is gone")
        press = await self.use(commands.ticket_transcript)
        answer = press.answers[-1]
        self.assertTrue(answer["file"].filename.endswith("-transcript.txt"))
        self.assertIn(b"my kit is gone", answer["file"].fp.read())
        self.assertIn("The ticket stays open", cards.words(answer))
        self.assertIn(f"attachment://{answer['file'].filename}", str(answer["view"].to_components()))

    async def test_the_numbers(self):
        press = await self.use(commands.ticket_stats, channel=self.server.support)
        self.assertIn("**Open now:** 1", press.words())

    async def test_outside_a_ticket_or_for_players(self):
        for command in (
            commands.ticket_tools,
            commands.ticket_add,
            commands.ticket_remove,
            commands.ticket_claim,
            commands.ticket_transfer,
            commands.ticket_close,
            commands.ticket_priority,
            commands.ticket_note,
            commands.ticket_notes,
            commands.ticket_summary,
            commands.ticket_draft,
            commands.ticket_assistant,
            commands.ticket_transcript,
        ):
            press = await self.use(command, channel=self.server.support)
            self.assertIn("### ❌ Not a ticket", press.words(), command.name)
        press = await self.use(commands.ticket_requestclose, channel=self.server.support)
        self.assertIn("### ❌ Not a ticket", press.words())

    async def test_no_command_asks_for_options(self):
        for command in commands.ticket_group.commands:
            self.assertEqual(command.parameters, [], command.name)

    def test_players_see_the_one_command_that_is_for_them(self):
        shown = [c.name for c in commands.ticket_group.commands if c.default_permissions is None]
        self.assertEqual(shown, ["requestclose"])

    async def test_reimburse_opens_the_form(self):
        self.db.update_ticket("AB12CD34", status="closed")
        press = await self.use(commands.reimburse, by=self.server.player, channel=self.server.support)
        self.assertEqual(press.response.modal.title, "Open a ticket: Reimbursement")


class QueueTests(CommandCase):
    """Three tickets: Kestrel's (normal, nobody has it), Fern's (urgent, Fennick's) and Wren's (low, Bramble's)."""

    def setUp(self):
        super().setUp()
        self.urgent = self.server.ticket_of(21, "Fern", "FERN0001", priority="urgent", claimed_by=50)
        self.low = self.server.ticket_of(22, "Wren", "WREN0001", priority="low", claimed_by=100)
        reply_tracker.player_wrote(self.db, self.urgent.row(), utcnow() - timedelta(minutes=135))

    async def show(self, by=None):
        press = await self.use(commands.ticket_list, by=by, channel=self.server.support)
        return press.answers[-1]["view"]

    async def test_the_most_urgent_ones_come_first(self):
        words = cards.words(await self.show())
        self.assertIn("**3 open.** Nobody has 1 of them yet. 2 players wait for an answer.", words)
        lines = [line for line in words.splitlines() if "<#" in line]
        self.assertEqual(
            [line.split(">")[0] for line in lines],
            [f"🔴 <#{self.urgent.id}", f"🔵 <#{self.channel.id}", f"🟢 <#{self.low.id}"],
        )
        self.assertIn("<@50>, **waiting for 2 h 15 min**", lines[0])
        self.assertIn("**nobody yet**", lines[1])

    async def test_it_can_show_only_mine_or_only_the_free_ones(self):
        card = await self.show()
        press = self.server.press(self.server.moderator, self.server.support)
        await cards.press(card, "Mine", press)
        words = press.words()
        self.assertIn(f"<#{self.urgent.id}>", words)
        self.assertNotIn(f"<#{self.low.id}>", words)
        press = self.server.press(self.server.moderator, self.server.support)
        await cards.press(card, "Nobody has them", press)
        self.assertIn(f"<#{self.channel.id}>", press.words())
        self.assertNotIn(f"<#{self.urgent.id}>", press.words())

    async def test_a_long_list_has_pages(self):
        for number in range(12):
            self.server.ticket_of(100 + number, f"Player{number}", f"MORE{number:04}")
        card = await self.show()
        self.assertIn("Page 1 of 2", cards.words(card))
        press = self.server.press(self.server.moderator, self.server.support)
        await cards.press(card, "Next", press)
        self.assertIn("Page 2 of 2", press.words())
        self.assertIn(f"<#{self.low.id}>", press.words())

    async def test_nothing_open(self):
        for ticket_id in ("AB12CD34", "FERN0001", "WREN0001"):
            self.db.update_ticket(ticket_id, status="closed")
        words = cards.words(await self.show())
        self.assertIn("Nothing is open right now", words)
        self.assertNotIn("<#", words)

    def test_my_tickets(self):
        card = queue.my_tickets(self.db, 1, 50)
        words = cards.words(card)
        self.assertIn("**1 player waits for you.**", words)
        self.assertIn(f"🔴 <#{self.urgent.id}>, **waiting for 2 h 15 min**", words)
        reply_tracker.staff_wrote(self.db, self.urgent.row())
        words = cards.words(queue.my_tickets(self.db, 1, 50))
        self.assertIn("Nobody waits for you.", words)
        self.assertIn(f"🔴 <#{self.urgent.id}>, answered", words)
        self.assertIn("You don't have any open tickets", cards.words(queue.my_tickets(self.db, 1, 51)))


class PlacingThePanelTests(ToolsCase):
    async def test_it_is_posted_once_and_changed_from_then_on(self):
        support = self.server.support
        await panel.place(self.service, self.server, support)
        (message,) = support.messages
        self.assertIn("SpinBack support", cards.words(message.view))
        config = self.db.config(1)
        self.assertEqual(config["panel_message"], message.id)
        self.assertTrue(config["panel_fingerprint"])
        await panel.place(self.service, self.server, support)
        self.assertEqual(support.messages, [message])
        self.assertEqual(len(message.edits), 1)

    async def test_it_is_left_alone_while_nothing_changed(self):
        await panel.place(self.service, self.server, self.server.support)
        message = self.server.support.messages[0]
        await panel.keep_fresh(self.service, self.server)
        self.assertEqual(message.edits, [])
        self.db.upsert_config(1, panel_fingerprint="old")
        await panel.keep_fresh(self.service, self.server)
        self.assertEqual(len(message.edits), 1)

    async def test_it_comes_back_after_somebody_deleted_it(self):
        await panel.place(self.service, self.server, self.server.support)
        await self.server.support.messages[0].delete()
        self.db.upsert_config(1, panel_fingerprint="old")
        await panel.keep_fresh(self.service, self.server)
        self.assertEqual(len(self.server.support.messages), 1)
        self.assertEqual(self.db.config(1)["panel_message"], self.server.support.messages[0].id)

    async def test_another_channel_gets_a_panel_of_its_own(self):
        await panel.place(self.service, self.server, self.server.support)
        await panel.place(self.service, self.server, self.server.logs)
        self.assertEqual(len(self.server.logs.messages), 1)
        self.assertEqual(self.db.config(1)["panel_channel"], self.server.logs.id)
        self.assertEqual(self.server.support.messages, [], "the old one doesn't stay behind")

    async def test_what_is_missing_is_said(self):
        self.server.support.refuse = refuse(403)
        with self.assertRaises(kit.Refused) as no:
            await panel.place(self.service, self.server, self.server.support)
        self.assertIn("I can't post in", no.exception.title + no.exception.more)

    async def test_without_a_panel_there_is_nothing_to_do(self):
        self.db.upsert_config(1, panel_channel=None)
        await panel.keep_fresh(self.service, self.server)
        self.assertEqual(self.server.support.messages, [])


if __name__ == "__main__":
    unittest.main()
