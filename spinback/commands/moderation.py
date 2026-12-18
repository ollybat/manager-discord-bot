"""Moderation: /kick, /ban, /warn, /timeout, /unban, /untimeout, /purge, /modlog, /report and /anti-links."""

from __future__ import annotations

import json
import logging
import time

import discord
from discord import app_commands

from spinback.brand.theme import DANGER
from spinback.client import bot
from spinback.commands.access import admin, staff
from spinback.core.utils import (
    anti_link_config_updates,
    anti_link_list_updates,
    is_http_url,
    safe_json_list,
)
from spinback.staff.stats import moderation_history_lines
from spinback.ui.embeds import embed

log = logging.getLogger("spinback-manager")


@bot.tree.command(name="anti-links", description="Block outside links and invites")
@app_commands.default_permissions(manage_guild=True)
@app_commands.guild_only()
@admin()
@app_commands.describe(
    enabled="Enable or disable protection; omit to keep the current value",
    action="Action to take; omit to keep the current value",
    log_channel="Optional moderation log channel; omit to keep the current value",
    clear_log_channel="Clear the configured moderation log channel",
    allow_site="A website members may post, like youtube.com (its subdomains too)",
    block_site="Take a website off the allowed list",
    bypass_role="A role that may post any link; pick it again to take it off",
    repeat_timeout="Minutes to time out anyone who posts 3 links in 10 minutes (0 turns it off)",
)
@app_commands.choices(
    action=[
        app_commands.Choice(name="Delete", value="delete"),
        app_commands.Choice(name="Delete and warn", value="delete_warn"),
        app_commands.Choice(name="Delete and log", value="delete_log"),
    ]
)
async def anti_links(
    i: discord.Interaction,
    enabled: bool | None = None,
    action: app_commands.Choice[str] | None = None,
    log_channel: discord.TextChannel | None = None,
    clear_log_channel: bool = False,
    allow_site: app_commands.Range[str, 1, 100] | None = None,
    block_site: app_commands.Range[str, 1, 100] | None = None,
    bypass_role: discord.Role | None = None,
    repeat_timeout: app_commands.Range[int, 0, 1440] | None = None,
):
    await i.response.defer(ephemeral=True)
    if not i.guild:
        return await i.followup.send("❌ Use this command inside a server.", ephemeral=True)
    try:
        updates = anti_link_config_updates(
            enabled,
            action.value if action else None,
            log_channel.id if log_channel else None,
            clear_log_channel=clear_log_channel,
            timeout_minutes=repeat_timeout,
        )
        list_updates, notes = anti_link_list_updates(
            bot.database.config(i.guild.id),
            allow_domain=allow_site,
            unallow_domain=block_site,
            bypass_role_id=bypass_role.id if bypass_role else None,
        )
    except ValueError as error:
        return await i.followup.send(f"❌ {error}", ephemeral=True)
    updates.update(list_updates)
    if updates:
        bot.database.upsert_config(i.guild.id, **updates)
    config = bot.database.config(i.guild.id)
    sites = safe_json_list(config["anti_links_whitelist_domains"] if config else "[]", str)
    roles = safe_json_list(config["anti_links_bypass_roles"] if config else "[]", int)
    me = i.guild.me
    can_delete = bool(me and me.guild_permissions.manage_messages)
    timeout_minutes = int(config["anti_links_timeout_minutes"] or 0) if config else 0
    can_timeout = bool(me and me.guild_permissions.moderate_members)
    active = bool(config and config["anti_links_enabled"])
    mode = config["anti_links_action"] if config else "delete_warn"
    channel_id = config["anti_links_log_channel"] if config else None
    log_text = f"<#{channel_id}>" if channel_id else "not configured"
    await i.followup.send(
        embed=embed(
            "🛡️ Anti-links settings",
            f"Protection: {'enabled' if active else 'disabled'}\nAction: {mode}\nLog channel: {log_text}"
            + f"\nAllowed sites: {', '.join(f'`{d}`' for d in sites) or 'none'}"
            + f"\nRoles that can post links: {' '.join(f'<@&{r}>' for r in roles) or 'staff only'}"
            + f"\nRepeat timeout: {f'{timeout_minutes} min after 3 links in 10 min' if timeout_minutes else 'off'}"
            + ("\n" + "".join(f"\n• {note}" for note in notes) if notes else "")
            + (
                ""
                if can_delete
                else "\n\n⚠️ I don't have **Manage Messages**, so I can't delete links. Give my role that permission."
            )
            + (
                "\n⚠️ I don't have **Moderate Members**, so the repeat timeout can't work. Give my role that permission."
                if timeout_minutes and not can_timeout
                else ""
            )
            + (
                "\n\n✅ Supplied settings were saved; omitted settings were left unchanged."
                if updates
                else "\n\nNo changes requested; showing current settings."
            )
            + "\n\n-# Staff are never checked: the owner, admins and anyone with Manage Messages can post links,"
            " so test it with a normal member account. The bot needs Manage Messages to delete links.",
        ),
        ephemeral=True,
    )


