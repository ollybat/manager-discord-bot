"""The SpinBack rules panel: stored rule sections, the public panel, and the edit form.

The published panel is built with Discord's Components v2 layout so the accent bar, the text,
and the section buttons live inside one container instead of a button row sitting under an embed.
"""

from __future__ import annotations

import logging
import re
from typing import Any

import discord

from spinback.brand import emblem
from spinback.brand.identity import (
    BRAND_FOOTER,
    RULES_DEFAULTS,
    RULES_EMBLEM_NAMES,
    RULES_EMOJI_NAMES,
    RULES_FOOTER,
    RULES_INTRO,
    RULES_SECTIONS,
    RULES_TITLE,
    RULES_UPDATES,
    STORE_LINKS,
    WEBSITE_URL,
)
from spinback.brand.theme import SKY
from spinback.core.utils import rules_custom_id, server_emoji, utcnow
from spinback.staff.stats import timestamp_marker
from spinback.ui.embeds import embed

log = logging.getLogger(__name__)

RULES_COLOUR = SKY
SECTION_APP_EMOJIS = {"discord": "spinback_discord"}
"""Rule sections with one of the bot's own emojis (spinback/brand/emblem.py) as their icon."""
MAX_RULE_CHARS = 4000
MIN_RULE_CHARS = 20


def rules_section_meta(section: str) -> tuple[str, str, str, str]:
    """Look up one rule section, falling back to the Discord section."""
    for entry in RULES_SECTIONS:
        if entry[0] == section:
            return entry
    return RULES_SECTIONS[0]


def guild_section_key(section: str) -> str:
    """Normalize a section argument to a known key."""
    return rules_section_meta(section)[0]


def resolved_emojis(service: RulesService, guild: Any = None) -> dict[str, str]:
    """Panel icons: a staff override first, then the server's own emoji, then the built-in fallback."""
    overrides = service.emoji_overrides(getattr(guild, "id", None))
    resolved: dict[str, str] = {}
    for section, _label, fallback, _summary in RULES_SECTIONS:
        resolved[section] = (
            overrides.get(section)
            or server_emoji(guild, RULES_EMOJI_NAMES.get(section, ()))
            or emblem.current(SECTION_APP_EMOJIS.get(section, ""))
            or fallback
        )
    resolved["emblem"] = (
        overrides.get("emblem") or server_emoji(guild, RULES_EMBLEM_NAMES) or emblem.current()
    )
    return resolved


_DECORATED_CHANNEL = re.compile(r"[^\s┃│︱・|]+[┃│︱・|]\S*\w")
"""A channel name as servers decorate them: "🎫┃ticket-support"."""


def link_channels(text: str, guild: Any) -> str:
    """Decorated channel names in the rules as links members can press, for every channel that exists."""
    channels = {channel.name: channel.id for channel in getattr(guild, "text_channels", None) or ()}
    return _DECORATED_CHANNEL.sub(
        lambda found: f"<#{channels[found[0]]}>" if found[0] in channels else found[0], text or ""
    )


def rules_section_embed(
    section: str, body: str, updated_at: str | None = None, emoji: str | None = None
) -> discord.Embed:
    """One set of rules, opened with its own button."""
    _key, label, fallback, _summary = rules_section_meta(section)
    icon = fallback if emoji is None else emoji
    result = embed(f"{RULES_TITLE.rsplit(' ', 1)[0]} • {label} {icon}".strip(), body, RULES_COLOUR)
    footer = f"Press another button for the other rules • {BRAND_FOOTER}"
    if updated_at:
        footer = f"Updated {timestamp_marker(updated_at)} • {footer}"
    result.set_footer(text=footer[:2048])
    return result


def rules_panel_view(service: RulesService, guild: Any = None) -> discord.ui.LayoutView:
    """The published rules panel: one container holding the text and the section buttons."""
    emojis = resolved_emojis(service, guild)
    view = discord.ui.LayoutView(timeout=None)
    children: list[Any] = [
        discord.ui.TextDisplay(f"# {RULES_TITLE}"),
        discord.ui.TextDisplay(RULES_INTRO),
        discord.ui.Separator(),
    ]
    for section, label, _fallback, summary in RULES_SECTIONS:
        heading = f"**{label} {emojis.get(section, '')}**".strip()
        children.append(
            discord.ui.Section(
                discord.ui.TextDisplay(f"{heading}\n{summary}"),
                accessory=_rules_button(service, section, label),
            )
        )
    # The small SpinBack mark sits inside the footer line as an emoji, not as a big picture beside it.
    mark = emojis.get("emblem", "")
    children.append(
        discord.ui.TextDisplay(f"***{mark} {RULES_FOOTER}***" if mark else f"***{RULES_FOOTER}***")
    )
    view.add_item(discord.ui.Container(*children, accent_colour=RULES_COLOUR))
    return view


