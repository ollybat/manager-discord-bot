"""The blocks every message of the bot is made of (spinback/ui/kit.py), its icons and its banners."""

import unittest
from types import SimpleNamespace
from unittest import mock

import discord
from discord.components import _component_factory as _component

import cards
from spinback.brand import banners, emblem, icons
from spinback.core.reading import said
from spinback.ui import kit


class CardTests(unittest.IsolatedAsyncioTestCase):
    def test_a_sentence_after_the_title_starts_behind_a_full_stop(self):
        self.assertEqual(kit.done("Saved", "Players see it now."), "✅ **Saved**. Players see it now.")
        self.assertEqual(kit.done("Posted", "in <#5>"), "✅ **Posted** in <#5>")
        self.assertEqual(kit.done("Saved"), "✅ **Saved**")
        self.assertEqual(kit.problem("Not yet!", "Pick a role."), "⚠️ **Not yet!** Pick a role.")

    def test_a_card_is_one_box_with_the_brand_line_last(self):
        card = kit.Card("## Heading", None, ["One", ["Two", None]], kit.divider(), kit.row(None))
        (box,) = card.to_components()
        self.assertEqual(box["type"], 17)
        self.assertEqual(box["accent_color"], 0x2F7CF6)
        self.assertEqual(
            [part.get("content") for part in box["components"]],
            ["## Heading", "One", "Two", None, "***Powered by SpinBack***"],
            "nothing for None or a row without buttons",
        )
        self.assertTrue(card.has_components_v2())

    def test_every_card_ends_with_a_line_and_the_moving_logo(self):
        def ends(card):
            return [(part["type"], part.get("content")) for part in card.to_components()[0]["components"]]

        self.assertEqual(ends(kit.Card("Hi")), [(10, "Hi"), (14, None), (10, "***Powered by SpinBack***")])
        emblem.set_current("<a:spinback_emblem:42>")
        self.addCleanup(emblem.set_current, "")
        last = (10, "***<a:spinback_emblem:42> Powered by SpinBack***")
        self.assertEqual(ends(kit.Card("Hi")), [(10, "Hi"), (14, None), last])
        self.assertEqual(ends(kit.Card("Hi", kit.divider()))[1:], [(14, None), last], "never two lines")
        self.assertIn("<:own:1> Powered", cards.words(kit.Card("Hi", logo="<:own:1>")))
        # Discord takes 40 blocks in one message: the line across goes first, then the brand.
        self.assertEqual(ends(kit.Card(*"x" * 37))[-2:], [(14, None), last])
        self.assertEqual(ends(kit.Card(*"x" * 38))[-2:], [(10, "x"), last])
        self.assertEqual(ends(kit.Card(*"x" * 39))[-1], (10, "x"))

    def test_the_last_line_is_known_with_and_without_the_logo(self):
        for words in ("-# ***Powered by SpinBack***", "***<a:sb_emblem:1> Powered by SpinBack***"):
            self.assertTrue(kit.is_brand(words))
        self.assertFalse(kit.is_brand("Is it ***Powered by SpinBack***?"))

    def test_a_file_is_shown_on_the_card(self):
        card = kit.Card("Here you go", kit.file("ticket.txt"))
        part = card.to_components()[0]["components"][1]
        self.assertEqual((part["type"], part["file"]["url"]), (13, "attachment://ticket.txt"))

    async def test_a_button_runs_what_it_was_given(self):
        pressed = []

        async def go(interaction):
            pressed.append(interaction)

        card = kit.Card(kit.row(kit.button("Go", go, style="green", emoji="✅"), kit.button("Off", off=True)))
        await cards.press(card, "Go", "press")
        self.assertEqual(pressed, ["press"])
        go_button, off = (part for part in cards.walk(card) if part["type"] == 2)
        self.assertEqual((go_button["style"], go_button["emoji"]["name"]), (3, "✅"))
        self.assertTrue(off["disabled"])

    async def test_a_menu_hands_over_what_was_picked(self):
        got = []

        async def picked(interaction, values):
            got.append(values)

        card = kit.Card(kit.menu("Pick one", [("Low", "low"), ("High", "high", "Right away", "🔴")], picked))
        await cards.pick(card, ["high"], None)
        self.assertEqual(got, [["high"]])
        select = next(part for part in cards.walk(card) if part["type"] == 3)
        self.assertEqual([o["label"] for o in select["options"]], ["Low", "High"])
        self.assertEqual(select["options"][1]["description"], "Right away")

    def test_a_setting_stands_beside_the_button_that_changes_it(self):
        card = kit.Card(kit.setting("Logs", "<#5>", kit.button("Change")), kit.setting("Name", "SpinBack"))
        section, plain, _line, _brand = card.to_components()[0]["components"]
        self.assertEqual(section["type"], 9)
        self.assertEqual(section["components"][0]["content"], "**Logs**\n<#5>")
        self.assertEqual(section["accessory"]["label"], "Change")
        self.assertEqual(plain["content"], "**Name**\nSpinBack")

    def test_on_and_off(self):
        on, off = kit.toggle(True), kit.toggle(False)
        self.assertEqual((on.label, on.style), ("On", discord.ButtonStyle.success))
        self.assertEqual((off.label, off.style), ("Off", discord.ButtonStyle.secondary))

    def test_too_much_text_is_shortened_instead_of_refused(self):
        card = kit.Card("Short", "x" * 3900, "y" * 900)
        texts = [part["content"] for part in cards.walk(card) if part["type"] == 10]
        self.assertLessEqual(sum(map(len, texts)), 4000)
        self.assertEqual(texts[0], "Short")
        self.assertTrue(texts[1].endswith("…"), "the longest block is cut")
        self.assertEqual(texts[2], "y" * 900)

    def test_long_labels_and_menus_stay_within_what_discord_takes(self):
        card = kit.Card(
            kit.row(kit.button("b" * 200)),
            kit.menu("p" * 300, [("l" * 200, str(n), "d" * 200) for n in range(40)]),
        )
        button = next(part for part in cards.walk(card) if part["type"] == 2)
        select = next(part for part in cards.walk(card) if part["type"] == 3)
        self.assertEqual(len(button["label"]), 80)
        self.assertEqual((len(select["placeholder"]), len(select["options"])), (150, 25))
        self.assertEqual({len(o["label"]) for o in select["options"]}, {100})
        self.assertEqual({len(o["description"]) for o in select["options"]}, {100})

    async def test_only_the_person_who_opened_a_card_can_use_it(self):
        pressed = []

        async def go(interaction):
            pressed.append(interaction.user.id)

        card = kit.Card(kit.row(kit.button("Go", go)), only=1)
        other = cards.Press(SimpleNamespace(id=2))
        await cards.press(card, "Go", other)
        self.assertEqual(pressed, [])
        self.assertIn("Not your panel", other.words())
        self.assertTrue(other.response.sent[0]["ephemeral"])
        await cards.press(card, "Go", cards.Press(SimpleNamespace(id=1)))
        self.assertEqual(pressed, [1])

    async def test_a_button_that_breaks_says_so_and_writes_it_down(self):
        card = kit.Card(kit.row(kit.button("Go")))
        i = cards.Press()
        with self.assertLogs("spinback.ui.kit", "ERROR"):
            await card.on_error(i, RuntimeError("no"), cards.button(card, "Go"))
        self.assertIn("That didn't work", i.words())

    def test_done_problem_and_notices(self):
        self.assertEqual(kit.done("Saved."), "✅ **Saved.**")
        self.assertEqual(kit.problem("Not saved.", "Try again."), "⚠️ **Not saved.** Try again.")
        self.assertIn(
            "### ❌ No access\nOnly staff.", cards.words(kit.notice("error", "No access", "Only staff."))
        )
        self.assertIn("### ✅ Saved", cards.words(kit.notice("ok", "Saved")))

    async def test_an_answer_goes_wherever_discord_still_takes_it(self):
        first, late = cards.Press(), cards.Press()
        await kit.answer(first, kit.notice("ok", "Saved"))
        self.assertTrue(first.response.sent[0]["ephemeral"])
        await late.response.defer()
        await kit.answer(late, "✅ **Saved.**", private=False)
        self.assertEqual(len(late.followups), 1)
        self.assertFalse(late.followups[0]["ephemeral"])
        self.assertIn("Saved.", cards.words(late.followups[0]), "plain words become a card")

    async def test_a_press_changes_the_card_it_was_on(self):
        i = cards.Press(message=SimpleNamespace(flags=discord.MessageFlags(components_v2=True)))
        await kit.redraw(i, kit.Card("New"))
        self.assertEqual(list(i.response.edits[0]), ["view"])
        old = cards.Press(message=SimpleNamespace(flags=discord.MessageFlags()))
        await kit.redraw(old, kit.Card("New"))
        self.assertEqual(old.response.edits[0]["embeds"], [], "an old message loses its embed")
        self.assertIsNone(old.response.edits[0]["content"])

    async def test_a_button_nothing_listens_to_any_more_says_so(self):
        async def go(interaction): ...

        def tap(custom_id, kind=discord.InteractionType.component):
            return cards.Press(type=kind, data={"custom_id": custom_id})

        card = kit.Card(kit.row(kit.button("Go", go, id="still-works")))
        works, gone = tap("still-works"), tap("from-last-week")
        await kit.out_of_date(works)
        await kit.out_of_date(gone)
        self.assertEqual(works.answers, [])
        self.assertIn("Out of date\nThis button no longer works. Run the command again.", gone.words())
        card.stop()
        late, command = tap("still-works"), tap("x", discord.InteractionType.application_command)
        await kit.out_of_date(late)
        await kit.out_of_date(command)
        self.assertIn("Out of date", late.words(), "its time is over")
        self.assertEqual(command.answers, [], "only for buttons and menus")

    async def test_a_form_hands_over_the_answers_by_name(self):
        got = []

        async def sent(interaction, answers):
            got.append((interaction, answers))

        form = kit.Form(
            "Close this ticket",
            sent,
            why=kit.choice(
                "How did it end?", [("Solved", "solved", "", "", True), ("Something else", "other")]
            ),
            more=kit.field("Say more", "The player reads this", long=True, needed=False),
            files=kit.upload("Screenshots", about="Up to 3", most=3),
        )
        payload = form.to_dict()
        self.assertEqual(payload["title"], "Close this ticket")
        self.assertEqual([part["type"] for part in payload["components"]], [18, 18, 18])
        (why, more, files) = (part["component"] for part in payload["components"])
        self.assertEqual([o.get("default") for o in why["options"]], [True, False])
        self.assertEqual(
            (more["style"], more["required"], more["placeholder"]), (2, False, "The player reads this")
        )
        self.assertNotIn("label", {k: v for k, v in more.items() if v is not None})
        self.assertEqual((files["type"], files["min_values"], files["max_values"]), (19, 0, 3))
        picture = object()
        await cards.submit(
            form, {"How did it end?": "other", "Say more": " Sent \n again ", "Screenshots": [picture]}, "i"
        )
        self.assertEqual(got, [("i", {"why": "other", "more": "Sent \n again", "files": [picture]})])

    async def test_whoever_asks_for_something_impossible_hears_why(self):
        async def refuse(*_anything):
            raise kit.Refused(
                "Not a ticket", "Use this in a ticket.", kit.row(kit.link("Support", "https://x.example"))
            )

        card, press = kit.Card(kit.row(kit.button("Go", refuse))), cards.Press()
        await card.on_error(press, kit.Refused("Not a ticket", "Use this in a ticket."), None)
        self.assertEqual(
            press.words(), "### ❌ Not a ticket\nUse this in a ticket.\n***Powered by SpinBack***"
        )
        form, press = kit.Form("x", refuse, a=kit.field("a")), cards.Press()
        with self.assertRaises(kit.Refused) as raised:
            await form.on_submit(press)
        await form.on_error(press, raised.exception)
        self.assertEqual(cards.labels(press.answers[0]["view"]), ["Support"])

    async def test_a_form_that_breaks_says_so(self):
        async def broken(_interaction, _answers):
            raise RuntimeError("no")

        form, press = kit.Form("Note", broken, text=kit.field("Note")), cards.Press()
        with self.assertLogs("spinback.ui.kit", "ERROR"):
            await form.on_error(press, RuntimeError("no"))
        self.assertIn("That didn't work", press.words())

    def test_a_form_stays_within_what_discord_takes(self):
        form = kit.Form(
            "t" * 90, None, a=kit.field("l" * 90, "h" * 200, value="v" * 50, most=20, about="d" * 200)
        )
        (label,) = form.to_dict()["components"]
        self.assertEqual((len(form.title), len(label["label"]), len(label["description"])), (45, 45, 100))
        self.assertEqual(
            (len(label["component"]["placeholder"]), len(label["component"]["value"])), (100, 20)
        )

    def test_a_card_that_says_the_same_has_the_same_fingerprint(self):
        one, same, other = (kit.Card(words, kit.row(kit.button("Go", id="go"))) for words in ("A", "A", "B"))
        self.assertEqual(one.fingerprint(), same.fingerprint())
        self.assertNotEqual(one.fingerprint(), other.fingerprint())

    async def test_the_buttons_come_off_a_posted_card_and_the_words_stay(self):
        card = kit.Card(
            "### Closing",
            kit.section("Priority", kit.button("Change")),
            kit.row(kit.button("Keep it open")),
        )
        message = cards.posted(card)
        await kit.take_buttons_off(message)
        after = message.edits[0]["view"]
        self.assertEqual(cards.words(after), "### Closing\nPriority\n***Powered by SpinBack***")
        self.assertEqual(
            [item.disabled for item in cards.items(after)], [True], "only the one beside the words"
        )
        self.assertIsNone(after.timeout)

    async def test_the_buttons_come_off_an_old_message_too(self):
        old = cards.posted(embeds=[object()])
        await kit.take_buttons_off(old)
        self.assertEqual(old.edits, [{"view": None}])

        async def gone(**_changes):
            raise discord.NotFound(SimpleNamespace(status=404, reason="Not Found"), "gone")

        await kit.take_buttons_off(cards.posted(card=kit.Card("x"), edit=gone))
        await kit.take_buttons_off(None)

    def test_words(self):
        self.assertEqual(kit.plural(1, "ticket"), "1 ticket")
        self.assertEqual(kit.plural(2, "reply", "replies"), "2 replies")
        self.assertEqual(kit.plural(1200, "member"), "1,200 members")
        self.assertEqual(kit.in_words([]), "")
        self.assertEqual(kit.in_words(["a"]), "a")
        self.assertEqual(kit.in_words(["a", "b", "c"]), "a, b and c")
        self.assertEqual(kit.lasting(0), "less than a minute")
        self.assertEqual(kit.lasting(1), "1 minute")
        self.assertEqual(kit.lasting(60), "1 hour")
        self.assertEqual(kit.lasting(150), "2 h 30 min")
        self.assertEqual(kit.lasting(2880), "2 days")
        self.assertEqual(kit.lasting(1500), "1 day 1 h")
        self.assertEqual(kit.code("a`b"), "`aˋb`")
        self.assertEqual(kit.bar(3, 12), "▰▰▰▱▱▱▱▱▱▱▱▱")
        self.assertEqual(kit.bar(0, 0), "▱" * 12)


class IconTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.addCleanup(icons.use, {})
        self.addCleanup(banners.use, None)

    def test_ordinary_emoji_until_the_bot_has_its_own(self):
        self.assertIn("✅ Saved", cards.words(kit.Card("✅ Saved")))

    def test_its_own_icons_take_their_place(self):
        icons.use({"sb_ok": 11, "sb_ok_w": 12, "sb_ticket": 13, "sb_lock": 14})
        card = kit.Card(
            "## 🎫 Tickets\n✅ Saved, `✅` stays, [✅ link](https://example.com)",
            kit.row(kit.button("Go", emoji="✅", style="green"), kit.button("Go", emoji="✅")),
            kit.menu("Pick", [("Close", "close", "", "🔒")]),
        )
        self.assertIn(
            "## <:sb_ticket:13> Tickets\n<:sb_ok:11> Saved, `✅` stays, [✅ link]", cards.words(card)
        )
        green, grey = (part for part in cards.walk(card) if part["type"] == 2)
        self.assertEqual(green["emoji"], {"id": "12", "name": "sb_ok_w"}, "white on a coloured button")
        self.assertEqual(grey["emoji"], {"id": "11", "name": "sb_ok"})
        select = next(part for part in cards.walk(card) if part["type"] == 3)
        self.assertEqual(select["options"][0]["emoji"], {"id": "14", "name": "sb_lock"})

    def test_a_joined_emoji_or_one_without_an_icon_stays(self):
        icons.use({"sb_heart": 9, "sb_ok": 1})
        text = cards.words(kit.Card("❤️‍🔥 and 🦀 and ❤️"))
        self.assertIn("❤️‍🔥 and 🦀 and <:sb_heart:9>", text)

    def test_icons_never_make_a_card_too_long(self):
        icons.use({"sb_ok": 1234567890123456789})
        card = kit.Card("\n".join(["✅ done"] * 480))
        texts = [part["content"] for part in cards.walk(card) if part["type"] == 10]
        self.assertLessEqual(sum(map(len, texts)), 4000)
        self.assertIn("✅ done", texts[0], "then the ordinary emoji stay")

    def test_a_bar_is_drawn_with_its_own_pieces(self):
        icons.use({f"sb_{name}": n for n, name in enumerate(icons.BAR, 1)})
        self.assertIn(
            "<:sb_bar_l:1><:sb_bar_m:2><:sb_bar_m0:5><:sb_bar_r0:6>", cards.words(kit.Card(kit.bar(2, 4, 4)))
        )

    def test_every_icon_has_its_picture(self):
        for name in icons.names():
            data = icons.path(name).read_bytes()
            self.assertTrue(data.startswith(b"\x89PNG"), name)
            self.assertLess(len(data), 256 * 1024, name)
        seen = [emoji for words in icons.ICONS.values() for emoji in words.split()]
        self.assertEqual(len(seen), len(set(seen)), "two icons for one emoji")

    async def test_the_bot_uploads_what_is_missing_once(self):
        made = []

        async def create(*, name, image):
            made.append(name)
            return SimpleNamespace(id=100 + len(made), name=name)

        client = SimpleNamespace(
            fetch_application_emojis=mock.AsyncMock(
                return_value=[SimpleNamespace(name="sb_ok", id=5), SimpleNamespace(name="other", id=6)]
            ),
            create_application_emoji=create,
        )
        with self.assertLogs("spinback.brand.icons", "INFO"):
            await icons.ensure(client)
        self.assertNotIn("sb_ok", made)
        self.assertEqual(len(made), len(icons.names()) - 1)
        self.assertIn("<:sb_ok:5>", cards.words(kit.Card("✅ Saved")))

    async def test_a_refusal_by_discord_leaves_ordinary_emoji(self):
        client = SimpleNamespace(fetch_application_emojis=mock.AsyncMock(side_effect=RuntimeError("down")))
        with self.assertLogs("spinback.brand.icons", "WARNING"):
            await icons.ensure(client)
        self.assertIn("✅ Saved", cards.words(kit.Card("✅ Saved")))


