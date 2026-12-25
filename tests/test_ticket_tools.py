"""The buttons under a ticket and the staff tools (spinback/tickets/tools.py and actions.py)."""

import asyncio
import unittest
import unittest.mock
from datetime import timedelta
from types import SimpleNamespace

import cards
from spinback.core import background
from spinback.core.rce import PlayerProfile, StoreOrder, StoreSummary
from spinback.core.utils import utcnow
from spinback.tickets import actions, saved_replies, tools
from spinback.ui import kit
from test_ticket_live import TicketCase, refuse


class Helper:
    """An AI helper that answers at once."""

    available = True

    def __init__(self, **answers):
        self.answers = answers
        self.rce = None
        self.asked = []

    def enabled_for(self, _guild_id):
        return True

    def can_reply(self, row):
        return not row["claimed_by"]

    async def _say(self, what):
        self.asked.append(what)
        answer = self.answers.get(what, "")
        if isinstance(answer, Exception):
            raise answer
        return answer

    async def summarise(self, _channel, _row):
        return await self._say("summary")

    async def draft(self, _channel, _row):
        return await self._say("draft")

    async def translate(self, _channel, _row):
        return await self._say("translate")

    async def translate_reply(self, _channel, _row, english):
        self.asked.append(english)
        return self.answers.get("reply", english)


class ToolsCase(TicketCase):
    def setUp(self):
        super().setUp()
        self.channel = self.server.ticket(details="What's wrong? Nothing came")

    @property
    def row(self):
        return self.channel.row()

    def audits(self):
        with self.db.connect() as db:
            return [r["action"] for r in db.execute("SELECT action FROM audit_log ORDER BY id")]

    async def click(self, label, user=None):
        """Someone presses a button on the ticket's card."""
        press = self.server.press(user or self.server.moderator, self.channel)
        card = kit.Card(*tools.ticket_buttons(self.service))
        button = cards.button(card, label)
        try:
            await button.callback(press)
        except kit.Refused as no:
            await kit.answer(press, no.card())
        await background.settled()
        return press