def _rules_button(service: RulesService, section: str, label: str) -> discord.ui.Button:
    """A section button inside the panel container."""
    button = discord.ui.Button(
        label=label, style=discord.ButtonStyle.secondary, custom_id=rules_custom_id(section)
    )

    async def callback(interaction: discord.Interaction) -> None:
        await _show_rules(service, interaction, section)

    button.callback = callback
    return button


async def _respond(interaction: discord.Interaction, *args, **kwargs) -> None:
    """Answer once, using a follow-up when the handler already deferred."""
    if interaction.response.is_done():
        await interaction.followup.send(*args, **kwargs)
    else:
        await interaction.response.send_message(*args, **kwargs)


async def _delete_previous_panel(database: Any, guild: discord.Guild) -> None:
    """Remove the panel a previous post left behind, so re-posting replaces it instead of duplicating it."""
    config = database.config(guild.id)
    if not config or not config["rules_channel"] or not config["rules_message"]:
        return
    channel = guild.get_channel(int(config["rules_channel"]))
    if channel is None or not hasattr(channel, "fetch_message"):
        return
    try:
        message = await channel.fetch_message(int(config["rules_message"]))
    except (discord.Forbidden, discord.HTTPException, discord.NotFound):
        log.info("Could not find the previous rules panel in guild %s", guild.id, exc_info=True)
        return
    try:
        await message.delete()
    except (discord.Forbidden, discord.HTTPException, discord.NotFound):
        log.info("Could not remove the previous rules panel in guild %s", guild.id, exc_info=True)


async def _show_rules(service: RulesService, interaction: discord.Interaction, section: str) -> None:
    """Open one set of rules privately for the member who pressed its button."""
    if interaction.guild is None:
        return await _respond(interaction, "❌ The rules only open inside the server.", ephemeral=True)
    body, updated_at = service.text_with_meta(interaction.guild.id, section)
    body = link_channels(body, interaction.guild)
    emoji = resolved_emojis(service, interaction.guild).get(section)
    extra: dict[str, Any] = {}
    if section == "store":
        extra["view"] = store_links_view()
    await _respond(
        interaction, embed=rules_section_embed(section, body, updated_at, emoji), ephemeral=True, **extra
    )


def store_links_view(website: str = WEBSITE_URL) -> discord.ui.View:
    """Link buttons under the Store rules: the store itself, the Terms of Service and the Privacy Policy."""
    view = discord.ui.View(timeout=None)
    for label, icon, path in STORE_LINKS:
        view.add_item(discord.ui.Button(label=label, emoji=icon, url=website + path))
    return view


class RulesEditModal(discord.ui.Modal):
    """Replace one section of the server rules."""

    def __init__(self, service: RulesService, section: str):
        _key, label, emoji, _summary = rules_section_meta(section)
        super().__init__(title=f"Edit {label} rules", timeout=900.0)
        self.service = service
        self.section = section
        self.body = discord.ui.TextInput(
            label=f"{label} {emoji} rules".strip(),
            style=discord.TextStyle.paragraph,
            placeholder="Write the rules here — one rule per line reads best.",
            max_length=MAX_RULE_CHARS,
            required=True,
        )
        self.icon = discord.ui.TextInput(
            label=f"{label} icon (optional)",
            placeholder="A server emoji like <:discord:1234567890>. Leave blank to keep the current one.",
            max_length=120,
            required=False,
        )
        self.emblem = discord.ui.TextInput(
            label="Footer logo (optional)",
            placeholder="A server emoji for the panel footer. Leave blank to keep the current one.",
            max_length=120,
            required=False,
        )
        self.add_item(self.body)
        self.add_item(self.icon)
        self.add_item(self.emblem)

    def with_current_text(self, current: str) -> RulesEditModal:
        """Prefill the box with the text staff are about to replace."""
        self.body.default = (current or "")[:MAX_RULE_CHARS]
        return self

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self.service.save(
            interaction,
            self.section,
            str(self.body.value),
            icon=str(self.icon.value or ""),
            emblem=str(self.emblem.value or ""),
        )


