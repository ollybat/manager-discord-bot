import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import discord

from spinback.commands.panels import UNSET, CommandPanel, SavedChannel, panelize
from spinback.core.database import Database
from tests.test_panels import interaction, make_tree


class FakeGuild:
    def __init__(self):
        self.id = 7
        self.members = {5: discord.Object(id=5)}
        self.channels = {9: SimpleNamespace(id=9, mention="<#9>")}

    def get_member(self, user_id):
        return self.members.get(user_id)

    def get_role(self, role_id):
        return None

    def get_channel_or_thread(self, channel_id):
        return self.channels.get(channel_id)


class PanelSaveTests(unittest.TestCase):
    def setUp(self):
        self.database = Database(Path(tempfile.mkdtemp()) / "t.db")
        for name in ("initialize", "setup", "migrate", "init"):
            if hasattr(self.database, name):
                getattr(self.database, name)()

    def test_database_keeps_and_forgets_picks(self):
        self.assertEqual(self.database.panel_picks(1, 2, "kickish"), {})
        self.database.save_panel_picks(1, 2, "kickish", {"mode": {"value": "hard"}})
        self.assertEqual(self.database.panel_picks(1, 2, "kickish"), {"mode": {"value": "hard"}})
        self.assertEqual(self.database.panel_picks(1, 3, "kickish"), {})  # someone else's
        self.database.save_panel_picks(1, 2, "kickish", {})
        self.assertEqual(self.database.panel_picks(1, 2, "kickish"), {})

    def test_save_then_reopen_brings_the_picks_back(self):
        async def go():
            client, tree, _ = make_tree()
            client.database = self.database
            panelize(tree)
            command = tree.get_command("kickish")
            guild = FakeGuild()
            panel = CommandPanel(command, 1, command._callback)
            member = guild.members[5]
            panel.values.update(mode="hard", minutes=10, reason="spam", loud=True)
            panel.values["member"] = member
            panel.build()
            save = next(item for item in panel.children if getattr(item, "label", "") == "Save")
            self.assertFalse(save.disabled)
            clicked = interaction(client)
            clicked.guild = guild
            await panel.save(clicked)
            self.assertIn("Saved 5 pick", panel.notice)

            again = CommandPanel(command, 1, command._callback)
            restored = again.restore(self.database.panel_picks(7, 1, "kickish"), guild)
            self.assertEqual(restored, 5)
            self.assertEqual(again.values["mode"], "hard")
            self.assertEqual(again.values["minutes"], 10)
            self.assertEqual(again.values["reason"], "spam")
            self.assertIs(again.values["loud"], True)
            self.assertIs(again.values["member"], member)

        asyncio.run(go())

    def test_gone_members_and_bad_values_are_skipped(self):
        client, tree, _ = make_tree()
        panelize(tree)
        command = tree.get_command("kickish")
        panel = CommandPanel(command, 1, command._callback)
        count = panel.restore(
            {"member": {"user": 404}, "mode": {"value": "nuke"}, "minutes": {"value": 999}}, FakeGuild()
        )
        self.assertEqual(count, 0)
        self.assertTrue(all(value is UNSET for value in panel.values.values()))

    def test_saved_channel_resolves_to_the_real_channel(self):
        channel = SimpleNamespace(id=9, mention="<#9>")
        saved = SavedChannel(channel)
        self.assertIs(saved.resolve(), channel)
        self.assertEqual(saved.mention, "<#9>")

    def test_empty_panel_cannot_save(self):
        client, tree, _ = make_tree()
        panelize(tree)
        panel = CommandPanel(tree.get_command("kickish"), 1, None)
        save = next(item for item in panel.children if getattr(item, "label", "") == "Save")
        self.assertTrue(save.disabled)
        self.assertIsInstance(save, discord.ui.Button)


if __name__ == "__main__":
    unittest.main()
