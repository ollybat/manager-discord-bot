"""/ticket, for staff inside a ticket, and /reimburse for everyone.

Every command goes straight to the page of the staff tools it is about, so nothing has to be typed behind it.
"""

from __future__ import annotations

import io
import logging
from typing import Any

import discord
from discord import app_commands

from spinback.client import bot
from spinback.commands.access import staff
from spinback.core.utils import active_ticket_owner
from spinback.staff.stats import collect
from spinback.tickets import actions, cards, panel, queue, tools
from spinback.tickets.closing import transcript_file, upload_limit
from spinback.ui import kit
from spinback.ui.kit import Refused

log = logging.getLogger("spinback-manager")

ticket_group = app_commands.Group(name="ticket", description="Work on support tickets", guild_only=True)
bot.tree.add_command(ticket_group)

STAFF_ONLY = app_commands.default_permissions(manage_messages=True)


def _slowly(times: int, seconds: float) -> Any:
    """How often one member of staff may use a command that is a lot of work."""
    return app_commands.checks.cooldown(times, seconds, key=lambda i: (i.guild_id, i.user.id))


@ticket_group.command(name="tools", description="Everything staff can do with this ticket")
@STAFF_ONLY
@staff()
async def ticket_tools(i: discord.Interaction):
    await tools.open_tools(bot.tickets, i)


@ticket_group.command(name="claim", description="Take this ticket")
@STAFF_ONLY
@staff()
async def ticket_claim(i: discord.Interaction):
    await tools.claim(bot.tickets, i)


@ticket_group.command(name="transfer", description="Give this ticket to someone else on staff")
@STAFF_ONLY
@staff()
async def ticket_transfer(i: discord.Interaction):
    here = tools.for_staff(bot.tickets, i)
    await here.show(i, here.giving)


@ticket_group.command(name="priority", description="Say how urgent this ticket is")
@STAFF_ONLY
@staff()
async def ticket_priority(i: discord.Interaction):
    here = tools.for_staff(bot.tickets, i)
    await here.show(i, here.priority)


@ticket_group.command(name="add", description="Let someone else see this ticket")
@STAFF_ONLY
@staff()
async def ticket_add(i: discord.Interaction):
    here = tools.for_staff(bot.tickets, i)
    await here.show(i, here.people)


@ticket_group.command(name="remove", description="Take someone out of this ticket")
@STAFF_ONLY
@staff()
async def ticket_remove(i: discord.Interaction):
    here = tools.for_staff(bot.tickets, i)
    await here.show(i, here.people)


@ticket_group.command(name="note", description="Write a note only staff can read")
@STAFF_ONLY
@staff()
async def ticket_note(i: discord.Interaction):
    await i.response.send_modal(tools.for_staff(bot.tickets, i).note_form())


@ticket_group.command(name="notes", description="Read what staff wrote about this ticket")
@STAFF_ONLY
@staff()
async def ticket_notes(i: discord.Interaction):
    here = tools.for_staff(bot.tickets, i)
    await here.show(i, here.notes)


@ticket_group.command(name="summary", description="Let the AI helper sum up this ticket")
@STAFF_ONLY
@staff()
@_slowly(3, 60.0)
async def ticket_summary(i: discord.Interaction):
    await tools.for_staff(bot.tickets, i).summarise(i)


@ticket_group.command(name="draft", description="Let the AI helper write an answer for you to check")
@STAFF_ONLY
@staff()
@_slowly(5, 60.0)
async def ticket_draft(i: discord.Interaction):
    await tools.for_staff(bot.tickets, i).write(i)


@ticket_group.command(name="assistant", description="Turn the AI helper off or on in this ticket")
@STAFF_ONLY
@staff()
async def ticket_assistant(i: discord.Interaction):
    await tools.for_staff(bot.tickets, i).switch_ai(i)


@ticket_group.command(name="requestclose", description="Ask for this ticket to be closed")
async def ticket_requestclose(i: discord.Interaction):
    """The player asks staff, and staff ask the player."""
    row = actions.may_ask(bot.tickets, i.channel, i.user)
    player = active_ticket_owner(row, i.user.id)
    if row["status"] == "close_requested":
        raise Refused(*(actions.STAFF_KNOW if player else actions.PLAYER_KNOWS), kind="info")
    await i.response.send_modal(tools.ask_form(bot.tickets, player))


@ticket_group.command(name="close", description="Close this ticket and save the chat")
@STAFF_ONLY
@staff()
async def ticket_close(i: discord.Interaction):
    await tools.close(bot.tickets, i)


@ticket_group.command(name="transcript", description="Get the chat as a file. The ticket stays open")
@STAFF_ONLY
@staff()
@_slowly(3, 60.0)
async def ticket_transcript(i: discord.Interaction):
    tools.for_staff(bot.tickets, i)
    await i.response.defer(ephemeral=True)
    try:
        text = await bot.tickets.transcript(i.channel)
    except discord.DiscordException as error:
        log.warning("Could not read channel %s for its transcript: %s", i.channel.id, error)
        raise Refused("I couldn't read this channel", "Try again in a moment.") from None
    name, data = transcript_file(i.channel.name, text, upload_limit(i.guild))
    await kit.answer(i, cards.chat_card(i.channel, name), file=discord.File(io.BytesIO(data), name))


@ticket_group.command(name="list", description="All open tickets, the most urgent ones first")
@STAFF_ONLY
@staff()
@_slowly(5, 60.0)
async def ticket_list(i: discord.Interaction):
    await queue.OpenTickets(bot.tickets, i.guild, i.user).show(i)


@ticket_group.command(name="stats", description="How many tickets there are and how fast staff are")
@STAFF_ONLY
@staff()
@_slowly(5, 60.0)
async def ticket_stats(i: discord.Interaction):
    await i.response.defer(ephemeral=True)
    await kit.answer(i, cards.stats_card(i.guild, collect(bot.database, i.guild.id)))


@bot.tree.command(name="reimburse", description="Ask staff to give back items you lost to a bug")
@app_commands.guild_only()
@app_commands.checks.cooldown(3, 900.0, key=lambda i: (i.guild_id, i.user.id))
async def reimburse(i: discord.Interaction):
    """The support form with the questions for lost items. It opens a ticket like the panel does."""
    await panel.start(i, bot.tickets, panel.REIMBURSE)
