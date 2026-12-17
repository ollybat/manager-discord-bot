"""/ai: turn the ticket AI on or off, tell it about the server, and check its setup."""

from __future__ import annotations

import asyncio
import json
import logging

import discord
from discord import app_commands

from spinback.ai import channel_knowledge
from spinback.client import bot
from spinback.commands.access import admin
from spinback.ui.embeds import embed

log = logging.getLogger("spinback-manager")


ai_group = app_commands.Group(name="ai", description="Set up the AI helper that answers players in tickets")
bot.tree.add_command(ai_group)


class AiInfoModal(discord.ui.Modal, title="AI helper: server information"):
    """Staff-written facts the AI helper may use when it answers players."""

    def __init__(self, current: str):
        super().__init__(timeout=900.0)
        self.info = discord.ui.TextInput(
            label="What should the helper know?",
            style=discord.TextStyle.paragraph,
            placeholder="Servers, wipe days, group limits, store link, how to link with the RCE bot",
            default=current[:4000] or None,
            max_length=4000,
            required=False,
        )
        self.add_item(self.info)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        bot.database.set_ai_settings(
            interaction.guild.id, knowledge=str(self.info.value or ""), actor_id=interaction.user.id
        )
        bot.database.audit(interaction.guild.id, None, interaction.user.id, "ai_info_updated")
        await interaction.response.send_message(
            "✅ Saved. The AI helper uses this in every new reply.", ephemeral=True
        )


@ai_group.command(name="setup", description="Turn the AI helper on or off for tickets")
@app_commands.default_permissions(manage_guild=True)
@admin()
@app_commands.guild_only()
@app_commands.describe(
    enabled="On: new tickets get an instant AI reply and players can chat with it until staff claim"
)
async def ai_setup(i: discord.Interaction, enabled: bool):
    bot.database.set_ai_settings(i.guild.id, enabled=enabled, actor_id=i.user.id)
    bot.database.audit(i.guild.id, None, i.user.id, "ai_settings", json.dumps({"enabled": enabled}))
    message = (
        "✅ The AI helper is **on** for tickets."
        if enabled
        else "✅ The AI helper is **off**; tickets work as before."
    )
    if enabled and not bot.assistant.available:
        message += "\n⚠️ It will stay quiet until the host adds a free `GROQ_API_KEY` in Railway Variables."
    await i.response.send_message(message + "\nUse `/ai info` to tell it about your servers.", ephemeral=True)


@ai_group.command(name="info", description="Tell the AI helper about your server")
@app_commands.default_permissions(manage_guild=True)
@admin()
@app_commands.guild_only()
async def ai_info(i: discord.Interaction):
    await i.response.send_modal(AiInfoModal(str(bot.database.ai_settings(i.guild.id)["knowledge"])))


async def _rce_rules_line(guild: discord.Guild) -> str:
    if not bot.rce.configured:
        return "➖ off (needs the RCE bot link)"
    try:
        text = await asyncio.wait_for(asyncio.shield(bot.rce.ensure_rules(guild.id)), timeout=1.5)
    except TimeoutError:
        return "reading them now, run /ai status again in a moment"
    if not text:
        return "⚠️ none yet (update the RCE bot, or check RCE_API_URL)"
    sets = text.count("Rule set: ")
    terms = " + website terms" if "Website terms" in text else ""
    return f"✅ {sets} rule set{'s' if sets != 1 else ''}{terms}"


async def _channels_line(guild: discord.Guild) -> str:
    enabled, _chosen = channel_knowledge.configured()
    if not enabled:
        return "off (AI_KNOWLEDGE_CHANNELS is off)"
    try:
        # Discord needs an answer within 3 seconds; a slow first read just finishes in the background.
        await asyncio.wait_for(asyncio.shield(bot.assistant.channels.ensure(guild)), timeout=1.5)
    except TimeoutError:
        return "reading them now, run /ai status again in a moment"
    except Exception:
        log.exception("Could not read the info channels for /ai status")
    names, stamp = bot.assistant.channels.status(guild.id)
    if not names:
        return (
            "none found. Name read-only channels like #rules, #announcements or #wipe-info, "
            "or list them in AI_KNOWLEDGE_CHANNELS"
        )
    when = f" (read <t:{int(stamp)}:R>)" if stamp else ""
    return ", ".join(f"#{name}" for name in names) + when


def _mock_timeout_line(guild: discord.Guild) -> str:
    minutes = bot.assistant.mock_timeout_minutes
    if minutes <= 0:
        return "mocking the AI: no timeout (AI_MOCK_TIMEOUT_MINUTES is 0)"
    line = f"mocking the AI in a ticket: {minutes} min timeout"
    if not guild.me.guild_permissions.moderate_members:
        line += " ⚠️ give the bot **Timeout Members** so this works"
    return line


@ai_group.command(name="status", description="Check the AI helper's setup")
@app_commands.default_permissions(manage_guild=True)
@admin()
@app_commands.guild_only()
async def ai_status(i: discord.Interaction):
    current = bot.database.ai_settings(i.guild.id)
    lines = [
        f"**API key:** {'✅ set' if bot.assistant.available else '❌ missing — add a free GROQ_API_KEY (console.groq.com) in Railway'}",
        f"**This server:** {'✅ on' if current['enabled'] else '⏸️ off'}",
        f"**RCE bot link:** {'✅ set — the helper knows linked gamer tags and clans' if bot.rce.configured else '➖ off (set RCE_API_URL and RCE_API_KEY)'}",
        f"**AI service:** {bot.assistant.settings.provider_info.name}"
        + (" (free)" if bot.assistant.settings.provider_info.free else "")
        + f" · `{bot.assistant.model}`",
        f"**Replies per ticket:** up to {bot.assistant.settings.max_replies} before staff take over",
        f"**Server info:** {len(str(current['knowledge']))} characters saved (edit with `/ai info`)",
        f"**Topic:** Rust only · {_mock_timeout_line(i.guild)}",
        f"**Reads your channels:** {await _channels_line(i.guild)}",
        f"**Rules from the RCE bot:** {await _rce_rules_line(i.guild)}",
    ]
    if bot.assistant.problem:
        when = f" (<t:{int(bot.assistant.problem_at)}:R>)" if bot.assistant.problem_at else ""
        lines.append(f"\n⚠️ **Last problem{when}:** {bot.assistant.problem}")
    elif bot.assistant.available:
        lines.append("\n✅ **Working:** no problems since the bot started.")
    await i.response.send_message(embed=embed("🤖 AI helper", "\n".join(lines)), ephemeral=True)