class ReadingTests(unittest.TestCase):
    """What a message says, for the AI and for the transcript (spinback/core/reading.py)."""

    def setUp(self):
        self.addCleanup(icons.use, {})

    @staticmethod
    def message(card=None, content="", embeds=()):
        parts = [_component(part) for part in card.to_components()] if card is not None else []
        return SimpleNamespace(content=content, embeds=list(embeds), components=parts)

    def test_a_card_is_read_without_the_brand_line_and_with_ordinary_emoji(self):
        icons.use({"sb_ok": 11, "sb_bar_l": 1, "sb_bar_m0": 2, "sb_bar_r0": 3})
        card = kit.Card(
            "## Billing", kit.setting("Handled by", "✅ <@5>", kit.button("Claim")), kit.bar(1, 3, 3)
        )
        self.assertIn("<:sb_ok:11>", cards.words(card))
        self.assertEqual(said(self.message(card)), "## Billing\n**Handled by**\n✅ <@5>\n▰▱▱")

    def test_plain_words_and_embeds_are_read_too(self):
        box = discord.Embed(title="Wipe", description="Friday")
        box.add_field(name="Time", value="20:00")
        self.assertEqual(
            said(self.message(content="Hello", embeds=[box])), "Hello\nWipe\nFriday\nTime: 20:00"
        )
        self.assertEqual(said(SimpleNamespace(content=None)), "")