class TicketButtonTests(ToolsCase):
    def test_the_two_rows(self):
        top, more = tools.ticket_buttons(self.service, self.row)
        self.assertEqual(
            [b.label for b in top.children],
            ["Not claimed", "Close ticket", "Rename ticket", "View purchases"],
        )
        self.assertEqual([b.label for b in more.children], ["Teleport", "Add staff", "Staff tools"])
        names = ("claim", "close-any", "rename", "purchases", "teleport", "add-staff", "tools")
        self.assertEqual(
            {b.custom_id for b in [*top.children, *more.children]}, {f"spinback:ticket:{n}" for n in names}
        )

    async def test_claim_takes_the_ticket_and_tells_everyone(self):
        press = await self.click("Not claimed")
        self.assertEqual(self.row["claimed_by"], 50)
        self.assertEqual(press.response.deferred, {})
        self.assertIn("✋ <@50> is handling this ticket.", self.channel.words())
        self.assertIn("### ✋ Fennick has your ticket", self.server.player.words())

    async def test_the_new_handler_gets_a_summary_nobody_else_sees(self):
        self.service.assistant = Helper(summary="Paid for Gems, nothing came.")
        press = await self.click("Not claimed")
        (answer,) = press.followups
        self.assertTrue(answer["ephemeral"])
        self.assertIn("Paid for Gems, nothing came.", cards.words(answer["view"]))
        self.assertIn("Draft a reply", cards.labels(answer["view"]))

    async def test_a_ticket_somebody_has_is_not_taken_by_accident(self):
        self.db.set_claim("AB12CD34", 100)
        press = await self.click("Not claimed")
        self.assertIn("Someone else has this ticket", press.words())
        self.assertIn("<@100>", press.words())
        self.assertEqual(self.row["claimed_by"], 100)

    async def test_players_cannot_claim_or_open_the_staff_tools(self):
        for label in ("Not claimed", "Staff tools", "Rename ticket", "Teleport"):
            press = await self.click(label, self.server.player)
            self.assertIn("Only for staff", press.words())
        self.assertIsNone(self.row["claimed_by"])

    async def test_get_staff_calls_them_once_in_ten_minutes(self):
        self.db.set_ai_settings(1, enabled=True)
        press = await self.click("Add staff", self.server.player)
        self.assertIn("Staff were called", press.words())
        self.assertIn("### 📣 The player asks for a person\n<@&15>", self.channel.words())
        self.assertIsNotNone(self.db.ticket_ai("AB12CD34")["handed_off_at"], "the AI steps back")
        count = len(self.channel.messages)
        press = await self.click("Add staff", self.server.player)
        self.assertIn("Staff were called already", press.words())
        self.assertRegex(press.words(), r"<t:\d+:R>")
        self.assertEqual(len(self.channel.messages), count)
        self.db.update_ticket("AB12CD34", urgent_at=(utcnow() - timedelta(minutes=11)).isoformat())
        await self.click("Add staff", self.server.player)
        self.assertGreater(len(self.channel.messages), count)

    async def test_get_staff_calls_whoever_has_the_ticket(self):
        self.db.set_claim("AB12CD34", 50)
        await self.click("Add staff", self.server.player)
        self.assertIn("### 📣 The player is waiting for you\n<@50>", self.channel.words())
        allowed = self.channel.messages[-1].sent["allowed_mentions"]
        self.assertEqual([user.id for user in allowed.users], [50])

    async def test_a_friend_in_the_ticket_does_not_call_staff(self):
        friend = SimpleNamespace(id=77, mention="<@77>", display_name="Pal")
        press = await self.click("Add staff", friend)
        self.assertIn("Only for the player", press.words())

    async def test_when_nobody_can_be_called_the_player_hears_it(self):
        self.channel.refuse = refuse(500)
        press = await self.click("Add staff", self.server.player)
        self.assertIn("I couldn't call staff", press.words())

    async def test_the_player_closes_their_ticket_with_one_press(self):
        await self.click("Close ticket", self.server.player)
        self.assertEqual(self.db.ticket("AB12CD34")["status"], "closed")
        self.assertTrue(self.channel.deleted)

    async def test_with_closing_off_the_player_asks_staff(self):
        with unittest.mock.patch.dict("os.environ", {"AI_AUTO_CLOSE": "0"}):
            press = await self.click("Close ticket", self.server.player)
            self.assertIn("Staff will close it", press.words())
            self.assertEqual(self.row["status"], "close_requested")
            self.assertIn("### 📣 The player is done\n<@&15>", self.channel.words())
            press = await self.click("Close ticket", self.server.player)
            self.assertIn("Staff know already", press.words())

    async def test_staff_say_how_it_ended(self):
        press = await self.click("Close ticket")
        form = press.response.modal
        self.assertEqual(list(cards.fields(form)), ["How did it end?", "Anything to add?"])
        sent = self.server.press(self.server.moderator, self.channel)
        await cards.submit(form, {"How did it end?": "solved", "Anything to add?": "Gems are back."}, sent)
        await background.settled()
        row = self.db.ticket("AB12CD34")
        self.assertEqual((row["status"], row["closed_by"]), ("closed", 50))
        self.assertEqual(row["close_reason"], "Solved. Gems are back.")

    async def test_a_friend_in_the_ticket_cannot_close_it(self):
        friend = SimpleNamespace(id=77, mention="<@77>", display_name="Pal")
        press = await self.click("Close ticket", friend)
        self.assertIn("Only for the player and staff", press.words())

    async def test_buttons_of_a_closed_ticket_say_so(self):
        self.db.update_ticket("AB12CD34", status="closed")
        for label in (
            "Not claimed",
            "Staff tools",
            "Add staff",
            "Close ticket",
            "Rename ticket",
            "View purchases",
            "Teleport",
        ):
            self.assertIn("This ticket is closed", (await self.click(label)).words())

    async def test_the_old_buttons_still_do_their_job(self):
        old = {item.custom_id: item for item in cards.items(tools.old_buttons(self.service))}
        self.assertEqual(
            set(old),
            {
                f"spinback:ticket:{name}"
                for name in (
                    "claim",
                    "urgent",
                    "keep-open",
                    "request-staff",
                    "request-close",
                    "close",
                    "get-staff",
                )
            },
        )
        self.db.update_ticket("AB12CD34", inactivity_notice_at=utcnow().isoformat())
        press = self.server.press(self.server.player, self.channel)
        await old["spinback:ticket:keep-open"].callback(press)
        self.assertIn("Your ticket stays open", press.words())
        self.assertIsNone(self.row["inactivity_notice_at"])
        press = self.server.press(self.server.player, self.channel)
        await old["spinback:ticket:urgent"].callback(press)
        self.assertIn("Staff were called", press.words())

    async def test_staff_ask_a_colleague_to_help(self):
        press = await self.click("Add staff")
        self.assertIn("## ➕ Add staff", press.words())
        card = press.response.sent[0]["view"]
        for who, expected in (
            (self.server.player, "Pick someone from staff"),
            (self.server.moderator, "That's you"),
            (self.server.owner, "✅ **Asked**"),
        ):
            await self.click("Staff tools")
            press = await self.click("Add staff")
            card = press.response.sent[0]["view"]
            sent = self.server.press(self.server.moderator, self.channel)
            await cards.pick(card, [who], sent)
            await background.settled()
            self.assertIn(expected, cards.words(sent.response.edits[-1]["view"]))
        self.assertIn("➕ <@50> asked <@100> to help in this ticket.", self.channel.words())
        self.assertEqual([u.id for u in self.channel.messages[-1].sent["allowed_mentions"].users], [100])
        self.assertTrue(self.channel.can[100], "they can see it now")

    async def rename(self, name):
        form = (await self.click("Rename ticket")).response.modal
        sent = self.server.press(self.server.moderator, self.channel)
        try:
            await cards.submit(form, {"New name": name}, sent)
        except kit.Refused as no:
            return cards.words(no.card())
        await background.settled()
        return sent.words()

    async def test_a_new_name_stays_when_the_priority_changes(self):
        self.assertIn("Renamed", await self.rename("Missing Gems!"))
        self.assertEqual(self.channel.name, "🔵-missing-gems")
        await actions.set_priority(self.service, self.channel, "urgent", self.server.moderator)
        await background.settled()
        self.assertEqual(self.channel.name, "🔴-missing-gems")
        self.assertIn("name can't be used", await self.rename("???"))
        self.assertIn("usual name", await self.rename(""))
        self.assertIn("ab12cd34", self.channel.name)

    async def test_a_slow_rename_does_not_keep_staff_waiting(self):
        edit = self.channel.edit
        go = asyncio.Event()

        async def slow(**more):
            await go.wait()
            return await edit(**more)

        self.channel.edit = slow
        with unittest.mock.patch.object(actions, "RENAME_PATIENCE", 0.01):
            said = await actions.rename(self.service, self.channel, "gems", self.server.moderator)
        self.assertIn("follows a bit later", said)
        go.set()
        await background.settled()
        self.assertEqual(self.channel.name, "🔵-gems")

    def game(self, profile=None, moved=None):
        asked = []

        async def player(*_who):
            return profile

        async def teleport(*who, bring):
            asked.append((*who, bring))
            return moved

        self.service.assistant = Helper()
        self.service.assistant.rce = SimpleNamespace(configured=True, player=player, teleport=teleport)
        return asked

    async def test_purchases_are_shown_to_staff_and_the_player_in_private(self):
        order = StoreOrder("ord_1", "1,000 Gems", 7.99, "GBP", "paid", "2026-12-20", False)
        store = StoreSummary((order,), 1, 250, True, "lifetime")
        self.game(PlayerProfile(linked=True, gamer_tag="Kestrel", store=store))
        for who in (self.server.moderator, self.server.player):
            press = await self.click("View purchases", who)
            words = press.words()
            self.assertIn("**1,000 Gems** for £7.99\nPaid on 20 Dec 2026, paid, not delivered yet", words)
            self.assertIn("**Gems:** 250", words)
            self.assertIn("**Not paid yet:** 1 checkout", words)
            self.assertEqual(press.response.deferred, {"ephemeral": True})
        press = await self.click(
            "View purchases", SimpleNamespace(id=77, mention="<@77>", display_name="Pal")
        )
        self.assertIn("Only for the player and staff", press.words())
        self.game(None)
        self.assertIn("The store didn't answer", (await self.click("View purchases")).words())

    async def test_without_the_game_bot_its_buttons_say_so(self):
        self.assertIn("The RCE bot isn't linked", (await self.click("View purchases")).words())

    async def teleport(self, label):
        press = await self.click("Teleport")
        card = press.response.sent[0]["view"]
        sent = self.server.press(self.server.moderator, self.channel)
        await cards.press(card, label, sent)
        await background.settled()
        return cards.words(sent.response.edits[-1]["view"])

    async def test_staff_teleport_to_the_player_or_bring_them(self):
        asked = self.game(moved={"moved": True})
        self.assertIn("You're with the player", await self.teleport("Go to the player"))
        self.assertIn("The player is with you", await self.teleport("Bring them to me"))
        self.assertEqual(asked, [(1, 50, 7, False), (1, 50, 7, True)])
        self.assertEqual(self.audits().count("staff_teleport"), 2)

    async def test_why_nobody_was_teleported(self):
        for answer, expected in (
            ({"moved": False, "reason": "player_offline"}, "The player isn't in the game"),
            ({"moved": False, "reason": "something new"}, "The Rust server doesn't answer"),
            (None, "The RCE bot didn't answer"),
        ):
            self.game(moved=answer)
            self.assertIn(expected, await self.teleport("Go to the player"))
        self.assertNotIn("staff_teleport", self.audits())

    def test_they_work_after_a_restart(self):
        for card in (tools.listeners(self.service), tools.old_buttons(self.service)):
            self.assertTrue(card.is_persistent())