@bot.tree.command(name="report", description="Report a member to staff privately")
@app_commands.guild_only()
@app_commands.checks.cooldown(3, 60.0, key=lambda i: (i.guild_id, i.user.id))
@app_commands.describe(
    member="Member being reported",
    reason="What happened?",
    proof_link="Optional link to supporting evidence",
    proof_file="Optional screenshot or evidence file",
)
async def report_member(
    i: discord.Interaction,
    member: discord.Member,
    reason: str | None = None,
    proof_link: str | None = None,
    proof_file: discord.Attachment | None = None,
):
    guild = i.guild
    if not guild:
        return await i.response.send_message(
            "❌ Use /report inside the server where the incident happened.", ephemeral=True
        )
    config = bot.database.config(guild.id)
    report_channel = (
        guild.get_channel(config["report_channel"]) if config and config["report_channel"] else None
    )
    if not isinstance(report_channel, discord.TextChannel):
        return await i.response.send_message(
            "⚠️ Reports are not configured yet. Ask a server owner to choose a report channel in /dashboard.",
            ephemeral=True,
        )
    if report_channel.permissions_for(guild.default_role).view_channel:
        return await i.response.send_message(
            "⚠️ The configured report channel is visible to @everyone. Ask an admin to restrict it to trusted staff before submitting reports.",
            ephemeral=True,
        )
    link = (proof_link or "").strip()
    if link:
        if len(link) > 1000 or not is_http_url(link):
            return await i.response.send_message(
                "❌ Proof link must be a valid http(s) URL under 1000 characters.", ephemeral=True
            )
    if proof_file and proof_file.size > 8_000_000:
        return await i.response.send_message("❌ Evidence files must be 8 MB or smaller.", ephemeral=True)
    await i.response.defer(ephemeral=True)
    e = embed("🚩 Member report", "A server member submitted a report for staff review.", DANGER)
    e.add_field(name="Reported member", value=f"{member.mention} (`{member.id}`)", inline=True)
    e.add_field(name="Submitted by", value=f"{i.user.mention} (`{i.user.id}`)", inline=True)
    clean_reason = (reason or "").strip() or "No reason provided"
    e.add_field(name="Reason", value=discord.utils.escape_markdown(clean_reason)[:1000], inline=False)
    if link:
        e.add_field(name="Proof link", value=link, inline=False)
    if proof_file:
        e.add_field(
            name="Uploaded evidence",
            value=f"{discord.utils.escape_markdown(proof_file.filename)} ({proof_file.size:,} bytes)",
            inline=False,
        )
    e.set_footer(text=f"{guild.name} • Report submitted privately")
    try:
        upload = await proof_file.to_file() if proof_file else None
        await report_channel.send(embed=e, file=upload, allowed_mentions=discord.AllowedMentions.none())
    except discord.DiscordException as error:
        log.exception("Could not deliver a member report in guild %s: %s", guild.id, error)
        return await i.followup.send(
            "❌ I could not deliver this report. Please contact a moderator directly.", ephemeral=True
        )
    metadata = json.dumps(
        {
            "target_id": member.id,
            "reason": (reason or "").strip()[:1000],
            "proof_link": link or None,
            "proof_filename": proof_file.filename if proof_file else None,
            "channel_id": report_channel.id,
        }
    )
    try:
        bot.database.audit(guild.id, None, i.user.id, "report_submitted", metadata)
    except Exception:
        log.exception("Report was delivered but its audit row could not be recorded (guild %s)", guild.id)
    await i.followup.send(
        "✅ Your report was sent privately to the server's report channel. Thank you.", ephemeral=True
    )


