"""The rules panel, a set of rules opened from it, and the staff page behind /rules (spinback/community/rules.py)."""

import json
import unittest

import cards
from spinback.brand import emblem
from spinback.brand.identity import RULES_DEFAULTS
from spinback.commands import community as commands
from spinback.community import posted, rules, start
from spinback.core import background
from test_community_start import CommandCase, CommunityCase

LONG = "\n\n".join(
    f"**{number}. Rule {number}**\n" + "- Be nice to each other. " * 20 for number in range(1, 9)
)


class Emoji:
    def __init__(self, name, number):
        self.name, self.id = name, number

    def __str__(self):
        return f"<:{self.name}:{self.id}>"


class RulesCase(CommunityCase):
    def setUp(self):
        super().setUp()
        self.rules = self.bot.rules

    def panel(self):
        return rules.panel(self.rules, self.server)


class PanelTests(RulesCase):
    def test_a_line_and_a_button_for_every_set(self):
        card = self.panel()
        said = cards.words(card)
        self.assertIn("Thank you all for reading and respecting these rules.", said)
        for line in ("**Discord 💬**", "**Game 🎮**", "**Store 💎**", "All Discord related rules."):
            self.assertIn(line, said)
        self.assertEqual(cards.labels(card), ["Discord", "Game", "Store"])
        self.assertEqual(
            [item.custom_id for item in cards.items(card)],
            ["spinback:rules:discord", "spinback:rules:game", "spinback:rules:store"],
            "panels from before keep working",
        )
        self.assertIsNone(card.timeout)

    def test_the_small_logo_stands_in_the_last_line(self):
        self.assertTrue(cards.words(self.panel()).rstrip().endswith("***Powered by SpinBack***"))
        emblem.set_current("<a:spinback_emblem:42>")
        emblem.set_current("<:spinback_discord:43>", "spinback_discord")
        self.addCleanup(emblem.set_current, "")
        self.addCleanup(emblem.set_current, "", "spinback_discord")
        said = cards.words(self.panel())
        self.assertIn("***<a:spinback_emblem:42> Powered by SpinBack***", said)
        self.assertIn("**Discord <:spinback_discord:43>**", said)

    def test_icons_come_from_staff_then_from_the_server(self):
        self.server.emojis = [Emoji("discord", 111), Emoji("spinback", 222)]
        self.assertEqual(self.rules.icons(self.server)["discord"], "<:discord:111>")
        self.assertEqual(self.rules.icons(self.server)["emblem"], "<:spinback:222>")
        self.db.set_rules_emojis(1, discord="<:custom:999>")
        self.assertEqual(self.rules.icons(self.server)["discord"], "<:custom:999>")
        self.assertEqual(self.rules.icons(None), {"discord": "💬", "game": "🎮", "store": "💎", "emblem": ""})

    async def test_a_button_opens_the_set_in_private(self):
        press = await cards.press(self.panel(), "Game", self.server.press())
        self.assertTrue(press.answers[-1]["ephemeral"])
        said = press.words()
        self.assertIn("## 🎮 Game rules", said)
        self.assertIn("**1. No cheating.**", said)
        opened = press.card
        other = await cards.press(opened, "Store", self.server.press())
        self.assertIn("Everything is digital", other.words())
        self.assertTrue(other.response.edits, "the same message changes")
        links = [item.url for item in cards.items(other.card) if getattr(item, "url", None)]
        self.assertEqual([url.rsplit("/", 1)[1] for url in links], ["store", "terms", "privacy"])

    async def test_a_long_set_has_pages(self):
        self.db.set_rule_text(1, "game", LONG[:4000], 50)
        press = await cards.press(self.panel(), "Game", self.server.press())
        said = press.words()
        self.assertIn("Page 1 of 2", said)
        self.assertLessEqual(len(said), 4000)
        press = await cards.press(press.card, "Next", self.server.press())
        self.assertIn("Page 2 of 2", press.words())
        self.assertNotIn("**1. Rule 1**", press.words())

    async def test_a_channel_named_in_the_rules_is_a_link(self):
        self.server.support.name = "🎫┃ticket-support"
        press = await cards.press(self.panel(), "Discord", self.server.press())
        self.assertIn("open a ticket in <#200> instead of arguing in chat.", press.words())
        self.assertIn("🎫┃ticket-support", rules.link_channels(RULES_DEFAULTS["discord"], None))


