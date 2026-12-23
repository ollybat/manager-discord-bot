import asyncio
import os
import unittest
from datetime import timedelta
from types import SimpleNamespace
from unittest import mock

from cards import posted
from spinback.ai.assistant import AssistantSettings, server_context
from spinback.ai.channel_knowledge import ChannelKnowledge, configured, message_text, pick_channels
from spinback.core.utils import utcnow
from spinback.ui import kit


def perms(**granted):
    base = dict(view_channel=True, read_message_history=True, send_messages=False)
    base.update(granted)
    return SimpleNamespace(**base)


class Channel:
    def __init__(self, cid, name, position, *, members_post=False, bot_reads=True, posts=()):
        self.id, self.name, self.position = cid, name, position
        self.members_post, self.bot_reads, self.posts = members_post, bot_reads, list(posts)

    def permissions_for(self, who):
        if who == "everyone":
            return perms(send_messages=self.members_post)
        return perms(view_channel=self.bot_reads, read_message_history=self.bot_reads)

    def history(self, limit=10):
        async def gen():
            for post in self.posts[:limit]:
                yield post

        return gen()


def post(text, days=0, embeds=()):
    return SimpleNamespace(content=text, embeds=list(embeds), created_at=utcnow() - timedelta(days=days))


def guild(*channels):
    return SimpleNamespace(
        id=1, name="SpinBack", me="bot", default_role="everyone", text_channels=list(channels)
    )


class ChannelKnowledgeTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.dict(os.environ, {}, clear=False)
        patcher.start()
        os.environ.pop("AI_KNOWLEDGE_CHANNELS", None)
        self.addCleanup(patcher.stop)

    def test_picks_read_only_info_channels(self):
        rules = Channel(1, "📜・rules", 2)
        wipe = Channel(2, "wipe-info", 1)
        general = Channel(3, "general", 0, members_post=True)
        open_info = Channel(4, "info-chat", 3, members_post=True)  # members can post: skipped
        hidden = Channel(5, "announcements", 4, bot_reads=False)
        self.assertEqual(
            [c.name for c in pick_channels(guild(rules, wipe, general, open_info, hidden))],
            ["wipe-info", "📜・rules"],
        )

    def test_railway_variable_names_the_channels_or_turns_it_off(self):
        general = Channel(3, "general", 0, members_post=True)
        with mock.patch.dict(os.environ, {"AI_KNOWLEDGE_CHANNELS": "#general, 99"}):
            enabled, chosen = configured()
            self.assertTrue(enabled)
            self.assertEqual([c.name for c in pick_channels(guild(general), chosen)], ["general"])
        with mock.patch.dict(os.environ, {"AI_KNOWLEDGE_CHANNELS": "off"}):
            self.assertFalse(configured()[0])
            self.assertEqual(asyncio.run(ChannelKnowledge().ensure(guild(general))), "")

    def test_reads_newest_posts_with_embeds_and_dates(self):
        announcement = SimpleNamespace(title="Wipe Thursday", description="EU 2x wipes at 7pm UK", fields=[])
        wipe = Channel(
            2, "announcements", 1, posts=[post("", 0, [announcement]), post("Old: wipe Friday", 20)]
        )
        knowledge = ChannelKnowledge()
        text = asyncio.run(knowledge.ensure(guild(wipe)))
        self.assertIn("#announcements:", text)
        self.assertIn("[today] Wipe Thursday EU 2x wipes at 7pm UK", text)
        self.assertIn("[2 weeks ago] Old: wipe Friday", text)
        self.assertEqual(knowledge.status(1)[0], ["announcements"])
        # cached: a new post is not read again until the cache is old
        wipe.posts.insert(0, post("Brand new"))
        self.assertNotIn("Brand new", asyncio.run(knowledge.ensure(guild(wipe))))

    def test_message_text_skips_empty_posts(self):
        self.assertEqual(message_text(post("  hi \n there ")), "hi there")
        self.assertEqual(message_text(post("")), "")

    def test_news_on_a_card_is_read_too(self):
        card = kit.Card("## 🗺️ Wipe day", "The map is new, and **blueprints** stay.")
        self.assertEqual(
            message_text(posted(card)),
            "## 🗺️ Wipe day The map is new, and **blueprints** stay.",
        )

    def test_posts_reach_the_ai_as_server_information(self):
        database = mock.Mock(
            ai_settings=mock.Mock(return_value={"knowledge": ""}), wipes=mock.Mock(return_value=[])
        )
        settings = AssistantSettings(api_key_present=True, model="m", max_replies=3, server_info="")
        text = server_context(database, guild(), settings, channel_posts="#rules:\n- [today] No roof camping")
        self.assertIn("newer post wins", text)
        self.assertIn("No roof camping", text)
        self.assertNotIn("info channels", server_context(database, guild(), settings))


if __name__ == "__main__":
    unittest.main()
