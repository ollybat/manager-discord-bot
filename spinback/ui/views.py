"""Persistent buttons and menus: the /dashboard shell, verification and confirmations."""

from __future__ import annotations

import logging
import time

import discord

from spinback.brand.identity import BRAND_SHORT
from spinback.brand.theme import BLUE
from spinback.ui.embeds import embed

log = logging.getLogger(__name__)


class DashboardSelect(discord.ui.Select):
    OPTIONS = [
        ("ticket", "Support tickets", "Set the support panel, ticket channels, and reminders", "🎫"),
        ("staff", "Extra ticket access", "Let extra roles view tickets; staff ping roles stay the same", "🛡️"),
        ("permission", "Staff roles", "Set Owner, Co-owner, Head Admin, Admin, and Moderator", "🔐"),
        ("verification", "Verification", "Choose the panel channel and verified role", "✅"),
        ("welcome", "Welcome messages", "Choose the five community message channels", "👋"),
        ("moderation", "Moderation commands", "Learn about moderation and link protection", "🧰"),
        ("server", "Server overview", "See member, role, and channel counts", "🌐"),
        (
            "announcement",
            "Wipe announcements",
            "Choose the channel and enable or disable announcements",
            "📣",
        ),
        ("status", "Bot health", "See latency, uptime, and connected servers", "💙"),
        ("reports", "Member reports", "Choose a private staff report destination", "🚩"),
    ]

    def __init__(self, view: DashboardView):
        self.dashboard = view
        super().__init__(
            placeholder="Choose an area to view or set up…",
            options=[
                discord.SelectOption(label=label, value=value, description=description, emoji=emoji)
                for value, label, description, emoji in self.OPTIONS
            ],
            custom_id="spinback:dashboard:module",
            row=0,
        )

    async def callback(self, interaction: discord.Interaction):
        self.dashboard.selected_module = self.values[0]
        self.dashboard._sync_configure_button()
        await self.dashboard.show_module(interaction, self.values[0])


