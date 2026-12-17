import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from aiohttp import web

from spinback.ai import budget as ai_budget
from spinback.ai.assistant import AssistantSettings, AssistantUnavailable, TicketAssistant, TicketHistory
from spinback.core.database import Database
from test_ai_providers import run_with_server

GROQ_ENV = {"AI_PROVIDER": "groq", "GROQ_API_KEY": "gsk_test", "AI_MODEL": "openai/gpt-oss-120b"}


class BudgetTests(unittest.TestCase):
    def test_default_budget_only_for_groq_and_overridable(self):
        self.assertEqual(ai_budget.prompt_budget("groq", {}), 2000)
        self.assertEqual(ai_budget.prompt_budget("gemini", {}), 0)
        self.assertEqual(ai_budget.prompt_budget("groq", {"AI_PROMPT_TOKENS": "5000"}), 5000)
        self.assertEqual(ai_budget.prompt_budget("groq", {"AI_PROMPT_TOKENS": "0"}), 0)
        self.assertEqual(ai_budget.prompt_budget("groq", {"AI_PROMPT_TOKENS": "lots"}), 2000)

    def test_history_keeps_the_form_and_the_newest_messages(self):
        lines = ["Player: FORM my base was raided on EU 3"] + [
            f"Player: message {i} " + "x" * 80 for i in range(60)
        ]
        text = "\n".join(lines)
        trimmed = ai_budget.trim_history(text, 1200)
        self.assertLessEqual(len(trimmed), 1200)
        self.assertTrue(trimmed.startswith("Player: FORM my base was raided"))
        self.assertIn("message 59", trimmed)
        self.assertNotIn("message 0 ", trimmed)
        self.assertIn("earlier message(s) left out", trimmed)
        self.assertEqual(ai_budget.trim_history("short", 1200), "short")

    def test_context_keeps_header_and_the_relevant_blocks(self):
        blocks = [
            "Server name: SpinBack",
            "Current time: Thursday",
            "PvP rules:\n" + "no offline raiding. " * 20,
            "Refund rules:\nRefunds for lost items need a clip. " + "refund policy text. " * 20,
            "Building rules:\n" + "no building near monuments. " * 20,
        ]
        context = "\n\n".join(blocks)
        fitted = ai_budget.fit_context(context, "I lost my items and want a refund", 700)
        self.assertLessEqual(len(fitted), 760)
        self.assertTrue(fitted.startswith("Server name: SpinBack\n\nCurrent time: Thursday"))
        self.assertIn("Refund rules", fitted)
        self.assertEqual(ai_budget.fit_context(context, "refund", 0), context)

    def test_retry_after(self):
        self.assertAlmostEqual(ai_budget.retry_after("Please try again in 4.1925s. Need more"), 4.1925)
        self.assertAlmostEqual(ai_budget.retry_after("try again in 1m2.5s"), 62.5)
        self.assertAlmostEqual(ai_budget.retry_after("try again in 350ms"), 0.35)
        self.assertIsNone(ai_budget.retry_after("Rate limit reached"))

    def test_backups_skip_the_current_model(self):
        self.assertEqual(ai_budget.backups("groq", "openai/gpt-oss-20b"), ["llama-3.1-8b-instant"])
        self.assertEqual(ai_budget.backups("custom", "x"), [])


def database(tmp):
    db = Database(Path(tmp) / "t.sqlite3")
    db.migrate()
    return db


class PromptBudgetTests(unittest.TestCase):
    def test_groq_prompt_fits_the_budget_and_claude_keeps_everything(self):
        long_history = "\n".join(
            ["Player: the form"] + [f"Player: line {i} " + "y" * 100 for i in range(200)]
        )
        history = TicketHistory(long_history, [])
        row = {"issue": "base", "region": "EU", "ticket_id": "AB12CD34", "guild_id": 1}
        guild = SimpleNamespace(id=1, name="SpinBack")
        with tempfile.TemporaryDirectory() as tmp:
            db = database(tmp)
            db.set_ai_settings(1, knowledge="Server info about trading. " * 400)
            free = TicketAssistant(db, settings=AssistantSettings(True, "m", 5, "", provider="groq"))
            with mock.patch.dict(os.environ, {}, clear=True):
                prompt = free._prompt(guild, row, history, "Reply.")
            self.assertLess(len(prompt), 2000 * 4 + 600)
            self.assertIn("Player: the form", prompt)
            self.assertIn("line 199", prompt)
            self.assertIn("Server name: SpinBack", prompt)
            paid = TicketAssistant(db, settings=AssistantSettings(True, "m", 5, "", provider="anthropic"))
            full = paid._prompt(guild, row, history, "Reply.")
            self.assertIn("line 0 ", full)
            self.assertGreater(len(full), 25000)


class RateLimitTests(unittest.TestCase):
    def run_groq(self, handler):
        with tempfile.TemporaryDirectory() as tmp:
            db = database(tmp)

            async def body(url):
                with (
                    mock.patch.dict(os.environ, GROQ_ENV, clear=True),
                    mock.patch("spinback.ai.assistant.ai_providers.base_url", return_value=url),
                    mock.patch("spinback.ai.assistant.asyncio.sleep", new=mock.AsyncMock()) as slept,
                ):
                    assistant = TicketAssistant(db, settings=AssistantSettings.from_env())
                    try:
                        return await assistant._ask("s", "p", structured=False), slept
                    except AssistantUnavailable as error:
                        return error, slept

            return asyncio.run(run_with_server(handler, body))

    def test_short_wait_is_ridden_out(self):
        calls = []

        async def handler(request):
            calls.append((await request.json())["model"])
            if len(calls) == 1:
                return web.json_response({"error": {"message": "Please try again in 4.19s."}}, status=429)
            return web.json_response({"choices": [{"message": {"content": "answered"}}]})

        text, slept = self.run_groq(handler)
        self.assertEqual(text, "answered")
        self.assertEqual(calls, ["openai/gpt-oss-120b", "openai/gpt-oss-120b"])
        slept.assert_awaited_once()

    def test_long_wait_uses_a_backup_model(self):
        calls = []

        async def handler(request):
            model = (await request.json())["model"]
            calls.append(model)
            if model == "openai/gpt-oss-120b":
                return web.json_response({"error": {"message": "try again in 5m0s"}}, status=429)
            if model == "openai/gpt-oss-20b":
                return web.json_response({"error": {"message": "model_not_found"}}, status=404)
            return web.json_response({"choices": [{"message": {"content": "from backup"}}]})

        text, slept = self.run_groq(handler)
        self.assertEqual(text, "from backup")
        self.assertEqual(calls, ["openai/gpt-oss-120b", "openai/gpt-oss-20b", "llama-3.1-8b-instant"])
        slept.assert_not_awaited()

    def test_everything_busy_still_reports_the_limit(self):
        async def handler(request):
            return web.json_response({"error": {"message": "Rate limit reached"}}, status=429)

        error, _ = self.run_groq(handler)
        self.assertIsInstance(error, AssistantUnavailable)
        self.assertIn("limit", str(error))


if __name__ == "__main__":
    unittest.main()