@bot.tree.command(name="modlog", description="Show a member's moderation history")
@app_commands.default_permissions(manage_messages=True)
@staff()
@app_commands.guild_only()
@app_commands.describe(member="Member whose recorded kick, ban, warn, and timeout history you want")
@app_commands.checks.cooldown(5, 60.0, key=lambda i: (i.guild_id, i.user.id))
async def modlog(i: discord.Interaction, member: discord.Member):
    """Summarise the moderation actions recorded against one member."""
    rows = bot.database.member_history(i.guild.id, member.id)
    result = embed(
        "🧾 Moderation history",
        f"Recorded actions against {member.mention}, newest first.",
    )
    result.add_field(
        name=f"Records ({len(rows)})",
        value="\n".join(moderation_history_lines(rows)) or "Nothing recorded for this member.",
        inline=False,
    )
    result.set_footer(
        text="Kick, ban, warn, and timeout records only; warnings are recorded, not applied automatically."
    )
    await i.response.send_message(embed=result, ephemeral=True)


@bot.tree.command(name="kick", description="Kick a member, with a reason")
@app_commands.default_permissions(manage_messages=True)
@staff()
@app_commands.describe(member="Member to kick", reason="Why the member is being kicked")
async def moderation_kick(i: discord.Interaction, member: discord.Member, reason: str = "No reason provided"):
    if member.id == i.user.id or member.id == i.guild.owner_id:
        return await i.response.send_message(
            "❌ You cannot kick yourself or the server owner.", ephemeral=True
        )
    if member.top_role >= i.user.top_role and i.user.id != i.guild.owner_id:
        return await i.response.send_message(
            "❌ That member has an equal or higher role than you.", ephemeral=True
        )
    if not i.guild.me or member.top_role >= i.guild.me.top_role:
        return await i.response.send_message("❌ My bot role must be above that member.", ephemeral=True)
    await i.response.defer(ephemeral=True)
    try:
        await member.kick(reason=f"{reason} • Moderator: {i.user}")
    except discord.Forbidden:
        return await i.followup.send(
            "❌ Discord denied the kick. Check Kick Members permission and role hierarchy.", ephemeral=True
        )
    bot.database.audit(
        i.guild.id,
        None,
        i.user.id,
        "kick",
        f"member={member.id}; {discord.utils.escape_markdown(reason)[:450]}",
    )
    await i.followup.send(
        embed=embed(
            "💙 Member kicked",
            f"✅ {member.mention} was removed from the server.\n\n**Reason:** {discord.utils.escape_markdown(reason)[:500]}",
        ),
        ephemeral=True,
    )


