import unittest

from discord import app_commands

import spinback.bot as bot_module
from spinback.commands import guides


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
        bot_module.lock_to_staff(tree)
        self.assertEqual(bot_module.lock_to_staff(tree), 0)  # only once
        paths = {command.qualified_name for command in leaves(tree)}
        self.assertTrue(bot_module.PLAYER_COMMANDS <= paths, bot_module.PLAYER_COMMANDS - paths)
        for command in leaves(tree):
            path = command.qualified_name
            gated = bot_module._staff_gate in command.checks
            if path in bot_module.PLAYER_COMMANDS or path in bot_module.OWN_ACCESS:
                self.assertFalse(gated, path)
            else:
                self.assertTrue(gated, path)

    def test_the_guide_matches_the_lock(self):
        for entry in guides.catalog(bot_module.bot.tree):
            if entry.path not in bot_module.PLAYER_COMMANDS:
                self.assertNotEqual(entry.access, guides.EVERYONE, entry.path)


if __name__ == "__main__":
    unittest.main()
