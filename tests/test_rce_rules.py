import asyncio
import unittest
from unittest import mock

from aiohttp import web

from spinback.ai.assistant import AssistantSettings, server_context
from spinback.core.rce import RceLink, format_rules

KEY = "k" * 32
RULES = {
    "sets": [
        {
            "name": "Base",
            "emoji": "🏠",
            "title": "Base rules",
            "intro": "Build fair.",
            "outro": "Staff decide.",
            "sections": [
                {"group": "Defenders", "title": "FOB BUILDING", "body": "- No FOBs within 5 grids"},
                {"group": "Defenders", "title": "SEA WALLS", "body": "- Max 2 layers"},
            ],
        }
    ],
    "terms": "## 4. Refunds\n- Ask within 14 days.\n## 5. Rules and bans\nBanned players are not refunded.",
}


async def serve(handler, body):
    app = web.Application()
    app.router.add_get("/internal/rules", handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    try:
        return await body(f"http://127.0.0.1:{port}")
    finally:
        await runner.cleanup()


class RceRulesTests(unittest.TestCase):
    def test_rules_and_terms_read_like_the_rules_channel(self):
        text = format_rules(RULES)
        self.assertIn("Rule set: 🏠 Base (Base rules)", text)
        self.assertEqual(text.count("[Defenders]"), 1)
        self.assertIn("FOB BUILDING:\n- No FOBs within 5 grids", text)
        self.assertIn("Staff decide.", text)
        self.assertIn("Website terms (store, refunds, bans):\n## 4. Refunds", text)
        self.assertEqual(format_rules(None), "")
        self.assertEqual(format_rules({"sets": ["junk", {}], "terms": ""}), "Rule set: Rules")

    def test_the_server_rules_are_not_read_twice(self):
        own = {"builtin": "server", "name": "Server Rules", "sections": [{"title": "NO SPAM", "body": "- x"}]}
        text = format_rules({"sets": [own, *RULES["sets"]], "terms": ""})
        self.assertNotIn("NO SPAM", text)
        self.assertIn("FOB BUILDING", text)

    def test_long_rule_sets_are_trimmed(self):
        huge = {"sets": [{"name": "Big", "sections": [{"title": "", "body": "- rule\n" * 2000}]}]}
        text = format_rules(huge)
        self.assertLess(len(text), 2600)
        self.assertTrue(text.endswith("(more rules in the rules channel)"))

    def test_rules_are_fetched_with_the_key_and_cached(self):
        seen = []

        async def handler(request):
            seen.append((request.headers.get("Authorization"), dict(request.query)))
            return web.json_response(RULES)

        async def body(url):
            link = RceLink(url, KEY)
            first = await link.ensure_rules(111111111111111111)
            second = await link.ensure_rules(111111111111111111)
            await link.close()
            return link, first, second

        link, first, second = asyncio.run(serve(handler, body))
        self.assertEqual(first, second)
        self.assertIn("FOB BUILDING", link.rules_text(111111111111111111))
        self.assertEqual(seen, [(f"Bearer {KEY}", {"guild": "111111111111111111"})])

    def test_old_rce_bot_or_no_setup_means_no_rules(self):
        async def handler(request):
            return web.json_response({"error": "Not found."}, status=404)

        async def body(url):
            link = RceLink(url, KEY)
            text = await link.ensure_rules(1)
            await link.close()
            return text

        self.assertEqual(asyncio.run(serve(handler, body)), "")
        self.assertEqual(asyncio.run(RceLink("", "").ensure_rules(1)), "")

    def test_rules_reach_the_ai(self):
        database = mock.Mock(
            ai_settings=mock.Mock(return_value={"knowledge": ""}), wipes=mock.Mock(return_value=[])
        )
        settings = AssistantSettings(api_key_present=True, model="m", max_replies=3, server_info="")
        text = server_context(database, None, settings, rce_rules=format_rules(RULES))
        self.assertIn("Official server rules and website terms", text)
        self.assertIn("No FOBs within 5 grids", text)


if __name__ == "__main__":
    unittest.main()
