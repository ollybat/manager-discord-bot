import asyncio
import unittest
from types import SimpleNamespace

import discord
from discord import app_commands

from spinback.commands.panels import UNSET, CommandPanel, DetailsForm, panel_fields, panelize, parse_text


def make_tree():
    client = discord.Client(intents=discord.Intents.none())
    tree = app_commands.CommandTree(client)
    calls = []

    @tree.command(name="kickish", description="Kick a member")
    @app_commands.describe(member="Who", reason="Why", minutes="How long")
    @app_commands.choices(
        mode=[app_commands.Choice(name="Soft", value="soft"), app_commands.Choice(name="Hard", value="hard")]
    )
    async def kickish(
        interaction: discord.Interaction,
        member: discord.Member,
        mode: app_commands.Choice[str],
        minutes: app_commands.Range[int, 1, 60],
        reason: str | None = None,
        loud: bool = False,
    ):
        calls.append({"member": member, "mode": mode, "minutes": minutes, "reason": reason, "loud": loud})

    @tree.command(name="plain", description="No options")
    async def plain(interaction: discord.Interaction):
        calls.append("plain")

    return client, tree, calls


class FakeResponse:
    def __init__(self):
        self.sent = []
        self.edits = []
        self.modals = []

    async def send_message(self, *args, **kwargs):
        self.sent.append({**kwargs, "content": args[0] if args else kwargs.get("content")})

    async def edit_message(self, **kwargs):
        self.edits.append(kwargs)

    async def send_modal(self, modal):
        self.modals.append(modal)


def interaction(client, user_id=1):
    edits = []

    async def edit_original_response(**kwargs):
        edits.append(kwargs)

    return SimpleNamespace(
        user=SimpleNamespace(id=user_id),
        guild=None,
        client=client,
        response=FakeResponse(),
        followup=None,
        edit_original_response=edit_original_response,
        edits=edits,
    )


class PanelTests(unittest.TestCase):
    def test_commands_with_options_lose_them_and_open_a_panel(self):
        async def go():
            client, tree, calls = make_tree()
            self.assertEqual(panelize(tree), 1)
            self.assertEqual(panelize(tree), 0)  # only once
            command = tree.get_command("kickish")
            self.assertEqual(command.to_dict(tree).get("options", []), [])
            self.assertEqual(
                [f.name for f in panel_fields(command)], ["member", "mode", "minutes", "reason", "loud"]
            )
            opener = interaction(client)
            await command._do_call(opener, {})
            panel = opener.response.sent[0]["view"]
            self.assertTrue(opener.response.sent[0]["ephemeral"])
            self.assertIsInstance(panel, CommandPanel)
            run = next(item for item in panel.children if getattr(item, "label", "") == "Run")
            self.assertTrue(run.disabled)  # member, mode and minutes are required
            self.assertEqual(tree.get_command("plain")._params, {})

        asyncio.run(go())

    def test_run_passes_the_values_the_command_expects(self):
        async def go():
            client, tree, calls = make_tree()
            panelize(tree)
            command = tree.get_command("kickish")
            panel = CommandPanel(command, 1, command._callback)
            member = discord.Object(id=5)
            panel.values.update(member=member, mode="hard", minutes=10)
            panel.build()
            run = next(item for item in panel.children if getattr(item, "label", "") == "Run")
            self.assertFalse(run.disabled)

            async def transform(field_interaction, value):
                return value

            for field in panel.fields:
                if field.name == "member":
                    field.param.transform = transform  # a real Member needs a gateway
            await panel.run(interaction(client))
            self.assertEqual(len(calls), 1)
            self.assertIs(calls[0]["member"], member)
            self.assertEqual(calls[0]["mode"].value, "hard")
            self.assertEqual((calls[0]["minutes"], calls[0]["reason"], calls[0]["loud"]), (10, None, False))

        asyncio.run(go())

    def test_only_the_person_who_opened_it_can_use_it(self):
        async def go():
            client, tree, _ = make_tree()
            panelize(tree)
            panel = CommandPanel(tree.get_command("kickish"), 1, None)
            stranger = interaction(client, user_id=2)
            self.assertFalse(await panel.interaction_check(stranger))
            self.assertIn("someone else", str(stranger.response.sent))

        asyncio.run(go())

    def test_form_checks_numbers_and_ranges(self):
        async def go():
            client, tree, _ = make_tree()
            panelize(tree)
            panel = CommandPanel(tree.get_command("kickish"), 1, None)
            minutes = next(f for f in panel.fields if f.name == "minutes")
            self.assertEqual(parse_text(minutes, " 15 "), 15)
            self.assertIs(parse_text(minutes, ""), UNSET)
            with self.assertRaises(ValueError):
                parse_text(minutes, "abc")
            with self.assertRaises(ValueError):
                parse_text(minutes, "500")
            form = DetailsForm(panel, panel.texts)
            form.inputs["minutes"].default = None
            form.inputs["minutes"]._value = "99"
            form.inputs["reason"]._value = "griefing"
            submit = interaction(client)
            await form.on_submit(submit)
            self.assertIn("at most 60", panel.problem)
            self.assertEqual(panel.values["reason"], "griefing")
            self.assertEqual(len(submit.response.edits), 1)

        asyncio.run(go())


class SuggestionTests(unittest.TestCase):
    def test_autocomplete_options_become_a_dropdown(self):
        async def go():
            client = discord.Client(intents=discord.Intents.none())
            tree = app_commands.CommandTree(client)
            ended = []

            @tree.command(name="endpoll", description="End a poll")
            async def endpoll(interaction: discord.Interaction, poll_id: str):
                ended.append(poll_id)

            @endpoll.autocomplete("poll_id")
            async def suggest(interaction, current):
                return [app_commands.Choice(name="Best wipe day?", value="P1")]

            panelize(tree)
            opener = interaction(client)
            await tree.get_command("endpoll")._do_call(opener, {})
            panel = opener.response.sent[0]["view"]
            select = next(item for item in panel.children if isinstance(item, discord.ui.Select))
            self.assertEqual([option.label for option in select.options], ["Best wipe day?"])
            select._values = ["0"]
            await select.callback(interaction(client))
            self.assertEqual(panel.values["poll_id"], "P1")
            await panel.run(interaction(client))
            self.assertEqual(ended, ["P1"])
            self.assertIn("Running /endpoll", opener.edits[0]["embed"].description)

        asyncio.run(go())


if __name__ == "__main__":
    unittest.main()