class RulesService:
    """Read, edit, and publish the server's rules panel."""

    def __init__(self, database: Any) -> None:
        self.database = database

    def text(self, guild_id: int, section: str) -> str:
        key = guild_section_key(section)
        stored = self.database.rule_text(guild_id, key) if guild_id else None
        return stored or RULES_DEFAULTS.get(key, "")

    def text_with_meta(self, guild_id: int, section: str) -> tuple[str, str | None]:
        key = guild_section_key(section)
        stored = self.database.rule_row(guild_id, key) if guild_id else None
        if stored:
            return str(stored["body"]), str(stored["updated_at"])
        return RULES_DEFAULTS.get(key, ""), None

    def apply_updates(self, guild_id: int) -> list[str]:
        """Switch one server to newly written built-in rules, once each. Returns the sections replaced."""
        replaced = [
            section
            for update, section in RULES_UPDATES
            if self.database.replace_rule_text_once(guild_id, section, update)
        ]
        if replaced:
            log.info(
                "New rules in guild %s: %s (the old text is in the audit log)", guild_id, ", ".join(replaced)
            )
        return replaced

    def emoji_overrides(self, guild_id: int | None) -> dict[str, str]:
        """Stored panel icon overrides for one guild."""
        return self.database.rules_emojis(guild_id) if guild_id else {}

    def panel(self, guild: Any = None) -> discord.ui.LayoutView:
        """A fresh panel view; callbacks stay valid across restarts."""
        return rules_panel_view(self, guild)

    async def post(self, interaction: discord.Interaction, channel: discord.TextChannel) -> None:
        guild = interaction.guild
        if guild is None:
            return await interaction.response.send_message(
                "❌ Post the rules inside a server.", ephemeral=True
            )
        await interaction.response.defer(ephemeral=True)
        await _delete_previous_panel(self.database, guild)
        try:
            message = await channel.send(view=self.panel(guild))
        except discord.Forbidden:
            return await interaction.followup.send(
                f"❌ I cannot post in {channel.mention}. Check View Channel and Send Messages, then try again.",
                ephemeral=True,
            )
        except discord.HTTPException:
            log.exception("Posting the rules panel failed for guild %s", guild.id)
            return await interaction.followup.send(
                "❌ Discord refused that post. Please try again shortly.", ephemeral=True
            )
        self.database.set_rules_panel(guild.id, channel.id, message.id)
        await interaction.followup.send(
            "✅ Rules posted in "
            f"{channel.mention} — the buttons sit inside the panel, on the right of each rule set. "
            "Posting again replaces this panel, and /rules edit changes the text later.",
            ephemeral=True,
        )

    async def refresh_panel(self, guild: discord.Guild) -> bool:
        """Refresh the posted panel after an edit so members always read the current text."""
        config = self.database.config(guild.id)
        if not config or not config["rules_channel"] or not config["rules_message"]:
            return False
        channel = guild.get_channel(int(config["rules_channel"]))
        if channel is None or not hasattr(channel, "fetch_message"):
            return False
        try:
            message = await channel.fetch_message(int(config["rules_message"]))
            # attachments=[] drops the big logo picture older panels carried.
            await message.edit(view=self.panel(guild), attachments=[])
        except (discord.Forbidden, discord.HTTPException, discord.NotFound):
            log.info("Could not refresh the rules panel in guild %s", guild.id, exc_info=True)
            return False
        return True

    async def save(
        self,
        interaction: discord.Interaction,
        section: str,
        body: str,
        icon: str | None = None,
        emblem: str | None = None,
    ) -> None:
        guild = interaction.guild
        if guild is None:
            return await interaction.response.send_message(
                "❌ Edit the rules inside a server.", ephemeral=True
            )
        text = (body or "").strip()
        if len(text) < MIN_RULE_CHARS:
            return await interaction.response.send_message(
                f"❌ That is too short to be a rule set — write at least {MIN_RULE_CHARS} characters.",
                ephemeral=True,
            )
        key = guild_section_key(section)
        _k, label, emoji, _summary = rules_section_meta(key)
        self.database.set_rule_text(
            guild.id, key, text[:MAX_RULE_CHARS], interaction.user.id, utcnow().isoformat()
        )
        icons: dict[str, str] = {}
        if (icon or "").strip():
            icons[key] = str(icon).strip()
        if (emblem or "").strip():
            icons["emblem"] = str(emblem).strip()
        if icons:
            self.database.set_rules_emojis(guild.id, **icons)
        refreshed = await self.refresh_panel(guild)
        note = (
            "The posted rules panel was updated for everyone."
            if refreshed
            else "No rules panel is posted yet — publish it with /rules post."
        )
        changed = " The panel icon was updated too." if icons else ""
        await interaction.response.send_message(
            f"✅ Saved the {label} {emoji} rules.{changed} {note}",
            ephemeral=True,
        )
