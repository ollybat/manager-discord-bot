import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from aiohttp import web

from spinback.ai import providers as ai_providers
from spinback.ai.assistant import AssistantSettings, AssistantUnavailable, TicketAssistant, parse_reply
from spinback.core.database import Database


async def run_with_server(handler, body):
    app = web.Application()
    app.router.add_post("/v1/chat/completions", handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    try:
        return await body(f"http://127.0.0.1:{port}/v1")
    finally:
        await runner.cleanup()


class ChooseProviderTests(unittest.TestCase):
    def test_no_key_means_no_provider(self):
        self.assertIsNone(ai_providers.choose_provider({}))

    def test_free_key_wins_over_anthropic(self):
        env = {"ANTHROPIC_API_KEY": "a", "GROQ_API_KEY": "g"}
        self.assertEqual(ai_providers.choose_provider(env).key, "groq")

    def test_gemini_and_anthropic_alone(self):
        self.assertEqual(ai_providers.choose_provider({"GEMINI_API_KEY": "x"}).key, "gemini")
        self.assertEqual(ai_providers.choose_provider({"ANTHROPIC_API_KEY": "x"}).key, "anthropic")

    def test_ai_provider_forces_choice(self):
        env = {"ANTHROPIC_API_KEY": "a", "GROQ_API_KEY": "g", "AI_PROVIDER": "Anthropic"}
        self.assertEqual(ai_providers.choose_provider(env).key, "anthropic")
        self.assertIsNone(ai_providers.choose_provider({"AI_PROVIDER": "gemini", "GROQ_API_KEY": "g"}))

    def test_custom_needs_base_url(self):
        self.assertIsNone(ai_providers.choose_provider({"AI_API_KEY": "k"}))
        env = {"AI_API_KEY": "k", "AI_BASE_URL": "http://x/v1/"}
        provider = ai_providers.choose_provider(env)
        self.assertEqual(provider.key, "custom")
        self.assertEqual(ai_providers.base_url(provider, env), "http://x/v1")

    def test_model_defaults_and_claude_name_ignored_on_free(self):
        groq = ai_providers.PROVIDERS["groq"]
        anthropic = ai_providers.PROVIDERS["anthropic"]
        self.assertEqual(ai_providers.choose_model(groq, {}), "openai/gpt-oss-120b")
        self.assertEqual(ai_providers.choose_model(groq, {"AI_MODEL": "claude-opus-5-5"}), groq.default_model)
        self.assertEqual(
            ai_providers.choose_model(groq, {"AI_MODEL": "llama-3.1-8b-instant"}), "llama-3.1-8b-instant"
        )
        self.assertEqual(ai_providers.choose_model(anthropic, {"AI_MODEL": "llama"}), anthropic.default_model)

    def test_settings_from_env(self):
        with mock.patch.dict(os.environ, {"GROQ_API_KEY": "g"}, clear=True):
            settings = AssistantSettings.from_env()
        self.assertTrue(settings.api_key_present)
        self.assertEqual(settings.provider, "groq")
        self.assertEqual(settings.provider_info.name, "Groq")
        with mock.patch.dict(os.environ, {"GROQ_API_KEY": "g", "AI_DISABLED": "1"}, clear=True):
            self.assertFalse(AssistantSettings.from_env().api_key_present)
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertFalse(AssistantSettings.from_env().api_key_present)


class KeyCleanupTests(unittest.TestCase):
    def test_paste_mistakes_are_undone(self):
        groq = ai_providers.PROVIDERS["groq"]
        for pasted in (
            "gsk_abc123",
            "  gsk_abc123\n",
            '"gsk_abc123"',
            "Bearer gsk_abc123",
            "GROQ_API_KEY=gsk_abc123",
            "GROQ_API_KEY='gsk_abc123'",
            "gsk_abc 123",
        ):
            self.assertEqual(ai_providers.clean_key(pasted, groq), "gsk_abc123", pasted)

    def test_key_shape_is_checked(self):
        groq = ai_providers.PROVIDERS["groq"]
        self.assertIsNone(ai_providers.key_problem(groq, "gsk_abc"))
        self.assertIn("start with `gsk_`", ai_providers.key_problem(groq, "sk-ant-abc"))
        self.assertIn("is empty", ai_providers.key_problem(groq, ""))
        self.assertIsNone(ai_providers.key_problem(ai_providers.PROVIDERS["gemini"], "AIzaSy"))

    def test_retired_model_is_replaced_by_one_the_provider_has(self):
        seen = []

        async def chat(request):
            body = await request.json()
            seen.append(body["model"])
            if body["model"] == "old-model":
                return web.json_response({"error": {"message": "model_not_found"}}, status=404)
            return web.json_response({"choices": [{"message": {"content": "Hello again"}}]})

        async def models(request):
            ids = ["whisper-large-v3", "old-model", "new-model"]
            return web.json_response({"data": [{"id": i, "active": True} for i in ids]})

        async def run():
            app = web.Application()
            app.router.add_post("/v1/chat/completions", chat)
            app.router.add_get("/v1/models", models)
            runner = web.AppRunner(app)
            await runner.setup()
            site = web.TCPSite(runner, "127.0.0.1", 0)
            await site.start()
            port = site._server.sockets[0].getsockname()[1]
            env = {
                "AI_PROVIDER": "custom",
                "AI_API_KEY": "k",
                "AI_BASE_URL": f"http://127.0.0.1:{port}/v1",
                "AI_MODEL": "old-model",
            }
            try:
                with tempfile.TemporaryDirectory() as tmp:
                    database = Database(Path(tmp) / "t.sqlite3")
                    database.migrate()
                    with mock.patch.dict(os.environ, env, clear=True):
                        assistant = TicketAssistant(database, settings=AssistantSettings.from_env())
                        first = await assistant._ask("s", "p", structured=False)
                        second = await assistant._ask("s", "p", structured=False)
                        return assistant, first, second
            finally:
                await runner.cleanup()

        assistant, first, second = asyncio.run(run())
        self.assertEqual((first, second), ("Hello again", "Hello again"))
        self.assertEqual(assistant.model, "new-model")
        self.assertEqual(seen, ["old-model", "new-model", "new-model"])  # only one failed try

    def test_pick_model_prefers_good_chat_models(self):
        available = [
            "whisper-large-v3",
            "llama-3.1-8b-instant",
            "openai/gpt-oss-120b",
            "meta-llama/llama-guard-4-12b",
        ]
        self.assertEqual(
            ai_providers.pick_model("groq", available, "llama-3.3-70b-versatile"), "openai/gpt-oss-120b"
        )
        self.assertEqual(ai_providers.pick_model("groq", ["whisper-large-v3"], "x"), None)
        self.assertEqual(
            ai_providers.pick_model("gemini", ["gemini-2.5-flash"], "gemini-1.5-pro"), "gemini-2.5-flash"
        )


class ErrorTextTests(unittest.TestCase):
    def test_errors_name_the_right_variable(self):
        groq = ai_providers.PROVIDERS["groq"]
        self.assertIn("GROQ_API_KEY", ai_providers.explain_provider_error(groq, 401, "bad"))
        self.assertIn("console.groq.com", ai_providers.explain_provider_error(groq, 401, "bad"))
        self.assertIn("Forbidden here", ai_providers.explain_provider_error(groq, 403, "Forbidden here"))
        self.assertIn("free Groq limit", ai_providers.explain_provider_error(groq, 429, "slow down"))
        self.assertIn("AI_MODEL", ai_providers.explain_provider_error(groq, 404, "no model"))


class ChatTests(unittest.TestCase):
    def test_structured_request_and_reply(self):
        seen = {}

        async def handler(request):
            seen["auth"] = request.headers.get("Authorization")
            seen["body"] = await request.json()
            reply = {"reply": "Hi!", "needs_staff": False, "staff_summary": "", "suggested_priority": "low"}
            return web.json_response({"choices": [{"message": {"content": json.dumps(reply)}}]})

        async def body(url):
            return await ai_providers.chat(
                ai_providers.PROVIDERS["groq"],
                api_key="key",
                model="m",
                system="be nice",
                prompt="help",
                images=["http://ignored/pic.png"],
                structured=True,
                url=url,
            )

        text = asyncio.run(run_with_server(handler, body))
        self.assertEqual(parse_reply(text).reply, "Hi!")
        self.assertEqual(seen["auth"], "Bearer key")
        self.assertEqual(seen["body"]["response_format"], {"type": "json_object"})
        self.assertIn('"needs_staff"', seen["body"]["messages"][0]["content"])
        # Groq has no vision: the user message stays plain text.
        self.assertEqual(seen["body"]["messages"][1]["content"], "help")

    def test_http_error_becomes_assistant_unavailable(self):
        async def handler(request):
            return web.json_response({"error": {"message": "Rate limit reached"}}, status=429)

        with tempfile.TemporaryDirectory() as tmp:
            database = Database(Path(tmp) / "t.sqlite3")
            database.migrate()

            async def body(url):
                env = {"AI_PROVIDER": "custom", "AI_API_KEY": "k", "AI_BASE_URL": url}
                with mock.patch.dict(os.environ, env, clear=True):
                    assistant = TicketAssistant(database, settings=AssistantSettings.from_env())
                    with self.assertRaises(AssistantUnavailable):
                        await assistant._ask("s", "p", structured=False)
                    return assistant

            assistant = asyncio.run(run_with_server(handler, body))
            self.assertIn("limit", assistant.problem)

    def test_ticket_assistant_uses_free_service(self):
        async def handler(request):
            return web.json_response({"choices": [{"message": {"content": "Hello from free AI"}}]})

        with tempfile.TemporaryDirectory() as tmp:
            database = Database(Path(tmp) / "t.sqlite3")
            database.migrate()

            async def body(url):
                env = {"AI_PROVIDER": "custom", "AI_API_KEY": "k", "AI_BASE_URL": url, "AI_MODEL": "m"}
                with mock.patch.dict(os.environ, env, clear=True):
                    assistant = TicketAssistant(database, settings=AssistantSettings.from_env())
                    return await assistant._ask("s", "p", structured=False)

            self.assertEqual(asyncio.run(run_with_server(handler, body)), "Hello from free AI")


if __name__ == "__main__":
    unittest.main()