@bot.tree.command(name="ban", description="Ban a member, with a reason")
@app_commands.default_permissions(manage_messages=True)
@staff()
@app_commands.describe(member="Member to ban", reason="Why the member is being banned")
async def moderation_ban(i: discord.Interaction, member: discord.Member, reason: str = "No reason provided"):
    if member.id == i.user.id or member.id == i.guild.owner_id:
        return await i.response.send_message(
            "❌ You cannot ban yourself or the server owner.", ephemeral=True
        )
    if member.top_role >= i.user.top_role and i.user.id != i.guild.owner_id:
        return await i.response.send_message(
            "❌ That member has an equal or higher role than you.", ephemeral=True
        )
    if not i.guild.me or member.top_role >= i.guild.me.top_role:
        return await i.response.send_message("❌ My bot role must be above that member.", ephemeral=True)
    await i.response.defer(ephemeral=True)
    try:
        await member.ban(reason=f"{reason} • Moderator: {i.user}", delete_message_seconds=0)
    except discord.Forbidden:
        return await i.followup.send(
            "❌ Discord denied the ban. Check Ban Members permission and role hierarchy.", ephemeral=True
        )
    bot.database.audit(
        i.guild.id,
        None,
        i.user.id,
        "ban",
        f"member={member.id}; {discord.utils.escape_markdown(reason)[:450]}",
    )
    await i.followup.send(
        embed=embed(
            "💙 Member banned",
            f"🔨 {member.mention} was banned from the server.\n\n**Reason:** {discord.utils.escape_markdown(reason)[:500]}",
        ),
        ephemeral=True,
    )


@bot.tree.command(name="warn", description="Warn a member")
@app_commands.default_permissions(manage_messages=True)
@staff()
@app_commands.describe(
    member="Member receiving the warning", reason="What rule or behavior the warning concerns"
)
async def moderation_warn(i: discord.Interaction, member: discord.Member, reason: str):
    if member.id == i.user.id or member.id == i.guild.owner_id:
        return await i.response.send_message(
            "❌ You cannot warn yourself or the server owner.", ephemeral=True
        )
    bot.database.audit(
        i.guild.id,
        None,
        i.user.id,
        "warn",
        f"member={member.id}; {discord.utils.escape_markdown(reason)[:450]}",
    )
    await i.response.send_message(
        embed=embed(
            "💙 Warning recorded",
            f"⚠️ A warning was recorded for {member.mention}.\n\n**Reason:** {discord.utils.escape_markdown(reason)[:500]}",
        ),
        ephemeral=True,
    )


@bot.tree.command(name="timeout", description="Time a member out (1 minute to 28 days)")
@app_commands.default_permissions(manage_messages=True)
@staff()
@app_commands.describe(
    member="Member to timeout",
    minutes="Duration in minutes (1–40320)",
    reason="Why the timeout is being applied",
)
async def moderation_timeout(
    i: discord.Interaction,
    member: discord.Member,
    minutes: app_commands.Range[int, 1, 40320],
    reason: str = "No reason provided",
):
    if member.id == i.user.id or member.id == i.guild.owner_id:
        return await i.response.send_message(
            "❌ You cannot timeout yourself or the server owner.", ephemeral=True
        )
    if member.top_role >= i.user.top_role and i.user.id != i.guild.owner_id:
        return await i.response.send_message(
            "❌ That member has an equal or higher role than you.", ephemeral=True
        )
    if not i.guild.me or member.top_role >= i.guild.me.top_role:
        return await i.response.send_message("❌ My bot role must be above that member.", ephemeral=True)
    await i.response.defer(ephemeral=True)
    try:
        await member.timeout(
            discord.utils.utcnow() + __import__("datetime").timedelta(minutes=minutes),
            reason=f"{reason} • Moderator: {i.user}",
        )
    except discord.Forbidden:
        return await i.followup.send(
            "❌ Discord denied the timeout. Check Moderate Members permission and role hierarchy.",
            ephemeral=True,
        )
    bot.database.audit(
        i.guild.id,
        None,
        i.user.id,
        "timeout",
        f"member={member.id}; minutes={minutes}; {discord.utils.escape_markdown(reason)[:400]}",
    )
    await i.followup.send(
        embed=embed(
            "💙 Member timed out",
            f"⏳ {member.mention} was timed out for **{minutes} minute(s)**.\n\n**Reason:** {discord.utils.escape_markdown(reason)[:500]}",
        ),
        ephemeral=True,
    )


