"""Who gets in, what people read when they don't, and that a panel asks again (spinback/commands/access.py)."""

import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

import cards
from server import Server
from spinback.commands import access
from spinback.ui import kit
from spinback.ui.panel import Panel
from test_ai import make_db


class Pages(Panel):
    def home(self):
        return self.card("## A panel", kit.row(kit.button("Again", self.go(self.home))))


class AccessTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.server = Server(make_db(folder.name))
        self.bot = SimpleNamespace(database=self.server.database)
        patched = mock.patch.object(access, "bot", self.bot)
        patched.start()
        self.addCleanup(patched.stop)
        self.admin = self.server.join(60, "Wren", "admin")
        self.co_owner = self.server.join(61, "Fern", "co_owner")

    async def ask(self, member, *checks):
        """Somebody uses a command with these checks on it."""
        press = self.server.press(member, extras={})

        async def command():
            return None

        for check in checks:
            check(command)
        for predicate in reversed(command.__discord_app_commands_checks__):
            await predicate(press)
        return press

    async def refused(self, member, check):
        with self.assertRaises(access.NotAllowed) as no:
            await self.ask(member, check)
        return f"{no.exception.title}. {no.exception.more}"

    async def test_who_gets_in(self):
        server = self.server
        for check, inside, outside in (
            (access.staff(), (server.owner, self.admin, server.moderator), (server.player,)),
            (access.admin(), (server.owner, self.co_owner, self.admin), (server.moderator, server.player)),
            (access.dashboard_access(), (server.owner, self.co_owner), (self.admin, server.moderator)),
            (access.server_owner_only(), (server.owner,), (self.co_owner, self.admin)),
        ):
            for member in inside:
                await self.ask(member, check)
            for member in outside:
                await self.refused(member, check)

    async def test_the_reason_fits_who_asked(self):
        self.assertIn("Only for staff", await self.refused(self.server.player, access.staff()))
        self.assertIn("Only for admins", await self.refused(self.server.moderator, access.admin()))
        self.assertIn("Only for staff", await self.refused(self.server.player, access.admin()))
        self.assertIn(
            "Only for owners and co-owners", await self.refused(self.admin, access.dashboard_access())
        )
        self.assertIn(
            "Only for the owner of this server", await self.refused(self.co_owner, access.server_owner_only())
        )
        self.server.database.upsert_config(1, admin_role=None)
        self.assertIn(
            "The staff roles aren't set up yet", await self.refused(self.server.player, access.staff())
        )

    async def test_an_open_panel_stops_when_the_role_is_gone(self):
        press = await self.ask(self.admin, access.admin())
        await access._staff_gate(press)  # the lock on every command: it must not make the rule softer
        await Pages().show(press)
        again = await cards.press(press.card, "Again", self.server.press(self.admin))
        self.assertIn("## A panel", again.words())
        self.admin.own_roles = [self.server.roles_by_key["moderator"]]
        again = await cards.press(press.card, "Again", self.server.press(self.admin))
        self.assertIn("### ❌ Only for admins", again.words())

    async def test_the_owner_starts_without_any_roles(self):
        self.server.database.upsert_config(1, owner_role=None, co_owner_role=None)
        await self.ask(self.server.owner, access.dashboard_access())
        await self.refused(self.co_owner, access.dashboard_access())


if __name__ == "__main__":
    unittest.main()