class TextTests(RulesCase):
    def test_a_server_starts_with_the_text_that_comes_with_the_bot(self):
        self.assertEqual(self.rules.text(1, "discord"), RULES_DEFAULTS["discord"])
        self.assertEqual(self.rules.text(1, "not a set"), RULES_DEFAULTS["discord"])
        self.assertEqual(self.rules.text_with_meta(1, "game"), (RULES_DEFAULTS["game"], None))
        for body in RULES_DEFAULTS.values():
            self.assertLessEqual(len(body), rules.MAX_RULE_CHARS, "the form can hold it")
            self.assertEqual(len(rules.pages(body)), 1, "one page")

    def test_pages_break_between_rules_and_lose_nothing(self):
        found = rules.pages(LONG, room=1000)
        self.assertGreater(len(found), 3)
        self.assertTrue(all(len(page) <= 1000 for page in found))
        self.assertTrue(all(page.startswith("**") for page in found))
        self.assertEqual("".join("".join(found).split()), "".join(LONG.split()))
        self.assertEqual([len(page) for page in rules.pages("x" * 2500, room=1000)], [1000, 1000, 500])
        self.assertEqual(rules.pages(""), [""])

    def test_newly_written_rules_come_once_and_the_old_text_is_kept(self):
        self.db.set_rule_text(1, "discord", "1. The old Discord rules, written by staff.", 50)
        self.db.set_rule_text(1, "game", "1. Our own game rules stay as they are.", 50)
        self.assertEqual(self.rules.apply_updates(1), ["discord"])
        self.assertEqual(self.rules.text(1, "discord"), RULES_DEFAULTS["discord"])
        self.assertEqual(self.rules.text(1, "game"), "1. Our own game rules stay as they are.")
        with self.db.connect() as db:
            kept = db.execute("SELECT metadata FROM audit_log WHERE action LIKE 'rules_update:%'").fetchall()
        self.assertEqual(
            [json.loads(row["metadata"])["old"] for row in kept],
            ["1. The old Discord rules, written by staff."],
        )
        self.db.set_rule_text(1, "discord", "1. Rules we wrote after the update.", 50)
        self.assertEqual(rules.RulesService(self.db).apply_updates(1), [])
        self.assertEqual(self.rules.text(1, "discord"), "1. Rules we wrote after the update.")
        self.assertEqual(
            self.rules.apply_updates(2), [], "nothing to replace on the text that came with the bot"
        )


