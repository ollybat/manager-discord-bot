"""How tickets look: the support panel, the card on top of a ticket, the queue, the rating and the log (tickets/cards.py)."""

import unittest
from datetime import timedelta
from types import SimpleNamespace

import cards
from spinback.brand import banners
from spinback.core.utils import utcnow
from spinback.staff.stats import TicketStats
from spinback.tickets import cards as look


def ticket(**more):
    now = utcnow().isoformat()
    return {
        "ticket_id": "AB12CD34",
        "guild_id": 1,
        "owner_id": 7,
        "issue": "billing",
        "region": "EU",
        "status": "open",
        "claimed_by": None,
        "priority": "normal",
        "opened_at": now,
        "last_activity_at": now,
        "owner_left": 0,
        "auto_close_at": None,
        "details": "In-game name: Kestrel\nWhich purchase is it about? 1,000 Gems\nWhat's wrong? Paid at 18:30: nothing came",
        **more,
    }


class SupportPanelTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(banners.use, None)

    def test_one_box_with_every_topic_and_one_menu(self):
        panel = look.support_panel("https://discord.gg/spinback", None)
        self.assertTrue(panel.is_persistent())
        said = cards.words(panel)
        self.assertIn("## 🎫 SpinBack support", said)
        for _key, emoji, name, about in look.TOPICS:
            self.assertIn(f"**{emoji} {name}**\n{about}", said)
        self.assertIn("discord.gg/spinback", said)
        self.assertNotIn("discord.gg", cards.words(look.support_panel("", None)))
        select = cards.menu(panel)
        self.assertEqual(select.custom_id, "spinback:ticket:type")
        self.assertEqual([o.value for o in select.options], ["ingame", "billing", "bounty", "general"])

    def test_the_banner_replaces_the_heading_and_stays_out_of_the_holidays(self):
        banners.use({"set": 1, "look": "christmas", "names": {"tickets": "Support"}})
        panel = look.support_panel("", None)
        self.assertNotIn("## ", cards.words(panel))
        url = next(p for p in cards.walk(panel) if p["type"] == 12)["items"][0]["media"]["url"]
        self.assertTrue(url.endswith("/banners/1/tickets.jpg"), url)


class TicketCardTests(unittest.TestCase):
    def test_the_player_reads_what_they_wrote_and_who_is_on_it(self):
        said = cards.words(look.ticket_card(ticket()))
        self.assertIn("## 🛒 Billing", said)
        self.assertIn("<@7>, welcome!", said)
        self.assertIn("**In-game name:** Kestrel", said)
        self.assertIn("**Which purchase is it about?** 1,000 Gems", said)
        self.assertIn("**What's wrong?** Paid at 18:30: nothing came", said)
        self.assertIn("**Handled by:** nobody yet", said)
        self.assertIn("**Priority:** 🔵 Normal", said)
        self.assertIn("🇪🇺 EU", said)
        self.assertIn("`AB12CD34`", said)

    def test_it_says_who_has_the_ticket_and_how_urgent_it_is(self):
        said = cards.words(look.ticket_card(ticket(claimed_by=50, priority="urgent")))
        self.assertIn("**Handled by:** <@50>", said)
        self.assertIn("**Priority:** 🔴 Urgent", said)

    def test_it_says_when_a_quiet_ticket_closes_by_itself(self):
        now = utcnow()
        quiet = ticket(last_activity_at=(now - timedelta(hours=30)).isoformat())
        self.assertIn(
            "🟡 **Quiet.** The last message was <t:", cards.words(look.ticket_card(quiet, hours=24))
        )
        closing = ticket(
            last_activity_at=(now - timedelta(hours=60)).isoformat(),
            auto_close_at=(now + timedelta(hours=5)).isoformat(),
        )
        self.assertIn("🔴 **Closes <t:", cards.words(look.ticket_card(closing, hours=24)))
        self.assertNotIn("Quiet", cards.words(look.ticket_card(ticket(), hours=24)))

    def test_it_says_when_the_player_is_done_or_gone(self):
        self.assertIn("ready to close", cards.words(look.ticket_card(ticket(status="close_requested"))))
        self.assertIn("left the server", cards.words(look.ticket_card(ticket(owner_left=1))))

    def test_what_the_game_bot_knows_and_the_ai_get_their_own_lines(self):
        said = cards.words(look.ticket_card(ticket(), about="**In game:** Kestrel (Xbox)", ai=True))
        self.assertIn("**In game:** Kestrel (Xbox)", said)
        self.assertIn("AI helper", said)
        self.assertNotIn("AI helper", cards.words(look.ticket_card(ticket())))

    def test_old_tickets_still_read_well(self):
        old = ticket(
            issue="raid",
            details="🎮 In-game name: Kestrel\n❓ Which raid, and when did it happen? Friday at 20:00\n📝 Details: They\nlogged off",
        )
        said = cards.words(look.ticket_card(old))
        self.assertIn("**In-game name:** Kestrel", said)
        self.assertIn("**Which raid, and when did it happen?** Friday at 20:00", said)
        self.assertIn("**Details:** They logged off", said)
        self.assertEqual(look.answers(""), [])
        self.assertEqual(look.answers("just words"), [("What happened:", "just words")])

    def test_what_a_player_wrote_cant_change_the_look(self):
        said = cards.words(look.ticket_card(ticket(details="In-game name: **x** # `y`")))
        self.assertIn("**In-game name:** \\*\\*x\\*\\* # \\`y\\`", said)


