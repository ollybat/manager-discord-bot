"""Ideas from players: the card everyone votes on, sending one, and the staff page (spinback/community/suggestions.py)."""

import unittest
from datetime import timedelta

import cards
from spinback.commands import community as commands
from spinback.community import posted, start, suggestions
from spinback.core import background
from spinback.core.utils import utcnow
from spinback.ui import kit
from test_community_start import CommandCase
from test_ticket_live import refuse


class IdeaCase(CommandCase):
    def setUp(self):
        super().setUp()
        self.db.upsert_config(1, suggestion_channel=self.news.id)

    async def send(self, words="Add a shop at Outpost", by=None):
        """Somebody sends an idea; gives back its row."""
        press = self.server.press(by or self.server.player)
        await suggestions.start(press, self.bot)
        await cards.submit(
            press.response.modal, {"Your idea": words}, self.server.press(by or self.server.player)
        )
        return self.db.guild_suggestions(1)[0]

    def posted_card(self, number=-1):
        return self.news.messages[number].view


class PlayerTests(IdeaCase):
    async def test_an_idea_goes_to_the_channel(self):
        press = self.server.press()
        await suggestions.start(press, self.bot)
        press = await cards.submit(
            press.response.modal, {"Your idea": "Add a *shop*\nat Outpost"}, self.server.press()
        )
        self.assertIn("### ✅ Your idea is up", press.words())
        self.assertTrue(press.answers[-1]["ephemeral"])
        self.assertIn("Go to it", cards.labels(press.card))
        said = self.news.words()
        self.assertIn("### 💡 Idea from Kestrel", said)
        self.assertIn(r"Add a \*shop\*" + "\nat Outpost", said)
        self.assertIn("No votes yet", said)
        self.assertEqual(cards.labels(self.posted_card()), ["0", "0", "Suggest something"])
        ids = [item.custom_id for item in cards.items(self.posted_card())]
        row = self.db.guild_suggestions(1)[0]
        self.assertEqual(
            ids[:2], [f"spinback:suggestion:{row['suggestion_id']}:{way}" for way in ("up", "down")]
        )
        self.assertEqual((row["channel_id"], row["message_id"]), (210, self.news.messages[0].id))

    async def test_votes_count_and_can_be_taken_back(self):
        row = await self.send()
        press = self.server.press(message=self.news.messages[0])
        yes, no = cards.items(self.posted_card())[:2]
        await yes.callback(press)
        self.assertEqual(cards.labels(press.card)[:2], ["1", "0"])
        self.assertIn("**100% want it**, 1 vote", press.words())
        self.assertNotIn("Your vote", press.words(), "everyone sees this card")
        press = self.server.press(self.server.moderator, message=self.news.messages[0])
        await cards.items(self.posted_card())[1].callback(press)
        self.assertIn("**50% want it**, 2 votes", press.words())
        press = self.server.press(message=self.news.messages[0])
        await yes.callback(press)
        self.assertEqual(self.db.suggestion_votes(row["suggestion_id"]), {"up": 0, "down": 1})
        self.assertEqual(cards.labels(press.card)[:2], ["0", "1"])

    async def test_sending_one_from_somebody_elses_card(self):
        await self.send()
        press = await cards.press(
            self.posted_card(), "Suggest something", self.server.press(self.server.moderator)
        )
        self.assertEqual(press.response.modal.title, "Suggest something")

    async def test_changing_your_mind(self):
        press = self.server.press()
        await suggestions.start(press, self.bot)
        press = await cards.submit(press.response.modal, {"Your idea": "Add a shop"}, self.server.press())
        press = await cards.press(press.card, "Take it back", self.server.press())
        self.assertIn("Your idea is gone", press.words())
        self.assertEqual(self.news.messages, [])
        self.assertEqual(self.db.guild_suggestions(1), [])

    async def test_too_short_twice_the_same_and_too_many(self):
        press = self.server.press()
        await suggestions.start(press, self.bot)
        form = press.response.modal
        sent = await cards.submit(form, {"Your idea": "a b"}, self.server.press())
        self.assertIn("Write a little more", sent.words())
        await cards.submit(form, {"Your idea": "Add a shop"}, self.server.press())
        sent = await cards.submit(form, {"Your idea": "add  a shop"}, self.server.press())
        self.assertIn("That idea is there already", sent.words())
        await cards.submit(form, {"Your idea": "Add a second shop"}, self.server.press())
        await cards.submit(form, {"Your idea": "Add a third shop"}, self.server.press())
        sent = await cards.submit(form, {"Your idea": "Add a fourth shop"}, self.server.press())
        self.assertIn("That's a lot of ideas", sent.words())
        self.assertEqual(len(self.news.messages), 3)

    async def test_no_channel_yet(self):
        self.db.upsert_config(1, suggestion_channel=None)
        press = await self.use(commands.suggestion_send, by=self.server.player)
        self.assertIn("Suggestions aren't set up yet", press.words())
        self.db.upsert_config(1, suggestion_channel=12345)
        press = await self.use(commands.suggestion_send, by=self.server.player)
        self.assertIn("Suggestions aren't set up yet", press.words())

    async def test_discord_does_not_take_it(self):
        self.news.refuse = refuse(403)
        press = self.server.press()
        await suggestions.start(press, self.bot)
        press = await cards.submit(press.response.modal, {"Your idea": "Add a shop"}, self.server.press())
        self.assertIn("I can't post in #news", press.words())
        self.assertEqual(self.db.guild_suggestions(1), [], "nothing is left behind")

    async def test_a_thread_to_talk_about_it(self):
        posted.save(self.db, 1, "ideas", settings={"threads": True})
        await self.send(
            "Add a shop at Outpost with better prices than the one at Bandit Camp, please, and fast"
        )
        await background.settled()
        self.assertEqual(
            self.news.messages[0].threads,
            ["Add a shop at Outpost with better prices than the one at Bandit Camp,…"],
        )