class StaffTests(RulesCase):
    async def open(self):
        pages = rules.RulesPages(self.bot, self.server)
        press = self.server.press(self.server.owner)
        await pages.show(press)
        return press.card

    async def test_every_set_and_where_the_panel_is(self):
        self.db.set_rule_text(1, "game", "**1. No teaming.** Not even once.", 50)
        said = cards.words(await self.open())
        self.assertIn("**Discord**\n9 rules, the text that came with the bot", said)
        self.assertRegex(said, r"\*\*Game\*\*\n1 rule, changed <t:\d+:R>")
        self.assertIn("Not posted yet", said)

    async def test_picking_a_channel_posts_the_panel(self):
        press = await cards.pick(await self.open(), [self.news], self.server.press())
        self.assertIn("**Posted** in <#210>", press.words())
        self.assertIn("**Discord", self.news.words())
        self.assertTrue(posted.get(self.db, 1, "rules").up)
        press = await cards.press(press.card, "Take it down", self.server.press())
        self.assertIn("Take the rules panel down?", press.words())
        press = await cards.press(press.card, "Take it down", self.server.press())
        self.assertIn("**Taken down**", press.words())
        self.assertEqual(self.news.messages, [])

    async def test_changing_a_set_and_taking_it_back(self):
        press = await cards.press(await self.open(), "Open", self.server.press(), 1)
        page = press.card
        self.assertIn("**1. No cheating.**", cards.words(page))
        press = await cards.press(page, "Edit", self.server.press(self.server.owner))
        form = press.response.modal
        self.assertEqual(cards.fields(form)["The rules"].default, RULES_DEFAULTS["game"])
        press = await cards.submit(
            form, {"The rules": "**1. No teaming.** Not even once."}, self.server.press(self.server.owner)
        )
        self.assertIn("**Saved**", press.words())
        self.assertEqual(self.rules.text(1, "game"), "**1. No teaming.** Not even once.")
        self.assertEqual(self.db.rule_row(1, "game")["updated_by"], self.server.owner.id)
        with self.db.connect() as db:
            kept = db.execute("SELECT metadata FROM audit_log WHERE action='rules_changed'").fetchone()
        self.assertIn("No cheating", json.loads(kept["metadata"])["old"])
        press = await cards.press(press.card, "Undo", self.server.press())
        self.assertIn("**Undone**", press.words())
        self.assertEqual(self.rules.text(1, "game"), RULES_DEFAULTS["game"])
        self.assertIsNone(self.db.rule_row(1, "game"))

    async def test_going_back_to_the_text_that_came_with_the_bot(self):
        self.db.set_rule_text(1, "store", "**1. Ours.** We wrote this one ourselves.", 50)
        press = await cards.press(await self.open(), "Open", self.server.press(), 2)
        press = await cards.press(press.card, "Use the bot's text", self.server.press())
        self.assertIn("Your own text goes", press.words())
        press = await cards.press(press.card, "Use the bot's text", self.server.press())
        self.assertEqual(self.rules.text(1, "store"), RULES_DEFAULTS["store"])
        self.assertNotIn("Use the bot's text", cards.labels(press.card))
        await cards.press(press.card, "Undo", self.server.press())
        self.assertIn("We wrote this one ourselves", self.rules.text(1, "store"))

    async def test_a_text_that_is_too_short_is_refused(self):
        press = await cards.press(await self.open(), "Open", self.server.press(), 0)
        press = await cards.press(press.card, "Edit", self.server.press())
        press = await cards.submit(press.response.modal, {"The rules": "Be nice"}, self.server.press())
        self.assertIn("**That's too short**", press.words())
        self.assertIsNone(self.db.rule_row(1, "discord"))

    async def test_own_icons_show_on_the_posted_panel(self):
        await cards.pick(await self.open(), [self.news], self.server.press())
        press = await cards.press(await self.open(), "Icons", self.server.press())
        form = press.response.modal
        press = await cards.submit(
            form, {"Game": "<:pad:100000000000000005>", "Small logo": "S"}, self.server.press()
        )
        self.assertIn("isn't an emoji", press.words())
        press = await cards.submit(
            form, {"Game": "<:pad:100000000000000005>", "Small logo": ""}, self.server.press()
        )
        self.assertIn("**Saved**", press.words())
        await background.settled()
        self.assertIn("**Game <:pad:100000000000000005>**", self.news.words())


class CommandTests(CommandCase):
    async def test_each_opens_its_page_in_private(self):
        for command, words in (
            (commands.rules_post, "## 📜 The rules panel"),
            (commands.rules_edit, "## 💬 Discord rules"),
            (commands.rules_preview, "Thank you all for reading"),
        ):
            press = await self.use(command)
            self.assertIn(words, press.words())
            self.assertTrue(press.answers[-1]["ephemeral"])
            self.assertEqual(command.parameters, [])


class StartTests(RulesCase):
    async def test_a_panel_from_before_is_found_and_drawn_again(self):
        old = await self.news.send("the old panel")
        self.db.upsert_config(1, rules_channel=210, rules_message=old.id)
        start.listen(self.bot)
        await start.refresh(self.bot)
        self.assertIn("**Discord", self.news.words())
        self.assertNotIn("the old panel", self.news.words())
        await posted.take_down(self.db, self.server, "rules")
        start.listen(self.bot)
        self.assertFalse(posted.get(self.db, 1, "rules").up, "one that staff took down stays away")

    def test_its_buttons_work_after_a_restart(self):
        start.listen(self.bot)
        ids = {getattr(item, "custom_id", None) for view in self.bot.views for item in view.walk_children()}
        self.assertLessEqual({f"spinback:rules:{key}" for key in ("discord", "game", "store")}, ids)


if __name__ == "__main__":
    unittest.main()
