import unittest

import discord
from discord import app_commands

from spinback.commands.access import PLAYER_COMMANDS, hide_from_players


def tree_with(*names):
    tree = app_commands.CommandTree(discord.Client(intents=discord.Intents.none()))
    for name in names:
        if " " in name:
            group_name, child = name.split(" ", 1)
            group = tree.get_command(group_name) or app_commands.Group(name=group_name, description="g")
            if tree.get_command(group_name) is None:
                tree.add_command(group)

            async def callback(interaction: discord.Interaction):
                pass

            group.add_command(app_commands.Command(name=child, description="c", callback=callback))
        else:

            async def callback(interaction: discord.Interaction):
                pass

            tree.add_command(app_commands.Command(name=name, description="c", callback=callback))
    return tree


class StaffVisibilityTests(unittest.TestCase):
    def test_staff_groups_are_hidden_and_player_ones_stay(self):
        tree = tree_with(
            "bounty create", "bounty list", "setup roles", "help", "ticket requestclose", "ticket close"
        )
        hidden = hide_from_players(tree)
        self.assertEqual(sorted(hidden), ["bounty", "setup"])
        self.assertTrue(tree.get_command("bounty").default_permissions.manage_messages)
        self.assertTrue(
            tree.get_command("setup").default_permissions.administrator
        )  # /setup roles is owner-only
        self.assertIsNone(tree.get_command("help").default_permissions)
        self.assertIsNone(
            tree.get_command("ticket").default_permissions
        )  # mixed: refused by the lock instead

    def test_running_twice_changes_nothing(self):
        tree = tree_with("bounty create")
        hide_from_players(tree)
        self.assertEqual(hide_from_players(tree), [])

    def test_player_list_still_has_the_basics(self):
        for name in ("help", "account", "report", "ticket requestclose"):
            self.assertIn(name, PLAYER_COMMANDS)

    def test_runtime_tree_matches_the_help_guide(self):
        import spinback.bot as bot_module
        from spinback.commands import guides

        hide_from_players(bot_module.bot.tree)
        bits = {"manage_messages": 8192, "manage_guild": 32, "administrator": 8}
        for command in bot_module.bot.tree.get_commands():
            perms = command.default_permissions
            if perms is None:
                continue
            paths = (
                [c.qualified_name for c in command.walk_commands()]
                if isinstance(command, app_commands.Group)
                else [command.qualified_name]
            )
            tiers = {guides.COMMAND_ACCESS.get(path) for path in paths}
            self.assertNotIn(guides.EVERYONE, tiers, f"/{command.name} hides a player command")
            self.assertIn(perms.value, set(bits.values()) | {0}, command.name)


if __name__ == "__main__":
    unittest.main()
