"""The quick ! commands: !help, !whois, !serverinfo, !stats, !mytickets, !aigaps, !weekly, !clear, !lock
and !unlock."""

from __future__ import annotations

import discord
from discord.ext import commands

from spinback.ai.learning import knowledge_gaps
from spinback.client import bot
from spinback.commands import guides
from spinback.commands.access import _prefix_privileged, no_access
from spinback.commands.help import HelpPages
from spinback.community import people
from spinback.staff import records, weekly_report
from spinback.staff.channel_tools import clear_and_tell
from spinback.staff.hub import gap_parts
from spinback.staff.stats import collect
from spinback.tickets import cards, queue
from spinback.ui import kit
from spinback.ui.kit import Refused

NOBODY = discord.AllowedMentions.none()


def only_staff(ctx) -> None:
    """Text commands are for the roles picked with /setup roles. Raises Refused for everyone else."""
    if not ctx.guild or not _prefix_privileged(ctx, True):
        raise no_access(ctx.guild)


async def _let_write(ctx, allowed: bool | None, why: str) -> None:
    """Whether members can write in this channel. None is what the channel's own settings say."""
    try:
        await ctx.channel.set_permissions(
            ctx.guild.default_role, send_messages=allowed, reason=f"{why} by {ctx.author}"
        )
    except discord.Forbidden:
        raise Refused(
            "I may not do that", "Give me **Manage Channels** and **Manage Permissions** in this channel."
        ) from None


@bot.command(name="lock", help="Stop members from writing in this channel")
async def prefix_lock(ctx):
    only_staff(ctx)
    await _let_write(ctx, False, "Locked")
    await ctx.send(
        view=cards.note(f"### 🔒 This channel is locked\n{ctx.author.mention} will open it again.")
    )


@bot.command(name="unlock", help="Let members write in this channel again")
async def prefix_unlock(ctx):
    only_staff(ctx)
    await _let_write(ctx, None, "Unlocked")
    await ctx.send(view=cards.note("### 🔓 This channel is open again\nEveryone can write here."))


@bot.command(name="help", help="The commands you can use")
async def prefix_help(ctx):
    """Everybody who presses the button gets their own list, in private."""

    async def mine(interaction: discord.Interaction) -> None:
        await HelpPages(bot, interaction.guild, interaction.user).show(interaction)

    await ctx.send(
        view=kit.Card(
            kit.banner("help", "## 👋 What you can do here"),
            "Everything I can do starts with a `/`. Press the button for the commands you can use.",
            kit.row(kit.button("Show my commands", mine, emoji="📋", style="blue")),
            timeout=86400,
        )
    )


@bot.command(name="whois", help="Who somebody is")
async def prefix_whois(ctx, member: discord.Member):
    only_staff(ctx)
    noted = records.totals(bot.database.member_history(ctx.guild.id, member.id, 25))
    await ctx.send(
        view=kit.Card(
            f"## {kit.escape(member.display_name)}",
            kit.section(
                f"<@{member.id}>, {kit.code(member.id)}\n**Name:** {kit.escape(member.name)}",
                member.display_avatar.url,
            ),
            f"{people.facts(member)}\n**What staff noted:** {noted}",
            f"-# {guides.mention('modlog')} has the whole story, in private.",
        ),
        allowed_mentions=NOBODY,
    )


@bot.command(name="serverinfo", help="This server in numbers")
@commands.guild_only()
async def prefix_serverinfo(ctx):
    await ctx.send(view=people.server_card(bot, ctx.guild), allowed_mentions=NOBODY)


@bot.command(name="stats", help="How many tickets there are and how fast staff are")
@commands.cooldown(3, 60.0, commands.BucketType.user)
async def prefix_stats(ctx):
    only_staff(ctx)
    await ctx.send(view=cards.stats_card(collect(bot.database, ctx.guild.id)), allowed_mentions=NOBODY)


@bot.command(name="mytickets", help="Your open tickets, the players who wait for you first")
@commands.cooldown(3, 60.0, commands.BucketType.user)
async def prefix_mytickets(ctx):
    only_staff(ctx)
    await ctx.send(view=queue.my_tickets(bot.database, ctx.guild.id, ctx.author.id), allowed_mentions=NOBODY)


@bot.command(name="aigaps", help="What the AI helper didn't know")
@commands.cooldown(3, 60.0, commands.BucketType.user)
async def prefix_aigaps(ctx):
    only_staff(ctx)
    found = knowledge_gaps(bot.database, ctx.guild.id, days=30, limit=15)
    card = kit.Card("## ❓ What the AI helper didn't know", *gap_parts(found))
    await ctx.send(view=card, allowed_mentions=NOBODY)


@bot.command(name="weekly", help="The last 7 days of tickets")
@commands.cooldown(2, 300.0, commands.BucketType.guild)
async def prefix_weekly(ctx):
    only_staff(ctx)
    async with ctx.typing():
        week = await weekly_report.look(bot.database, bot.assistant, ctx.guild.id)
    await ctx.send(view=weekly_report.card(*week), allowed_mentions=NOBODY)


@bot.command(name="clear", help="Delete the newest messages here, or all of them")
@commands.cooldown(2, 60.0, commands.BucketType.user)
async def prefix_clear(ctx, count: int | None = None, *, reason: str = ""):
    only_staff(ctx)
    if not hasattr(ctx.channel, "purge"):
        raise Refused("Not here", "Use it in a text channel.")
    if count is not None:
        if not 1 <= count <= 10_000:
            raise Refused("Not that many", "Pick a number from 1 to 10,000. Without one, everything goes.")
        said = await clear_and_tell(bot.database, ctx.channel, ctx.author, count, why=reason)
        await ctx.send(view=cards.note(said))
        return

    async def everything(interaction: discord.Interaction) -> None:
        await kit.redraw(interaction, kit.Card("⏳ Deleting", signed=False))
        said = await clear_and_tell(bot.database, ctx.channel, interaction.user, None, why=reason)
        await ctx.channel.send(view=cards.note(said))

    async def nothing(interaction: discord.Interaction) -> None:
        await kit.redraw(interaction, kit.notice("info", "Cancelled", "Nothing was changed."))

    question = kit.Card(
        "### Delete everything in this channel?",
        "Every message goes, also this one. They can't come back.",
        kit.row(
            kit.button("Delete everything", everything, style="red", emoji="🗑️"),
            kit.button("Cancel", nothing),
        ),
        only=ctx.author.id,
    )
    await ctx.send(view=question)
