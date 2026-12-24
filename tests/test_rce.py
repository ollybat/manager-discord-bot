import asyncio
import tempfile
import unittest
from datetime import UTC, datetime
from types import SimpleNamespace

from aiohttp import web

from spinback.ai.assistant import AssistantSettings, TicketAssistant, TicketHistory
from spinback.core.rce import GameServer, PlayerProfile, RceLink
from test_ai import make_db, open_ticket

KEY = "k" * 32
LINKED = {
    "linked": True,
    "gamerTag": "Kestrel Raider",
    "platform": "xbox",
    "linkedAt": "2026-12-01T00:00:00.000Z",
    "clan": {"name": "Alpha", "tag": "ALP", "rank": "Leader"},
    "online": True,
}


async def run_with_server(handler, body, path="/internal/player"):
    app = web.Application()
    app.router.add_get(path, handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    try:
        return await body(f"http://127.0.0.1:{port}")
    finally:
        await runner.cleanup()


class GameServerTests(unittest.TestCase):
    """Is the game server up, and what does the game bot know about it?"""

    ANSWER = {
        "reachable": True,
        "playersOnline": 37,
        "slots": 100,
        "queued": 4,
        "name": "SpinBack 6X",
        "nextWipe": "2026-12-25T20:00:00.000Z",
    }

    def test_everything_it_says(self):
        server = GameServer.from_json(self.ANSWER)
        self.assertTrue(server.up)
        self.assertEqual((server.players, server.slots, server.queued), (37, 100, 4))
        self.assertEqual(server.name, "SpinBack 6X")
        self.assertEqual(server.next_wipe, datetime(2026, 12, 25, 20, tzinfo=UTC))

    def test_an_older_game_bot_says_less(self):
        server = GameServer.from_json({"reachable": False, "playersOnline": None})
        self.assertFalse(server.up)
        self.assertEqual(
            (server.players, server.slots, server.name, server.next_wipe), (None, None, "", None)
        )

    def test_no_game_server(self):
        self.assertIsNone(GameServer.from_json({"reachable": None}))
        self.assertIsNone(GameServer.from_json("junk"))

    def test_it_is_asked_at_most_once_a_minute(self):
        asked = []

        async def handler(request):
            asked.append(dict(request.query))
            return web.json_response(self.ANSWER)

        async def body(url):
            link = RceLink(url, KEY)
            server = await link.server(1)
            line = await link.ensure_status(1)
            await link.close()
            return server, line, link.status_text(1), await RceLink("", "").server(1)

        server, line, kept, missing = asyncio.run(run_with_server(handler, body, "/internal/server"))
        self.assertEqual(server.players, 37)
        self.assertIn("37 players on", line)
        self.assertEqual(kept, line)
        self.assertIsNone(missing)
        self.assertEqual(asked, [{"guild": "1"}])


class RceLinkTests(unittest.TestCase):
    def test_profile_reads_the_rce_answer(self):
        profile = PlayerProfile.from_json(LINKED)
        self.assertEqual(
            profile.line(), "**Kestrel Raider** (Xbox), Leader of Alpha [ALP], 🟢 on the server now"
        )
        self.assertIn("Linked gamer tag: Kestrel Raider", profile.for_ai())
        self.assertIn("On the server right now: yes", profile.for_ai())
        unlinked = PlayerProfile.from_json({"linked": False})
        self.assertFalse(unlinked.linked)
        self.assertEqual(unlinked.line(), "no gamer tag linked yet")
        self.assertEqual(
            PlayerProfile.from_json(
                {**LINKED, "gamerTag": "x_Kes_x", "online": False, "clan": {"name": "Void", "rank": "Member"}}
            ).line(),
            "**x\\_Kes\\_x** (Xbox), Member of Void, not on the server",
        )
        self.assertIn("not linked a gamer tag", unlinked.for_ai())
        self.assertIsNone(PlayerProfile.from_json({**LINKED, "online": None}).online)

    def test_lookup_sends_the_key_and_caches(self):
        seen = []

        async def handler(request):
            seen.append((request.headers.get("Authorization"), dict(request.query)))
            return web.json_response(LINKED)

        async def body(url):
            link = RceLink(url, KEY)
            first = await link.player(111111111111111111, 222222222222222222)
            second = await link.player(111111111111111111, 222222222222222222)
            await link.close()
            return first, second

        first, second = asyncio.run(run_with_server(handler, body))
        self.assertEqual(first.gamer_tag, "Kestrel Raider")
        self.assertEqual(second, first)
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0][0], f"Bearer {KEY}")
        self.assertEqual(seen[0][1], {"guild": "111111111111111111", "user": "222222222222222222"})

    def test_unlink_posts_with_the_key_and_forgets_the_cached_profile(self):
        seen = []

        async def lookup(request):
            return web.json_response(LINKED)

        async def unlink(request):
            seen.append((request.method, request.headers.get("Authorization"), dict(request.query)))
            return web.json_response({"unlinked": True, "gamerTag": "Kestrel Raider"})

        async def body(url):
            link = RceLink(url, KEY)
            await link.player(1, 2)
            result = await link.unlink(1, 2)
            cached = (1, 2) in link._cache
            missing = await RceLink(None, None).unlink(1, 2)
            await link.close()
            return result, cached, missing

        async def serve():
            app = web.Application()
            app.router.add_get("/internal/player", lookup)
            app.router.add_post("/internal/unlink", unlink)
            runner = web.AppRunner(app)
            await runner.setup()
            site = web.TCPSite(runner, "127.0.0.1", 0)
            await site.start()
            port = site._server.sockets[0].getsockname()[1]
            try:
                return await body(f"http://127.0.0.1:{port}")
            finally:
                await runner.cleanup()

        result, cached, missing = asyncio.run(serve())
        self.assertEqual(result, {"unlinked": True, "gamerTag": "Kestrel Raider"})
        self.assertFalse(cached)
        self.assertIsNone(missing)
        self.assertEqual(seen, [("POST", f"Bearer {KEY}", {"guild": "1", "user": "2"})])

    def test_errors_and_missing_setup_are_skipped_quietly(self):
        async def handler(request):
            return web.json_response({"error": "Unauthorized."}, status=401)

        async def body(url):
            link = RceLink(url, KEY)
            result = await link.player(1, 2)
            await link.close()
            return result

        self.assertIsNone(asyncio.run(run_with_server(handler, body)))
        self.assertFalse(RceLink("", "").configured)
        self.assertIsNone(asyncio.run(RceLink("", "").player(1, 2)))

        async def unreachable():
            link = RceLink("http://127.0.0.1:9", KEY)
            result = await link.player(1, 2)
            await link.close()
            return result

        self.assertIsNone(asyncio.run(unreachable()))

    def test_ai_prompt_carries_the_profile(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            row = open_ticket(database)
            assistant = TicketAssistant(database, settings=AssistantSettings(True, "claude-opus-5-5", 3, ""))
            history = TicketHistory("Player: help", profile=PlayerProfile.from_json(LINKED).for_ai())
            prompt = assistant._prompt(SimpleNamespace(id=1, name="SpinBack EU"), row, history, "Reply.")
            self.assertIn('<player_profile source="RCE bot">', prompt)
            self.assertIn("Linked gamer tag: Kestrel Raider", prompt)


if __name__ == "__main__":
    unittest.main()


class StoreProfileTests(unittest.TestCase):
    SAMPLE = {
        "linked": True,
        "gamerTag": "Kestrel Raider",
        "platform": "xbox",
        "store": {
            "orders": [
                {
                    "id": "ord_1",
                    "items": "2× Raid Kit",
                    "total": 10,
                    "currency": "GBP",
                    "status": "paid",
                    "paidAt": "2026-12-14T18:00:00.000Z",
                    "delivered": False,
                },
                {"id": "ord_0", "items": "VIP", "total": 5, "currency": "GBP", "status": "refunded"},
            ],
            "waitingForPayment": 1,
            "gems": 1250,
            "vip": {"active": True, "until": "2027-01-14T00:00:00.000Z"},
        },
    }

    def test_store_is_read_and_summarised_for_staff(self):
        from spinback.core.rce import PlayerProfile

        profile = PlayerProfile.from_json(self.SAMPLE)
        self.assertEqual(len(profile.store.orders), 2)
        self.assertEqual(
            profile.store.line(),
            "last order 2× Raid Kit for £10.00 on 14 Dec 2026, paid, not delivered yet. "
            "⚠️ 1 paid order not delivered. 1 checkout not paid yet. VIP until 14 Jan 2027. 1,250 Gems.",
        )

    def test_ai_gets_every_order_with_its_state(self):
        from spinback.core.rce import PlayerProfile

        text = PlayerProfile.from_json(self.SAMPLE).for_ai()
        self.assertIn("Order ord_1: 2× Raid Kit, £10.00, paid 2026-12-14, paid, not delivered yet", text)
        self.assertIn("Order ord_0: VIP, £5.00", text)
        self.assertIn("refunded", text)
        self.assertIn("VIP: yes, until 2027-01-14", text)

    def test_unlinked_players_still_get_their_store_record(self):
        from spinback.core.rce import PlayerProfile

        profile = PlayerProfile.from_json({"linked": False, "store": {"orders": [], "gems": 0}})
        self.assertFalse(profile.linked)
        self.assertEqual(profile.store.line(), "no orders.")
        self.assertIn("No paid or refunded store orders", profile.for_ai())

    def test_bad_store_data_is_ignored(self):
        from spinback.core.rce import PlayerProfile

        self.assertIsNone(PlayerProfile.from_json({"linked": True, "gamerTag": "x", "store": "oops"}).store)
        odd = PlayerProfile.from_json(
            {"linked": True, "store": {"orders": ["x", {"total": "abc"}], "gems": "?"}}
        )
        self.assertEqual(len(odd.store.orders), 1)
        self.assertEqual(odd.store.gems, 0)
