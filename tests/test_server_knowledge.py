import asyncio
import unittest
from types import SimpleNamespace
from unittest import mock

from spinback.ai.assistant import server_context
from spinback.ai.server_layout import layout_text
from spinback.core.rce import RceLink, format_knowledge


class Channel(SimpleNamespace):
    def permissions_for(self, who):
        return SimpleNamespace(view_channel=self.public)


class Role(SimpleNamespace):
    def is_default(self):
        return self.name == "@everyone"


def guild(channels=None, roles=None):
    channels = channels or [
        (SimpleNamespace(name="INFO"), [Channel(name="rules", topic="Read me", public=True)]),
        (
            SimpleNamespace(name="STAFF"),
            [Channel(name="staff-chat", topic="", public=False)],
        ),
        (None, [Channel(name="general", topic="", public=True)]),
    ]
    roles = roles or [
        Role(name="@everyone", position=0, managed=False, members=[1, 2, 3]),
        Role(name="Owner", position=9, managed=False, members=[1]),
        Role(name="VIP", position=3, managed=False, members=[1, 2]),
        Role(name="SpinBack Bot", position=8, managed=True, members=[99]),
    ]
    return SimpleNamespace(
        id=1,
        name="SpinBack",
        member_count=1234,
        default_role="everyone",
        roles=roles,
        by_category=lambda: channels,
    )


class LayoutTests(unittest.TestCase):
    def test_layout_lists_public_channels_and_roles(self):
        text = layout_text(guild())
        self.assertIn("Members: 1234", text)
        self.assertIn("INFO:\n  #rules: Read me", text)
        self.assertIn("No category:\n  #general", text)
        self.assertNotIn("staff-chat", text)
        self.assertNotIn("STAFF", text)
        self.assertLess(text.index("@Owner (1 members)"), text.index("@VIP (2 members)"))
        self.assertNotIn("@everyone", text)
        self.assertNotIn("SpinBack Bot", text)

    def test_layout_is_capped(self):
        many = [
            (
                SimpleNamespace(name="BIG"),
                [Channel(name=f"chan-{n}", topic="x" * 80, public=True) for n in range(500)],
            )
        ]
        self.assertLessEqual(len(layout_text(guild(channels=many))), 4000)

    def test_layout_reaches_the_ai(self):
        database = mock.Mock()
        database.ai_settings.return_value = {"knowledge": ""}
        database.wipes.return_value = []
        settings = SimpleNamespace(server_info="")
        text = server_context(database, guild(), settings, layout="Members: 5", rce_knowledge="Store: VIP")
        self.assertIn("This Discord server:\nMembers: 5", text)
        self.assertIn("From the SpinBack RCE bot (live):\nStore: VIP", text)


class KnowledgeTests(unittest.TestCase):
    def test_format_knowledge(self):
        text = format_knowledge(
            {
                "store": [
                    {
                        "name": "VIP",
                        "category": "VIP",
                        "price": 9.99,
                        "billing": "per month",
                        "description": "Queue skip",
                    },
                    {"name": ""},
                ],
                "events": [
                    {
                        "name": "King of the Hill",
                        "state": "open",
                        "nextAt": "2026-12-24T19:00:00.000Z",
                        "format": "Free for all",
                        "prize": "Gold kit",
                    }
                ],
            }
        )
        self.assertIn("- VIP (VIP) £9.99 per month: Queue skip", text)
        self.assertIn(
            "- King of the Hill: open, next Thu 24 Dec 19:00 UTC, Free for all, prize: Gold kit", text
        )
        self.assertEqual(format_knowledge(None), "")
        self.assertEqual(format_knowledge({"store": [], "events": []}), "")

    def test_knowledge_404_is_empty(self):
        link = RceLink(url="http://rce", key="k" * 20)

        class Response:
            status = 404

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

        session = mock.Mock(closed=False)
        session.get = mock.Mock(return_value=Response())
        link._session = session
        self.assertEqual(asyncio.run(link.ensure_knowledge(1)), "")
        self.assertEqual(link.knowledge_text(1), "")

    def test_unconfigured_link_skips(self):
        self.assertEqual(asyncio.run(RceLink(url="", key="").ensure_knowledge(1)), "")


if __name__ == "__main__":
    unittest.main()
