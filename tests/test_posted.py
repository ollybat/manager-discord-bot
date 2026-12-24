"""The panels staff post for everyone (spinback/community/posted.py)."""

import unittest

import cards
from server import Channel
from spinback.community import posted
from spinback.ui import kit
from test_ticket_live import TicketCase, refuse


def card(words="Hello"):
    return kit.Card(words, timeout=None)


class PostedTests(TicketCase):
    def setUp(self):
        super().setUp()
        posted.ensure_table(self.db)
        self.news = Channel(self.server, 210, "news")
        self.server.channels.append(self.news)

    async def put(self, words="Hello", channel=None):
        await posted.put(self.db, self.server, "links", card(words), channel)

    async def test_settings_are_kept_one_by_one_for_every_server(self):
        posted.save(self.db, 1, "links", settings={"website": "https://a.example"})
        saved = posted.save(self.db, 1, "links", settings={"store": "https://b.example"}, message_id=5)
        self.assertEqual(saved.settings, {"website": "https://a.example", "store": "https://b.example"})
        self.assertEqual(posted.get(self.db, 1, "links"), saved)
        self.assertEqual(posted.get(self.db, 2, "links"), posted.Posted())
        self.assertEqual(posted.everywhere(self.db, "links"), [(1, saved)])

    async def test_it_is_posted_once_and_changed_where_it_is(self):
        await self.put("One", self.support)
        await self.put("Two")
        self.assertEqual(len(self.support.messages), 1)
        self.assertIn("Two", self.support.words())
        self.assertEqual(posted.get(self.db, 1, "links").channel_id, self.support.id)

    async def test_it_moves_to_another_channel(self):
        await self.put("One", self.support)
        await self.put("One", self.news)
        self.assertEqual(self.support.messages, [])
        self.assertIn("One", self.news.words())

    async def test_it_comes_back_when_somebody_deleted_it(self):
        await self.put("One", self.support)
        await self.support.messages[0].delete()
        await self.put("One")
        self.assertIn("One", self.support.words())

    async def test_it_needs_a_channel(self):
        with self.assertRaises(kit.Refused) as no:
            await self.put()
        self.assertIn("Pick a channel first", no.exception.title)
        await self.put("One", self.support)
        self.server.channels.remove(self.support)
        with self.assertRaises(kit.Refused):
            await self.put("Two")

    async def test_a_channel_the_bot_may_not_post_in(self):
        self.news.refuse = refuse(403)
        with self.assertRaises(kit.Refused) as no:
            await self.put("One", self.news)
        self.assertEqual(no.exception.title, "I can't post in #news")
        self.assertIsNone(posted.get(self.db, 1, "links").message_id)

    async def test_it_is_drawn_again_only_when_it_changed(self):
        await self.put("One", self.support)
        message = self.support.messages[0]
        self.assertFalse(await posted.redraw(self.db, self.server, "links", card("One")))
        self.assertEqual(message.edits, [])
        self.assertTrue(await posted.redraw(self.db, self.server, "links", card("Two")))
        self.assertIn("Two", self.support.words())

    async def test_a_deleted_panel_is_forgotten_and_not_posted_again_by_itself(self):
        await self.put("One", self.support)
        await self.support.messages[0].delete()
        self.assertFalse(await posted.redraw(self.db, self.server, "links", card("Two")))
        self.assertEqual(self.support.messages, [])
        self.assertIsNone(posted.get(self.db, 1, "links").message_id)
        self.assertFalse(await posted.redraw(self.db, self.server, "links", card("Three")))

    async def test_drawing_again_never_stops_anything_else(self):
        await self.put("One", self.support)
        self.support.messages[0].edit = self.fails
        with self.assertLogs(posted.log, "WARNING"):
            self.assertFalse(await posted.redraw(self.db, self.server, "links", card("Two")))

    async def fails(self, **_changes):
        raise refuse(500)

    async def test_taking_it_down(self):
        await self.put("One", self.support)
        await posted.take_down(self.db, self.server, "links")
        self.assertEqual(self.support.messages, [])
        self.assertFalse(posted.get(self.db, 1, "links").up)
        await posted.take_down(self.db, self.server, "links")

    async def test_nobody_is_pinged(self):
        await self.put("<@7>", self.support)
        self.assertEqual(self.support.messages[0].sent["allowed_mentions"].to_dict(), {"parse": []})
        self.assertIn("<@7>", cards.words(self.support.messages[0].view))

    @property
    def support(self):
        return self.server.support


if __name__ == "__main__":
    unittest.main()