class OtherCardTests(unittest.TestCase):
    def test_the_place_in_the_queue(self):
        said = cards.words(look.queue_card(1, 1, None, dms=False))
        self.assertIn("You're next in line", said)
        self.assertNotIn("message you", said)
        said = cards.words(look.queue_card(3, 4, 25, dms=True))
        self.assertIn("You're number 3 in line", said)
        self.assertIn("25 min", said)
        self.assertIn("private message", said)

    def test_the_rating_says_what_staff_see(self):
        said = cards.words(look.rating_card())
        self.assertIn("How did we do?", said)
        self.assertNotIn("only ever see the average", said)
        self.assertIn("Staff can see your rating", said)

    def test_the_log_card(self):
        closer = SimpleNamespace(mention="<@50>")
        row = ticket(closed_by=50, claimed_by=50)
        said = cards.words(look.archive_card(row, closer, "Gems *sent*", "billing.txt"))
        self.assertIn("**Ticket:** `AB12CD34`", said)
        self.assertIn("**Player:** <@7>", said)
        self.assertIn("**Closed by:** <@50>", said)
        self.assertIn("**Why:** Gems \\*sent\\*", said)

    def test_the_numbers(self):
        guild = SimpleNamespace(name="SpinBack")
        empty = cards.words(look.stats_card(guild, TicketStats()))
        self.assertIn("Nothing is open right now", empty)
        self.assertIn("No ratings yet", empty)
        busy = cards.words(
            look.stats_card(
                guild,
                TicketStats(
                    open_total=3,
                    unclaimed=2,
                    claimed=1,
                    close_requested=1,
                    closed_recent=8,
                    closed_month=30,
                    average_claim_minutes=12,
                    average_close_minutes=600,
                    regions=[("EU", 2), ("NA", 1)],
                    priorities=[("urgent", 1), ("normal", 2)],
                    top_claimers=[(5, 9, 14.0)],
                    rating_average=4.5,
                    rating_count=8,
                ),
            )
        )
        for line in (
            "**Open now:** 3",
            "**Nobody on it:** 2",
            "<@5>: 9 tickets",
            "4.5 out of 5",
            "EU 2, NA 1",
        ):
            self.assertIn(line, busy)

    def test_how_long_it_has_been_quiet(self):
        naive = utcnow().replace(tzinfo=None).isoformat()
        self.assertEqual(look.quiet(naive, 24), "🟢")
        old = (utcnow() - timedelta(hours=49)).isoformat()
        self.assertEqual(look.quiet(old, 24), "🔴")
        self.assertEqual(look.quiet(old, 48), "🟡")
        self.assertEqual(look.quiet(naive, 24, owner_left=True), "🔴")


if __name__ == "__main__":
    unittest.main()
