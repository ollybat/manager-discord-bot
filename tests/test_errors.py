"""What people read when a command is refused or goes wrong (commands/errors.py and the handlers in bot.py)."""

import inspect
import unittest
from types import SimpleNamespace

import discord
from discord import app_commands
from discord.ext import commands

import cards
from spinback import bot as bot_module
from spinback.commands import access
from spinback.commands.tickets import ticket_group
from spinback.ui import kit

COMMAND = ticket_group.get_command("claim")


def http(status, code=0, kind=discord.HTTPException):
    return kind(SimpleNamespace(status=status, reason="no"), {"code": code, "message": "no"})


def inside(error):
    """The error as discord.py hands it over when it came out of the command's own code."""
    return app_commands.CommandInvokeError(COMMAND, error)


class SlashCommandErrorTests(unittest.IsolatedAsyncioTestCase):
    async def fail(self, error, press=None):
        press = press or cards.Press()
        await bot_module.on_app_command_error(press, error)
        return press

    async def test_a_refusal_is_shown_in_its_own_words(self):
        press = await self.fail(inside(kit.Refused("Not a ticket", "Use this in the channel of a ticket.")))
        (answer,) = press.answers
        self.assertTrue(answer["ephemeral"])
        self.assertIn("### ❌ Not a ticket\nUse this in the channel of a ticket.", press.words())

    async def test_every_known_error_says_what_to_do(self):
        cooldown = app_commands.Cooldown(1, 60)
        for error, title, more in (
            (app_commands.CommandOnCooldown(cooldown, 44.2), "Not so fast", "again in 45 seconds."),
            (app_commands.CommandOnCooldown(cooldown, 75), "Not so fast", "again in 2 minutes."),
            (inside(http(429)), "Discord is busy", "Wait a moment"),
            (inside(http(403, kind=discord.Forbidden)), "I'm not allowed to do that", "permission"),
            (
                app_commands.BotMissingPermissions(["manage_messages", "ban_members"]),
                "I'm missing a permission",
                "Give me **Manage Messages** and **Ban Members**, then try again.",
            ),
            (
                app_commands.MissingPermissions(["manage_guild"]),
                "You can't use this command",
                "It needs **Manage Server**.",
            ),
            (app_commands.NoPrivateMessage(), "Only on the server", ""),
            (app_commands.CheckFailure("no"), "You can't use this command", "`/help`"),
        ):
            press = await self.fail(error)
            self.assertEqual(len(press.answers), 1, title)
            self.assertIn(title, press.words())
            self.assertIn(more, press.words())

    async def test_the_staff_lock_says_why(self):
        press = await self.fail(access.NotAllowed("Only for staff", "`/help` shows what you can use."))
        self.assertIn("### ❌ Only for staff\n`/help` shows what you can use.", press.words())

    async def test_our_own_mistakes_are_logged_and_not_shown(self):
        with self.assertLogs("spinback-manager", "ERROR") as logs:
            press = await self.fail(inside(KeyError("ticket_category")))
        self.assertIn("ticket_category", "".join(logs.output))
        self.assertIn("### ❌ That didn't work", press.words())
        self.assertNotIn("ticket_category", press.words())

    async def test_after_an_answer_it_comes_as_another_message(self):
        press = cards.Press()
        await press.response.defer(ephemeral=True)
        await self.fail(inside(kit.Refused("Not a ticket")), press)
        self.assertEqual(len(press.followups), 1)

    async def test_a_command_discord_gave_up_on_gets_no_answer(self):
        press = await self.fail(inside(http(404, 10062, discord.NotFound)))
        self.assertEqual(press.answers, [])


class TextCommandErrorTests(unittest.IsolatedAsyncioTestCase):
    async def fail(self, error, name="whois"):
        sent = []

        async def send(content=None, **more):
            sent.append({"content": content, **more})

        ctx = SimpleNamespace(send=send, guild=None, command=bot_module.bot.get_command(name))
        await bot_module.on_command_error(ctx, error)
        return "\n".join(cards.words(answer) for answer in sent)

    async def test_what_people_read(self):
        member = commands.Parameter("member", inspect.Parameter.POSITIONAL_OR_KEYWORD)
        cooldown = commands.CommandOnCooldown(commands.Cooldown(1, 60), 12, commands.BucketType.user)
        for error, title, more in (
            (commands.MissingRequiredArgument(member), "Something is missing", "`!whois <member>`"),
            (commands.MemberNotFound("x"), "I can't find that member", "user ID"),
            (commands.BadArgument("x"), "I don't understand that", "`!whois <member>`"),
            (cooldown, "Not so fast", "12 seconds"),
            (commands.NoPrivateMessage(), "Only on the server", ""),
            (commands.CommandInvokeError(kit.Refused("Only for staff", "x")), "Only for staff", "x"),
        ):
            words = await self.fail(error)
            self.assertIn(title, words)
            self.assertIn(more, words)

    async def test_an_unknown_command_is_left_alone(self):
        self.assertEqual(await self.fail(commands.CommandNotFound("x")), "")

    async def test_our_own_mistakes_are_logged(self):
        with self.assertLogs("spinback-manager", "ERROR"):
            words = await self.fail(commands.CommandInvokeError(KeyError("x")))
        self.assertIn("That didn't work", words)


if __name__ == "__main__":
    unittest.main()
