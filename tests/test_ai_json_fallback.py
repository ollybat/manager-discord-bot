import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from aiohttp import web

from spinback.ai import providers as ai_providers
from spinback.ai.assistant import AssistantSettings, TicketAssistant, parse_reply
from spinback.core.database import Database
from tests.test_ai_providers import run_with_server


class JsonFallbackTests(unittest.TestCase):
    def test_json_mode_failure_is_recognised(self):
        self.assertTrue(
            ai_providers.json_mode_failed(400, "Failed to generate JSON. Please adjust your prompt.")
        )
        self.assertTrue(ai_providers.json_mode_failed(400, "json_validate_failed"))
        self.assertFalse(ai_providers.json_mode_failed(429, "Failed to generate JSON"))
        self.assertFalse(ai_providers.json_mode_failed(400, "Invalid API key"))

    def test_a_refused_json_answer_is_asked_again_as_plain_text(self):
        seen = []

        async def handler(request):
            body = await request.json()
            seen.append("response_format" in body)
            if "response_format" in body:
                return web.json_response({"error": {"message": "Failed to generate JSON."}}, status=400)
            text = (
                'Sure:\n```json\n{"reply": "Restart the game, then link again.", "needs_staff": false}\n```'
            )
            return web.json_response({"choices": [{"message": {"content": text}}]})

        with tempfile.TemporaryDirectory() as tmp:
            database = Database(Path(tmp) / "t.sqlite3")
            database.migrate()

            async def body(url):
                env = {"AI_PROVIDER": "custom", "AI_API_KEY": "k", "AI_BASE_URL": url, "AI_MODEL": "m"}
                with mock.patch.dict(os.environ, env, clear=True):
                    assistant = TicketAssistant(database, settings=AssistantSettings.from_env())
                    return await assistant._ask("s", "p", structured=True)

            text = asyncio.run(run_with_server(handler, body))
        self.assertEqual(seen, [True, False])
        reply = parse_reply(text)
        self.assertEqual(reply.reply, "Restart the game, then link again.")
        self.assertFalse(reply.needs_staff)

    def test_parse_reply_finds_json_inside_prose(self):
        self.assertEqual(parse_reply('Here you go {"reply": "Hi"} thanks').reply, "Hi")
        self.assertEqual(parse_reply("no json at all").reply, "no json at all")


if __name__ == "__main__":
    unittest.main()
