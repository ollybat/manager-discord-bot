"""Opening a ticket and the card on top of it (spinback/tickets/service.py and live.py)."""

import io
import os
import tempfile
import unittest
from datetime import timedelta
from types import SimpleNamespace
from unittest import mock

import discord

import cards
from server import Server
from spinback.core import background
from spinback.core.rce import PlayerProfile
from spinback.core.utils import utcnow
from spinback.staff import duty
from spinback.tickets.service import TicketService
from test_ai import make_db

PNG = b"\x89PNG\r\n\x1a\n" + b"a picture"


def refuse(status, words="no"):
    kind = {403: discord.Forbidden, 404: discord.NotFound}.get(status, discord.HTTPException)
    return kind(SimpleNamespace(status=status, reason="x"), words)


def upload(name, kind="image/png", size=1000):
    async def to_file(*, filename=None, **_more):
        return discord.File(io.BytesIO(b"x"), filename=filename or name)

    return SimpleNamespace(filename=name, content_type=kind, size=size, to_file=to_file)


class TicketCase(unittest.IsolatedAsyncioTestCase):
    """A server with tickets set up."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = make_db(folder.name)
        self.server = Server(self.db)
        self.service = TicketService(self.db)
        self.service.close_grace = 0

    def game_bot(self, profile):
        async def player(_guild_id, _user_id):
            return profile

        rce = SimpleNamespace(configured=True, player=player)
        self.service.assistant = SimpleNamespace(
            rce=rce,
            available=False,
            enabled_for=lambda _guild_id: False,
            can_reply=lambda _row: False,
            schedule=lambda *_a, **_k: None,
        )

    async def open(self, issue="billing", region="EU", details="What's wrong? Nothing came", files=()):
        press = self.server.press()
        await self.service.create(press, issue, region, details, files)
        await background.settled()
        channel = next((c for c in reversed(self.server.channels) if getattr(c, "topic", None)), None)
        return press, channel

    def card(self, channel):
        """The card on top of the ticket as it is now."""
        return next(m for m in channel.messages if "ticket `" in cards.words(m.view)).view


class OpeningTests(TicketCase):
    async def test_a_ticket_opens_with_its_card_and_staff_are_called(self):
        press, channel = await self.open()
        row = self.db.ticket_by_channel(channel.id)
        self.assertEqual((row["issue"], row["region"], row["owner_id"]), ("billing", "EU", 7))
        self.assertIn(row["ticket_id"].lower(), channel.name)

        words = cards.words(self.card(channel))
        self.assertIn("## 🛒 Billing\nSupport staff will be with you shortly, <@7>.", words)
        self.assertIn("**What's wrong?**\nNothing came", words)
        self.assertIn("-# Called: <@&15> <@&14> <@&13> <@&12> <@&11>", words)
        allowed = channel.messages[0].sent["allowed_mentions"]
        self.assertEqual([user.id for user in allowed.users], [7])
        self.assertEqual({role.id for role in allowed.roles}, {11, 12, 13, 14, 15})

        self.assertEqual(press.response.deferred, {"ephemeral": True, "thinking": True})
        self.assertIn("Your ticket is open", press.words())
        self.assertEqual(cards.items(press.answers[0]["view"])[0].url, channel.jump_url)

    async def test_whoever_is_on_duty_is_called_instead_of_everyone(self):
        duty.toggle(self.db, self.server.id, self.server.moderator.id)
        duty.toggle(self.db, self.server.id, 404)  # left the server
        _press, channel = await self.open()
        self.assertIn("Called: <@50>", channel.words())
        allowed = channel.messages[0].sent["allowed_mentions"]
        self.assertEqual({user.id for user in allowed.users}, {7, 50})
        self.assertFalse(allowed.roles)

    async def test_everyone_can_be_called_while_somebody_is_on_duty(self):
        duty.toggle(self.db, self.server.id, self.server.moderator.id)
        with mock.patch.dict(os.environ, {"DUTY_PINGS": "0"}):
            _press, channel = await self.open()
        self.assertNotIn("<@50>", channel.words())
        self.assertTrue(channel.messages[0].sent["allowed_mentions"].roles)

    async def test_the_place_in_line_follows_when_there_is_no_ai(self):
        _press, channel = await self.open()
        self.assertIn("You're next in line", cards.words(channel.messages[1].view))

    async def test_what_the_game_bot_knows_is_on_the_card(self):
        self.game_bot(PlayerProfile(linked=True, gamer_tag="Kestrel", platform="xbox", online=True))
        _press, channel = await self.open()
        self.assertIn("**In game:** **Kestrel** (Xbox), 🟢 on the server now", channel.words())

    async def test_pictures_and_clips_from_the_form_are_put_in_the_ticket(self):
        files = [
            upload("my screen shot.PNG"),
            upload("fight.mp4", "video/mp4"),
            upload("log.txt", "text/plain"),
            upload("raid.mov", "video/quicktime", size=50_000_000),
        ]
        _press, channel = await self.open(files=files)
        message = channel.messages[1]
        self.assertEqual(
            [f.filename for f in message.attachments], ["1-my-screen-shot.PNG", "2-fight.mp4", "3-log.txt"]
        )
        gallery = next(i for i in message.view.walk_children() if isinstance(i, discord.ui.MediaGallery))
        self.assertEqual(
            [item.media.url for item in gallery.items],
            ["attachment://1-my-screen-shot.PNG", "attachment://2-fight.mp4"],
        )
        words = cards.words(message.view)
        self.assertIn("From <@7>", words)
        self.assertIn("`raid.mov` is too big", words)

    async def test_many_big_files_go_in_more_than_one_message(self):
        files = [upload(f"{n}.png", size=6_000_000) for n in range(3)]
        _press, channel = await self.open(files=files)
        self.assertEqual([len(m.attachments) for m in channel.messages[1:4]], [1, 1, 1])

    async def test_someone_with_an_open_ticket_is_sent_there(self):
        channel = self.server.ticket()
        press, _channel = await self.open()
        self.assertIn("You already have a ticket open", press.words())
        self.assertEqual(cards.items(press.answers[0]["view"])[0].url, channel.jump_url)

    async def test_a_ticket_whose_channel_is_gone_does_not_stand_in_the_way(self):
        gone = self.server.ticket("GONE0001")
        self.server.channels.remove(gone)
        press, _channel = await self.open()
        self.assertIn("Your ticket is open", press.words())
        self.assertEqual(self.db.ticket("GONE0001")["status"], "closed")

    async def test_when_discord_does_not_say_whether_the_old_ticket_is_there_it_waits(self):
        gone = self.server.ticket("GONE0001")
        self.server.channels.remove(gone)
        self.server.refuse = refuse(500)
        press, _channel = await self.open()
        self.assertIn("Discord didn't answer", press.words())
        self.assertEqual(self.db.ticket("GONE0001")["status"], "open")

    async def test_what_is_missing_is_named(self):
        for change, expected in (
            ({"ticket_category": None}, "Tickets aren't set up yet"),
            ({"ticket_category": 12345}, "The ticket category is gone"),
            (
                {"ticket_category": self.server.category.id, "logs_channel": 12345},
                "The ticket log channel is gone",
            ),
        ):
            self.db.upsert_config(self.server.id, **change)
            press, channel = await self.open()
            self.assertIn(expected, press.words())
            self.assertIsNone(channel)

    async def test_missing_permissions_are_listed(self):
        self.server.logs.permissions = discord.Permissions(view_channel=True, send_messages=True)
        press, _channel = await self.open()
        self.assertIn("I need **Embed Links** and **Attach Files** in <#201>", press.words())

    async def test_a_region_that_does_not_exist_is_refused(self):
        press, channel = await self.open(region="ASIA")
        self.assertIn("Pick EU or NA", press.words())
        self.assertIsNone(channel)

    async def test_a_channel_discord_will_not_make_is_explained(self):
        self.server.refuse = refuse(403)
        with self.assertLogs("spinback.tickets.service", "ERROR"):
            press, _channel = await self.open()
        self.assertIn("I may not make a channel for you", press.words())

    async def test_a_ticket_that_cannot_be_saved_leaves_no_channel_behind(self):
        def broken(**_values):
            raise RuntimeError("disk full")

        self.db.create_ticket = broken
        with self.assertLogs("spinback.tickets.service", "ERROR"):
            press, channel = await self.open()
        self.assertIn("Your ticket couldn't be saved", press.words())
        self.assertIsNone(channel)

    async def test_without_its_card_staff_are_called_the_plain_way(self):
        made = self.server.create_text_channel
        tries = []

        async def create(name, **more):
            channel = await made(name, **more)
            send = channel.send

            async def first_fails(*args, **kwargs):
                tries.append(1)
                if len(tries) == 1:
                    raise refuse(500)
                return await send(*args, **kwargs)

            channel.send = first_fails
            return channel

        self.server.create_text_channel = create
        with self.assertLogs("spinback.tickets.live", "ERROR"):
            press, channel = await self.open()
        self.assertIn("### 📣 A new ticket\n<@&15>", channel.words())
        self.assertIn("Your ticket is open", press.words())


class LiveCardTests(TicketCase):
    async def test_it_changes_when_the_ticket_does_and_only_then(self):
        _press, channel = await self.open()
        top = channel.messages[0]
        await self.service.refresh_status(channel)
        self.assertEqual(top.edits, [], "nothing changed")
        rest = ["Close ticket", "Rename ticket", "View purchases", "Teleport", "Add staff", "Staff tools"]
        self.assertEqual(cards.labels(top.view), ["Not claimed", *rest])

        self.db.set_claim(self.db.ticket_by_channel(channel.id)["ticket_id"], 50)
        await self.service.refresh_status(channel)
        await self.service.refresh_status(channel)
        self.assertEqual(len(top.edits), 1)
        self.assertIn("Claimed by <@50>. Opened by <@7>.", cards.words(top.view))
        self.assertNotIn("Called:", cards.words(top.view))
        self.assertEqual(cards.labels(top.view), ["Claimed", *rest])
        self.assertTrue(cards.button(top.view, "Claimed").disabled, "nobody has to claim it any more")
        self.assertEqual(top.edits[0]["allowed_mentions"].to_dict(), discord.AllowedMentions.none().to_dict())

    async def test_a_quiet_ticket_says_so(self):
        _press, channel = await self.open()
        ticket_id = self.db.ticket_by_channel(channel.id)["ticket_id"]
        self.db.update_ticket(ticket_id, last_activity_at=(utcnow() - timedelta(hours=30)).isoformat())
        await self.service.refresh_status(channel)
        self.assertIn("🟡 **Quiet.**", cards.words(channel.messages[0].view))

    async def test_what_the_game_bot_said_stays_while_it_cannot_be_reached(self):
        self.game_bot(PlayerProfile(linked=True, gamer_tag="Kestrel", online=True))
        _press, channel = await self.open()
        self.game_bot(None)
        self.db.set_claim(self.db.ticket_by_channel(channel.id)["ticket_id"], 50)
        await self.service.refresh_status(channel)
        self.assertIn("**Kestrel**", cards.words(channel.messages[0].view))
        self.game_bot(PlayerProfile(linked=True, gamer_tag="Kestrel", online=False))
        await self.service.refresh_status(channel)
        self.assertIn("not on the server", cards.words(channel.messages[0].view))

    async def test_a_ticket_from_before_the_cards_becomes_one(self):
        channel = self.server.ticket(details="🎮 Gamer tag: Kes")
        old = await channel.send("<@7>", embed=discord.Embed(title="🟢 🎫 Billing • Private support ticket"))
        await self.service.refresh_status(channel)
        self.assertEqual(len(channel.messages), 1)
        self.assertEqual((old.content, old.embeds), ("", []))
        self.assertIn("## 🛒 Billing", cards.words(old.view))

    async def test_one_discord_will_not_change_is_left_alone(self):
        channel = self.server.ticket()
        old = await channel.send(embed=discord.Embed(title="🎫 Billing • Private support ticket"))
        tries = []

        async def edit(**_changes):
            tries.append(1)
            raise refuse(400)

        old.edit = edit
        await self.service.refresh_status(channel)
        await self.service.refresh_status(channel)
        self.assertEqual(len(tries), 1, "not every five minutes again")

    async def test_a_card_somebody_deleted_is_not_posted_again(self):
        _press, channel = await self.open()
        await channel.messages[0].delete()
        before = len(channel.messages)
        self.db.set_claim(self.db.ticket_by_channel(channel.id)["ticket_id"], 50)
        await self.service.refresh_status(channel)
        self.assertEqual(len(channel.messages), before)

    async def test_the_servers_own_logo_goes_along(self):
        self.db.set_guild_logo(self.server.id, PNG, "spinback-logo.png", "image/png", 1)
        _press, channel = await self.open()
        top = channel.messages[0]
        self.assertEqual([f.filename for f in top.attachments], ["spinback-logo.png"])
        thumbnail = next(i for i in top.view.walk_children() if isinstance(i, discord.ui.Thumbnail))
        self.assertEqual(thumbnail.media.url, "attachment://spinback-logo.png")
        self.db.set_claim(self.db.ticket_by_channel(channel.id)["ticket_id"], 50)
        await self.service.refresh_status(channel)
        self.assertEqual([f.filename for f in top.edits[0]["attachments"]], ["spinback-logo.png"])


if __name__ == "__main__":
    unittest.main()
