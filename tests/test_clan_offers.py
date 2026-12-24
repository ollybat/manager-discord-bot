"""The weekly clan offers: the panel players use and the staff pages (spinback/community/clan_offers.py)."""

import unittest
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest import mock

import cards
from server import Channel
from spinback.community import clan_offers as offers
from spinback.community import posted
from spinback.core import background
from spinback.core.rce import PlayerProfile
from spinback.core.utils import utcnow
from test_ticket_live import TicketCase, refuse

THURSDAY = datetime(2026, 12, 17, 12, tzinfo=UTC)
TUESDAY = datetime(2026, 12, 15, 23, tzinfo=UTC)
ALWAYS = {"open_day": 0, "open_hour": 0, "close_day": 0, "close_hour": 0}  # Monday to Monday


class WindowTests(unittest.TestCase):
    times = dict(offers.TIMES)  # Wednesday 00:00 to Saturday 18:00

    def test_open_and_closed(self):
        is_open, start, end = offers.window(self.times, THURSDAY)
        self.assertTrue(is_open)
        self.assertEqual(start, datetime(2026, 12, 16, tzinfo=UTC))
        self.assertEqual(end, datetime(2026, 12, 19, 18, tzinfo=UTC))
        is_open, start, _end = offers.window(self.times, TUESDAY)
        self.assertFalse(is_open)
        self.assertEqual(start, datetime(2026, 12, 16, tzinfo=UTC))
        is_open, start, _end = offers.window(self.times, datetime(2026, 12, 20, 9, tzinfo=UTC))
        self.assertFalse(is_open)
        self.assertEqual(start, datetime(2026, 12, 23, tzinfo=UTC))

    def test_across_the_weekend(self):
        times = {"open_day": 5, "open_hour": 12, "close_day": 0, "close_hour": 12}  # Sat noon to Mon noon
        is_open, start, end = offers.window(times, datetime(2026, 12, 20, 9, tzinfo=UTC))
        self.assertTrue(is_open)
        self.assertEqual(start, datetime(2026, 12, 19, 12, tzinfo=UTC))
        self.assertEqual(end, datetime(2026, 12, 21, 12, tzinfo=UTC))

    def test_odd_settings_fall_back_to_the_usual_times(self):
        self.assertEqual(
            offers.times({"open_day": "x", "close_hour": "20"}), {**self.times, "close_hour": 20}
        )


class PanelTests(unittest.TestCase):
    def test_open(self):
        card = offers.offers_card({}, now=THURSDAY)
        said = cards.words(card)
        self.assertIn("## 🛡️ Clan offers", said)
        self.assertIn("🟢 **Open now** until <t:1797703200:F>, <t:1797703200:R>", said)
        self.assertEqual(cards.labels(card), ["Ask for your clan", "Offer list"])
        self.assertFalse(cards.button(card, "Ask for your clan").disabled)
        self.assertIsNone(card.timeout)

    def test_closed(self):
        card = offers.offers_card({}, now=TUESDAY)
        self.assertIn("🔴 **Closed.** Opens <t:1797379200:F>", cards.words(card))
        self.assertTrue(cards.button(card, "Closed").disabled)

    def test_the_buttons_keep_their_names(self):
        for now in (THURSDAY, TUESDAY):
            ids = [item.custom_id for item in cards.items(offers.offers_card({}, now=now))]
            self.assertEqual(ids, ["spinback:clanoffers:request", "spinback:clanoffers:list"])

    def test_it_looks_the_same_all_through_the_window(self):
        later = THURSDAY + timedelta(hours=5)
        self.assertEqual(
            offers.offers_card({}, now=THURSDAY).fingerprint(),
            offers.offers_card({}, now=later).fingerprint(),
        )


