"""The quick ! commands: !help, !whois, !serverinfo, !stats, !mytickets, !aigaps, !weekly, !clear, !lock
and !unlock."""

from __future__ import annotations

import discord
from discord.ext import commands

from spinback.ai import learning as ai_learning
from spinback.brand.identity import BRAND_SHORT
from spinback.brand.theme import BLUE
from spinback.client import bot, settings
from spinback.commands.access import _access_notice, _prefix_privileged
from spinback.commands.guides import prefix_guide_lines
from spinback.commands.moderation import _CLEAR_SECONDS, _report_clear
from spinback.staff import weekly_report
from spinback.staff.stats import collect as collect_ticket_stats
from spinback.staff.stats import moderation_history_lines
from spinback.tickets import reply_tracker
from spinback.ui.embeds import embed, ticket_stats_embed
from spinback.ui.views import (
    ConfirmView,
)


@bot.command(name="lock", help="Prevent members from sending messages in this channel (staff only).")
async def prefix_lock(ctx):
    if not ctx.guild or not _prefix_privileged(ctx, True):
        return await ctx.send(_access_notice(ctx.guild))
    try:
        await ctx.channel.set_permissions(
            ctx.guild.default_role, send_messages=False, reason=f"Channel locked by {ctx.author}"
        )
    except discord.Forbidden:
        return await ctx.send("❌ I cannot lock this channel. Check Manage Channels and Manage Permissions.")
    await ctx.send("🔒 This channel is now locked for members.")


@bot.command(name="unlock", help="Restore member messaging in this channel (staff only).")
async def prefix_unlock(ctx):
    if not ctx.guild or not _prefix_privileged(ctx, True):
        return await ctx.send(_access_notice(ctx.guild))
    try:
        await ctx.channel.set_permissions(
            ctx.guild.default_role, send_messages=None, reason=f"Channel unlocked by {ctx.author}"
        )
    except discord.Forbidden:
        return await ctx.send(
            "❌ I cannot unlock this channel. Check Manage Channels and Manage Permissions."
        )
    await ctx.send("🔓 This channel is now unlocked for members.")


async def _require_staff_prefix(ctx, require_staff: bool = True) -> bool:
    """Gate a prefix command on the roles selected by /setup roles."""
    if _prefix_privileged(ctx, require_staff):
        return True
    await ctx.send(_access_notice(ctx.guild))
    return False


@bot.command(name="help", help="Show the prefix commands and point at the slash guide.")
async def prefix_help(ctx):
    guide = embed(
        f"💙 {BRAND_SHORT} • Prefix commands",
        f"Everything else lives in slash commands — run `/help` for the full guide, or "
        f"`/help` (type a command name on its panel) for one command in full. This server's prefix is `{settings.prefix}`.",
        BLUE,
    )
    guide.add_field(name="⌨️ Prefix commands", value="\n".join(prefix_guide_lines())[:1024], inline=False)
    guide.set_footer(text="Staff commands need one of the roles saved by /setup roles.")
    await ctx.send(embed=guide)


@bot.command(name="whois", help="Show a member's account age, join date, roles, and records (staff only).")
async def prefix_whois(ctx, member: discord.Member):
    if not ctx.guild:
        return await ctx.send("❌ Member details are only available inside a server.")
    if not await _require_staff_prefix(ctx):  # it shows warnings, bans and timeouts
        return
    records = bot.database.member_history(ctx.guild.id, member.id)
    detail = embed(f"🔎 {member}", f"{member.mention} • `{member.id}`", BLUE)
    detail.add_field(
        name="Account created", value=discord.utils.format_dt(member.created_at, "R"), inline=True
    )
    detail.add_field(
        name="Joined here",
        value=discord.utils.format_dt(member.joined_at, "R") if member.joined_at else "unknown",
        inline=True,
    )
    detail.add_field(name="Top role", value=getattr(member.top_role, "mention", "none"), inline=True)
    detail.add_field(name="Roles", value=str(max(0, len(member.roles) - 1)), inline=True)
    detail.add_field(
        name="Timed out",
        value=discord.utils.format_dt(member.timed_out_until, "R") if member.timed_out_until else "no",
        inline=True,
    )
    detail.add_field(name="Recorded actions", value=str(len(records)), inline=True)
    if records:
        detail.add_field(
            name="Latest record", value=moderation_history_lines(records[:1])[0][:1024], inline=False
        )
    await ctx.send(embed=detail)


