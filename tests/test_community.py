import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

from spinback.community import boards as community
from spinback.core.database import Database
from spinback.core.rce import PlayerProfile


def make_db(tmp):
    database = Database(Path(tmp) / "t.sqlite3")
    database.migrate()
    community.ensure_tables(database)
    return database


class BountyTests(unittest.TestCase):
    def test_add_update_wipe_and_board(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = make_db(tmp)
            _row, new = community.add_bounty(db, 1, tag="[kos]", name="KOS", reward=18, grid="w25")
            self.assertTrue(new)
            row, new = community.add_bounty(db, 1, tag="KOS", name="KOS", reward=20, grid="W25")
            self.assertFalse(new)
            self.assertEqual(row["reward"], 20)
            community.add_bounty(db, 1, tag="SEA", name="Seaklan", reward=30, role_id=55)
            rows = community.active_bounties(db, 1)
            self.assertEqual([r["clan_tag"] for r in rows], ["SEA", "KOS"])  # biggest reward first
            community.set_wipes(db, row["bounty_id"], 2)
            board = community.bounty_board(
                community.active_bounties(db, 1), currency="GBP", note="make a ticket before raiding"
            )
            self.assertEqual(board.title, "💎 Bounty Board 💎")
            self.assertIn("W25 **[KOS] KOS** — 💵 **£20** `2/3 wipes`", board.description)
            self.assertIn("**<@&55>**", board.description)
            self.assertIn("**Total: £50 GBP**", board.description)
            self.assertIn("> make a ticket before raiding", board.description)
            community.close_bounty(db, row["bounty_id"], "claimed", 9)
            self.assertIsNone(community.find_bounty(db, 1, "KOS"))
            self.assertEqual(len(community.active_bounties(db, 2)), 0)

    def test_empty_board(self):
        self.assertIn("No bounties", community.bounty_board([]).description)


class ClanOfferTests(unittest.TestCase):
    schedule = dict(community.OFFERS_DEFAULT)  # Wednesday 00:00 to Saturday 18:00

    def test_window_open_and_closed(self):
        thursday = datetime(2026, 12, 17, 12, tzinfo=UTC)
        is_open, start, end = community.offers_window(self.schedule, thursday)
        self.assertTrue(is_open)
        self.assertEqual(start, datetime(2026, 12, 16, tzinfo=UTC))
        self.assertEqual(end, datetime(2026, 12, 19, 18, tzinfo=UTC))
        tuesday = datetime(2026, 12, 15, 23, tzinfo=UTC)
        is_open, start, _end = community.offers_window(self.schedule, tuesday)
        self.assertFalse(is_open)
        self.assertEqual(start, datetime(2026, 12, 16, tzinfo=UTC))
        sunday = datetime(2026, 12, 20, 9, tzinfo=UTC)
        is_open, start, _end = community.offers_window(self.schedule, sunday)
        self.assertFalse(is_open)
        self.assertEqual(start, datetime(2026, 12, 23, tzinfo=UTC))

    def test_window_across_the_weekend(self):
        schedule = {"open_day": 5, "open_hour": 12, "close_day": 0, "close_hour": 12}  # Sat noon to Mon noon
        sunday = datetime(2026, 12, 20, 9, tzinfo=UTC)
        is_open, start, end = community.offers_window(schedule, sunday)
        self.assertTrue(is_open)
        self.assertEqual(start, datetime(2026, 12, 19, 12, tzinfo=UTC))
        self.assertEqual(end, datetime(2026, 12, 21, 12, tzinfo=UTC))

    def test_one_request_per_clan_per_week(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = make_db(tmp)
            saved, earlier = community.add_offer_request(db, 1, "2026-12-16", "Alpha Clan", 7, "4x VIP", "")
            self.assertTrue(saved)
            saved, earlier = community.add_offer_request(
                db, 1, "2026-12-16", "  alpha   CLAN ", 8, "rank", ""
            )
            self.assertFalse(saved)
            self.assertEqual(earlier["user_id"], 7)
            saved, _ = community.add_offer_request(db, 1, "2026-12-23", "Alpha Clan", 7, "4x VIP", "")
            self.assertTrue(saved)
            self.assertEqual(len(community.offer_requests(db, 1, "2026-12-16")), 1)

    def test_panel_buttons_follow_the_window(self):
        open_view = community.ClanOffersPanel(None, self.schedule, datetime(2026, 12, 17, tzinfo=UTC))
        closed_view = community.ClanOffersPanel(None, self.schedule, datetime(2026, 12, 15, tzinfo=UTC))
        self.assertTrue(open_view.is_persistent())

        def request_button(view):
            return next(
                i
                for i in view.walk_children()
                if getattr(i, "custom_id", None) == community.OFFERS_REQUEST_ID
            )

        self.assertFalse(request_button(open_view).disabled)
        self.assertEqual(request_button(open_view).label, "Request offer")
        self.assertTrue(request_button(closed_view).disabled)
        text = " ".join(getattr(i, "content", "") for i in closed_view.walk_children())
        self.assertIn("Closed. Opens <t:", text)


class PanelTests(unittest.TestCase):
    def test_panel_settings_merge(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = make_db(tmp)
            community.save_panel(db, 1, "links", settings={"website": "https://a.example"})
            saved = community.save_panel(
                db, 1, "links", settings={"store": "https://b.example"}, message_id=5
            )
            self.assertEqual(saved.settings, {"website": "https://a.example", "store": "https://b.example"})
            self.assertEqual(community.get_panel(db, 1, "links").message_id, 5)
            self.assertEqual(community.get_panel(db, 2, "links").settings, {})

    def test_links_panel_only_shows_set_links(self):
        view = community.LinksPanel({"website": "https://a.example", "discord": "https://discord.gg/x"})
        buttons = [i for i in view.walk_children() if getattr(i, "url", None)]
        self.assertEqual([b.label for b in buttons], ["Join", "Open"])
        self.assertEqual(community._https("site.example"), "https://site.example")
        self.assertEqual(community._https(""), "")

    def test_store_and_gems_panels(self):
        store = community.StorePanel("https://s.example", "https://p.example", account_button=True)
        labels = [getattr(i, "label", None) for i in store.walk_children()]
        self.assertIn("Visit Store", labels)
        self.assertIn("Privacy Policy", labels)
        self.assertIn("My orders", labels)
        gems = community.GemsPanel("https://g.example")
        text = " ".join(getattr(i, "content", "") for i in gems.walk_children())
        self.assertIn("Gems System", text)
        self.assertIn("Clan Crate", text)


class AccountTests(unittest.TestCase):
    def member(self):
        return SimpleNamespace(
            display_name="Kestrel", display_avatar=SimpleNamespace(url="https://cdn.example/a.png")
        )

    def test_account_with_store(self):
        profile = PlayerProfile.from_json(
            {
                "linked": True,
                "gamerTag": "Kestrel Raider",
                "platform": "xbox",
                "store": {
                    "orders": [
                        {
                            "id": "o1",
                            "items": "1× VIP",
                            "total": 9.99,
                            "currency": "GBP",
                            "status": "paid",
                            "paidAt": "2026-12-01T10:00:00Z",
                            "delivered": True,
                        }
                    ],
                    "gems": 1200,
                    "vip": {"active": True, "until": "lifetime"},
                },
            }
        )
        result = community.account_embed(self.member(), profile)
        values = {field.name: field.value for field in result.fields}
        self.assertIn("Kestrel Raider", values["🎮 Gamer tag"])
        self.assertEqual(values["💎 Gems"], "**1,200**")
        self.assertIn("£9.99", values["🧾 Recent orders"])

    def test_account_unreachable_and_unlinked(self):
        self.assertIn("can't be reached", community.account_embed(self.member(), None).description)
        result = community.account_embed(self.member(), PlayerProfile(linked=False))
        self.assertIn("Not linked", result.fields[0].value)


if __name__ == "__main__":
    unittest.main()