class OfferCase(TicketCase):
    def setUp(self):
        super().setUp()
        posted.ensure_table(self.db)
        offers.ensure_table(self.db)
        self.bot = SimpleNamespace(database=self.db, rce=self.rce(None))
        self.staff_room = Channel(self.server, 210, "staff-offers")
        self.public = Channel(self.server, 211, "clan-offers")
        self.server.channels += [self.staff_room, self.public]
        posted.save(self.db, 1, "clanoffers", settings={**ALWAYS, "staff_channel": 210})

    def rce(self, profile):
        async def player(_guild_id, _user_id):
            return profile

        return SimpleNamespace(configured=profile is not None, player=player)

    def press_by(self, user=None, **more):
        press = self.server.press(user, self.public, **more)
        press.client = self.bot
        return press

    async def ask(self, user=None, clan="Alpha", wanted="4x VIP", team="Kestrel\nWren"):
        card = offers.card(self.bot, self.server)
        press = await cards.press(card, "Ask for your clan", self.press_by(user))
        form = press.response.modal
        given = {"Clan name": clan, "What do you still need?": wanted, "Your team": team}
        press = await cards.submit(form, given, self.press_by(user))
        await background.settled()
        return press

    def last(self, press):
        return press.answers[-1]["view"]

    @property
    def request(self):
        return offers.requests(self.db, 1, offers.this_week(self.bot, 1))[0]


class AskingTests(OfferCase):
    async def test_a_clan_asks_and_staff_are_told(self):
        press = await self.ask()
        self.assertIn("✅ Sent to staff", press.words())
        self.assertIn("> 4x VIP", press.words())
        said = self.staff_room.words()
        self.assertIn("### 🛡️ Alpha asks for their clan offer", said)
        self.assertIn("**Asked by:** <@7>", said)
        self.assertIn("**They need**\n> 4x VIP", said)
        self.assertIn("**Their team**\n> Kestrel\n> Wren", said)
        self.assertEqual(
            cards.labels(self.staff_room.messages[0].view), ["Sorted", "Write to them", "Turn it down"]
        )

    async def test_the_game_bot_fills_in_the_clan(self):
        self.bot.rce = self.rce(
            PlayerProfile(
                linked=True, gamer_tag="Kestrel", clan_name="Alpha", clan_tag="ALP", clan_rank="Leader"
            )
        )
        card = offers.card(self.bot, self.server)
        press = await cards.press(card, "Ask for your clan", self.press_by())
        self.assertEqual(cards.fields(press.response.modal)["Clan name"].default, "Alpha")
        await self.ask()
        self.assertIn("**In game:** **Kestrel**, Leader of Alpha [ALP]", self.staff_room.words())

    async def test_one_request_a_week_for_each_clan(self):
        await self.ask()
        press = await self.ask(self.server.join(8, "Wren"), clan="  alpha ")
        self.assertIn("Alpha asked already this week", press.words())
        self.assertIn("by <@7>", press.words())
        self.assertEqual(len(offers.requests(self.db, 1, offers.this_week(self.bot, 1))), 1)
        self.assertEqual(len(self.staff_room.messages), 1)
        with mock.patch.object(offers, "utcnow", lambda: utcnow() + timedelta(weeks=1)):
            self.assertIn("✅ Sent to staff", (await self.ask()).words())

    async def test_whoever_asked_sees_how_it_stands_when_they_press_again(self):
        await self.ask()
        card = offers.card(self.bot, self.server)
        press = await cards.press(card, "Ask for your clan", self.press_by())
        self.assertIn("### ⏳ Staff have your request", press.words())
        self.assertIn("> 4x VIP", press.words())
        press = await cards.press(self.last(press), "Ask for another clan", self.press_by())
        self.assertEqual(press.response.modal.title, "Ask for your clan")

    async def test_closed(self):
        posted.save(self.db, 1, "clanoffers", settings=dict(offers.TIMES))
        with mock.patch.object(offers, "utcnow", lambda: TUESDAY):
            card = offers.offers_card({}, now=THURSDAY)  # a press on a panel that didn't notice yet
            press = await cards.press(card, "Ask for your clan", self.press_by())
        self.assertIn("Clan offers are closed", press.words())
        self.assertIn("<t:1797379200:F>", press.words())

    async def test_the_offer_list(self):
        card = offers.card(self.bot, self.server)
        press = await cards.press(card, "Offer list", self.press_by())
        self.assertIn("Staff haven't filled in the list yet", press.words())
        posted.save(self.db, 1, "clanoffers", settings={"offers": "- VIP for 4 members"})
        press = await cards.press(card, "Offer list", self.press_by())
        self.assertIn("- VIP for 4 members", press.words())

    async def test_a_missing_staff_channel_loses_nothing(self):
        posted.save(self.db, 1, "clanoffers", settings={"staff_channel": 999})
        self.assertIn("✅ Sent to staff", (await self.ask()).words())
        self.assertEqual(self.request["clan_name"], "Alpha")


