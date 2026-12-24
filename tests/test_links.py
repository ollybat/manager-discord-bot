"""The links, Gems and store panels and the staff pages behind /panel (spinback/community/links.py)."""

import re
import unittest
from types import SimpleNamespace

import cards
from server import Channel
from spinback.brand.identity import WEBSITE_URL
from spinback.community import links, posted
from spinback.core import background
from test_ticket_live import TicketCase, refuse


class LinksCase(TicketCase):
    def setUp(self):
        super().setUp()
        posted.ensure_table(self.db)
        self.bot = SimpleNamespace(database=self.db, rce=SimpleNamespace(configured=True))
        self.news = Channel(self.server, 210, "links")
        self.server.channels.append(self.news)

    def there(self):
        return self.server.press(self.server.owner, self.news)

    def urls(self, card):
        return {item.label: item.url for item in cards.items(card) if item.url}


class PublicTests(LinksCase):
    def test_the_links_are_filled_in_from_the_website(self):
        card = links.links_card({})
        said = cards.words(card)
        self.assertIn("**Store**", said)
        self.assertIn("**Leaderboards**", said)
        self.assertNotIn("**Discord**", said)  # the website doesn't know the invite
        addresses = [item.url for item in cards.items(card)]
        self.assertIn(WEBSITE_URL, addresses)
        self.assertIn(WEBSITE_URL + "/leaderboard", addresses)

    def test_staff_can_change_and_hide_them(self):
        card = links.links_card(
            {"discord": "https://discord.gg/abc", "store": "", "clans": "https://c.example"}
        )
        self.assertIn("**Discord**", cards.words(card))
        self.assertNotIn("**Store**", cards.words(card))
        self.assertIn("https://c.example", [item.url for item in cards.items(card)])
        self.assertEqual(cards.labels(card)[0], "Join")

    def test_nothing_left_to_show(self):
        card = links.links_card({name: "" for name in links.LINKS})
        self.assertIn("Staff haven't added any links yet.", cards.words(card))

    def test_gems(self):
        card = links.gems_card({"note": "Double Gems on Friday"}, account=True)
        said = cards.words(card)
        self.assertIn("## 💎 Gems", said)
        self.assertIn("Lucky Dip and Clan Crate", said)
        self.assertIn("> Double Gems on Friday", said)
        self.assertEqual(self.urls(card), {"Open the Gems page": WEBSITE_URL + "/gems"})
        self.assertIn("My Gems", cards.labels(card))
        self.assertNotIn("My Gems", cards.labels(links.gems_card({}, account=False)))

    def test_gems_are_not_earned_by_playing(self):
        """Nothing in either bot gives Gems for playing, so no panel may promise it."""
        said = cards.words(links.gems_card({}, account=True)).lower()
        self.assertNotIn("just by playing", said)
        self.assertNotIn("every hour", said)

    def test_the_store_says_the_same_about_refunds_as_the_terms(self):
        card = links.store_card({}, account=True)
        said = cards.words(card)
        self.assertNotIn("No refunds", said)
        self.assertIn("within 14 days", said)
        self.assertEqual(
            self.urls(card),
            {
                "Open the store": WEBSITE_URL + "/store",
                "Terms": WEBSITE_URL + "/terms",
                "Privacy": WEBSITE_URL + "/privacy",
            },
        )
        self.assertIn("My orders", cards.labels(card))

    def test_a_link_without_an_address_is_no_button(self):
        self.assertEqual(
            self.urls(links.store_card({"terms": "", "privacy": ""}, account=False)).keys(),
            {"Open the store"},
        )

    def test_they_look_the_same_until_something_changes(self):
        for build in (links.links_card, links.gems_card, links.store_card):
            self.assertEqual(build({}).fingerprint(), build({}).fingerprint())
            self.assertIsNone(build({}).timeout)

    def test_addresses(self):
        self.assertEqual(links.address("site.example/x"), "https://site.example/x")
        self.assertEqual(links.address(" https://site.example "), "https://site.example")
        self.assertEqual(links.address(""), "")
        for wrong in ("not a site", "javascript:alert(1)", "ftp://x.example", "https://"):
            with self.assertRaises(links.Refused, msg=wrong):
                links.address(wrong)


