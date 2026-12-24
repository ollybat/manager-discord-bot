"""Who may use which command: everything is for staff, except the commands players need."""

import asyncio
import tempfile
import unittest
from unittest import mock

import discord
from discord import app_commands

import spinback.bot as bot_module
import spinback.commands.access as access_module
from server import Server
from spinback.commands import guides
from spinback.core.utils import utcnow
from test_ai import make_db


def leaves(tree):
    def walk(command):
        if isinstance(command, app_commands.Group):
            for child in command.commands:
                yield from walk(child)
        else:
            yield command

    for command in tree.get_commands():
        yield from walk(command)


class StaffLockTests(unittest.TestCase):
    def test_every_command_but_the_player_ones_is_staff_only(self):
        tree = bot_module.bot.tree
        access_module.lock_to_staff(tree)
        self.assertEqual(access_module.lock_to_staff(tree), 0)  # only once
        paths = {command.qualified_name for command in leaves(tree)}
        self.assertTrue(access_module.PLAYER_COMMANDS <= paths, access_module.PLAYER_COMMANDS - paths)
        for command in leaves(tree):
            path = command.qualified_name
            gated = access_module._staff_gate in command.checks
            if path in access_module.PLAYER_COMMANDS or path in access_module.OWN_ACCESS:
                self.assertFalse(gated, path)
            else:
                self.assertTrue(gated, path)

    def test_a_player_is_refused_even_as_an_administrator(self):
        tree = bot_module.bot.tree
        access_module.lock_to_staff(tree)
        with tempfile.TemporaryDirectory() as folder:
            server = Server(make_db(folder))
            server.player.may_everything = True
            press = server.press(created_at=utcnow(), permissions=discord.Permissions.all())
            with mock.patch.object(bot_module.bot, "database", server.database, create=True):
                for command in leaves(tree):
                    path = command.qualified_name
                    if path in access_module.PLAYER_COMMANDS or path in access_module.OWN_ACCESS:
                        continue
                    with self.assertRaises(app_commands.CheckFailure, msg=path):
                        asyncio.run(self.check(command, press))

    async def check(self, command, press):
        for check in command.checks:
            if not await discord.utils.maybe_coroutine(check, press):
                raise app_commands.CheckFailure

    def test_the_guide_matches_the_lock(self):
        for entry in guides.catalog(bot_module.bot.tree):
            if entry.path not in access_module.PLAYER_COMMANDS:
                self.assertNotEqual(entry.access, guides.EVERYONE, entry.path)


if __name__ == "__main__":
    unittest.main()