class StaffTests(IdeaCase):
    async def open(self, by=None):
        return (await self.use(commands.suggestion_list, by=by)).card

    async def test_every_idea_with_its_votes(self):
        self.assertIn("Nobody has sent an idea yet", cards.words(await self.open()))
        row = await self.send()
        self.db.record_suggestion_vote(row["suggestion_id"], 5, 1, utcnow().isoformat())
        said = cards.words(await self.open())
        self.assertIn("**1 idea** waits for an answer", said)
        self.assertIn(f"👍 1 👎 0 [Add a shop at Outpost]({self.news.jump_url}/{row['message_id']})", said)

    async def test_the_most_wanted_come_first(self):
        old = await self.send("The old one")
        await self.send("The new one")
        for voter in (1, 2):
            self.db.record_suggestion_vote(old["suggestion_id"], voter, 1, utcnow().isoformat())
        said = cards.words(await self.open())
        self.assertLess(said.index("The new one"), said.index("The old one"))
        press = await cards.press(await self.open(), "Most wanted", self.server.press(self.server.owner))
        self.assertLess(press.words().index("The old one"), press.words().index("The new one"))

    async def test_staff_answer_and_the_player_hears_it(self):
        row = await self.send()
        press = await cards.pick(
            await self.open(), [row["suggestion_id"]], self.server.press(self.server.moderator)
        )
        self.assertIn("## 💡 Idea from Kestrel", press.words())
        press = await cards.press(press.card, "Planned", self.server.press(self.server.moderator))
        form = press.response.modal
        press = await cards.submit(
            form, {"What you want to say": "After the *next* wipe"}, self.server.press(self.server.moderator)
        )
        self.assertIn("**Planned** and Kestrel knows", press.words())
        said = self.news.words()
        self.assertIn("📌 **Planned**", said)
        self.assertIn(r"After the \*next\* wipe", said)
        self.assertEqual(
            cards.labels(self.posted_card()), ["0", "0", "Suggest something"], "people can still vote"
        )
        self.assertIn("📌 Your idea is planned", self.server.player.words())
        self.assertIn("Add a shop at Outpost", self.server.player.words())
        press = await cards.press(await self.open(), "Answered", self.server.press(self.server.moderator))
        self.assertIn("📌 👍 0 👎 0 [Add a shop at Outpost]", press.words())

    async def test_no_more_votes_once_it_is_done(self):
        row = await self.send()
        await suggestions.settle(self.bot, self.server, self.server.moderator, row["suggestion_id"], "done")
        yes, no, more = cards.items(self.posted_card())
        self.assertEqual((yes.disabled, no.disabled, more.disabled), (True, True, False))
        self.assertIn("✅ **Done**", self.news.words())
        with self.assertRaisesRegex(kit.Refused, "The voting is over"):
            await suggestions.vote(self.bot, row["suggestion_id"], 1, self.server.press())
        self.assertEqual(self.db.suggestion_votes(row["suggestion_id"]), {"up": 0, "down": 0})

    async def test_a_player_without_private_messages(self):
        self.server.player.dms_closed = True
        row = await self.send()
        page = suggestions.Ideas(self.bot, self.server)
        page.picked = row["suggestion_id"]
        press = self.server.press(self.server.moderator)
        await page.show(press, page.look)
        press = await cards.press(press.card, "Not this time", self.server.press(self.server.moderator))
        press = await cards.submit(
            press.response.modal, {"What you want to say": ""}, self.server.press(self.server.moderator)
        )
        self.assertIn("Kestrel doesn't take private messages", press.words())

    async def test_taking_one_down(self):
        row = await self.send()
        press = await cards.pick(
            await self.open(), [row["suggestion_id"]], self.server.press(self.server.owner)
        )
        press = await cards.press(press.card, "Take it down", self.server.press(self.server.owner))
        press = await cards.press(press.card, "Take it down", self.server.press(self.server.owner))
        self.assertIn("**Taken down**", press.words())
        self.assertEqual((self.news.messages, self.db.guild_suggestions(1)), ([], []))

    async def test_the_settings_are_for_admins(self):
        self.assertNotIn("Settings", cards.labels(await self.open(by=self.server.moderator)))
        self.assertIn("Settings", cards.labels(await self.open(by=self.server.owner)))
        press = await self.use(commands.suggestion_config)
        self.assertIn("**Ideas go to:** <#210>", press.words())
        press = await cards.pick(press.card, [self.server.support], self.server.press(self.server.owner))
        self.assertIn("**Ideas go to:** <#200>", press.words())
        self.assertIn("What would make the server better?", self.server.support.words())
        self.assertEqual(self.db.config(1)["suggestion_channel"], 200)
        press = await cards.press(press.card, "Off", self.server.press(self.server.owner))
        self.assertTrue(posted.get(self.db, 1, "ideas").settings["threads"])