class DashboardView(discord.ui.View):
    """Private, owner-level configuration dashboard; never grants moderator access."""

    MODULE_LABELS = {
        "ticket": "Support tickets",
        "staff": "Extra ticket access",
        "permission": "Staff roles",
        "verification": "Verification",
        "welcome": "Welcome messages",
        "moderation": "Moderation commands",
        "server": "Server overview",
        "announcement": "Wipe announcements",
        "status": "Bot health",
        "reports": "Member reports",
    }
    NEXT_ACTIONS = {
        "ticket": "Choose **Set up section** to select the panel, logs, category, and reminder time. Save before publishing.",
        "staff": "Optional: add roles that may view tickets. Your configured staff roles still receive ticket pings.",
        "permission": "As the server owner, choose five different roles. This unlocks the dashboard for Owner and Co-owner roles.",
        "verification": "Choose a panel channel and manageable role, then save or publish.",
        "welcome": "Choose five text channels for welcome and community messages, then save.",
        "moderation": "The moderation commands are ready. Use `/help` to see who can run each one.",
        "server": "This section is view-only. Server details update when you reopen it.",
        "announcement": "Choose the wipe announcement channel and enable/disable its posting switch.",
        "status": "This section is view-only. Reopen it to refresh latency and uptime.",
        "reports": "Choose a private staff-only text channel. Members can then use `/report`.",
    }
    CONFIG_WIZARDS = {
        "ticket": "TicketSetupWizardView",
        "staff": "ExtraTicketAccessWizardView",
        "permission": "PermissionRolesStepOneView",
        "verification": "VerificationWizardView",
        "welcome": "WelcomeStepOneView",
        "announcement": "AnnouncementSettingsWizardView",
        "reports": "ReportChannelWizardView",
    }

    def __init__(self, database, bot_owner_id: int | None):
        super().__init__(timeout=600)
        self.database = database
        self.bot_owner_id = bot_owner_id
        self.selected_module = None
        self.viewer_id = None
        self.guild_owner_id = None
        self.add_item(DashboardSelect(self))
        self._sync_configure_button()

    def _sync_configure_button(self):
        enabled = self.selected_module in self.CONFIG_WIZARDS
        label = "Set up section" if enabled else "View only" if self.selected_module else "Choose an area"
        if (
            self.selected_module == "permission"
            and self.viewer_id is not None
            and self.guild_owner_id is not None
            and self.viewer_id != self.guild_owner_id
        ):
            enabled = False
            label = "Server owner only"
        for item in self.children:
            if isinstance(item, discord.ui.Button) and item.custom_id == "spinback:dashboard:configure":
                item.label = label
                item.disabled = not enabled

    def authorized(self, interaction: discord.Interaction) -> bool:
        guild = interaction.guild
        member = interaction.user
        if not guild or not isinstance(member, discord.Member):
            return False
        # Always let the server owner enter to perform first-time setup.
        if member.id == guild.owner_id:
            return True
        config = self.database.config(guild.id)
        if not config or not config["owner_role"] or not config["co_owner_role"]:
            return False
        allowed = {int(config["owner_role"]), int(config["co_owner_role"])}
        return any(role.id in allowed for role in member.roles)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if not self.authorized(interaction):
            await interaction.response.send_message(
                "🔒 This dashboard is restricted to the server owner and configured Owner/Co-owner roles.",
                ephemeral=True,
            )
            return False
        self.viewer_id = interaction.user.id
        self.guild_owner_id = interaction.guild.owner_id
        return True

    def dashboard_embed(self, guild: discord.Guild) -> discord.Embed:
        config = self.database.config(guild.id)
        roles_ready = bool(config and config["owner_role"] and config["co_owner_role"])
        intro = "🧭 Choose an area from the dropdown. Review the next step, then press **Set up section**. Changes apply only when you press Save or Publish."
        if not roles_ready:
            intro += "\n\n✨ First time here? Select **Staff roles** first. The server owner can always open this dashboard to finish setup."
        e = embed(f"🎛️ Easy Setup — {guild.name}", intro, BLUE)
        access = (
            "Server owner can always enter; configured Owner/Co-owner roles can also enter."
            if roles_ready
            else "Server owner access • first-time setup is ready."
        )
        configuration = (
            "✅ Owner and Co-owner roles configured" if roles_ready else "🆕 Start with Staff roles"
        )
        e.add_field(name="🔐 Who can use this?", value=access, inline=True)
        e.add_field(name="⚙️ Setup", value=configuration, inline=True)
        e.add_field(name="📡 Visibility", value="Private to you", inline=True)
        statuses = self.module_statuses(guild)
        counts = {"🟢 Active": 0, "🟡 Partial": 0, "🔴 Disabled / Not Setup": 0}
        for _, state in statuses:
            counts[state] = counts.get(state, 0) + 1
        e.add_field(
            name="📊 Overview",
            value=f"🟢 Ready: **{counts['🟢 Active']}** • 🟡 Needs attention: **{counts['🟡 Partial']}** • ⚪ Not set up: **{counts['🔴 Disabled / Not Setup']}**",
            inline=False,
        )
        e.add_field(
            name="🧩 Sections",
            value="\n".join(f"{state} **{label}**" for label, state in statuses),
            inline=False,
        )
        if guild.icon:
            e.set_thumbnail(url=guild.icon.url)
        e.set_footer(text="Select a section • Save or Publish to apply changes")
        return e

    def module_statuses(self, guild: discord.Guild):
        """Return all ten modules using persisted configuration and live runtime state."""
        config = self.database.config(guild.id)

        def state(required=(), partial=()):
            if not config:
                return "🔴 Disabled / Not Setup"
            present = sum(config[key] not in (None, "", 0) for key in required)
            if required and present == len(required):
                return "🟢 Active"
            if present or any(config[key] not in (None, "", 0) for key in partial):
                return "🟡 Partial"
            return "🔴 Disabled / Not Setup"

        return [
            ("Support tickets", state(("panel_channel", "logs_channel", "ticket_category", "panel_message"))),
            ("Extra ticket access", state(("staff_role_1",), tuple(f"staff_role_{n}" for n in range(2, 11)))),
            (
                "Staff roles",
                state(("owner_role", "co_owner_role"), ("moderator_role", "admin_role", "head_admin_role")),
            ),
            ("Verification", state(("verify_panel_channel", "verify_role", "verify_panel_message"))),
            (
                "Welcome messages",
                state(
                    (
                        "welcome_channel",
                        "link_channel",
                        "bot_commands_channel",
                        "shop_channel",
                        "verify_channel",
                    )
                ),
            ),
            ("Moderation commands", "🟢 Active" if config else "🔴 Disabled / Not Setup"),
            ("Server overview", "🟢 Active"),
            ("Wipe announcements", state(("wipe_announce_enabled", "wipe_channel"))),
            ("Bot health", "🟢 Active" if guild.me else "🟡 Partial"),
            ("Member reports", state(("report_channel",))),
        ]

    async def show_module(self, interaction: discord.Interaction, module: str):
        guild = interaction.guild
        if not guild:
            return await interaction.response.send_message(
                "❌ This dashboard only works inside a server.", ephemeral=True
            )
        config = self.database.config(guild.id)
        labels = self.MODULE_LABELS
        status = dict(self.module_statuses(guild)).get(labels.get(module, module.title()), "🟡 Partial")
        if module == "server":
            value = f"**Owner:** <@{guild.owner_id}>\n**Members:** `{guild.member_count or 0:,}`\n**Channels:** `{len(guild.channels)}`\n**Roles:** `{max(0, len(guild.roles) - 1)}`"
        elif module == "status":
            latency = (
                f"{round(interaction.client.latency * 1000)} ms"
                if interaction.client.latency >= 0
                else "Unavailable"
            )
            uptime = max(0, int(time.time() - getattr(interaction.client, "started_at", time.time())))
            days, remainder = divmod(uptime, 86400)
            hours, remainder = divmod(remainder, 3600)
            minutes, seconds = divmod(remainder, 60)
            parts = (
                ([f"{days}d"] if days else [])
                + ([f"{hours}h"] if hours else [])
                + ([f"{minutes}m"] if minutes else [])
                + [f"{seconds}s"]
            )
            value = f"**Gateway:** `{latency}`\n**Guilds:** `{len(interaction.client.guilds)}`\n**Uptime:** `{' '.join(parts)}`"
        else:
            fields = {
                "ticket": (
                    ("Panel", "panel_channel"),
                    ("Logs", "logs_channel"),
                    ("Category", "ticket_category"),
                    ("Inactivity hours", "inactivity_hours"),
                ),
                "staff": (("Extra ticket access role", "staff_role_1"),),
                "permission": (
                    ("Owner role", "owner_role"),
                    ("Co-owner role", "co_owner_role"),
                    ("Moderator/Admin roles", "moderator_role"),
                ),
                "verification": (
                    ("Panel channel", "verify_panel_channel"),
                    ("Verification role", "verify_role"),
                ),
                "welcome": (
                    ("Welcome channel", "welcome_channel"),
                    ("Link channel", "link_channel"),
                    ("Verify channel", "verify_channel"),
                ),
                "moderation": (("Policy", None),),
                "announcement": (
                    ("Automatic posting", "wipe_announce_enabled"),
                    ("Channel", "wipe_channel"),
                    ("Ping role", "wipe_ping_role"),
                ),
                "reports": (("Report channel", "report_channel"),),
            }.get(module, ())
            lines = []
            for label, key in fields:
                raw = (
                    "Existing moderation commands remain unchanged."
                    if key is None
                    else (config[key] if config else None)
                )
                if key and "channel" in key and raw:
                    raw = f"<#{raw}>"
                if key and key.endswith("role") and raw:
                    raw = f"<@&{raw}>"
                lines.append(f"**{label}:** {raw if raw not in (None, 0, '') else '`Not configured`'}")
            if module == "staff":
                roles = [
                    config[f"staff_role_{n}"] for n in range(1, 11) if config and config[f"staff_role_{n}"]
                ]
                role_mentions = ", ".join(f"<@&{role}>" for role in roles)
                access_summary = role_mentions if roles else "`None (permission roles still receive pings)`"
                lines = [f"**Extra ticket access:** {access_summary}"]
            value = "\n".join(lines)
        value = f"**Status:** {status}\n{self.NEXT_ACTIONS.get(module, 'Next action: return to the overview and refresh configuration.')}\n\n{value}"
        e = embed(
            f"💙 Dashboard • {labels.get(module, module.title())}",
            value,
            BLUE,
        )
        e.set_footer(text="Changes are private and saved to SQLite; use Back to return to the overview.")
        if interaction.response.is_done():
            await interaction.edit_original_response(embed=e, view=self)
        else:
            await interaction.response.edit_message(embed=e, view=self)

    async def _configure(self, interaction, wizard_name):
        if not self.authorized(interaction):
            return await interaction.response.send_message(
                "🔒 Your dashboard access is no longer valid.", ephemeral=True
            )
        from spinback.ui import dashboard_setup

        wizard_cls = getattr(dashboard_setup, wizard_name)
        if (
            getattr(wizard_cls, "server_owner_only", False)
            and interaction.user.id != interaction.guild.owner_id
        ):
            return await interaction.response.send_message(
                "🔒 Only the server owner can change the five Permission roles.", ephemeral=True
            )
        wizard = wizard_cls(self, interaction.guild)
        await interaction.response.edit_message(embed=wizard.progress_embed(), view=wizard)

    @discord.ui.button(
        label="Set up section",
        style=discord.ButtonStyle.primary,
        emoji="⚙️",
        row=1,
        custom_id="spinback:dashboard:configure",
        disabled=True,
    )
    async def configure_selected(self, interaction: discord.Interaction, button: discord.ui.Button):
        wizard_name = self.CONFIG_WIZARDS.get(self.selected_module)
        if not wizard_name:
            return await interaction.response.send_message(
                "👆 Choose a setup area from the dropdown first.", ephemeral=True
            )
        await self._configure(interaction, wizard_name)

    @discord.ui.button(
        label="Home / refresh",
        style=discord.ButtonStyle.secondary,
        emoji="🏠",
        row=1,
        custom_id="spinback:dashboard:home",
    )
    async def home(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.selected_module = None
        self._sync_configure_button()
        await interaction.response.edit_message(embed=self.dashboard_embed(interaction.guild), view=self)

    @discord.ui.button(
        label="Close",
        style=discord.ButtonStyle.secondary,
        emoji="✖️",
        row=1,
        custom_id="spinback:dashboard:close",
    )
    async def close(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(content="💙 Dashboard closed.", embed=None, view=None)


class VerifyPanel(discord.ui.View):
    """Persistent neon-purple verification panel."""

    def __init__(self, database):
        super().__init__(timeout=None)
        self.database = database

    @discord.ui.button(
        label="Start verification",
        style=discord.ButtonStyle.primary,
        emoji="💙",
        custom_id="spinback:verify:start",
    )
    async def verify(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer(ephemeral=True)
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return await interaction.followup.send(
                "❌ Verification is only available inside the server.", ephemeral=True
            )
        config = self.database.config(interaction.guild.id)
        role = interaction.guild.get_role(config["verify_role"]) if config and config["verify_role"] else None
        me = interaction.guild.me
        if not isinstance(role, discord.Role):
            return await interaction.followup.send("⚠️ Verification is not configured yet.", ephemeral=True)
        if not me or role.is_default() or role.managed or role >= me.top_role:
            return await interaction.followup.send(
                f"⚠️ {BRAND_SHORT} cannot manage this role. Move the bot role above it.", ephemeral=True
            )
        if role in interaction.user.roles:
            return await interaction.followup.send("✅ You are already verified.", ephemeral=True)
        age_days = max(0, (discord.utils.utcnow() - interaction.user.created_at).days)
        if age_days < 7:
            return await interaction.followup.send(
                f"🛡️ Your Discord account is **{age_days} days old**. Accounts under 7 days require staff review. Please open a ticket.",
                ephemeral=True,
            )
        text = f"Your Discord account is **{age_days} days old**.\n\n✅ Confirm you have read and will follow the server rules.\n✅ Confirm this account belongs to you.\n\nClick **Confirm rules** to receive {role.mention}."
        await interaction.followup.send(
            embed=embed("💙 Verification review", text),
            view=VerificationConfirm(self.database, role.id),
            ephemeral=True,
        )


class VerificationConfirm(discord.ui.View):
    def __init__(self, database, role_id):
        super().__init__(timeout=300)
        self.database, self.role_id = database, role_id

    @discord.ui.button(label="Confirm rules", style=discord.ButtonStyle.success, emoji="✅")
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer(ephemeral=True)
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return await interaction.followup.send("❌ Complete this in the server.", ephemeral=True)
        role = interaction.guild.get_role(self.role_id)
        me = interaction.guild.me
        if not role or not me or role >= me.top_role:
            return await interaction.followup.send(
                "⚠️ The verification role is not currently manageable.", ephemeral=True
            )
        try:
            await interaction.user.add_roles(role, reason="SpinBack verification completed")
        except discord.Forbidden:
            return await interaction.followup.send(
                "❌ I cannot assign the role. Check Manage Roles and role order.", ephemeral=True
            )
        await interaction.edit_original_response(
            embed=embed(
                "💙 Verification complete",
                f"🎉 Welcome, {interaction.user.mention}! You now have {role.mention}.",
            ),
            view=None,
        )


class ConfirmView(discord.ui.View):
    """Ask the caller to confirm a destructive action before it runs."""

    def __init__(self, on_confirm, *, author_id: int, confirm_label: str = "Confirm", timeout: float = 90.0):
        super().__init__(timeout=timeout)
        self._on_confirm = on_confirm
        self.author_id = author_id
        self.message: discord.Message | None = None
        confirm = discord.ui.Button(label=confirm_label[:80], style=discord.ButtonStyle.danger, emoji="✅")
        confirm.callback = self._confirm
        cancel = discord.ui.Button(label="Cancel", style=discord.ButtonStyle.secondary, emoji="✖️")
        cancel.callback = self._cancel
        self.add_item(confirm)
        self.add_item(cancel)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                "🔒 Only the member who ran the command can answer this prompt.", ephemeral=True
            )
            return False
        return True

    async def _confirm(self, interaction: discord.Interaction) -> None:
        self.stop()
        await self._on_confirm(interaction)

    async def _cancel(self, interaction: discord.Interaction) -> None:
        self.stop()
        await interaction.response.edit_message(embed=embed("✖️ Cancelled", "Nothing was changed."), view=None)

    async def on_timeout(self) -> None:
        """Explain the expired prompt instead of leaving dead buttons."""
        if self.message is None:
            return
        try:
            await self.message.edit(
                embed=embed(
                    "⌛ Confirmation expired",
                    "Nothing was changed. Run the command again if you still want it.",
                ),
                view=None,
            )
        except discord.HTTPException:
            log.debug("Could not update an expired confirmation prompt", exc_info=True)
