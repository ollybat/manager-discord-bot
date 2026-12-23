"""The saved chat of a ticket (spinback/tickets/transcript.py), in the layout the server's owner asked for."""

import asyncio
import unittest
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from spinback.core import background
from spinback.tickets import actions, cards, saved_replies
from spinback.tickets.transcript import render
from test_ticket_live import TicketCase

START = datetime(2026, 12, 21, 17, 55, 38, tzinfo=UTC)


class CardTests(TicketCase):
    """A ticket as it looks now: everything the bot says is on a card."""

    def setUp(self):
        super().setUp()
        self.channel = self.server.ticket(
            issue="billing", details="What's wrong? My Gems never came\nWhen did you buy it? Yesterday"
        )
        self.at = 0

    def after(self, seconds):
        """The newest message was sent this long after the ticket was opened."""
        self.channel.messages[-1].created_at = START + timedelta(seconds=seconds)

    async def text(self, **more):
        self.db.update_ticket("AB12CD34", closed_at=(START + timedelta(hours=2)).isoformat(), **more)
        row = dict(self.channel.row(), opened_at=START.isoformat())
        messages = [message async for message in self.channel.history(limit=None, oldest_first=True)]
        called = self.service.live.called(row)
        return await render(messages, self.channel, {"id": "AB12CD34", "owner": "7"}, row, called=called)

    async def call(self, title, more="", *, who=None, **facts):
        await self.channel.send(view=cards.staff_call(" ".join(w.mention for w in who), title, more, **facts))

    async def test_a_whole_ticket(self):
        player, staff, me = self.server.player, self.server.moderator, self.server.me
        roles = list(self.server.roles_by_key.values())
        await self.service.live.post(self.channel, self.channel.row(), roles)
        self.after(0)
        self.channel.said(player, "hello, are they lost?")
        self.after(10)
        await self.channel.send(view=cards.ai_answer("They come within **5 minutes**.", first=True))
        self.after(12)
        self.channel.said(player, "!pop")
        self.after(60)
        await self.call(
            cards.HANDOVER, who=roles, summary="Paid for 500 Gems, they never came", priority="high"
        )
        self.after(120)
        await self.call("Nobody has this ticket yet", "It has waited 45 minutes.", who=roles)
        self.after(2820)
        await actions.take(self.service, self.channel, staff)
        self.after(3000)
        await self.channel.send(view=cards.staff_answer(staff, "Hi <@7>, I gave you the Gems."))
        self.after(3060)
        await background.settled()
        text = await self.text(status="closed", closed_by=me.id, close_reason="Gems given")
        lines = text.splitlines()

        for line in (
            "• Topic:           🛒 Billing",
            "• Region:          🇪🇺 EU",
            "• Priority:        🔵 Normal",
            "• Claimed By:      Fennick",
            "• Final Status:    🔒 Closed automatically — Gems given",
            "• Escalated:       Dec 21, 2026 at 5:57:38 PM (After 2m)",
            "• Message Count:   8 messages (3 User | 5 Bot)",
            "• Avg Bot Reply:   ~2.0 seconds",
            "[05:55:38 PM] 🤖 SpinBack Manager [BOT]",
            "   ├─ 📦 [Ticket Card: 🛒 Billing]",
            "   │     What's wrong? My Gems never came",
            f'   └─ 📣 Staff Alert: Pinged {len(roles)} Staff Roles — "A new ticket"',
            "   └─ 🤖 [AI Response]",
            "         They come within 5 minutes.",
            f'   ├─ 📣 Staff Alert: Pinged {len(roles)} Staff Roles — "The AI helper asks for a person"',
            "   ├─ What it's about: Paid for 500 Gems, they never came",
            f"   └─ ⏰ SLA Reminder: Pinged {len(roles)} Staff Roles — "
            '"Nobody has this ticket yet. It has waited 45 minutes."',
            "   └─ ✋ @Fennick is handling this ticket.",
            "[06:46:38 PM] 👤 Fennick (sent with the staff tools)",
            "   └─ Hi @Kestrel, I gave you the Gems.",
        ):
            self.assertIn(line, lines)
        i = lines.index("📝 ACTIVITY SUMMARY") + 2
        self.assertEqual(
            lines[i : lines.index("", i)],
            [
                f"1. User opened the ticket; bot notified {len(roles)} staff roles.",
                "2. User talked to the AI helper (1 message).",
                '3. User ran the "!pop" command.',
                "4. The AI helper handed the ticket over and re-pinged staff: Paid for 500 Gems, they never came.",
                "5. Ticket went unanswered for 45 minutes, triggering an automated reminder.",
                "6. Fennick took the ticket.",
                "7. Staff replied: Fennick.",
                "8. The bot closed the ticket: Gems given.",
            ],
        )
        self.assertNotIn("**", text)
        self.assertNotIn("Powered by", text)

    async def test_what_happened_to_the_ticket(self):
        friend = self.server.join(8, "Wren")
        other = self.server.owner
        await actions.take(self.service, self.channel, self.server.moderator)
        await actions.let_in(self.service, self.channel, friend, self.server.moderator)
        await actions.take(self.service, self.channel, other, by=self.server.moderator, over=True)
        await self.call("The player asks for a person", who=[self.server.moderator])
        await background.settled()
        text = await self.text()
        for line in (
            "Fennick took the ticket.",
            "Fennick added Wren to the ticket.",
            "Fennick gave the ticket to Bramble.",
            "User asked for a person; staff were pinged.",
        ):
            self.assertIn(line, text)
        self.assertIn('📣 Staff Alert: Pinged @Fennick — "The player asks for a person"', text)

    async def test_files_from_the_form_are_linked(self):
        await self.channel.send(view=cards.files_card(7, ["raid.png"], [], []))
        self.channel.messages[-1].attachments = [
            SimpleNamespace(filename="raid.png", url="https://cdn.example/attachments/raid.png")
        ]
        text = await self.text()
        self.assertIn("   ├─ 📥 Added to the form by @Kestrel", text)
        self.assertIn("   └─ 📎 Attachment: raid.png — https://cdn.example/attachments/raid.png", text)

    async def test_times_and_own_icons_are_written_out(self):
        self.channel.said(self.server.player, "wipe <t:1766340000:R> <:gg:123> </pop:55>")
        text = await self.text()
        self.assertIn("wipe Dec 21, 2025 at 6:00:00 PM :gg: /pop", text)

    async def test_a_saved_reply_is_from_whoever_sent_it(self):
        saved_replies.save_reply(self.db, 1, "Restart", "Restart your game please.", 50)
        await actions.say(self.service, self.channel, self.server.moderator, "Restart your game please.")
        self.assertIn("Staff replied: Fennick.", await self.text())