class AnsweringTests(OfferCase):
    """What staff do with a request, on its card."""

    async def asyncSetUp(self):
        await self.ask()
        self.message = self.staff_room.messages[0]

    def staff(self):
        return self.press_by(self.server.moderator, message=self.message)

    async def test_sorted(self):
        await cards.press(self.message.view, "Sorted", self.staff())
        await background.settled()
        said = cards.words(self.message.view)
        self.assertIn("✅ **Sorted** by <@50>", said)
        self.assertEqual(cards.labels(self.message.view), ["Write to them"])
        self.assertIn("### ✅ Your clan offer is sorted", self.server.player.words())
        self.assertEqual(self.request["status"], "done")

    async def test_writing_to_them(self):
        press = await cards.press(self.message.view, "Write to them", self.staff())
        given = {"Your message": "Who is your co-leader?"}
        press = await cards.submit(press.response.modal, given, self.staff())
        await background.settled()
        self.assertIn("### 💬 Staff wrote about your clan offer", self.server.player.words())
        self.assertIn("> Who is your co-leader?", self.server.player.words())
        self.assertIn("**<@50> wrote:** Who is your co-leader?", cards.words(self.message.view))
        self.assertIn("Sorted", cards.labels(self.message.view))  # it still has to be done

    async def test_turning_it_down(self):
        press = await cards.press(self.message.view, "Turn it down", self.staff())
        press = await cards.submit(press.response.modal, {"Why": "Wren is on another list"}, self.staff())
        await background.settled()
        self.assertIn("❌ **Turned down** by <@50>", cards.words(self.message.view))
        self.assertIn("> Wren is on another list", self.server.player.words())
        self.assertEqual(self.request["status"], "no")

    async def test_a_clan_that_was_turned_down_may_ask_again(self):
        await offers.settle(self.bot, self.server, self.server.moderator, 1, "no", "Wren is on another list")
        card = offers.card(self.bot, self.server)
        press = await cards.press(card, "Ask for your clan", self.press_by())
        self.assertIn("### ❌ Your clan offer was turned down", press.words())
        self.assertIn("**Staff wrote**\n> Wren is on another list", press.words())
        press = await cards.press(self.last(press), "Ask again", self.press_by())
        form = press.response.modal
        self.assertEqual(cards.fields(form)["Your team"].default, "Kestrel\nWren")
        press = await cards.submit(form, {"What do you still need?": "2x VIP"}, self.press_by())
        await background.settled()
        self.assertIn("✅ Sent to staff", press.words())
        self.assertNotIn("Wren is on another list", cards.words(self.staff_room.messages[1].view))
        self.assertEqual((self.request["wanted"], self.request["status"]), ("2x VIP", "waiting"))
        self.assertEqual(len(self.staff_room.messages), 2)

    async def test_a_player_without_private_messages(self):
        self.server.player.dms_closed = True
        press = await cards.press(self.message.view, "Sorted", self.staff())
        self.assertIn("<@7> doesn't take private messages", press.words())
        self.assertIn("✅ **Sorted** by <@50>", cards.words(self.message.view))

    async def test_only_staff(self):
        press = await cards.press(self.message.view, "Sorted", self.press_by(message=self.message))
        self.assertIn("Only for staff", press.words())
        self.assertEqual(self.request["status"], "waiting")

    async def test_the_buttons_work_after_a_restart(self):
        listening = {
            item.custom_id
            for view in offers.listeners(self.bot)
            for item in view.walk_children()
            if hasattr(item, "custom_id")
        }
        self.assertLessEqual({item.custom_id for item in cards.items(self.message.view)}, listening)
        self.assertIn("spinback:clanoffers:request", listening)