class VoteTests(IdeaCase):
    async def test_one_vote_each_and_the_same_again_takes_it_back(self):
        idea = (await self.send())["suggestion_id"]
        for user_id, value, stored, votes in (
            (2, 1, 1, {"up": 1, "down": 0}),
            (3, 1, 1, {"up": 2, "down": 0}),
            (2, 1, 0, {"up": 1, "down": 0}),
            (3, -1, -1, {"up": 0, "down": 1}),
        ):
            self.assertEqual(self.db.record_suggestion_vote(idea, user_id, value, "now"), stored)
            self.assertEqual(self.db.suggestion_votes(idea), votes)
        nothing = {"up": 0, "down": 0}
        self.assertEqual(self.db.suggestion_votes_many([idea, "GONE"]), {idea: votes, "GONE": nothing})
        with self.assertRaises(ValueError):
            self.db.record_suggestion_vote(idea, 2, 5, "now")
        with self.assertRaises(ValueError):
            self.db.update_suggestion(idea, body="something else")


class StartTests(IdeaCase):
    async def test_old_cards_get_the_new_look_and_their_buttons_work(self):
        self.db.create_suggestion(
            suggestion_id="ABC123", guild_id=1, author_id=7, body="Old idea", created_at=utcnow().isoformat()
        )
        old = await self.news.send("the old card")
        self.db.update_suggestion("ABC123", channel_id=210, message_id=old.id)
        start.listen(self.bot)
        ids = {getattr(item, "custom_id", None) for view in self.bot.views for item in view.walk_children()}
        self.assertLessEqual(
            {"spinback:suggestion:ABC123:up", "spinback:suggestion:ABC123:down", "spinback:suggestion:new"},
            ids,
        )
        await start.refresh(self.bot)
        self.assertIn("Old idea", self.news.words())
        self.assertNotIn("the old card", self.news.words())
        edits = len(self.news.messages[0].edits)
        await start.refresh(self.bot)
        self.assertEqual(len(self.news.messages[0].edits), edits)

    async def test_one_that_staff_deleted_by_hand_is_left_alone(self):
        row = await self.send()
        self.db.update_suggestion(row["suggestion_id"], look="how it looked before")
        await self.news.messages[0].delete()
        await start.refresh(self.bot)
        self.assertEqual(self.news.messages, [])
        old = (utcnow() - timedelta(days=90)).isoformat()
        self.db.create_suggestion(
            suggestion_id="OLD001", guild_id=1, author_id=7, body="Very old", created_at=old
        )
        self.assertEqual([row["suggestion_id"] for row in self.db.suggestions_to_draw(days=60)], [])


if __name__ == "__main__":
    unittest.main()