@bot.tree.command(name="unban", description="Unban a member")
@app_commands.default_permissions(manage_messages=True)
@staff()
@app_commands.guild_only()
@app_commands.describe(
    user_id="Start typing to pick a banned member, or paste their numeric user ID",
    reason="Why the ban is being lifted",
)
async def moderation_unban(i: discord.Interaction, user_id: str, reason: str = "No reason provided"):
    if not i.guild:
        return await i.response.send_message("❌ Unbans only work inside a server.", ephemeral=True)
    try:
        target_id = int(str(user_id).strip())
    except (TypeError, ValueError):
        return await i.response.send_message(
            "❌ Pick a banned member from the list, or paste their numeric user ID.", ephemeral=True
        )
    await i.response.defer(ephemeral=True)
    try:
        entry = await i.guild.fetch_ban(discord.Object(id=target_id))
    except discord.NotFound:
        return await i.followup.send("ℹ️ That user is not banned in this server.", ephemeral=True)
    except discord.Forbidden:
        return await i.followup.send(
            "❌ I cannot read the ban list. Check the Ban Members permission.", ephemeral=True
        )
    try:
        await i.guild.unban(entry.user, reason=f"{reason} • Moderator: {i.user}")
    except discord.Forbidden:
        return await i.followup.send(
            "❌ Discord denied the unban. Check the Ban Members permission and try again.", ephemeral=True
        )
    bot.database.audit(
        i.guild.id,
        None,
        i.user.id,
        "unban",
        f"member={target_id}; {discord.utils.escape_markdown(reason)[:450]}",
    )
    await i.followup.send(
        embed=embed(
            "💙 Ban lifted",
            f"♻️ {entry.user} can join the server again.\n\n**Reason:** {discord.utils.escape_markdown(reason)[:500]}",
        ),
        ephemeral=True,
    )


@moderation_unban.autocomplete("user_id")
async def moderation_unban_autocomplete(i: discord.Interaction, current: str):
    """Offer this server's current bans so nobody has to hunt for a raw user ID."""
    if not i.guild:
        return []
    needle = (current or "").strip().lower()
    choices: list[app_commands.Choice[str]] = []
    try:
        async for entry in i.guild.bans(limit=100):
            user = entry.user
            label = f"{user} • {user.id}"
            if needle and needle not in label.lower() and needle not in str(user.id):
                continue
            choices.append(app_commands.Choice(name=label[:100], value=str(user.id)))
            if len(choices) >= 25:
                break
    except discord.HTTPException:
        log.warning("Could not read the ban list to autocomplete an unban")
        return []
    return choices


@bot.tree.command(name="untimeout", description="End a member's timeout early")
@app_commands.default_permissions(manage_messages=True)
@staff()
@app_commands.guild_only()
@app_commands.describe(member="Member whose timeout should end now", reason="Why the timeout is being lifted")
async def moderation_untimeout(
    i: discord.Interaction, member: discord.Member, reason: str = "No reason provided"
):
    if not i.guild:
        return await i.response.send_message("❌ Timeouts only work inside a server.", ephemeral=True)
    if member.id == i.user.id or member.id == i.guild.owner_id:
        return await i.response.send_message(
            "❌ You cannot change your own timeout or the server owner's.", ephemeral=True
        )
    if not i.guild.me or member.top_role >= i.guild.me.top_role:
        return await i.response.send_message("❌ My bot role must be above that member.", ephemeral=True)
    if member.timed_out_until is None:
        return await i.response.send_message("ℹ️ That member is not timed out right now.", ephemeral=True)
    await i.response.defer(ephemeral=True)
    try:
        await member.timeout(None, reason=f"{reason} • Moderator: {i.user}")
    except discord.Forbidden:
        return await i.followup.send(
            "❌ Discord denied the change. Check the Moderate Members permission and role hierarchy.",
            ephemeral=True,
        )
    bot.database.audit(
        i.guild.id,
        None,
        i.user.id,
        "untimeout",
        f"member={member.id}; {discord.utils.escape_markdown(reason)[:450]}",
    )
    await i.followup.send(
        embed=embed(
            "💙 Timeout lifted",
            f"🔓 {member.mention} can talk again.\n\n**Reason:** {discord.utils.escape_markdown(reason)[:500]}",
        ),
        ephemeral=True,
    )


