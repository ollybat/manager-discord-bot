"""What a player sees of their own account (spinback/community/account.py)."""

import unittest
from types import SimpleNamespace

import cards
from spinback.community import account
from spinback.core.rce import PlayerProfile
from test_ticket_live import TicketCase

ORDER = {
    "id": "ord_1",
    "items": "1× VIP",
    "total": 9.99,
    "currency": "GBP",
    "status": "paid",
    "paidAt": "2026-12-01T10:00:00Z",
    "delivered": True,
}


def profile(orders=(ORDER,), vip=None, **more):
    return PlayerProfile.from_json(
        {
            "linked": True,
            "gamerTag": "Kestrel Raider",
            "platform": "xbox",
            "clan": {"name": "Alpha", "tag": "ALP", "rank": "Leader"},
            "online": True,
            "store": {
                "orders": list(orders),
                "gems": 1200,
                "vip": vip or {"active": True, "until": "lifetime"},
            },
            **more,
        }
    )


class AccountTests(TicketCase):
    def bot(self, found, configured=True):
        async def player(_guild_id, _user_id):
            return found

        return SimpleNamespace(
            database=self.db, tickets=self.service, rce=SimpleNamespace(configured=configured, player=player)
        )

    async def see(self, found, **more):
        press = self.server.press()
        await account.show_account(press, self.bot(found, **more))
        return press

    async def test_everything_about_them(self):
        press = await self.see(profile())
        said = press.words()
        self.assertIn("## Kestrel", said)
        self.assertIn("**Gamer tag:** Kestrel Raider (Xbox)", said)
        self.assertIn("**Clan:** [ALP] Alpha, Leader", said)
        self.assertIn("🟢 On the server now", said)
        self.assertIn("**Gems:** 1,200", said)
        self.assertIn("**VIP:** for life", said)
        self.assertIn("- 1 Dec 2026: 1× VIP, £9.99, delivered", said)
        self.assertTrue(press.answers[-1]["ephemeral"])

    async def test_vip_that_runs_out_or_is_not_there(self):
        said = (await self.see(profile(vip={"active": True, "until": "2027-01-04T00:00:00Z"}))).words()
        self.assertIn("**VIP:** until 4 Jan 2027", said)
        self.assertIn("**VIP:** no", (await self.see(profile(vip={"active": False}))).words())

    async def test_no_orders_and_no_clan(self):
        said = (await self.see(profile(orders=(), clan=None))).words()
        self.assertIn("You haven't bought anything yet.", said)
        self.assertIn("**Clan:** none", said)

    async def test_something_that_did_not_arrive_can_be_asked_about_at_once(self):
        press = await self.see(profile(orders=({**ORDER, "delivered": False},)))
        card = press.answers[-1]["view"]
        self.assertIn("1 order you paid for hasn't been delivered yet", cards.words(card))
        press = await cards.press(card, "Get help with it", self.server.press())
        self.assertEqual(press.response.modal.title, "Open a ticket: Billing")
        asked = cards.fields(press.response.modal)["Which purchase is it about?"]
        self.assertEqual(asked.default, "1× VIP, order ord_1")

    async def test_not_linked_yet(self):
        self.db.upsert_config(1, link_channel=self.server.support.id)
        press = await self.see(PlayerProfile(linked=False))
        self.assertIn("You haven't linked your gamer tag yet", press.words())
        self.assertIn("Link it now", cards.labels(press.answers[-1]["view"]))
        self.db.upsert_config(1, link_channel=None)
        press = await self.see(PlayerProfile(linked=False))
        self.assertNotIn("Link it now", cards.labels(press.answers[-1]["view"]))

    async def test_the_game_bot_does_not_answer(self):
        self.assertIn("The game bot doesn't answer", (await self.see(None)).words())
        self.assertIn("isn't connected to the game bot", (await self.see(None, configured=False)).words())

    async def test_a_name_cannot_change_how_the_card_looks(self):
        self.assertIn(r"**Gamer tag:** \*x\* (Xbox)", (await self.see(profile(gamerTag="*x*"))).words())

    async def test_the_button_on_a_panel_opens_it(self):
        press = self.server.press()
        press.client = self.bot(profile())
        card = account.kit.Card(account.kit.row(account.account_button("My Gems")), timeout=None)
        self.assertEqual(cards.items(card)[0].custom_id, "spinback:account:show")
        await cards.press(card, "My Gems", press)
        self.assertIn("**Gems:** 1,200", press.words())


if __name__ == "__main__":
    unittest.main()