@bot.command(name="serverinfo", help="Show this server's size, age, and staff setup state.")
async def prefix_serverinfo(ctx):
    if not ctx.guild:
        return await ctx.send("❌ Server details are only available inside a server.")
    guild = ctx.guild
    missing = bot.database.missing_permission_roles(guild.id)
    detail = embed(
        f"🌐 {guild.name}",
        (guild.description or "No description set.")[:300],
        BLUE,
    )
    detail.add_field(name="Members", value=str(guild.member_count), inline=True)
    detail.add_field(name="Owner", value=f"<@{guild.owner_id}>", inline=True)
    detail.add_field(name="Created", value=discord.utils.format_dt(guild.created_at, "R"), inline=True)
    detail.add_field(name="Channels", value=str(len(guild.channels)), inline=True)
    detail.add_field(name="Roles", value=str(len(guild.roles)), inline=True)
    detail.add_field(name="Open tickets", value=str(len(bot.database.open_tickets(guild.id))), inline=True)
    detail.add_field(
        name="Staff setup",
        value="✅ All five staff roles are configured."
        if not missing
        else f"⚠️ Missing: {', '.join(missing)} — the server owner should run /setup roles.",
        inline=False,
    )
    await ctx.send(embed=detail)


@bot.command(name="stats", help="Show ticket workload and response times (staff only).")
@commands.cooldown(3, 60.0, commands.BucketType.user)
async def prefix_stats(ctx):
    if not await _require_staff_prefix(ctx):
        return
    await ctx.send(embed=ticket_stats_embed(ctx.guild, collect_ticket_stats(bot.database, ctx.guild.id)))


@bot.command(
    name="mytickets", help="List the open tickets you have, the ones waiting on you first (staff only)."
)
@commands.cooldown(3, 60.0, commands.BucketType.user)
async def prefix_mytickets(ctx):
    if not await _require_staff_prefix(ctx):
        return
    rows = [row for row in bot.database.open_tickets(ctx.guild.id) if row["claimed_by"] == ctx.author.id]
    lines = reply_tracker.my_tickets_lines(bot.database, rows)
    waiting = sum(1 for line in lines if line.startswith("💬"))
    title = f"📋 Your tickets ({len(rows)})"
    if not lines:
        text = "You don't have any open tickets. Claim one from the queue, or answer in a ticket to take it."
    else:
        text = (
            f"**{waiting} waiting on you.**\n" if waiting else "Nobody is waiting on you. 🎉\n"
        ) + "\n".join(lines)
    await ctx.send(embed=embed(title, text[:4000]), allowed_mentions=discord.AllowedMentions.none())


@bot.command(name="aigaps", help="Show questions the AI couldn't answer in the last 30 days (staff only).")
@commands.cooldown(3, 60.0, commands.BucketType.user)
async def prefix_aigaps(ctx):
    if not await _require_staff_prefix(ctx):
        return
    gaps = ai_learning.knowledge_gaps(bot.database, ctx.guild.id, days=30, limit=15)
    if not gaps:
        text = "The AI answered every server question it was asked in the last 30 days. 🎉"
    else:
        text = (
            ai_learning.gap_lines(gaps)
            + "\n\nAdd a saved reply for any of these (Staff tools → Saved replies → New reply), "
            "and the AI will use it from the next ticket on."
        )
    await ctx.send(embed=embed("❓ What the AI didn't know", text[:4000]))


@bot.command(name="weekly", help="Show the last 7 days of tickets, with the AI's summary (staff only).")
@commands.cooldown(2, 300.0, commands.BucketType.guild)
async def prefix_weekly(ctx):
    if not await _require_staff_prefix(ctx):
        return
    async with ctx.typing():
        card = await weekly_report.build(bot.database, bot.assistant, ctx.guild)
    await ctx.send(embed=card, allowed_mentions=discord.AllowedMentions.none())


@bot.command(
    name="clear", help="Delete the newest messages, or the whole channel when you give no count (staff only)."
)
@commands.cooldown(2, 60.0, commands.BucketType.user)
async def prefix_clear(ctx, count: int | None = None, *, reason: str = "No reason provided"):
    if not await _require_staff_prefix(ctx):
        return
    if not isinstance(ctx.channel, discord.TextChannel):
        return await ctx.send("❌ Clear needs a normal text channel.")
    if count is not None and not 1 <= count <= 10000:
        return await ctx.send(
            "❌ Give a count between 1 and 10000, or leave the count out to empty the channel completely."
        )
    if count is not None:
        return await _report_clear(ctx.send, ctx.channel, ctx.author, count, reason)
    prompt = embed(
        "🧹 Clear this channel?",
        f"This deletes **every** message in {ctx.channel.mention}, including this prompt. Discord cannot bulk-delete "
        f"messages older than 14 days, so those are removed one at a time and the job stops after about "
        f"{int(_CLEAR_SECONDS)} seconds, reporting what is left.\n\nThis cannot be undone.",
    )
    prompt.set_footer(text="Only you can answer this prompt, and it expires after 90 seconds.")

    async def confirmed(interaction: discord.Interaction) -> None:
        await interaction.response.edit_message(
            embed=embed("🧹 Clearing…", f"Deleting every message in {ctx.channel.mention}."), view=None
        )

        async def reply(embed=None, **kwargs):
            await interaction.followup.send(embed=embed, ephemeral=True, **kwargs)

        await _report_clear(reply, ctx.channel, ctx.author, None, reason)

    view = ConfirmView(confirmed, author_id=ctx.author.id, confirm_label="Delete everything")
    view.message = await ctx.send(embed=prompt, view=view)
