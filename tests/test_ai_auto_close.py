import asyncio
import os
import tempfile
import unittest
from unittest import mock

from spinback.ai.assistant import AUTO_CLOSE_REASON, AssistantReply, TicketAssistant
from test_ai import FakeChannel, make_db, msg, open_ticket, settings


def run(tmp, messages, answer, env=None):
    database = make_db(tmp)
    row = open_ticket(database)
    assistant = TicketAssistant(database, settings=settings(max_replies=5))
    assistant.action_view_factory = lambda kind: f"ACTION:{kind}"
    closed = []

    async def close_ticket(channel, reason):
        closed.append((channel.id, reason))

    assistant.close_ticket = close_ticket

    async def reply(*args):
        return answer

    assistant.reply_for = reply
    channel = FakeChannel(messages, row["channel_id"])
    with mock.patch.dict(os.environ, env or {}):
        asyncio.run(assistant.respond(channel, row))
    return database, row, channel, closed


class AutoCloseTests(unittest.TestCase):
    def test_owner_asking_to_close_gets_a_goodbye_then_the_ticket_closes(self):
        with tempfile.TemporaryDirectory() as tmp:
            database, row, channel, closed = run(
                tmp, [msg(7, "please delete my ticket")], AssistantReply("Done, bye!", action="close_ticket")
            )
            self.assertEqual(closed, [(row["channel_id"], AUTO_CLOSE_REASON)])
            content, kwargs = channel.sent[-1]
            self.assertNotIn("view", kwargs)
            self.assertIn("Closing this ticket", kwargs["embed"].footer.text)
            self.assertTrue(database.has_audit(row["ticket_id"], "ai_auto_closed"))

    def test_someone_else_asking_only_gets_the_button(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, _, channel, closed = run(
                tmp,
                [msg(7, "my base got raided"), msg(55, "close this ticket")],
                AssistantReply("Press close.", action="close_ticket"),
            )
            self.assertEqual(closed, [])
            self.assertEqual(channel.sent[-1][1]["view"], "ACTION:close_ticket")

    def test_can_be_switched_back_to_the_button(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, _, channel, closed = run(
                tmp,
                [msg(7, "close it")],
                AssistantReply("Press close.", action="close_ticket"),
                env={"AI_AUTO_CLOSE": "0"},
            )
            self.assertEqual(closed, [])
            self.assertEqual(channel.sent[-1][1]["view"], "ACTION:close_ticket")

    def test_other_answers_never_close(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, _, _, closed = run(tmp, [msg(7, "close it")], AssistantReply("Try relogging."))
            self.assertEqual(closed, [])


if __name__ == "__main__":
    unittest.main()


class CloseRequestTests(unittest.TestCase):
    def test_clear_requests_match_and_questions_do_not(self):
        from spinback.ai.assistant import wants_close

        for text in ("please delete my ticket", "get rid of it", "close it", "can you close my ticket?"):
            self.assertTrue(wants_close(text), text)
        for text in ("how do I close a ticket", "close this door", "why did you close my ticket", "my base"):
            self.assertFalse(wants_close(text), text)

    def test_negations_never_close(self):
        from spinback.ai.assistant import wants_close

        for text in (
            "dont close my ticket",
            "do not delete this ticket",
            "don't close it yet",
            "not yet, wait",
            "wait dont close",
            "pls don't delete it",
            "no need to close",
        ):
            self.assertFalse(wants_close(text), text)

    def test_everyday_phrasings_close(self):
        from spinback.ai.assistant import wants_close

        for text in (
            "all good you can close it",
            "sorted thanks you can close",
            "ok close it",
            "close it bro",
            "im done close it",
            "can u close this",
            "thanks all sorted, close please",
            "ticket can be closed",
            "issue fixed you can close the ticket",
            "close ticket",
            "delete ticket",
        ):
            self.assertTrue(wants_close(text), text)
        for text in (
            "how do i close my ticket",
            "why did you close my ticket",
            "done",
            "I'll close my base door tonight",
            "close this door",
        ):
            self.assertFalse(wants_close(text), text)

    def test_staff_short_commands(self):
        from spinback.ai.assistant import staff_wants_close

        for text in ("close", "close ticket", "close this", "delete ticket", "close pls"):
            self.assertTrue(staff_wants_close(text), text)
        for text in (
            "I'll close this once you send the clip",
            "can you close the gate",
            "closed",
            "close this door",
        ):
            self.assertFalse(staff_wants_close(text), text)

    def _service(self, tmp):
        from spinback.tickets.service import TicketService

        database = make_db(tmp)
        database.set_ai_settings(1, enabled=True, actor_id=1)
        service = TicketService(database, TicketAssistant(database, settings=settings()))
        closing = []

        async def close_on_request(channel, row):
            closing.append(channel)

        service.close_on_request = close_on_request
        service.start_assistant = lambda *args, **kwargs: None
        return database, service, closing

    def _message(self, author_id, text, staff=False):
        from types import SimpleNamespace

        return SimpleNamespace(
            author=SimpleNamespace(id=author_id), channel="chan", content=text, mentions=[]
        )

    def test_owner_asking_closes_even_when_they_are_staff(self):
        with tempfile.TemporaryDirectory() as tmp:
            database, service, closing = self._service(tmp)
            row = open_ticket(database)

            async def go():
                with mock.patch("spinback.tickets.service.staff_member", lambda member, db: True):
                    service.on_ticket_message(self._message(7, "please delete my ticket"), row)
                await asyncio.sleep(0)

            asyncio.run(go())
            self.assertEqual(closing, ["chan"])
            self.assertIsNone(database.ticket(row["ticket_id"])["claimed_by"])

    def test_others_asking_do_not_close(self):
        with tempfile.TemporaryDirectory() as tmp:
            database, service, closing = self._service(tmp)
            row = open_ticket(database)

            async def go():
                service.on_ticket_message(self._message(55, "close this ticket"), row)
                await asyncio.sleep(0)

            asyncio.run(go())
            self.assertEqual(closing, [])

    def test_switched_off_means_no_fast_close(self):
        with tempfile.TemporaryDirectory() as tmp:
            database, service, closing = self._service(tmp)
            row = open_ticket(database)

            async def go():
                with mock.patch.dict(os.environ, {"AI_AUTO_CLOSE": "0"}):
                    service.on_ticket_message(self._message(7, "close it"), row)
                await asyncio.sleep(0)

            asyncio.run(go())
            self.assertEqual(closing, [])


class CloseOnRequestTests(unittest.TestCase):
    def test_says_goodbye_then_closes_once(self):
        from types import SimpleNamespace

        from spinback.tickets.service import TicketService

        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            row = open_ticket(database)
            service = TicketService(database)
            service.close_grace = 0
            calls = []

            async def close_system(guild, channel, reason):
                calls.append(reason)
                database.update_ticket(row["ticket_id"], status="closed")

            service.close_system = close_system
            sent = []

            async def send(**kwargs):
                sent.append(kwargs["embed"].description)

            channel = SimpleNamespace(id=row["channel_id"], guild=SimpleNamespace(id=1), send=send)
            asyncio.run(service.close_on_request(channel, row))
            self.assertIn("closing your ticket", sent[0])
            self.assertEqual(calls, [AUTO_CLOSE_REASON])
            self.assertTrue(database.has_audit(row["ticket_id"], "ai_auto_closed"))

    def test_tells_staff_when_the_close_fails(self):
        from types import SimpleNamespace

        from spinback.tickets.service import TicketService

        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            row = open_ticket(database)
            service = TicketService(database)
            service.close_grace = 0
            notices = []

            async def close_system(guild, channel, reason):
                return None  # e.g. no logs channel: nothing happens

            async def notify_staff(guild, channel, ticket_id, notice=""):
                notices.append(notice)

            service.close_system = close_system
            service.notify_staff = notify_staff
            sent = []

            async def send(content=None, **kwargs):
                sent.append(content or kwargs["embed"].description)

            channel = SimpleNamespace(id=row["channel_id"], guild=SimpleNamespace(id=1), send=send)
            asyncio.run(service.close_on_request(channel, row))
            self.assertIn("couldn't close", sent[-1])
            self.assertEqual(notices, ["The player asked to close this ticket"])


class KeepOpenAndStaffCloseTests(unittest.TestCase):
    def _service(self, tmp, grace=0.0):
        from types import SimpleNamespace

        from spinback.tickets.service import TicketService

        database = make_db(tmp)
        row = open_ticket(database)
        service = TicketService(database)
        service.close_grace = grace
        closes, sent = [], []

        async def close_system(guild, channel, reason):
            closes.append(reason)
            database.update_ticket(row["ticket_id"], status="closed")

        async def send(content=None, **kwargs):
            sent.append(content or kwargs["embed"].description)
            return SimpleNamespace(edit=_noop_edit)

        service.close_system = close_system
        channel = SimpleNamespace(id=row["channel_id"], guild=SimpleNamespace(id=1), send=send)
        return database, service, row, channel, closes, sent

    def test_keep_open_cancels(self):
        from types import SimpleNamespace

        with tempfile.TemporaryDirectory() as tmp:
            database, service, row, channel, closes, sent = self._service(tmp, grace=5)

            async def go():
                task = asyncio.ensure_future(service.close_on_request(channel, row))
                await asyncio.sleep(0.01)
                result = service.keep_open(channel.id, SimpleNamespace(id=row["owner_id"]))
                await task
                return result

            self.assertEqual(asyncio.run(go()), "cancelled")
            self.assertEqual(closes, [])
            self.assertTrue(database.has_audit(row["ticket_id"], "ai_close_cancelled"))
            self.assertIn("staying open", sent[-1])

    def test_keep_open_refuses_strangers(self):
        from types import SimpleNamespace

        with tempfile.TemporaryDirectory() as tmp:
            database, service, row, channel, closes, sent = self._service(tmp, grace=0.05)

            async def go():
                task = asyncio.ensure_future(service.close_on_request(channel, row))
                await asyncio.sleep(0.01)
                with mock.patch("spinback.tickets.service.staff_member", lambda member, db: False):
                    result = service.keep_open(channel.id, SimpleNamespace(id=999))
                await task
                return result

            self.assertEqual(asyncio.run(go()), "denied")
            self.assertEqual(closes, [AUTO_CLOSE_REASON])

    def test_second_request_while_waiting_is_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            database, service, row, channel, closes, sent = self._service(tmp, grace=0.05)

            async def go():
                await asyncio.gather(
                    service.close_on_request(channel, row), service.close_on_request(channel, row)
                )

            asyncio.run(go())
            self.assertEqual(closes, [AUTO_CLOSE_REASON])

    def test_staff_close_audits_staff_typed_close(self):
        from spinback.tickets.service import STAFF_CLOSE_REASON

        with tempfile.TemporaryDirectory() as tmp:
            database, service, row, channel, closes, sent = self._service(tmp)
            asyncio.run(service.close_on_request(channel, row, by_staff=55))
            self.assertEqual(closes, [STAFF_CLOSE_REASON])
            self.assertTrue(database.has_audit(row["ticket_id"], "staff_typed_close"))
            self.assertFalse(database.has_audit(row["ticket_id"], "ai_auto_closed"))

    def test_staff_typing_close_closes(self):
        from types import SimpleNamespace

        from spinback.tickets.service import TicketService

        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            row = open_ticket(database)
            service = TicketService(database)
            calls = []

            async def close_on_request(channel, row, by_staff=None):
                calls.append(by_staff)

            service.close_on_request = close_on_request

            def message(text):
                return SimpleNamespace(
                    author=SimpleNamespace(id=55), channel="chan", content=text, mentions=[], guild=None
                )

            async def go():
                with mock.patch("spinback.tickets.service.staff_member", lambda member, db: True):
                    service.on_ticket_message(message("I'll close this once you send the clip"), row)
                    service.on_ticket_message(message("close ticket"), row)
                await asyncio.sleep(0)

            with mock.patch.object(service, "auto_claim", lambda *a, **k: None):
                asyncio.run(go())
            self.assertEqual(calls, [55])


async def _noop_edit(**kwargs):
    return None


class ReviewFixTests(unittest.TestCase):
    def test_negated_close_gets_the_button_not_a_close(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, _, channel, closed = run(
                tmp,
                [msg(7, "it's fixed but don't close yet, my mate has a question")],
                AssistantReply("Sure.", action="close_ticket"),
            )
            self.assertEqual(closed, [])
            self.assertEqual(channel.sent[-1][1]["view"], "ACTION:close_ticket")

    def test_no_ai_reply_while_a_close_countdown_runs(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            row = open_ticket(database)
            assistant = TicketAssistant(database, settings=settings(max_replies=5))
            assistant.is_closing = lambda channel_id: True
            asked = []

            async def reply(*args):
                asked.append(1)
                return AssistantReply("hi", action="close_ticket")

            assistant.reply_for = reply
            channel = FakeChannel([msg(7, "ty")], row["channel_id"])
            self.assertFalse(asyncio.run(assistant.respond(channel, row)))
            self.assertEqual(channel.sent, [])

    def test_cancel_pending_stops_a_queued_reply(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            row = open_ticket(database)
            assistant = TicketAssistant(database, settings=settings(max_replies=5))
            asked = []

            async def respond(*args, **kwargs):
                asked.append(1)

            assistant.respond = respond
            channel = FakeChannel([msg(7, "ty")], row["channel_id"])

            async def go():
                task = assistant.schedule(channel, row, delay=0.05)
                assistant.cancel_pending(channel.id)
                await asyncio.sleep(0.1)
                return task

            task = asyncio.run(go())
            self.assertTrue(task.done())
            self.assertEqual(asked, [])

    def _service(self, tmp, grace):
        from types import SimpleNamespace

        from spinback.tickets.service import TicketService

        database = make_db(tmp)
        row = open_ticket(database)
        service = TicketService(database)
        service.close_grace = grace
        closes = []

        async def close_system(guild, channel, reason):
            closes.append(reason)
            database.update_ticket(row["ticket_id"], status="closed")

        async def send(content=None, **kwargs):
            return SimpleNamespace(edit=_noop_edit)

        service.close_system = close_system
        channel = SimpleNamespace(id=row["channel_id"], guild=SimpleNamespace(id=1), send=send)
        return database, service, row, channel, closes

    def test_typing_dont_close_during_the_countdown_cancels_it(self):
        from types import SimpleNamespace

        with tempfile.TemporaryDirectory() as tmp:
            database, service, row, channel, closes = self._service(tmp, grace=5)
            service.start_assistant = lambda *a, **k: None

            async def go():
                task = asyncio.ensure_future(service.close_on_request(channel, row))
                await asyncio.sleep(0.01)
                message = SimpleNamespace(
                    author=SimpleNamespace(id=row["owner_id"]),
                    channel=channel,
                    content="NO wait dont close it",
                    mentions=[],
                )
                service.on_ticket_message(message, row)
                await task

            asyncio.run(go())
            self.assertEqual(closes, [])
            self.assertTrue(database.has_audit(row["ticket_id"], "ai_close_cancelled"))

    def test_keep_open_after_the_close_has_started_says_nothing(self):
        from types import SimpleNamespace

        with tempfile.TemporaryDirectory() as tmp:
            database, service, row, channel, closes = self._service(tmp, grace=0)
            seen = []

            async def close_system(guild, ch, reason):
                seen.append(service.keep_open(ch.id, SimpleNamespace(id=row["owner_id"])))
                database.update_ticket(row["ticket_id"], status="closed")

            service.close_system = close_system
            asyncio.run(service.close_on_request(channel, row))
            self.assertEqual(seen, ["nothing"])

    def test_close_cancels_a_queued_ai_reply(self):
        from types import SimpleNamespace

        with tempfile.TemporaryDirectory() as tmp:
            database, service, row, channel, closes = self._service(tmp, grace=0)
            cancelled = []
            service.assistant = SimpleNamespace(cancel_pending=cancelled.append)
            asyncio.run(service.close_on_request(channel, row))
            self.assertEqual(cancelled, [channel.id])

    def test_ai_close_goes_through_the_countdown_without_a_second_audit(self):
        with tempfile.TemporaryDirectory() as tmp:
            database, service, row, channel, closes = self._service(tmp, grace=0)
            asyncio.run(service.close_on_request(channel, row, from_ai=True))
            self.assertEqual(closes, [AUTO_CLOSE_REASON])
            self.assertFalse(database.has_audit(row["ticket_id"], "ai_auto_closed"))