class OlderTests(unittest.TestCase):
    def test_a_ticket_from_before_the_cards(self):
        read_called = False

        async def read_image():
            nonlocal read_called
            read_called = True
            return b"image-bytes"

        start = datetime(2026, 12, 21, 17, 55, 38, tzinfo=UTC)
        me = SimpleNamespace(id=1, display_name="SpinBack Manager", bot=True)
        rce = SimpleNamespace(id=2, display_name="SpinBack RCE", bot=True)
        owner = SimpleNamespace(id=7004, display_name="Kestrel", bot=False)
        roles = [SimpleNamespace(id=n) for n in range(5)]

        def msg(seconds, author, content="", **extra):
            base = {"mentions": [], "role_mentions": [], "embeds": [], "components": [], "attachments": []}
            base.update(extra)
            return SimpleNamespace(
                author=author, content=content, created_at=start + timedelta(seconds=seconds), **base
            )

        attachment = SimpleNamespace(
            filename="spinback-logo.jpg", url="https://cdn.example/logo.jpg", read=read_image
        )
        embed = SimpleNamespace(
            title="SpinBack AI", description="Here are the rules.", fields=[], author=None
        )
        messages = [
            msg(0, me, "<@7004>", mentions=[owner], attachments=[attachment]),
            msg(
                1,
                me,
                "📣 <@&0> <@&1> — A support ticket needs attention (ticket **C7E59B36**).",
                role_mentions=roles,
            ),
            msg(14, owner, "hello <@1>", mentions=[me]),
            msg(15, me, embeds=[embed]),
            msg(341, owner, "!pop"),
            msg(
                342,
                rce,
                embeds=[SimpleNamespace(title="Population", description="12 online", fields=[], author=None)],
            ),
            msg(
                13589,
                me,
                "📣 <@&0> — The AI helper handed this ticket over to staff (ticket **C7E59B36**).",
                role_mentions=roles,
            ),
            msg(
                15585,
                me,
                "📣 <@&0> — This ticket has waited 33 min with nobody on it (ticket **C7E59B36**).",
                role_mentions=roles,
            ),
            msg(16106, owner, "close my ticket <@1>", mentions=[me]),
        ]
        guild = SimpleNamespace(
            name="SpinBack", me=me, get_member=lambda member_id: {7004: owner}.get(member_id)
        )
        channel = SimpleNamespace(guild=guild, created_at=start, id=456, name="eu-general-kestrel-c7e59b36")
        record = {
            "ticket_id": "C7E59B36",
            "opened_at": start.isoformat(),
            "closed_at": (start + timedelta(seconds=16119)).isoformat(),
            "claimed_by": None,
            "status": "closed",
        }
        text = asyncio.run(
            render(
                messages,
                channel,
                {"id": "C7E59B36", "owner": "7004"},
                record,
                closed_by=owner,
                reason="Solved",
            )
        )

        self.assertFalse(read_called)
        self.assertIn("📋 SUPPORT TICKET TRANSCRIPT", text.splitlines()[1])
        self.assertTrue(text.startswith("╔"))
        for line in (
            "• Server:          SpinBack",
            "• Channel:         #eu-general-kestrel-c7e59b36",
            "• Ticket ID:       C7E59B36",
            "• Ticket Owner:    Kestrel (ID: 7004)",
            "• Claimed By:      ❌ Unclaimed (No staff responded)",
            "• Final Status:    🔒 Closed by User — Solved",
            "• Opened:          Dec 21, 2026 at 5:55:38 PM",
            "• Escalated:       Dec 21, 2026 at 9:42:07 PM (After 3h 46m)",
            "• Closed:          Dec 21, 2026 at 10:24:17 PM",
            "• Total Duration:  4 hours, 28 minutes, 39 seconds",
            "• Message Count:   9 messages (3 User | 6 Bot)",
            "• Avg Bot Reply:   ~1.0 seconds",
            "[05:55:38 PM] 🤖 SpinBack Manager [BOT]",
            "   ├─ Mentioned: @Kestrel",
            "   └─ 📎 Attachment: spinback-logo.jpg — https://cdn.example/logo.jpg",
            '   └─ 📣 Staff Alert: Pinged 5 Staff Roles — "A support ticket needs attention"',
            '   └─ ⏰ SLA Reminder: Pinged 5 Staff Roles — "This ticket has waited 33 min with nobody on it"',
            "[05:55:52 PM] 👤 Kestrel",
            "   └─ hello @SpinBack Manager",
            "[06:01:20 PM] ⚙️ SpinBack RCE [BOT]",
            "   └─ 📦 [Embed: Population]",
            "         12 online",
            '3. User ran the "!pop" command via SpinBack RCE.',
            "4. The AI helper handed the ticket over and re-pinged staff.",
            "5. Ticket went unanswered for 33 minutes, triggering an automated reminder.",
            "6. User closed the ticket: Solved.",
        ):
            self.assertIn(line, text)
        self.assertIn("2. User talked to the AI helper (2 messages).", text)
        self.assertTrue(text.endswith("═" * 76 + "\n"))
        self.assertTrue(all(len(line) <= 120 for line in text.splitlines()[:3]))

    def test_people_and_times_it_does_not_know(self):
        guild = SimpleNamespace(name="SpinBack", me=None, get_member=lambda _member_id: None)
        channel = SimpleNamespace(guild=guild, created_at=None, id=789, name="ticket-42")
        text = asyncio.run(render([], channel, {"owner": "9999"}, {"status": "open"}))
        self.assertIn("• Channel:         #ticket-42", text)
        self.assertIn("• Message Count:   0 messages (0 User | 0 Bot)", text)
        self.assertIn("• Opened:          Unknown", text)
        self.assertIn("• Ticket Owner:    Unknown (ID: 9999)", text)
        self.assertIn("• Claimed By:      ❌ Unclaimed (No staff responded)", text)
        self.assertIn("• Final Status:    🟢 Still open", text)
        self.assertIn("• Copy Made:", text)
        self.assertIn("Generated by SpinBack Manager • ", text)


if __name__ == "__main__":
    unittest.main()
