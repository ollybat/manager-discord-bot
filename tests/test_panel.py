"""The private panels with pages (spinback/ui/panel.py) and work in the background (spinback/core/background.py)."""

import asyncio
import io
import unittest
from unittest import mock

import discord

import cards
from spinback.core import background
from spinback.ui import kit
from spinback.ui import panel as panels
from spinback.ui.panel import Panel


class Counter(Panel):
    """A panel with a number on it."""

    def __init__(self):
        super().__init__()
        self.number = 0

    def home(self):
        return self.card(
            "## Counter",
            f"It is {self.number}.",
            [
                kit.row(
                    kit.button("One more", self.do(self.add)),
                    kit.button("Fewer", self.do(self.refuse)),
                    kit.button("Settings", self.go(self.settings)),
                    kit.button("Slow", self.do(self.add, busy="Counting")),
                    kit.button("Type it", self.ask(self.form)),
                ),
                kit.row(
                    kit.button(
                        "Reset", self.sure("Back to zero?", "The number is gone then.", "Reset", self.reset)
                    )
                ),
            ],
        )

    async def settings(self):
        return self.card("## Settings", self.back())

    def form(self):
        return kit.Form("Type it", self.do(self.typed), number=kit.field("Number"))

    async def add(self, _interaction):
        self.number += 1
        return kit.done("One more")

    async def typed(self, _interaction, answers):
        self.number = int(answers["number"])

    async def reset(self, _interaction):
        self.number = 0
        return kit.done("Back to zero")

    async def refuse(self, _interaction):
        raise kit.Refused("Not below zero", "Add some first.")