@bot.tree.command(name="purge", description="Delete recent messages, or empty the channel")
@app_commands.default_permissions(manage_messages=True)
@app_commands.guild_only()
@app_commands.checks.has_permissions(manage_messages=True)
@app_commands.checks.cooldown(3, 60.0, key=lambda i: (i.guild_id, i.user.id))
@app_commands.describe(
    count="How many recent messages to delete (1–100); ignored when everything is True",
    everything="Set to True to empty the channel instead of using count",
    reason="Why the messages are being removed",
)
async def moderation_purge(
    i: discord.Interaction,
    count: app_commands.Range[int, 1, 100],
    everything: bool = False,
    reason: str = "No reason provided",
):
    if not isinstance(i.channel, discord.TextChannel):
        return await i.response.send_message("❌ Purge needs a normal text channel.", ephemeral=True)
    await i.response.defer(ephemeral=True)

    async def reply(embed=None, **kwargs):
        await i.followup.send(embed=embed, ephemeral=True, **kwargs)

    await _report_clear(reply, i.channel, i.user, None if everything else int(count), reason)


_CLEAR_BATCH = 100
_CLEAR_SECONDS = 20.0


async def _clear_channel(
    channel, *, count: int | None, reason: str, seconds: float = _CLEAR_SECONDS
) -> tuple[int, bool]:
    """Delete messages in batches. Returns (deleted, stopped_early).

    A count of None empties the channel, stopping when Discord returns a short batch,
    when the time budget runs out, or on the first refusal so the caller can report it.
    """
    deleted = 0
    deadline = time.monotonic() + seconds
    while True:
        want = _CLEAR_BATCH if count is None else min(_CLEAR_BATCH, count - deleted)
        if want <= 0:
            return deleted, False
        batch = await channel.purge(limit=want, reason=reason)
        if not batch:
            return deleted, False
        deleted += len(batch)
        if len(batch) < want:
            return deleted, False
        if time.monotonic() >= deadline:
            return deleted, True


async def _report_clear(respond, channel, actor, count: int | None, reason: str) -> None:
    """Run a clear and reply with exactly what happened."""
    try:
        deleted, stopped = await _clear_channel(channel, count=count, reason=f"{reason} • Moderator: {actor}")
    except discord.Forbidden:
        return await respond("❌ I need the Manage Messages permission in this channel to delete anything.")
    except discord.HTTPException:
        log.exception("Bulk delete failed in channel %s", channel.id)
        return await respond(
            "❌ Discord rejected that delete. Try again in a moment, or clear a smaller number."
        )
    bot.database.audit(
        channel.guild.id,
        channel.id,
        actor.id,
        "purge",
        f"channel={channel.id}; deleted={deleted}; {'everything' if count is None else f'limit={count}'}; {discord.utils.escape_markdown(reason)[:360]}",
    )
    if count is None:
        summary = (
            f"Deleted **{deleted}** message(s) in {channel.mention} — the channel is clear."
            if not stopped
            else (
                f"Deleted **{deleted}** message(s) in {channel.mention} and stopped after {int(_CLEAR_SECONDS)} seconds "
                "to stay responsive. Run the command again to continue."
            )
        )
    else:
        summary = f"Deleted **{deleted}** message(s) in {channel.mention}."
    result = embed("🧹 Messages removed", summary)
    result.set_footer(
        text="Messages older than 14 days cannot be bulk-deleted, so those are removed one at a time."
    )
    await respond(embed=result)
