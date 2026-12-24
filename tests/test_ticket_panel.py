"""The support panel, the form behind it and /reimburse (spinback/tickets/panel.py)."""

import asyncio
import tempfile
import unittest
from types import SimpleNamespace

import discord

import cards
from server import Server
from spinback.core import rce
from spinback.core.rce import PlayerProfile
from spinback.tickets import panel
from spinback.tickets.service import TicketService
from spinback.ui import posting
from test_ai import make_db


class PanelTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = make_db(folder.name)
        self.server = Server(self.db)
        self.service = TicketService(self.db)
        self.made = []

        async def create(interaction, issue, region, details, files=()):
            self.made.append((issue, region, details, list(files)))

        self.service.create = create

    def linked(self, tag="Kestrel", wait=0.0):
        async def player(_guild_id, _user_id):
            await asyncio.sleep(wait)
            return PlayerProfile(linked=True, gamer_tag=tag)

        self.service.assistant = SimpleNamespace(rce=SimpleNamespace(configured=True, player=player))

    async def pick(self, topic):
        card = panel.support_panel(self.service, self.server, self.db)
        press = self.server.press(message=cards.posted(card))
        await cards.pick(card, [topic], press)
        await asyncio.sleep(0)
        return press

    async def test_picking_a_topic_opens_one_form_with_everything_on_it(self):
        self.linked()
        press = await self.pick("billing")
        form = press.response.modal
        self.assertEqual(form.title, "Open a ticket: Billing")
        boxes = cards.fields(form)
        self.assertEqual(
            list(boxes),
            [
                "In-game name",
                "Your region",
                "Which purchase is it about?",
                "What's wrong?",
                "Screenshots or clips",
            ],
        )
        self.assertEqual(boxes["In-game name"].default, "Kestrel", "filled in from the linked account")
        self.assertFalse(
            any(option.default for option in boxes["Your region"].options), "nobody is guessed for"
        )
        self.assertEqual([o.value for o in boxes["Your region"].options], ["EU", "NA"])
        self.assertFalse(boxes["Screenshots or clips"].required)

        clip = SimpleNamespace(filename="clip.mp4", size=10)
        sent = self.server.press()
        await cards.submit(
            form,
            {
                "Your region": "NA",
                "Which purchase is it about?": "1,000 Gems",
                "What's wrong?": "Paid at 18:30.\nNothing came.",
                "Screenshots or clips": [clip],
            },
            sent,
        )
        self.assertEqual(
            self.made,
            [
                (
                    "billing",
                    "NA",
                    "In-game name: Kestrel\nWhich purchase is it about? 1,000 Gems\n"
                    "What's wrong? Paid at 18:30.\n  Nothing came.",
                    [clip],
                )
            ],
        )

    async def test_the_same_topic_can_be_picked_again(self):
        press = await self.pick("general")
        self.assertEqual(
            len(press.message.edits), 1, "a menu forgets its pick only when the message is edited"
        )
        self.assertEqual(cards.menu(press.message.edits[0]["view"]).custom_id, "spinback:ticket:type")

    async def test_someone_who_was_here_before_finds_their_name_and_region_filled_in(self):
        self.server.ticket(
            "OLD00001", details="In-game name: Kes\nWhat's wrong? x", status="closed", region="NA"
        )
        boxes = cards.fields((await self.pick("ingame")).response.modal)
        self.assertEqual(boxes["In-game name"].default, "Kes")
        self.assertEqual([o.value for o in boxes["Your region"].options if o.default], ["NA"])

    async def test_a_slow_game_bot_does_not_hold_up_the_form(self):
        self.linked(wait=30)
        with unittest.mock.patch.object(rce, "PATIENCE", 0.01):
            press = await self.pick("ingame")
        self.assertIsNone(cards.fields(press.response.modal)["In-game name"].default)

    async def test_an_open_ticket_is_shown_instead_of_a_form(self):
        channel = self.server.ticket()
        press = await self.pick("billing")
        self.assertIsNone(press.response.modal)
        self.assertIn("You already have a ticket open", press.words())
        (link,) = cards.items(press.answers[0]["view"])
        self.assertEqual(link.url, channel.jump_url)

    async def test_without_a_set_up_it_says_so(self):
        self.db.upsert_config(self.server.id, ticket_category=None)
        press = await self.pick("billing")
        self.assertIsNone(press.response.modal)
        self.assertIn("Tickets aren't set up yet", press.words())

    async def test_reimburse_is_the_same_form_with_its_own_questions(self):
        press = self.server.press()
        await panel.start(press, self.service, "reimburse")
        self.assertEqual(press.response.modal.title, "Open a ticket: Reimbursement")
        self.assertEqual(
            list(cards.fields(press.response.modal))[2:4],
            ["Where did it happen?", "What did you lose, and how?"],
        )

    def test_every_question_fits(self):
        for topic, questions in panel.QUESTIONS.items():
            for label, hint in questions:
                self.assertLessEqual(len(label), 45, topic)
                self.assertLessEqual(len(hint), 100, topic)
                self.assertRegex(label, r"[?.:]$|more$", topic)

    async def test_the_panel_is_edited_in_place_or_posted_again(self):
        card = panel.support_panel(self.service, self.server, self.db)
        first = await posting.publish(self.server.support, card)
        self.assertEqual(len(self.server.support.messages), 1)
        again = await posting.publish(self.server.support, card, first.id)
        self.assertIs(again, first)
        self.assertEqual(len(first.edits), 1)
        await first.delete()
        fresh = await posting.publish(self.server.support, card, first.id)
        self.assertEqual(self.server.support.messages, [fresh])

    async def test_an_old_panel_discord_will_not_change_is_replaced(self):
        old = await self.server.support.send(embed=discord.Embed(title="Support"))

        async def refuse(**_changes):
            raise discord.HTTPException(SimpleNamespace(status=400, reason="Bad Request"), "no")

        old.edit = refuse
        fresh = await posting.publish(
            self.server.support, panel.support_panel(self.service, self.server, self.db), old.id
        )
        self.assertEqual(self.server.support.messages, [fresh])

    def test_the_panel_looks_the_same_until_something_on_it_changes(self):
        one, two = (panel.support_panel(self.service, self.server, self.db) for _ in range(2))
        self.assertEqual(one.fingerprint(), two.fingerprint())


if __name__ == "__main__":
    unittest.main()