class PanelTests(unittest.IsolatedAsyncioTestCase):
    async def opened(self):
        panel, press = Counter(), cards.Press()
        await panel.show(press)
        self.card = press.response.sent[0]["view"]
        self.assertTrue(press.response.sent[0]["ephemeral"])
        return panel

    async def press(self, label):
        """Presses a button on the panel and gives back everything it changed into."""
        press = cards.Press()
        await cards.press(self.card, label, press)
        self.assertEqual((press.response.sent, press.followups), ([], []), "the same message changes")
        if press.response.edits:
            self.card = press.response.edits[-1]["view"]
        return press

    async def test_it_opens_as_a_private_answer_and_then_changes_itself(self):
        await self.opened()
        self.assertIn("It is 0.", cards.words(self.card))
        await self.press("One more")
        self.assertIn("## Counter\n✅ **One more**\nIt is 1.", cards.words(self.card))
        await self.press("Settings")
        self.assertNotIn("One more", cards.words(self.card), "what happened is said once")
        await self.press("Back")
        self.assertIn("It is 1.", cards.words(self.card))

    async def test_what_cannot_be_done_is_said_on_the_panel(self):
        await self.opened()
        await self.press("Fewer")
        self.assertIn("## Counter\n⚠️ **Not below zero** Add some first.\nIt is 0.", cards.words(self.card))

    async def test_slow_work_says_so_first(self):
        await self.opened()
        press = await self.press("Slow")
        first, then = press.response.edits
        self.assertIn("⏳ Counting", cards.words(first["view"]))
        self.assertIn("It is 1.", cards.words(then["view"]))

    async def test_a_form_comes_back_to_the_page(self):
        await self.opened()
        press = await self.press("Type it")
        sent = cards.Press()
        await cards.submit(press.response.modal, {"Number": "7"}, sent)
        self.assertIn("It is 7.", sent.words())

    async def test_what_cannot_be_undone_asks_first(self):
        panel = await self.opened()
        panel.number = 3
        await self.press("Reset")
        self.assertIn("Back to zero?", cards.words(self.card))
        self.assertEqual(cards.labels(self.card), ["Reset", "Back"])
        self.assertEqual(panel.number, 3)
        await self.press("Reset")
        self.assertIn("✅ **Back to zero**\nIt is 0.", cards.words(self.card))

    async def test_a_page_that_cannot_be_shown_says_why(self):
        class Closed(Panel):
            def home(self):
                raise kit.Refused("This ticket is closed")

        press = cards.Press()
        await Closed().show(press)
        self.assertIn("### ❌ This ticket is closed", press.words())
        self.assertEqual(cards.labels(press.card), [], "there's nowhere to go back to")

    async def test_there_is_a_way_back_from_a_page_that_cannot_be_shown(self):
        panel = await self.opened()

        def closed():
            raise kit.Refused("No answer")

        panel.settings = closed
        await self.press("One more")  # draws the button again, with the page it opens now
        await self.press("Settings")
        self.assertIn("### ❌ No answer", cards.words(self.card))
        await self.press("Back")
        self.assertIn("It is 1.", cards.words(self.card))

    async def test_a_panel_opens_in_another_one_and_leads_back(self):
        class Inner(Panel):
            def home(self):
                return self.card("## Inner", kit.row(kit.button("Go on", self.go(self.closed))))

            def closed(self):
                raise kit.Refused("No answer")

            def other(self):
                return self.card("## The other page", self.back())

        class Outer(Counter):
            def home(self):
                return self.card(
                    "## Outer",
                    kit.row(
                        kit.button("Open", self.opens(Inner)),
                        kit.button("Straight on", self.opens(Inner, "other")),
                    ),
                )

        press = cards.Press()
        await Outer().show(press)
        self.card = press.card
        await self.press("Straight on")
        self.assertIn("## The other page", cards.words(self.card))
        await self.press("Back")
        self.assertIn("## Inner", cards.words(self.card))
        self.assertEqual(cards.labels(self.card), ["Go on", "Back"], "on the last row, beside what is there")
        await self.press("Go on")
        await self.press("Back")
        self.assertIn("## Inner", cards.words(self.card))
        await self.press("Back")
        self.assertIn("## Outer", cards.words(self.card))
        press = cards.Press()
        await Inner().show(press)
        self.assertEqual(cards.labels(press.card), ["Go on"], "on its own there's nowhere to go back to")

    async def test_the_way_back_gets_a_row_of_its_own_when_there_is_no_room(self):
        class Full(Panel):
            def home(self):
                return self.card("## Full", kit.row(*(kit.button(str(n)) for n in range(5))))

        class Plain(Panel):
            def home(self):
                return self.card("## Plain", "Only words.", kit.menu("Pick", [("One",)]))

        for inner in (Full, Plain):
            panel = inner()
            panel.outer = Counter()
            press = cards.Press()
            await panel.show(press)
            rows = cards.items(press.card, discord.ui.ActionRow)
            self.assertEqual([item.label for item in rows[-1].children], ["Back"])

    async def test_the_rule_of_the_command_is_asked_again_at_every_press(self):
        staff = [True]

        def rule(_interaction):
            if not staff[0]:
                raise kit.Refused("Only for staff")

        class Outer(Counter):
            def home(self):
                return self.card("## Outer", kit.row(kit.button("Open", self.opens(Counter))))

        press = cards.Press(extras={"guards": [rule]})
        await Outer().show(press)
        self.card = press.card
        await self.press("Open")
        await self.press("One more")
        self.assertIn("It is 1.", cards.words(self.card))
        staff[0] = False
        press = await cards.press(self.card, "One more", cards.Press())
        self.assertIn("### ❌ Only for staff", press.words())
        self.assertEqual(press.response.edits, [], "the panel stays as it is")

    async def test_a_page_can_carry_a_picture(self):
        class Album(Counter):
            def home(self):
                picture = discord.File(io.BytesIO(b"picture"), filename="logo.png")
                return self.card(
                    "## Album",
                    kit.section("Yours", "attachment://logo.png"),
                    kit.row(kit.button("Settings", self.go(self.settings))),
                    files=[picture],
                )

        press = cards.Press()
        await Album().show(press)
        self.assertEqual([file.filename for file in press.answers[0]["files"]], ["logo.png"])
        self.card = press.card
        press = await self.press("Settings")
        self.assertEqual(press.answers[0]["attachments"], [], "the picture goes when the page does")
        press = await self.press("Back")
        self.assertEqual([file.filename for file in press.answers[0]["attachments"]], ["logo.png"])

    async def test_an_inner_panel_that_cannot_be_shown_leads_back(self):
        class Closed(Panel):
            def home(self):
                raise kit.Refused("Not set up yet")

        class Outer(Counter):
            def home(self):
                return self.card("## Outer", kit.row(kit.button("Open", self.opens(Closed))))

        press = cards.Press()
        await Outer().show(press)
        self.card = press.card
        await self.press("Open")
        self.assertIn("Not set up yet", cards.words(self.card))
        await self.press("Back")
        self.assertIn("## Outer", cards.words(self.card))

    async def test_discord_does_not_give_up_on_a_slow_page(self):
        class Slow(Counter):
            async def home(self):
                await asyncio.sleep(0.05)
                return super().home()

        with mock.patch.object(panels, "PATIENCE", 0.01):
            first = cards.Press(type=discord.InteractionType.application_command)
            panel = Slow()
            await panel.show(first)
            self.assertEqual(first.response.deferred, {"ephemeral": True, "thinking": True})
            self.assertTrue(first.followups[0]["ephemeral"])
            press = await cards.press(first.card, "One more", cards.Press())
            self.assertEqual(press.response.deferred, {}, "the message stays as it is for now")
            self.assertIn("It is 1.", press.words())


class BackgroundTests(unittest.IsolatedAsyncioTestCase):
    async def test_work_goes_on_after_the_answer(self):
        done = []

        async def work():
            await asyncio.sleep(0.01)
            done.append(1)

        background.later(work())
        self.assertEqual(done, [])
        await background.settled()
        self.assertEqual(done, [1])

    async def test_what_goes_wrong_is_written_down(self):
        async def broken():
            raise RuntimeError("no")

        with self.assertLogs("spinback.core.background", "ERROR"):
            background.later(broken(), "the reminder")
            await background.settled()

    def test_without_a_running_bot_nothing_happens(self):
        async def work():
            self.fail("nobody can run this")

        background.later(work())


if __name__ == "__main__":
    unittest.main()
