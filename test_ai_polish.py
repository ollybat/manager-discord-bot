import unittest
from types import SimpleNamespace

from spinback.ai import SYSTEM_PROMPT, assistant_embed, bot_icon, handover_embed, polish_reply
from spinback.theme import CYAN, SKY, STEEL


class PolishTests(unittest.TestCase):
    def test_filler_sign_offs_and_blank_lines_are_removed(self):
        text = "Restart your console.\n\n\n\nThen rejoin.\nHope this helps!"
        self.assertEqual(polish_reply(text), "Restart your console.\n\nThen rejoin.")
        self.assertEqual(polish_reply("Done. Let me know if you need anything else :)"), "Done.")
        self.assertEqual(polish_reply("Keep the helps coming."), "Keep the helps coming.")

    def test_long_replies_are_cut_at_a_sentence(self):
        text = "First sentence here. " * 30
        short = polish_reply(text, limit=200)
        self.assertLessEqual(len(short), 200)
        self.assertTrue(short.endswith("here. …"))

    def test_ai_card_shows_what_happens_next(self):
        box = assistant_embed("Try a wired connection.", icon_url="https://cdn/bot.png")
        self.assertEqual(box.colour, CYAN)
        self.assertEqual(box.author.icon_url, "https://cdn/bot.png")
        self.assertIn("keep typing", box.footer.text)
        self.assertIsNotNone(box.timestamp)
        handed = assistant_embed("Staff are coming.", handed_off=True)
        self.assertEqual(handed.colour, SKY)
        self.assertIn("Staff have been notified", handed.footer.text)

    def test_handover_card_for_staff(self):
        box = handover_embed("Raid at G12, clip attached", "urgent")
        self.assertEqual(box.colour, STEEL)
        self.assertEqual(box.fields[0].value, "🔴 Urgent")
        self.assertIn("G12", box.description)

    def test_bot_icon_is_optional(self):
        self.assertIsNone(bot_icon(SimpleNamespace(me=SimpleNamespace(id=1))))
        guild = SimpleNamespace(me=SimpleNamespace(display_avatar=SimpleNamespace(url="https://cdn/a.png")))
        self.assertEqual(bot_icon(guild), "https://cdn/a.png")

    def test_prompt_has_examples_and_answer_first_rule(self):
        self.assertIn("<examples>", SYSTEM_PROMPT)
        self.assertIn("Answer first.", SYSTEM_PROMPT)


if __name__ == "__main__":
    unittest.main()