class BannerTests(unittest.IsolatedAsyncioTestCase):
    FOUND = {"set": 3, "look": "christmas", "names": {"tickets": "Support: Staff will help you"}}

    def setUp(self):
        self.addCleanup(banners.use, None)

    def test_a_heading_in_words_until_the_website_answers(self):
        self.assertIn("## Support", cards.words(kit.Card(kit.banner("tickets", "## Support"))))
        self.assertIsNone(kit.banner("tickets", None))

    def test_the_banner_takes_the_place_of_the_heading(self):
        banners.use(self.FOUND)
        card = kit.Card(kit.banner("tickets", "## Support"), "Hello")
        self.assertNotIn("## Support", cards.words(card))
        self.assertIn("[Support: Staff will help you]", cards.words(card))
        (gallery,) = (part for part in cards.walk(card) if part["type"] == 12)
        self.assertEqual(
            gallery["items"][0]["media"]["url"],
            "https://spinback.up.railway.app/banners/3/christmas/tickets.jpg",
        )

    def test_a_panel_that_stays_for_months_wears_no_holiday_lights(self):
        banners.use(self.FOUND)
        self.assertEqual(
            banners.url("tickets", plain=True), "https://spinback.up.railway.app/banners/3/tickets.jpg"
        )

    def test_a_banner_the_website_does_not_have_is_a_heading(self):
        banners.use(self.FOUND)
        self.assertIn("## Polls", cards.words(kit.Card(kit.banner("polls", "## Polls"))))

    def test_the_moving_logo_takes_the_place_of_a_banner(self):
        banners.use(self.FOUND)
        self.assertIn("/banners/3/", kit.banner("tickets", "## Support", moving=True).items[0].media.url)
        banners.use({**self.FOUND, "moving": "/spinback-1.gif"})
        item = kit.banner("tickets", "## Support", moving=True).items[0]
        self.assertTrue(item.media.url.endswith("/spinback-1.gif"))
        self.assertIn("SpinBack", item.description)
        self.assertIn("/banners/3/", kit.banner("tickets", "## Support").items[0].media.url)
        for bad in (7, "//evil.example/a.gif", "/a.html", "/../a.gif"):
            banners.use({**self.FOUND, "moving": bad})
            self.assertIn("/banners/3/", kit.banner("tickets", "", moving=True).items[0].media.url, bad)
        banners.use(None)
        self.assertEqual(kit.banner("tickets", "## Support", moving=True).content, "## Support")

    def test_nonsense_from_the_website_is_ignored(self):
        for bad in ([], {}, {"set": "x", "names": {"tickets": "a"}}, {"set": 1, "names": []}, "no"):
            banners.use(bad)
            self.assertIsNone(banners.url("tickets"), bad)
        banners.use({"set": 1, "look": "../evil", "names": {"tickets": "a", "../x": "b"}})
        self.assertEqual(banners.url("tickets"), "https://spinback.up.railway.app/banners/1/tickets.jpg")
        self.assertIsNone(banners.url("../x"))


if __name__ == "__main__":
    unittest.main()
