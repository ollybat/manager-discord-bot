"""/embed and /embed-edit: staff write a post, look at it, and the bot puts it in a channel."""

import unittest
from types import SimpleNamespace

import discord

import cards
from spinback.commands import access, posts
from spinback.staff import post_maker
from test_community_start import CommandCase

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 40


def picture(name="base.png", kind="image/png", size=50):
    async def read():
        return PNG

    return SimpleNamespace(filename=name, content_type=kind, size=size, read=read)


class PostCase(CommandCase):
    modules = (posts, access)

    def setUp(self):
        super().setUp()
        post_maker.ensure_table(self.db)
        self.me = self.server.moderator
        self.news.can[self.me.id] = True

    def by(self):
        return self.server.press(self.me, channel=self.news)

    async def write(self, press, label="Write it", **more):
        form = (await cards.press(press.card, label, self.by())).response.modal
        given = {"Title": "Wipe tonight", "What it says": "Be there at **8**!", **more}
        return await cards.submit(form, given, self.by())


class NewPostTests(PostCase):
    async def test_from_the_form_to_the_channel(self):
        press = await self.use(posts.embed, self.me)
        self.assertTrue(cards.button(press.card, "Post it").disabled)
        press = await self.write(
            press, **{"A picture": [picture()], "A link for a button": "https://example.com"}
        )
        self.assertIn("## Wipe tonight", press.words())
        self.assertIn("attachment://picture.png", str(press.card.to_components()))
        self.assertEqual(self.news.messages, [])
        press = await cards.press(press.card, "Post it", self.by())
        self.assertIn("**It's posted**", press.words())
        said = self.news.words()
        self.assertIn("## Wipe tonight\nBe there at **8**!", said)
        self.assertNotIn("SpinBack Manager", said)
        self.assertIn("https://example.com", str(self.news.messages[-1].view.to_components()))

    async def test_what_it_does_not_take(self):
        press = await self.use(posts.embed, self.me)
        for box, value, why in (
            ("A picture", [picture("notes.txt", "text/plain")], "isn't a picture"),
            ("A picture", [picture(size=20_000_000)], "too big"),
            ("A link for a button", "example", "isn't a web address"),
        ):
            answer = await self.write(press, **{box: value})
            self.assertIn(why, answer.words())
        empty = await self.write(press, Title="", **{"What it says": ""})
        self.assertIn("There's nothing in it", empty.words())

    async def test_only_where_they_may_write_themselves(self):
        press = await self.write(await self.use(posts.embed, self.me))
        self.news.can[self.me.id] = False
        press = await cards.press(press.card, "Post it", self.by())
        self.assertIn("You can't write in", press.words())
        self.assertEqual(self.news.messages, [])


class ChangeTests(PostCase):
    async def test_changing_a_post(self):
        press = await self.write(await self.use(posts.embed, self.me), **{"A picture": [picture()]})
        await cards.press(press.card, "Post it", self.by())
        press = await self.use(posts.embed_edit, self.me)
        press = await cards.pick(press.card, [str(self.news.messages[0].id)], self.by())
        self.assertIn("## Wipe tonight", press.words())
        press = await self.write(press, "Change the words", Title="Wipe tomorrow")
        self.assertNotIn("tomorrow", self.news.words())
        press = await cards.press(press.card, "Save it", self.by())
        self.assertIn("**It's changed**", press.words())
        self.assertIn("## Wipe tomorrow", self.news.words())
        self.assertEqual(len(self.news.messages), 1)

    async def test_an_old_embed_becomes_a_post(self):
        old = await self.news.send(embed=discord.Embed(title="Old news", description="Hello"))
        press = await self.use(posts.embed_edit, self.me)
        press = await cards.pick(press.card, [str(old.id)], self.by())
        self.assertIn("## Old news\nHello", press.words())
        await cards.press(press.card, "Save it", self.by())
        self.assertIn("## Old news\nHello", self.news.words())

    async def test_taking_one_down(self):
        press = await self.write(await self.use(posts.embed, self.me))
        await cards.press(press.card, "Post it", self.by())
        press = await self.use(posts.embed_edit, self.me)
        press = await cards.pick(press.card, [str(self.news.messages[0].id)], self.by())
        press = await cards.press(press.card, "Delete it", self.by())
        press = await cards.press(press.card, "Delete it", self.by())
        self.assertIn("There's nothing to change yet", press.words())
        self.assertTrue(not self.news.messages or self.news.messages[0].deleted)

    async def test_nothing_to_change(self):
        press = await self.use(posts.embed_edit, self.me)
        self.assertIn("There's nothing to change yet", press.words())


if __name__ == "__main__":
    unittest.main()