class StaffToolsTests(ToolsCase):
    async def open(self, page=None):
        self.press = await self.click("Staff tools")
        self.card = self.press.response.sent[0]["view"]
        self.assertTrue(self.press.response.sent[0]["ephemeral"])

    async def use(self, label):
        press = self.server.press(self.server.moderator, self.channel)
        await cards.press(self.card, label, press)
        await background.settled()
        if press.response.edits:
            self.card = press.response.edits[-1]["view"]
        return press

    async def pick(self, values):
        press = self.server.press(self.server.moderator, self.channel)
        await cards.pick(self.card, values, press)
        await background.settled()
        self.card = press.response.edits[-1]["view"]
        return press

    async def fill(self, press, **answers):
        sent = self.server.press(self.server.moderator, self.channel)
        await cards.submit(press.response.modal, answers, sent)
        await background.settled()
        self.card = sent.response.edits[-1]["view"]
        return sent

    @property
    def words(self):
        return cards.words(self.card)

    async def test_one_look_shows_everything_about_the_ticket(self):
        self.db.add_ticket_note("AB12CD34", 1, 50, "Paid twice")
        self.server.ticket("OLD00001", status="closed", close_reason="Solved")
        await self.open()
        self.assertIn("## 🛠️ Staff tools\n-# Ticket `AB12CD34` of <@7>", self.words)
        self.assertIn("**Handled by**\nNobody yet", self.words)
        self.assertIn("**Priority**\n🔵 Normal", self.words)
        self.assertIn("**Staff notes**\n1 note", self.words)
        self.assertIn("**Player**\n1 earlier ticket", self.words)
        self.assertLessEqual(sum(1 for _ in self.card.walk_children()), 40)

    async def test_claim_hand_back_and_take_over(self):
        await self.open()
        await self.use("Claim")
        self.assertIn("✅ **This ticket is yours now**", self.words)
        self.assertEqual(self.row["claimed_by"], 50)
        await self.use("Hand it back")
        self.assertIsNone(self.row["claimed_by"])
        self.assertIn("↩️ <@50> handed this ticket back.", self.channel.words())
        self.db.set_claim("AB12CD34", 100)
        await self.open()
        await self.use("Take over")
        self.assertEqual(self.row["claimed_by"], 50)

    async def test_the_priority_changes_on_its_own_page(self):
        await self.open()
        await self.use("Change")
        self.assertEqual(cards.labels(self.card), ["Low", "Normal", "High", "Urgent", "Back"])
        self.assertTrue(cards.button(self.card, "Normal").disabled)
        await self.use("Urgent")
        self.assertEqual(self.row["priority"], "urgent")
        self.assertIn("## 🛠️ Staff tools", self.words)
        self.assertIn("**Priority**\n🔴 Urgent", self.words)
        self.assertTrue(self.channel.name.startswith("🔴"))
        self.assertNotIn("Urgent", self.channel.words(), "the chat stays clean")

    async def test_the_ai_helper_is_switched_off_and_on(self):
        self.service.assistant = Helper()
        await self.open()
        await self.use("Turn off")
        self.assertTrue(self.db.ticket_ai("AB12CD34")["paused"])
        await self.use("Turn on")
        self.assertFalse(self.db.ticket_ai("AB12CD34")["paused"])

    async def test_without_an_ai_its_buttons_are_not_there(self):
        await self.open()
        for label in ("AI summary", "Draft a reply", "Translate", "Turn off"):
            self.assertNotIn(label, cards.labels(self.card))

    async def test_a_summary_and_a_draft_that_is_sent_with_one_press(self):
        self.service.assistant = Helper(summary="Gems are missing.", draft="Your Gems are on the way.")
        await self.open()
        press = await self.use("AI summary")
        self.assertIn("⏳", cards.words(press.response.edits[0]["view"]), "says at once that it is working")
        self.assertIn("Gems are missing.", self.words)
        await self.use("Draft a reply")
        self.assertIn("Your Gems are on the way.", self.words)
        await self.use("Send it")
        self.assertIn("✅ **Sent**", self.words)
        self.assertIn("Your Gems are on the way.", self.channel.words())
        self.assertIn("**Fennick**", self.channel.words())
        self.assertEqual(self.row["claimed_by"], 50, "whoever answers has the ticket")

    async def test_a_draft_can_be_changed_first(self):
        self.service.assistant = Helper(draft="Your Gems are on the way.")
        await self.open()
        await self.use("Draft a reply")
        press = await self.use("Change it first")
        self.assertEqual(
            cards.fields(press.response.modal)["Your answer"].default, "Your Gems are on the way."
        )
        await self.fill(press, **{"Your answer": "They are in your account now."})
        self.assertIn("They are in your account now.", self.channel.words())

    async def test_an_ai_that_fails_says_why(self):
        self.service.assistant = Helper(summary=RuntimeError("too many questions"))
        await self.open()
        with self.assertLogs("spinback.tickets.tools", "WARNING"):
            await self.use("AI summary")
        self.assertIn("⚠️ **The AI helper couldn't do that** too many questions", self.words)
        self.assertIn("## 🛠️ Staff tools", self.words)

    async def test_translating_both_ways(self):
        self.service.assistant = Helper(translate="My Gems are missing", reply="Tus gemas están aquí")
        await self.open()
        await self.use("Translate")
        self.assertIn("My Gems are missing", self.words)
        press = await self.use("Reply in their language")
        await self.fill(press, **{"Your answer, in English": "Your Gems are here"})
        self.assertIn("Tus gemas están aquí", self.channel.words())
        self.assertIn("-# In English: Your Gems are here", self.channel.words())

    async def test_a_player_who_writes_english_needs_no_translation(self):
        self.service.assistant = Helper(translate="ENGLISH")
        await self.open()
        await self.use("Translate")
        self.assertIn("The player writes in English", self.words)

    async def test_saved_replies_are_read_before_they_are_sent(self):
        saved_replies.save_reply(self.db, 1, "Refund", "Hi {player}, {staff} here. It is refunded.", 50)
        await self.open()
        await self.use("Saved replies")
        await self.pick(["Refund"])
        self.assertIn("Hi <@7>, Fennick here. It is refunded.", self.words)
        self.assertNotIn("refunded", self.channel.words())
        await self.use("Send it")
        self.assertIn("Hi <@7>, Fennick here. It is refunded.", self.channel.words())

    async def test_saved_replies_are_added_and_removed(self):
        await self.open()
        await self.use("Saved replies")
        press = await self.use("New reply")
        await self.fill(press, **{"Name": "Thanks", "Message": "Thank you {player}!"})
        self.assertIn("Thanks", dict(saved_replies.all_replies(self.db, 1)))
        await self.pick(["Thanks"])
        await self.use("Remove")
        await self.use("Remove it")
        self.assertNotIn("Thanks", dict(saved_replies.all_replies(self.db, 1)))

    async def test_notes_are_only_for_staff(self):
        await self.open()
        press = await self.use("Add a note")
        await self.fill(press, **{"Only staff can read this": "Paid twice"})
        self.assertIn("Paid twice", self.words)
        self.assertIn("<@50>", self.words)
        self.assertNotIn("Paid twice", self.channel.words())

    async def test_someone_is_let_in_and_the_ticket_is_given_away(self):
        await self.open()
        await self.use("People")
        await self.pick([self.server.owner])
        self.assertIn("➕ <@50> added <@100>", self.channel.words())
        self.assertTrue(self.channel.can[100])
        await self.open()
        await self.use("Transfer")
        await self.pick([self.server.player])
        self.assertIn("⚠️ **Pick someone from staff**", self.words)
        await self.pick([self.server.owner])
        self.assertEqual(self.row["claimed_by"], 100)
        self.assertIn("<@50> gave this ticket to <@100>.", self.channel.words())
        allowed = self.channel.messages[-1].sent["allowed_mentions"]
        self.assertEqual([user.id for user in allowed.users], [100])

    async def test_the_players_earlier_tickets(self):
        self.server.ticket("OLD00001", status="closed", close_reason="Gems given back", claimed_by=100)
        await self.open()
        await self.use("Look back")
        self.assertIn("Gems given back", self.words)
        self.assertIn("`OLD00001`", self.words)

    async def test_every_page_fits_in_one_message(self):
        self.service.assistant = Helper(summary="s " * 3000, draft="d " * 3000, translate="t " * 3000)
        for n in range(12):
            self.db.add_ticket_note("AB12CD34", 1, 50, "note " * 100)
            self.server.ticket(f"OLD{n:05}", status="closed", close_reason="why " * 60)
        for label in (
            "AI summary",
            "Draft a reply",
            "Translate",
            "Look back",
            "Read",
            "Saved replies",
            "Change",
        ):
            await self.open()
            await self.use(label)
            self.assertLessEqual(sum(1 for _ in self.card.walk_children()), 40, label)
            self.assertLessEqual(len(self.words), 4000, label)


