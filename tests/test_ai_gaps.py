import json
import tempfile
import unittest
from datetime import UTC, datetime, timedelta

import cards
from spinback.ai import learning as ai_learning
from spinback.ai.assistant import REPLY_SCHEMA, SYSTEM_PROMPT, parse_reply
from spinback.ai.providers import JSON_INSTRUCTION
from spinback.staff import weekly_report
from test_ai import make_db, open_ticket


class KnowledgeGapTests(unittest.TestCase):
    def test_model_can_report_what_it_did_not_know(self):
        self.assertIn("unknown_question", REPLY_SCHEMA["required"])
        self.assertIn("unknown_question", JSON_INSTRUCTION)
        self.assertIn("<knowledge_gaps>", SYSTEM_PROMPT)
        answer = parse_reply(
            json.dumps({"reply": "Staff will confirm.", "unknown_question": "  When is  wipe? "})
        )
        self.assertEqual(answer.unknown_question, "When is wipe?")
        self.assertEqual(parse_reply(json.dumps({"reply": "hi"})).unknown_question, "")

    def test_gaps_are_grouped_and_ranked(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            row = open_ticket(database)
            for question in ("When is EU wipe?", "when is eu wipe", "How do I get VIP?", ""):
                database.audit(1, row["ticket_id"], 0, "ai_knowledge_gap", json.dumps({"question": question}))
            database.audit(
                2, row["ticket_id"], 0, "ai_knowledge_gap", json.dumps({"question": "Other server?"})
            )
            gaps = ai_learning.knowledge_gaps(database, 1)
            self.assertEqual(gaps, [("when is eu wipe", 2), ("How do I get VIP?", 1)])
            self.assertIn("asked 2 times", ai_learning.gap_lines(gaps))

    def test_weekly_report_lists_gaps(self):
        start = datetime(2026, 12, 7, tzinfo=UTC)
        summary = weekly_report.WeekSummary(
            start=start, end=start + timedelta(days=7), opened=1, gaps=[("When is wipe?", 3)]
        )
        said = cards.words(weekly_report.card(summary))
        self.assertIn("When is wipe? (asked 3 times)", said)
        self.assertIn("### ❓ What the AI helper didn't know", said)


if __name__ == "__main__":
    unittest.main()