class StaffPageTests(OfferCase):
    """/clanoffers."""

    async def open(self, page="home", manages=True):
        panel = offers.OfferPages(self.bot, self.server, manages)
        press = self.press_by(self.server.owner)
        await panel.show(press, getattr(panel, page))
        return self.last(press)

    def there(self, **more):
        return self.press_by(self.server.owner, **more)

    async def test_the_week(self):
        await self.ask()
        await self.ask(self.server.join(8, "Wren"), clan="Beta", wanted="A clan rank")
        offers.set_state(self.db, 1, "done", 50)
        card = await self.open()
        said = cards.words(card)
        self.assertIn("**2 clans asked this week.** 1 waits for an answer.", said)
        self.assertIn("✅ **Alpha**, <@7>: 4x VIP", said)
        self.assertIn("⏳ **Beta**, <@8>: A clan rank", said)
        self.assertEqual(cards.labels(card), ["Last week", "The panel", "Offer list", "Opening times"])
        self.assertEqual(cards.labels(await self.open(manages=False)), ["Last week"])

    async def test_one_request(self):
        await self.ask()
        card = self.last(await cards.pick(await self.open(), ["1"], self.there()))
        self.assertIn("**They need**\n> 4x VIP", cards.words(card))
        press = await cards.press(card, "Sorted", self.there())
        await background.settled()
        self.assertIn("✅ **Sorted**", press.words())
        self.assertIn("✅ **Sorted** by <@100>", cards.words(self.staff_room.messages[0].view))
        self.assertIn("Your clan offer is sorted", self.server.player.words())

    async def test_nobody_asked(self):
        self.assertIn("No clan asked this week yet.", cards.words(await self.open()))

    async def test_the_panel_and_the_staff_channel(self):
        posted.save(self.db, 1, "clanoffers", settings={"staff_channel": None})
        self.assertIn("⚠️ Staff aren't told about new requests", cards.words(await self.open()))
        card = await self.open("panel")
        card = self.last(await cards.pick(card, [self.public], self.there()))
        self.assertIn("✅ **Posted** in <#211>", cards.words(card))
        self.assertIn("## 🛡️ Clan offers", self.public.words())
        card = self.last(await cards.pick(card, [self.staff_room], self.there(), 1))
        self.assertIn("✅ **Saved**. New requests go to <#210>.", cards.words(card))
        self.assertEqual(posted.get(self.db, 1, "clanoffers").settings["staff_channel"], 210)

    async def test_a_staff_channel_everybody_can_read(self):
        self.staff_room.can[self.server.default_role.id] = True
        press = await cards.pick(await self.open("panel"), [self.staff_room], self.there(), 1)
        self.assertIn("Everybody can read #staff-offers", press.words())

    async def test_the_opening_times(self):
        await posted.put(self.db, self.server, "clanoffers", offers.card(self.bot, self.server), self.public)
        card = await self.open("times")
        for number, value in enumerate(("4", "18", "6", "20")):
            card = self.last(await cards.pick(card, [value], self.there(), number))
        self.assertIn("Friday 18:00 to Sunday 20:00", cards.words(card))
        await background.settled()
        self.assertIn("Friday 18:00 to Sunday 20:00", self.public.words())

    async def test_the_offer_list_is_written_in_a_form(self):
        press = await cards.press(await self.open(), "Offer list", self.there())
        press = await cards.submit(press.response.modal, {"What clans can ask for": "- VIP"}, self.there())
        self.assertIn("✅ **Saved**", press.words())
        self.assertEqual(posted.get(self.db, 1, "clanoffers").settings["offers"], "- VIP")

    async def test_the_pages_fit(self):
        for page in ("home", "panel", "times"):
            card = await self.open(page)
            self.assertLessEqual(sum(1 for _ in card.walk_children()), 40)

    async def test_a_refused_message(self):
        self.staff_room.refuse = refuse(403)
        with self.assertLogs(offers.log, "WARNING"):
            self.assertIn("✅ Sent to staff", (await self.ask()).words())


if __name__ == "__main__":
    unittest.main()