class ActionTests(ToolsCase):
    async def test_a_member_who_is_in_already_or_a_bot_is_not_added(self):
        self.channel.can[100] = True
        with self.assertRaisesRegex(kit.Refused, "can see this ticket already"):
            await actions.let_in(self.service, self.channel, self.server.owner, self.server.moderator)
        with self.assertRaisesRegex(kit.Refused, "Bots can't be added"):
            await actions.let_in(self.service, self.channel, self.server.me, self.server.moderator)

    async def test_the_player_and_the_bot_cannot_be_removed(self):
        for member in (self.server.player, self.server.me):
            with self.assertRaises(kit.Refused):
                await actions.let_out(self.service, self.channel, member, self.server.moderator)
        self.channel.can[100] = True
        said = await actions.let_out(self.service, self.channel, self.server.owner, self.server.moderator)
        self.assertIn("<@100>", said)
        self.assertFalse(self.channel.can[100])

    async def test_missing_permissions_are_explained(self):
        self.channel.refuse = refuse(403)
        with self.assertRaises(kit.Refused) as no:
            await actions.let_in(self.service, self.channel, self.server.owner, self.server.moderator)
        self.assertIn("Manage Permissions", no.exception.more)

    async def test_outside_a_ticket_nothing_happens(self):
        with self.assertRaisesRegex(kit.Refused, "Not a ticket"):
            actions.ticket(self.service, self.server.support)

    async def test_the_same_priority_twice_is_no_news(self):
        with self.assertRaisesRegex(kit.Refused, "Nothing to change"):
            await actions.set_priority(self.service, self.channel, "normal", self.server.moderator)

    async def test_everything_is_written_down(self):
        await actions.take(self.service, self.channel, self.server.moderator)
        await actions.set_priority(self.service, self.channel, "high", self.server.moderator)
        await actions.hand_back(self.service, self.channel, self.server.moderator)
        await actions.switch_ai(self.service, self.channel, False, self.server.moderator)
        self.assertEqual(
            self.audits(),
            ["opened", "ticket_claimed", "priority_changed", "ticket_unclaimed", "ai_ticket_toggle"],
        )


if __name__ == "__main__":
    unittest.main()