class StaffTests(LinksCase):
    """/panel links, /panel gems and /panel store."""

    async def open(self, page="home"):
        panel = links.LinkPanels(self.bot, self.server)
        press = self.there()
        await panel.show(press, getattr(panel, page))
        return press.answers[-1]["view"]

    def last(self, press):
        return press.answers[-1]["view"]

    async def test_all_three_at_a_glance(self):
        await posted.put(self.db, self.server, "gems", links.gems_card({}), self.news)
        card = await self.open()
        said = cards.words(card)
        self.assertIn("**Our links**\nNot posted yet", said)
        self.assertIn("**Gems**\nIn <#210>", said)
        self.assertEqual(cards.labels(card), ["Open", "Open", "Open"])
        card = self.last(await cards.run(card, None, self.there(), cards.items(card)[1].callback))
        self.assertIn("## 💎 The Gems panel", cards.words(card))

    async def test_posting_it(self):
        card = await self.open("our_links")
        press = await cards.pick(card, [self.news], self.there())
        self.assertIn("✅ **Posted** in <#210>", press.words())
        self.assertIn("**Leaderboards**", self.news.words())

    async def test_changing_a_link_changes_the_posted_panel_too(self):
        await cards.pick(await self.open("our_links"), [self.news], self.there())
        press = await cards.pick(await self.open("our_links"), ["clans"], self.there(), 1)
        form = press.response.modal
        self.assertEqual(form.title, "The link to Clans")
        self.assertEqual(cards.fields(form)["Address"].default, WEBSITE_URL + "/clans")
        press = await cards.submit(form, {"Address": "clans.example"}, self.there())
        self.assertIn("✅ **Saved**", press.words())
        self.assertIn("**Clans:** https://clans.example", press.words())
        await background.settled()
        self.assertIn("https://clans.example", [i.url for i in cards.items(self.news.messages[0].view)])

    async def test_hiding_a_link_and_bringing_it_back(self):
        press = await cards.pick(await self.open("our_links"), ["map"], self.there(), 1)
        press = await cards.submit(press.response.modal, {"Address": ""}, self.there())
        self.assertIn("**Server map:** hidden", press.words())
        press = await cards.pick(self.last(press), ["map"], self.there(), 1)
        self.assertEqual(cards.fields(press.response.modal)["Address"].default, WEBSITE_URL + "/map")

    async def test_a_wrong_address(self):
        press = await cards.pick(await self.open("our_links"), ["clans"], self.there(), 1)
        press = await cards.submit(press.response.modal, {"Address": "my clans"}, self.there())
        self.assertIn("That isn't a web address", press.words())
        self.assertEqual(posted.get(self.db, 1, "links").settings, {})

    async def test_the_bot_makes_the_invite(self):
        made = []

        async def create_invite(**more):
            made.append(more)
            return SimpleNamespace(url="https://discord.gg/fresh")

        self.server.support.create_invite = create_invite
        self.server.rules_channel, self.server.system_channel = None, self.server.support
        self.server.vanity_url_code = None
        card = await self.open("our_links")
        self.assertIn("**Discord:** no invite yet", cards.words(card))
        press = await cards.press(card, "Make an invite", self.there())
        self.assertIn("**Discord:** https://discord.gg/fresh", press.words())
        self.assertEqual(made[0]["max_age"], 0)
        self.assertNotIn("Make an invite", cards.labels(self.last(press)))

    async def test_the_bot_may_not_make_an_invite(self):
        async def create_invite(**_more):
            raise refuse(403)

        self.server.support.create_invite = create_invite
        self.server.rules_channel, self.server.system_channel = self.server.support, None
        self.server.vanity_url_code = None
        press = await cards.press(await self.open("our_links"), "Make an invite", self.there())
        self.assertIn("I can't make an invite", press.words())

    async def test_a_server_with_its_own_address(self):
        self.server.vanity_url_code = "spinback"
        press = await cards.press(await self.open("our_links"), "Make an invite", self.there())
        self.assertIn("**Discord:** https://discord.gg/spinback", press.words())

    async def test_a_line_of_their_own(self):
        for page, name in (("our_links", "links"), ("gems", "gems"), ("store", "store")):
            press = await cards.press(await self.open(page), "Your line", self.there())
            press = await cards.submit(press.response.modal, {"Your line": "Sale until Friday"}, self.there())
            self.assertIn("> Sale until Friday", press.words())
            self.assertEqual(posted.get(self.db, 1, name).settings, {"note": "Sale until Friday"})

    async def test_the_pages_fit_on_a_card(self):
        for page in ("home", "our_links", "gems", "store"):
            card = await self.open(page)
            self.assertLessEqual(sum(1 for _ in card.walk_children()), 40, page)
            self.assertNotRegex(cards.words(card), re.compile("—|·"), page)


if __name__ == "__main__":
    unittest.main()
