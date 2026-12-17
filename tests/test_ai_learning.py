import json
import os
import tempfile
import unittest
from unittest import mock

from spinback.ai import learning as ai_learning
from spinback.ai.assistant import AssistantSettings, TicketAssistant, TicketHistory, server_context
from spinback.core.utils import utcnow
from spinback.tickets import saved_replies
from test_ai import make_db, open_ticket


def closed(database, ticket_id, owner, reason, score=None, summary="", ai_solved=False, issue="base"):
    open_ticket(database, ticket_id=ticket_id, owner_id=owner)
    with database.connect() as db:
        db.execute("UPDATE tickets SET issue=? WHERE ticket_id=?", (issue, ticket_id))
    database.update_ticket(ticket_id, status="closed", closed_at=utcnow().isoformat(), close_reason=reason)
    if score is not None:
        database.save_feedback(ticket_id, 1, owner, score)
    if summary:
        database.audit(1, ticket_id, 0, "ai_staff_summary", json.dumps({"summary": summary}))
    if ai_solved:
        database.audit(1, ticket_id, owner, "ai_solved")


class AiLearningTests(unittest.TestCase):
    def test_approved_answers_fill_placeholders_and_feed_the_prompt(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            saved_replies.save_reply(database, 1, "Wipe times", "Hi {player}, wipes are Thursday 7pm UK.", 9)
            text = ai_learning.approved_answers(database, 1)
            self.assertIn("- Wipe times: Hi you, wipes are Thursday 7pm UK.", text)
            context = server_context(
                database,
                None,
                AssistantSettings(api_key_present=True, model="m", max_replies=3, server_info=""),
                approved_answers=text,
            )
            self.assertIn("Approved staff answers", context)
            with mock.patch.dict(os.environ, {"AI_LEARN": "0"}):
                self.assertEqual(ai_learning.approved_answers(database, 1), "")

    def test_only_well_received_tickets_of_the_same_type(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            closed(
                database,
                "G1",
                1,
                "Reimbursed the AK after checking logs",
                score=5,
                summary="Lost AK to a desync",
            )
            closed(database, "G2", 2, "", ai_solved=True, summary="Asked how to reset TC auth")
            closed(database, "B1", 3, "Player was rude", score=1)
            closed(database, "N1", 4, "No rating, unknown outcome")
            closed(database, "S1", 5, "Refunded the VIP", score=5, issue="store")
            lines = ai_learning.solved_examples(database, 1, "base").splitlines()
            self.assertEqual(len(lines), 2)
            joined = "\n".join(lines)
            self.assertIn("Problem: Lost AK to a desync | Solved: Reimbursed the AK", joined)
            self.assertIn("the AI's answer fixed it", joined)
            self.assertNotIn("rude", joined)
            self.assertNotIn("VIP", joined)
            self.assertEqual(ai_learning.solved_examples(database, 1, "base", exclude="G1").count("\n"), 0)

    def test_examples_reach_the_model_with_a_privacy_rule(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            row = open_ticket(database)
            assistant = TicketAssistant(database)
            history = TicketHistory(text="player: my base got wiped", solved="- Solved: checked logs")
            prompt = assistant._prompt(None, row, history, "Reply.")
            self.assertIn("<how_staff_solved_similar>\n- Solved: checked logs", prompt)
            from spinback.ai.assistant import SYSTEM_PROMPT

            self.assertIn("never mention them", SYSTEM_PROMPT)


if __name__ == "__main__":
    unittest.main()
