from __future__ import annotations

import asyncio
import io
import json
import logging
import os
import time
import warnings
from datetime import UTC, timedelta

import discord
from discord import app_commands
from discord.ext import commands, tasks

from . import (
    ai_learning,
    ai_providers,
    channel_knowledge,
    duty,
    leaderboard,
    logo,
    reply_tracker,
    saved_replies,
    snapshots,
    weekly_report,
)
from .ai import AssistantReplyView, TicketAssistant
from .ai_actions import AiActionView
from .brand import BRAND_NAME, BRAND_SHORT, RULES_SECTIONS
from .commands import (
    OwnerConfigurationError,
    OwnerOnlyError,
    register_commands,
    register_info_commands,
)
from .community import register_community_commands, start_community
from .config import Settings, configure_logging, validate_runtime
from .database import SCHEMA_VERSION, Database
from .embeds import embed, inactivity_indicator, priority_embed, ticket_stats_embed
from .giveaways import (
    GiveawayEntryView,
    GiveawayService,
    register_giveaway_commands,
)
from .guides import build_choices, prefix_guide_lines
from .health import HealthServer
from .panels import panelize
from .polls import (
    PollService,
    PollVoteView,
    register_poll_commands,
)
from .rce import RceLink
from .rules import RulesEditModal, RulesService
from .staff_hub import StaffHubView, duty_message
from .stats import (
    collect as collect_ticket_stats,
)
from .stats import (
    moderation_history_lines,
    note_lines,
    queue_overview,
    timestamp_marker,
)
from .suggestions import SuggestionModal, SuggestionService, SuggestionVoteView, suggestion_line
from .theme import BLUE, DANGER
from .ticket_tools import TicketControls, post_as_staff
from .tickets import ReimburseModal, TicketService, bot_was_tagged, claim
from .utils import (
    PRIORITIES,
    PRIORITY_LABELS,
    active_ticket_owner,
    anti_link_config_updates,
    detected_external_links,
    is_http_url,
    is_ticket,
    legacy_custom_id,
    safe_json_list,
    staff_member,
    utcnow,
)
from .views import (
    ConfirmView,
    DashboardView,
    LegacyTicketControls,
    OwnerInactivityView,
    TicketFeedbackView,
    TicketPanel,
    VerifyPanel,
    publish_support_panel,
    support_panel,
)
from .welcomer import missing, send_welcome, welcome_embed
from .wipes import (
    WipeDashboardView,
    WipeService,
    announce_for_guilds,
    parse_wipe_time,
    wipe_sections,
)

# A harmless notice from inside discord.py (its own re.sub call) that Railway shows as a red "error".
warnings.filterwarnings(
    "ignore", message="'count' is passed as positional argument", category=DeprecationWarning
)

settings = Settings.from_env()
configure_logging(settings.log_level)
log = logging.getLogger("spinback-manager")
intents = discord.Intents.default()
intents.members = True
intents.message_content = True


class SpinBackBot(commands.Bot):
    def __init__(self):
        super().__init__(command_prefix=settings.prefix, intents=intents, help_command=None)
        self.database = Database(settings.database_path)
        self.tickets = TicketService(self.database)
        self.polls = PollService(self.database)
        self.giveaways = GiveawayService(self.database)
        self.wipes = WipeService(self.database)
        self.suggestions = SuggestionService(self.database)
        self.rules = RulesService(self.database)
        self.rce = RceLink()
        self.assistant = TicketAssistant(self.database, rules_text=self.rules.text, rce=self.rce)
        self.tickets.assistant = self.assistant
        self.assistant.view_factory = lambda: AssistantReplyView(self.tickets)
        self.assistant.action_view_factory = lambda kind: AiActionView(self.tickets, kind)
        self.assistant.close_ticket = lambda channel, reason: self.tickets.close_system(
            channel.guild, channel, reason
        )
        self._global_sync_last_at = 0.0
        self.settings_owner_id = settings.owner_id
        self.started_at = time.time()
        self._global_sync_in_progress = False
        self._stale_guild_commands_cleared = False
        self.health_server = HealthServer(self.health_report)
        register_commands(self)

    def health_report(self) -> dict[str, object]:
        """Small non-sensitive status document for the optional HTTP status endpoint."""
        gateway_ms = round(self.latency * 1_000) if self.latency >= 0 else None
        return {
            "status": "ok",
            "service": "spinback-manager",
            "uptime_seconds": max(0, int(time.time() - self.started_at)),
            "connected_servers": len(self.guilds),
            "gateway_latency_ms": gateway_ms,
            "schema_version": SCHEMA_VERSION,
            "checked_at": utcnow().isoformat(),
        }

    async def close(self) -> None:
        """Stop the optional status endpoint before disconnecting from Discord."""
        self.health_server.stop()
        await self.rce.close()
        await super().close()

    def add_persistent_view(self, build) -> None:
        """Register a persistent view, plus a twin that answers the pre-rename component IDs.

        Panels and buttons posted before the SpinBack rename still send their old IDs; the twin
        keeps them working until staff re-post the panel. Each call to build() makes a fresh view.
        """
        self.add_view(build())
        legacy = build()
        renamed = False
        for item in legacy.walk_children():
            old_id = legacy_custom_id(getattr(item, "custom_id", None))
            if old_id:
                item.custom_id = old_id
                renamed = True
        if renamed:
            self.add_view(legacy)

    async def setup_hook(self):
        log.info(
            "Starting SpinBack Manager: database=%s prefix=%s owner_configured=%s ai_helper=%s ai_service=%s rce_link=%s",
            self.database.path,
            settings.prefix,
            bool(settings.owner_id),
            self.assistant.available,
            self.assistant.settings.provider if self.assistant.available else "none",
            self.rce.configured,
        )
        if self.assistant.available and self.assistant.settings.provider != "anthropic":
            provider = self.assistant.settings.provider_info
            key_problem = ai_providers.key_problem(
                provider, ai_providers.clean_key(os.getenv(provider.key_env, ""), provider)
            )
            if key_problem:
                log.warning("AI helper: %s", key_problem)
        for problem in validate_runtime(settings):
            log.warning("Startup configuration: %s", problem)
        self.database.migrate()
        store = self.database.startup_check()
        if not store["ok"]:
            raise RuntimeError(f"SQLite startup check failed: {store}")
        log.info("SQLite ready: schema=%s WAL=enabled indexes=verified", store["schema_version"])
        # Optional: answer the host's public domain so platform health checks and uptime
        # monitors see a 200. Discord traffic never depends on this listener.
        self.health_server.start()
        self.add_persistent_view(lambda: TicketPanel(self.tickets))
        self.add_persistent_view(lambda: LegacyTicketControls(self.tickets))
        self.add_persistent_view(lambda: TicketControls(self.tickets))
        self.add_view(AssistantReplyView(self.tickets))
        self.add_view(AiActionView(self.tickets))
        start_community(self, self.community_offers)
        self.add_persistent_view(lambda: VerifyPanel(self.database))
        for row in self.database.open_tickets_all():
            self.add_persistent_view(lambda row=row: OwnerInactivityView(self.tickets, row["ticket_id"]))
        for ticket_id in self.database.feedback_pending():
            self.add_persistent_view(lambda ticket_id=ticket_id: TicketFeedbackView(self.tickets, ticket_id))
        for poll in self.database.polls_with_messages_all():
            options = self.database.poll_options(poll["poll_id"])
            if len(options) < 2:
                log.warning("Skipping persistent view for malformed poll %s", poll["poll_id"])
                continue
            self.add_persistent_view(
                lambda poll=poll, options=options: PollVoteView(
                    self.database,
                    poll["poll_id"],
                    options,
                    disabled=poll["status"] != "open",
                )
            )
        for giveaway in self.database.open_giveaways_all():
            self.add_persistent_view(
                lambda giveaway=giveaway: GiveawayEntryView(self.giveaways, giveaway["giveaway_id"])
            )
        for row in self.database.published_suggestions_all():
            self.add_persistent_view(
                lambda row=row: SuggestionVoteView(self.suggestions, row["suggestion_id"])
            )
        self.add_persistent_view(lambda: self.rules.panel())
        self.refresh_panels.start()
        self.inactivity_loop.start()
        self.poll_expiration_loop.start()
        self.giveaway_expiration_loop.start()
        self.wipe_announcer.start()
        self.ai_followup_loop.start()
        self.weekly_report_loop.start()
        if snapshots.enabled():
            self.snapshot_loop.start()
        locked = lock_to_staff(self.tree)
        log.info(
            "Staff lock: %s command(s) are staff-only; players keep %s",
            locked,
            ", ".join(sorted(PLAYER_COMMANDS)),
        )
        panelled = panelize(self.tree)
        log.info(
            "Command panels ready: %s command(s) now open a panel instead of asking for options", panelled
        )
        poll_command = self.tree.get_command("poll")
        if isinstance(poll_command, app_commands.Group):
            poll_subcommands = ", ".join(sorted(command.name for command in poll_command.commands))
            log.info("Poll command group ready for sync: /poll %s", poll_subcommands)
        else:
            log.error("Poll command group is missing from the runtime command tree")
        # Publish the global command tree during setup. Guild-specific stale
        # copies are cleared after the gateway is ready, when self.guilds is populated.
        try:
            synced = await self.tree.sync()
            synced_poll = next(
                (command for command in synced if command.name == "poll"),
                None,
            )
            local_poll_subcommands = (
                ", ".join(sorted(command.name for command in poll_command.commands))
                if isinstance(poll_command, app_commands.Group)
                else "missing from local tree"
            )
            log.info(
                "Command startup sync complete: published %s global command(s), poll root=%s, local poll subcommands=%s",
                len(synced),
                "published" if synced_poll is not None else "missing from sync result",
                local_poll_subcommands,
            )
        except discord.HTTPException as error:
            if error.status == 429:
                log.warning("Global command startup sync rate-limited; continuing startup")
            else:
                raise

    async def clear_stale_guild_command_copies(self):
        """Clear old guild-scoped command copies after the gateway populated guilds."""
        if self._stale_guild_commands_cleared:
            return
        retry_needed = False
        for existing_guild in list(self.guilds):
            guild_scope = discord.Object(id=existing_guild.id)
            self.tree.clear_commands(guild=guild_scope)
            try:
                await self.tree.sync(guild=guild_scope)
            except discord.HTTPException as error:
                retry_needed = True
                log.warning(
                    "Stale guild-command cleanup failed for guild %s (HTTP %s); will retry on reconnect",
                    existing_guild.id,
                    getattr(error, "status", "unknown"),
                )
            except Exception:
                retry_needed = True
                log.exception("Stale guild-command cleanup failed for guild %s", existing_guild.id)
        self._stale_guild_commands_cleared = not retry_needed
        if not retry_needed:
            log.info("Stale guild-command cleanup complete for %s guild(s)", len(self.guilds))

    async def sync_commands_on_request(self):
        """Run an explicit owner-requested sync with an in-memory cooldown/guard."""
        now = time.monotonic()
        cooldown = 60.0
        if self._global_sync_in_progress:
            raise RuntimeError("A command sync is already in progress; please wait for its response.")
        remaining = cooldown - (now - self._global_sync_last_at)
        if remaining > 0:
            raise RuntimeError(f"Global command sync is on cooldown; try again in {remaining:.0f}s.")
        self._global_sync_in_progress = True
        self._global_sync_last_at = now
        try:
            out = []
            # Remove stale guild-scoped copies from every guild, then publish one global set.
            for existing_guild in self.guilds:
                guild = discord.Object(id=existing_guild.id)
                self.tree.clear_commands(guild=guild)
                await self.tree.sync(guild=guild)
            out.append(f"cleared guild-scoped command copies from {len(self.guilds)} guild(s)")
            synced_global = await self.tree.sync()
            out.append(f"global: {len(synced_global)}")
            return out
        finally:
            self._global_sync_in_progress = False

    @tasks.loop(seconds=60)
    async def refresh_panels(self):
        for guild in self.guilds:
            try:
                await self.refresh_guild_panel(guild)
            except Exception:
                log.exception("Panel refresh failed for guild %s; continuing with other guilds", guild.id)

    async def refresh_guild_panel(self, guild):
        """Refresh one guild independently so one bad config never stops the loop."""
        config = self.database.config(guild.id)
        if not config or not config["panel_channel"] or not config["panel_message"]:
            return
        channel = guild.get_channel(config["panel_channel"])
        if not isinstance(channel, discord.TextChannel):
            return
        try:
            panel = support_panel(self.tickets, guild, self.database)
            fingerprint = panel.fingerprint()
            if config["panel_fingerprint"] != fingerprint:
                message = await publish_support_panel(channel, panel, config["panel_message"])
                self.database.upsert_config(guild.id, panel_message=message.id, panel_fingerprint=fingerprint)
        except discord.NotFound:
            try:
                panel = support_panel(self.tickets, guild, self.database)
                message = await channel.send(view=panel)
                self.database.upsert_config(
                    guild.id, panel_message=message.id, panel_fingerprint=panel.fingerprint()
                )
            except discord.DiscordException:
                log.exception("Panel recovery failed for guild %s", guild.id)
        except discord.DiscordServerError as error:
            log.warning(
                "Panel refresh temporarily unavailable for guild %s (HTTP %s); will retry next cycle",
                guild.id,
                getattr(error, "status", "unknown"),
            )
        except discord.HTTPException as error:
            log.warning(
                "Panel refresh request failed for guild %s (HTTP %s); will retry next cycle",
                guild.id,
                getattr(error, "status", "unknown"),
            )
        except discord.DiscordException:
            log.warning(
                "Panel refresh encountered a Discord error for guild %s; will retry next cycle", guild.id
            )

    @tasks.loop(hours=1)
    async def snapshot_loop(self):
        """Keep a daily copy of the database on the volume (Railway's own backups need the Pro plan)."""
        try:
            await asyncio.to_thread(snapshots.take, self.database)
        except Exception:
            log.exception("Database snapshot failed")

    @tasks.loop(minutes=30)
    async def weekly_report_loop(self):
        """Post last week's support report to each server's ticket logs channel on Monday mornings."""
        try:
            posted = await weekly_report.post_due(self)
        except Exception:
            log.exception("Weekly report pass failed")
            return
        if posted:
            log.info("Posted %s weekly support report(s)", posted)

    @tasks.loop(minutes=2)
    async def ai_followup_loop(self):
        """Check in once on players who went quiet after an AI answer."""
        try:
            await self.assistant.follow_up()
        except Exception:
            log.exception("AI follow-up check failed")

    @ai_followup_loop.before_loop
    async def before_ai_followup_loop(self):
        await self.wait_until_ready()

    @tasks.loop(minutes=5)
    async def wipe_announcer(self):
        """Post every wipe that is due whenever the server enabled automatic posting."""
        try:
            posted = await announce_for_guilds(self)
        except Exception:
            log.exception("Wipe announcer pass failed")
            return
        if posted:
            log.info("Posted %s due wipe announcement(s)", posted)

    @tasks.loop(minutes=5)
    async def inactivity_loop(self):
        from datetime import datetime, timedelta

        for guild in list(self.guilds):
            try:
                config = self.database.config(guild.id)
                if not config:
                    continue
                threshold = int(config["inactivity_hours"])
                for row in self.database.open_tickets(guild.id):
                    try:
                        channel = guild.get_channel(row["channel_id"])
                        if channel is None:
                            try:
                                channel = await guild.fetch_channel(row["channel_id"])
                            except discord.NotFound:
                                self.database.mark_channel_missing(row["channel_id"])
                                continue
                            except discord.Forbidden:
                                log.warning(
                                    "Cannot verify ticket channel %s; leaving its record untouched",
                                    row["channel_id"],
                                )
                                continue
                            except discord.HTTPException as error:
                                log.warning(
                                    "Could not fetch ticket channel %s (HTTP %s); retrying later",
                                    row["channel_id"],
                                    getattr(error, "status", "unknown"),
                                )
                                continue
                        if not isinstance(channel, discord.TextChannel):
                            log.warning(
                                "Ticket %s resolves to a non-text channel; leaving its record untouched",
                                row["ticket_id"],
                            )
                            continue
                        try:
                            await self.tickets.remind_unclaimed(guild, channel, row)
                        except Exception:
                            log.exception("Unclaimed reminder failed for ticket %s", row["ticket_id"])
                        try:
                            await self.tickets.nudge_claimer(channel, row)
                        except Exception:
                            log.exception("Claimer nudge failed for ticket %s", row["ticket_id"])
                        indicator, duration = inactivity_indicator(
                            row["last_activity_at"], threshold, bool(row["owner_left"])
                        )
                        red = indicator == "🔴"
                        if red and not row["inactivity_notice_at"]:
                            now = datetime.now(UTC)
                            deadline = (now + timedelta(hours=24)).isoformat()
                            if row["owner_left"]:
                                self.database.update_ticket(
                                    row["ticket_id"],
                                    inactivity_notice_at=now.isoformat(),
                                    auto_close_at=deadline,
                                    auto_close_reason="owner_left",
                                )
                                self.database.audit(
                                    guild.id,
                                    row["ticket_id"],
                                    0,
                                    "inactivity_owner_left",
                                    '{"auto_close_hours":24}',
                                )
                            else:
                                owner = guild.get_member(row["owner_id"])
                                if owner is None:
                                    try:
                                        owner = await guild.fetch_member(row["owner_id"])
                                    except discord.NotFound:
                                        self.database.update_ticket(
                                            row["ticket_id"],
                                            owner_left=1,
                                            inactivity_notice_at=now.isoformat(),
                                            auto_close_at=deadline,
                                            auto_close_reason="owner_left",
                                        )
                                        self.database.audit(
                                            guild.id,
                                            row["ticket_id"],
                                            0,
                                            "inactivity_owner_missing",
                                            '{"auto_close_hours":24}',
                                        )
                                        owner = None
                                    except discord.HTTPException as error:
                                        log.warning(
                                            "Could not fetch ticket owner %s (HTTP %s); leaving ticket open",
                                            row["owner_id"],
                                            getattr(error, "status", "unknown"),
                                        )
                                if owner is not None:
                                    view = OwnerInactivityView(self.tickets, row["ticket_id"])
                                    try:
                                        await owner.send(
                                            f"🔴 Your SpinBack ticket **{row['ticket_id']}** has been inactive for **{duration}**. Please choose an option below within 24 hours.",
                                            view=view,
                                        )
                                    except discord.Forbidden:
                                        log.info(
                                            "Ticket owner %s has DMs disabled; recording the failure and leaving the ticket open",
                                            row["owner_id"],
                                        )
                                        self.database.mark_inactivity_dm_unavailable(
                                            row["ticket_id"],
                                            now.isoformat(),
                                        )
                                    except discord.HTTPException as error:
                                        log.warning(
                                            "Could not send inactivity notice to %s (HTTP %s); ticket stays open and status will refresh",
                                            row["owner_id"],
                                            getattr(error, "status", "unknown"),
                                        )
                                    else:
                                        self.database.update_ticket(
                                            row["ticket_id"],
                                            inactivity_notice_at=now.isoformat(),
                                            auto_close_at=deadline,
                                        )
                                        self.database.audit(
                                            guild.id,
                                            row["ticket_id"],
                                            0,
                                            "inactivity_notice",
                                            '{"indicator":"red"}',
                                        )
                        elif (
                            red
                            and row["auto_close_at"]
                            and datetime.fromisoformat(row["auto_close_at"]) <= datetime.now(UTC)
                        ):
                            await self.tickets.close_system(
                                guild, channel, "Auto-closed after inactivity grace period"
                            )
                            continue
                        await self.tickets.refresh_status(channel, row)
                    except Exception:
                        log.exception("Inactivity ticket failed: %s", row["ticket_id"])
            except Exception:
                log.exception(
                    "Inactivity loop failed for guild %s; continuing", getattr(guild, "id", "unknown")
                )

    @tasks.loop(minutes=1)
    async def giveaway_expiration_loop(self):
        """End due giveaways and draw winners once, preserving state across restarts."""
        now = utcnow().isoformat()
        try:
            due_giveaways = self.database.giveaways_due(now)
        except Exception:
            log.exception("Could not load giveaways due for ending; retrying next cycle")
            return
        for giveaway in due_giveaways:
            guild = self.get_guild(giveaway["guild_id"])
            if guild is None:
                continue
            try:
                state, winners, panel_updated = await self.giveaways.finish(
                    guild,
                    giveaway["giveaway_id"],
                    ended_by=0,
                    force=False,
                )
                if state == "ended" and not panel_updated:
                    log.warning("Giveaway %s ended but its panel could not refresh", giveaway["giveaway_id"])
            except Exception:
                log.exception("Giveaway expiration failed for %s", giveaway["giveaway_id"])

    @tasks.loop(minutes=1)
    async def poll_expiration_loop(self):
        """Close expired polls and disable their persistent vote selectors."""
        now = utcnow().isoformat()
        try:
            due_polls = self.database.polls_due(now)
        except Exception:
            log.exception("Could not load polls for expiration; retrying next cycle")
            return

        for poll in due_polls:
            try:
                ended = self.database.end_poll(poll["poll_id"], 0, now)
                if not ended:
                    continue
                guild = self.get_guild(poll["guild_id"])
                if guild is None:
                    continue
                updated = await self.polls.update_message(
                    guild,
                    poll["poll_id"],
                    disabled=True,
                )
                if not updated:
                    log.warning("Poll %s expired but its message could not be refreshed", poll["poll_id"])
            except Exception:
                log.exception("Poll expiration failed for %s", poll["poll_id"])

    @inactivity_loop.before_loop
    async def before_inactivity_loop(self):
        await self.wait_until_ready()

    @giveaway_expiration_loop.before_loop
    async def before_giveaway_expiration_loop(self):
        await self.wait_until_ready()

    @poll_expiration_loop.before_loop
    async def before_poll_expiration_loop(self):
        await self.wait_until_ready()

    @refresh_panels.before_loop
    async def before_refresh_panels(self):
        await self.wait_until_ready()


bot = SpinBackBot()
setup_group = app_commands.Group(
    name="setup", description="Set up staff roles, tickets, welcomes and the logo"
)
welcomer_group = app_commands.Group(name="welcomer", description="Preview and test welcome messages")
ticket_group = app_commands.Group(name="ticket", description="Work on support tickets")
poll_group = app_commands.Group(name="poll", description="Create and run polls")
giveaway_group = app_commands.Group(name="giveaway", description="Run giveaways")
bot.tree.add_command(setup_group)
bot.tree.add_command(welcomer_group)
bot.tree.add_command(ticket_group)
bot.tree.add_command(poll_group)
bot.tree.add_command(giveaway_group)


def guild(i):
    return i.guild


def _member_role_ids(member) -> set[int]:
    return {role.id for role in getattr(member, "roles", ())}


def _elder_of(guild, user) -> bool:
    """The server owner and the bot owner always keep control of their own server."""
    if not guild or not user:
        return False
    return user.id in {guild.owner_id, settings.owner_id}


def _role_access(guild, member, require_staff: bool) -> bool:
    """Staff access comes only from the roles saved by /setup roles."""
    if not guild or not isinstance(member, discord.Member):
        return False
    if _elder_of(guild, member):
        return True
    allowed = set(
        bot.database.configured_admin_role_ids(guild.id)
        if not require_staff
        else bot.database.configured_permission_role_ids(guild.id)
    )
    if not allowed:
        return False
    return bool(_member_role_ids(member) & allowed)


def _privileged(interaction: discord.Interaction, require_staff: bool = False) -> bool:
    return _role_access(interaction.guild, interaction.user, require_staff)


def _prefix_privileged(ctx, require_staff: bool = False) -> bool:
    return _role_access(ctx.guild, ctx.author, require_staff)


def _access_notice(guild) -> str:
    """Explain a refused staff command, naming the setup step when it is missing."""
    if guild is None:
        return "❌ This only works inside a server."
    missing = bot.database.missing_permission_roles(guild.id)
    if missing:
        return (
            "⚠️ This server has not finished staff setup yet. The server owner must run "
            "/setup roles to choose the staff roles, and only those roles can use staff commands."
        )
    return (
        "🔒 Only members with a configured staff role can use that. Check /help for what each command needs."
    )


class StaffAccessError(app_commands.CheckFailure):
    """Refusal that carries its own reason, so the error handler can explain the setup step."""


def _permission_check(require_staff: bool = False):
    async def predicate(interaction: discord.Interaction) -> bool:
        if _privileged(interaction, require_staff):
            return True
        raise StaffAccessError(_access_notice(interaction.guild))

    return app_commands.check(predicate)


PLAYER_COMMANDS = frozenset(
    {
        "help",
        "avatar",
        "account",
        "report",
        "reimburse",
        "suggestion send",
        "ticket requestclose",
        "info user",
        "info bot",
        "info server",
    }
)
"""The only slash commands players may use; every other one is for the staff roles saved by /setup roles."""

OWN_ACCESS = frozenset({"ping", "sync", "backup"})
"""Bot-owner commands keep their own check: the bot owner may not hold a staff role in every server."""


async def _staff_gate(interaction: discord.Interaction) -> bool:
    if _privileged(interaction, True):
        return True
    raise StaffAccessError(_access_notice(interaction.guild))


def lock_to_staff(tree: app_commands.CommandTree) -> int:
    """Make every slash command staff-only except the player ones. Returns how many were locked."""
    locked = 0

    def walk(command) -> None:
        nonlocal locked
        if isinstance(command, app_commands.Group):
            for child in command.commands:
                walk(child)
            return
        path = command.qualified_name
        if path in PLAYER_COMMANDS or path in OWN_ACCESS or _staff_gate in command.checks:
            return
        command.add_check(_staff_gate)
        locked += 1

    for command in tree.get_commands():
        walk(command)
    return locked


def admin():
    return _permission_check(False)


def staff():
    return _permission_check(True)


def _dashboard_access(interaction: discord.Interaction) -> bool:
    if not interaction.guild or not isinstance(interaction.user, discord.Member):
        return False
    if interaction.user.id == interaction.guild.owner_id:
        return True
    config = bot.database.config(interaction.guild.id)
    if not config or not config["owner_role"] or not config["co_owner_role"]:
        return False
    return bool(
        {role.id for role in interaction.user.roles}
        & {int(config["owner_role"]), int(config["co_owner_role"])}
    )


def dashboard_access():
    async def predicate(interaction: discord.Interaction) -> bool:
        return _dashboard_access(interaction)

    return app_commands.check(predicate)


def server_owner_only():
    async def predicate(interaction: discord.Interaction) -> bool:
        return bool(
            interaction.guild and interaction.user and interaction.user.id == interaction.guild.owner_id
        )

    return app_commands.check(predicate)


@bot.tree.command(name="anti-links", description="Block outside links and invites")
@app_commands.default_permissions(manage_guild=True)
@app_commands.guild_only()
@admin()
@app_commands.describe(
    enabled="Enable or disable protection; omit to keep the current value",
    action="Action to take; omit to keep the current value",
    log_channel="Optional moderation log channel; omit to keep the current value",
    clear_log_channel="Clear the configured moderation log channel",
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
        )
    except ValueError as error:
        return await i.followup.send(f"❌ {error}", ephemeral=True)
    if updates:
        bot.database.upsert_config(i.guild.id, **updates)
    config = bot.database.config(i.guild.id)
    active = bool(config and config["anti_links_enabled"])
    mode = config["anti_links_action"] if config else "delete_warn"
    channel_id = config["anti_links_log_channel"] if config else None
    log_text = f"<#{channel_id}>" if channel_id else "not configured"
    await i.followup.send(
        embed=embed(
            "🛡️ Anti-links settings",
            f"Protection: {'enabled' if active else 'disabled'}\nAction: {mode}\nLog channel: {log_text}"
            + (
                "\n\n✅ Supplied settings were saved; omitted settings were left unchanged."
                if updates
                else "\n\nNo changes requested; showing current settings."
            ),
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


@bot.tree.command(name="staffhub", description="Your support overview: queue, your tickets, AI and ratings")
@app_commands.guild_only()
@app_commands.default_permissions(manage_messages=True)
async def staff_hub(i: discord.Interaction):
    """Everything a staff member needs before picking up work, on one private panel."""
    view = StaffHubView(bot.database, bot.tickets, i.user.id)
    await i.response.send_message(embed=view.render(i.guild), view=view, ephemeral=True)


@bot.tree.command(
    name="duty", description="Go on or off duty, so ticket pings come to the staff who are around"
)
@app_commands.guild_only()
@app_commands.default_permissions(manage_messages=True)
async def duty_command(i: discord.Interaction):
    """Clock on or off. While anyone is on duty, staff pings go to them instead of every staff role."""
    on, minutes = duty.toggle(bot.database, i.guild.id, i.user.id)
    current = duty.on_duty(bot.database, i.guild.id)
    team = ", ".join(f"<@{user_id}>" for user_id, _ in current[:10]) or "nobody"
    await i.response.send_message(
        f"{duty_message(on, minutes)}\n-# On duty now: {team}",
        ephemeral=True,
        allowed_mentions=discord.AllowedMentions.none(),
    )


@bot.tree.command(name="leaderboard", description="See how each staff member did over the last 7 days")
@app_commands.guild_only()
@app_commands.default_permissions(manage_messages=True)
async def staff_leaderboard(i: discord.Interaction):
    """Closes, claims, ratings, pick-up speed and duty hours for every staff member this week."""
    rows = leaderboard.collect(bot.database, i.guild.id, ignore={bot.user.id} if bot.user else None)
    await i.response.send_message(
        embed=leaderboard.leaderboard_embed(i.guild, rows, i.user.id),
        ephemeral=True,
        allowed_mentions=discord.AllowedMentions.none(),
    )


@bot.tree.command(name="reply", description="Send one of the server's saved replies in this ticket")
@app_commands.guild_only()
@app_commands.default_permissions(manage_messages=True)
@app_commands.describe(name="The saved reply to send")
async def saved_reply(i: discord.Interaction, name: str):
    """Post a saved reply under your name; {player} and {staff} are filled in."""
    row = bot.database.ticket_by_channel(i.channel_id) if i.channel_id else None
    if row is None or row["status"] not in ("open", "close_requested"):
        await i.response.send_message(
            "⚠️ Use `/reply` inside an open ticket. Add or change saved replies from the ticket's "
            "**Staff tools → Saved replies**.",
            ephemeral=True,
        )
        return
    body = saved_replies.get_reply(bot.database, i.guild.id, name)
    if body is None:
        await i.response.send_message(
            f"⚠️ There's no saved reply called **{name[:60]}**. Pick one from the list.", ephemeral=True
        )
        return
    await post_as_staff(bot.tickets, i, saved_replies.fill(body, row["owner_id"], i.user.display_name))
    await i.response.send_message(f"✅ Sent **{name[:60]}**.", ephemeral=True)


@saved_reply.autocomplete("name")
async def saved_reply_autocomplete(i: discord.Interaction, current: str):
    if not i.guild:
        return []
    needle = (current or "").strip().lower()
    return [
        app_commands.Choice(name=name[:100], value=name[:100])
        for name, body in saved_replies.all_replies(bot.database, i.guild.id)
        if not needle or needle in name.lower() or needle in body.lower()
    ][:25]


@bot.tree.command(name="backup", description="Bot owner: download a copy of the bot's database")
@app_commands.default_permissions(administrator=True)
async def backup_command(i: discord.Interaction):
    """Send the owner a fresh, gzipped copy of the database to keep somewhere other than Railway."""
    if bot.settings_owner_id is None or i.user.id != bot.settings_owner_id:
        await i.response.send_message(
            "🔒 Only the bot owner (OWNER_ID) can download backups.", ephemeral=True
        )
        return
    await i.response.defer(ephemeral=True, thinking=True)
    try:
        upload = await asyncio.to_thread(snapshots.latest_upload, bot.database)
    except Exception:
        log.exception("Backup download failed")
        await i.followup.send("⚠️ I couldn't make a copy right now. Check the Railway logs.", ephemeral=True)
        return
    kept = snapshots.existing(bot.database)
    note = (
        f"Nightly copies on the volume: **{len(kept)}** (newest `{kept[0].name}`)."
        if kept
        else "Nightly copies on the volume: none yet (the first is made within an hour of starting)."
    )
    if upload is None:
        await i.followup.send(
            "⚠️ The database is too big to send through Discord (over 9 MB compressed). " + note,
            ephemeral=True,
        )
        return
    name, data = upload
    await i.followup.send(
        "🗄️ **Database backup.** Save this file somewhere safe: it holds every ticket, note and setting.\n-# "
        + note,
        file=snapshots.as_file(name, data),
        ephemeral=True,
    )


@bot.tree.command(name="dashboard", description="Open the server setup dashboard")
@app_commands.default_permissions(manage_guild=True)
async def dashboard(i: discord.Interaction):
    await i.response.defer(ephemeral=True)
    if not _dashboard_access(i):
        return await i.followup.send(
            "🔒 Dashboard access requires the configured Owner or Co-owner role. The server owner can initialize these with `/setup roles`.",
            ephemeral=True,
        )
    if not i.guild:
        return await i.followup.send("❌ The dashboard can only be opened inside a server.", ephemeral=True)
    view = DashboardView(bot.database, settings.owner_id)
    await i.followup.send(embed=view.dashboard_embed(i.guild), view=view, ephemeral=True)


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


async def _require_staff_prefix(ctx, require_staff: bool = True) -> bool:
    """Gate a prefix command on the roles selected by /setup roles."""
    if _prefix_privileged(ctx, require_staff):
        return True
    await ctx.send(_access_notice(ctx.guild))
    return False


def _hierarchy_error(guild, author, member, me) -> str | None:
    """Shared safety checks for every prefix moderation action."""
    if member.id == author.id:
        return "❌ You cannot target yourself with a moderation action."
    if member.id == guild.owner_id:
        return "❌ The server owner cannot be moderated."
    if author.id != guild.owner_id and member.top_role >= author.top_role:
        return "❌ That member has an equal or higher role than you."
    if me is None or member.top_role >= me.top_role:
        return "❌ My bot role must be above that member."
    return None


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


@bot.command(name="ping", help="Check that the bot answers.")
async def prefix_ping(ctx):
    await ctx.send(f"🏓 Pong! Gateway latency {round(bot.latency * 1000)} ms.")


@bot.command(name="whois", help="Show a member's account age, join date, roles, and records.")
async def prefix_whois(ctx, member: discord.Member):
    if not ctx.guild:
        return await ctx.send("❌ Member details are only available inside a server.")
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


@bot.command(name="warn", help="Record a moderation warning (staff only).")
async def prefix_warn(ctx, member: discord.Member, *, reason: str):
    if not await _require_staff_prefix(ctx):
        return
    problem = _hierarchy_error(ctx.guild, ctx.author, member, ctx.guild.me)
    if problem and "bot role" not in problem:
        return await ctx.send(problem)
    body = discord.utils.escape_markdown(reason)[:450]
    bot.database.audit(ctx.guild.id, ctx.channel.id, ctx.author.id, "warn", f"member={member.id}; {body}")
    await ctx.send(
        embed=embed(
            "💙 Warning recorded", f"⚠️ A warning was recorded for {member.mention}.\n\n**Reason:** {body}"
        )
    )


@bot.command(name="timeout", help="Time a member out for 1 minute to 28 days (staff only).")
async def prefix_timeout(ctx, member: discord.Member, minutes: int, *, reason: str = "No reason provided"):
    if not await _require_staff_prefix(ctx):
        return
    problem = _hierarchy_error(ctx.guild, ctx.author, member, ctx.guild.me)
    if problem:
        return await ctx.send(problem)
    if not 1 <= minutes <= 40320:
        return await ctx.send("❌ Timeout length must be between 1 and 40320 minutes (28 days).")
    body = discord.utils.escape_markdown(reason)[:450]
    try:
        await member.timeout(
            discord.utils.utcnow() + timedelta(minutes=minutes), reason=f"{reason} • Moderator: {ctx.author}"
        )
    except discord.Forbidden:
        return await ctx.send("❌ Discord denied the timeout. Check Moderate Members and role hierarchy.")
    bot.database.audit(
        ctx.guild.id,
        ctx.channel.id,
        ctx.author.id,
        "timeout",
        f"member={member.id}; minutes={minutes}; {body}",
    )
    await ctx.send(
        embed=embed(
            "💙 Member timed out",
            f"⏳ {member.mention} was timed out for **{minutes} minute(s)**.\n\n**Reason:** {body}",
        )
    )


@bot.command(name="untimeout", help="End a member's timeout early (staff only).")
async def prefix_untimeout(ctx, member: discord.Member, *, reason: str = "No reason provided"):
    if not await _require_staff_prefix(ctx):
        return
    if member.timed_out_until is None:
        return await ctx.send("ℹ️ That member is not timed out right now.")
    if member.id == ctx.author.id or member.id == ctx.guild.owner_id:
        return await ctx.send("❌ You cannot change your own timeout or the server owner's.")
    try:
        await member.timeout(None, reason=f"{reason} • Moderator: {ctx.author}")
    except discord.Forbidden:
        return await ctx.send("❌ Discord denied the change. Check Moderate Members and role hierarchy.")
    body = discord.utils.escape_markdown(reason)[:450]
    bot.database.audit(
        ctx.guild.id, ctx.channel.id, ctx.author.id, "untimeout", f"member={member.id}; {body}"
    )
    await ctx.send(
        embed=embed("💙 Timeout lifted", f"🔓 {member.mention} can talk again.\n\n**Reason:** {body}")
    )


@bot.command(name="kick", help="Remove a member with a recorded reason (staff only).")
async def prefix_kick(ctx, member: discord.Member, *, reason: str = "No reason provided"):
    if not await _require_staff_prefix(ctx):
        return
    problem = _hierarchy_error(ctx.guild, ctx.author, member, ctx.guild.me)
    if problem:
        return await ctx.send(problem)
    body = discord.utils.escape_markdown(reason)[:450]
    try:
        await member.kick(reason=f"{reason} • Moderator: {ctx.author}")
    except discord.Forbidden:
        return await ctx.send("❌ Discord denied the kick. Check Kick Members and role hierarchy.")
    bot.database.audit(ctx.guild.id, ctx.channel.id, ctx.author.id, "kick", f"member={member.id}; {body}")
    await ctx.send(
        embed=embed(
            "💙 Member kicked", f"✅ {member.mention} was removed from the server.\n\n**Reason:** {body}"
        )
    )


@bot.command(name="ban", help="Ban a member with a recorded reason (staff only).")
async def prefix_ban(ctx, member: discord.Member, *, reason: str = "No reason provided"):
    if not await _require_staff_prefix(ctx):
        return
    problem = _hierarchy_error(ctx.guild, ctx.author, member, ctx.guild.me)
    if problem:
        return await ctx.send(problem)
    body = discord.utils.escape_markdown(reason)[:450]
    try:
        await member.ban(reason=f"{reason} • Moderator: {ctx.author}", delete_message_seconds=0)
    except discord.Forbidden:
        return await ctx.send("❌ Discord denied the ban. Check Ban Members and role hierarchy.")
    bot.database.audit(ctx.guild.id, ctx.channel.id, ctx.author.id, "ban", f"member={member.id}; {body}")
    await ctx.send(
        embed=embed(
            "💙 Member banned", f"🔨 {member.mention} was banned from the server.\n\n**Reason:** {body}"
        )
    )


@bot.command(name="unban", help="Lift a ban by user ID (staff only).")
async def prefix_unban(ctx, user_id: int, *, reason: str = "No reason provided"):
    if not await _require_staff_prefix(ctx):
        return
    try:
        entry = await ctx.guild.fetch_ban(discord.Object(id=int(user_id)))
    except discord.NotFound:
        return await ctx.send("ℹ️ That user is not banned in this server.")
    except discord.Forbidden:
        return await ctx.send("❌ I cannot read the ban list. Check the Ban Members permission.")
    try:
        await ctx.guild.unban(entry.user, reason=f"{reason} • Moderator: {ctx.author}")
    except discord.Forbidden:
        return await ctx.send("❌ Discord denied the unban. Check the Ban Members permission.")
    body = discord.utils.escape_markdown(reason)[:450]
    bot.database.audit(
        ctx.guild.id, ctx.channel.id, ctx.author.id, "unban", f"member={entry.user.id}; {body}"
    )
    await ctx.send(
        embed=embed("💙 Ban lifted", f"♻️ {entry.user} can join the server again.\n\n**Reason:** {body}")
    )


@bot.command(name="modlog", help="Show a member's recorded moderation history (staff only).")
async def prefix_modlog(ctx, member: discord.Member):
    if not await _require_staff_prefix(ctx):
        return
    rows = bot.database.member_history(ctx.guild.id, member.id)
    detail = embed("🧾 Moderation history", f"Recorded actions against {member.mention}, newest first.")
    detail.add_field(
        name=f"Records ({len(rows)})",
        value="\n".join(moderation_history_lines(rows)) or "Nothing recorded for this member.",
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


@bot.command(name="slowmode", help="Set this channel's slowmode in seconds (staff only, 0 disables).")
async def prefix_slowmode(ctx, seconds: int, *, reason: str = "No reason provided"):
    if not await _require_staff_prefix(ctx):
        return
    if not isinstance(ctx.channel, discord.TextChannel):
        return await ctx.send("❌ Slowmode needs a normal text channel.")
    if not 0 <= seconds <= 21600:
        return await ctx.send(
            "❌ Slowmode must be between 0 and 21600 seconds (6 hours). Use 0 to turn it off."
        )
    try:
        await ctx.channel.edit(slowmode_delay=seconds, reason=f"{reason} • Moderator: {ctx.author}")
    except (discord.Forbidden, discord.HTTPException):
        return await ctx.send("❌ I cannot change this channel's slowmode. Check Manage Channels.")
    bot.database.audit(
        ctx.guild.id,
        ctx.channel.id,
        ctx.author.id,
        "slowmode",
        f"seconds={seconds}; {discord.utils.escape_markdown(reason)[:400]}",
    )
    state = "turned off" if seconds == 0 else f"set to **{seconds}** second(s)"
    await ctx.send(embed=embed("🐌 Slowmode updated", f"Slowmode in {ctx.channel.mention} is now {state}."))


@setup_group.command(name="roles", description="Choose the five staff roles")
@app_commands.default_permissions(administrator=True)
@server_owner_only()
@app_commands.describe(
    owner_role="Owner staff role",
    co_owner_role="Co-owner staff role",
    head_admin_role="Head administrator staff role",
    admin_role="Administrator staff role",
    moderator_role="Moderator staff role",
)
async def setup_roles(
    i: discord.Interaction,
    owner_role: discord.Role,
    co_owner_role: discord.Role,
    head_admin_role: discord.Role,
    admin_role: discord.Role,
    moderator_role: discord.Role,
):
    await i.response.defer(ephemeral=True)
    roles = {
        "owner_role": owner_role,
        "co_owner_role": co_owner_role,
        "head_admin_role": head_admin_role,
        "admin_role": admin_role,
        "moderator_role": moderator_role,
    }
    invalid = [
        role.mention
        for role in roles.values()
        if role.guild.id != i.guild.id or role.is_default() or role.managed
    ]
    if invalid:
        return await i.followup.send(
            embed=embed("💙 Role setup not saved", "❌ These roles cannot be used: " + ", ".join(invalid)),
            ephemeral=True,
        )
    if len({role.id for role in roles.values()}) != len(roles):
        return await i.followup.send(
            embed=embed("💙 Role setup not saved", "❌ Each permission level must use a different role."),
            ephemeral=True,
        )
    bot.database.upsert_config(i.guild.id, **{name: role.id for name, role in roles.items()})
    e = embed(
        f"💙 {BRAND_SHORT} • Permission roles saved",
        "✅ Staff access roles are now configured for this server.",
        BLUE,
    )
    e.add_field(name="👑 Owner", value=owner_role.mention, inline=True)
    e.add_field(name="🤝 Co-owner", value=co_owner_role.mention, inline=True)
    e.add_field(name="🛡️ Head admin", value=head_admin_role.mention, inline=True)
    e.add_field(name="⚙️ Admin", value=admin_role.mention, inline=True)
    e.add_field(name="🔨 Moderator", value=moderator_role.mention, inline=True)
    e.set_footer(text=f"{BRAND_SHORT} • Permission configuration • Changes saved to SQLite")
    await i.followup.send(embed=e, ephemeral=True)


@setup_group.command(name="logo", description="Set the picture shown on panels and messages")
@app_commands.default_permissions(manage_guild=True)
@app_commands.guild_only()
@admin()
@app_commands.describe(
    image="PNG, JPEG, GIF, or WebP picture up to 512 KB",
    clear="Remove the uploaded picture and go back to the bundled SpinBack mark",
)
async def setup_logo(i: discord.Interaction, image: discord.Attachment | None = None, clear: bool = False):
    """Store this server's own logo, or drop it and fall back to the bundled SpinBack mark."""
    g = guild(i)
    await i.response.defer(ephemeral=True)
    if clear:
        removed = bot.database.clear_guild_logo(g.id)
        bot.database.upsert_config(g.id, panel_fingerprint=None)
        await bot.refresh_guild_panel(g)
        note = "Your uploaded picture was removed" if removed else "This server never uploaded a picture"
        return await i.followup.send(
            f"✅ {note}. Panels and messages use the bundled SpinBack mark again.", ephemeral=True
        )
    if image is None:
        return await i.followup.send(
            "❓ Attach a picture to use as this server's logo, or set `clear: True` to go back to the bundled mark.",
            ephemeral=True,
        )
    if image.size > logo.MAX_LOGO_BYTES:
        return await i.followup.send(
            f"❌ That picture is {image.size // 1024} KB. Keep logos under {logo.MAX_LOGO_KB} KB.",
            ephemeral=True,
        )
    try:
        data = await image.read()
    except discord.DiscordException:
        return await i.followup.send(
            "❌ Discord did not hand over that attachment. Try uploading it again.", ephemeral=True
        )
    try:
        data, filename, content_type = logo.validate_upload(data)
    except logo.LogoRejected as error:
        return await i.followup.send(f"❌ {error}", ephemeral=True)
    bot.database.set_guild_logo(g.id, data, filename, content_type, i.user.id)
    bot.database.upsert_config(g.id, panel_fingerprint=None)
    await bot.refresh_guild_panel(g)
    try:
        await bot.rules.refresh_panel(g)
    except Exception:
        log.exception("Could not refresh the rules panel in guild %s after a logo change", g.id)
    preview = embed(
        f"🎨 {BRAND_SHORT} • Server logo saved",
        f"Every panel and message on **{g.name}** now carries this picture. Servers that never upload one keep the bundled SpinBack mark.",
        BLUE,
    )
    preview.add_field(
        name="📷 Picture", value=f"{image.filename} • {len(data) // 1024} KB • {content_type}", inline=False
    )
    preview.set_image(url=logo.logo_url(filename))
    preview.set_footer(
        text="Posted panels were refreshed; run /setup tickets or /rules post to publish one that is not posted yet"
    )
    await i.followup.send(embed=preview, file=logo.logo_file(g.id, bot.database), ephemeral=True)


@setup_group.command(name="status", description="See which parts of setup are done")
@app_commands.default_permissions(manage_guild=True)
@app_commands.guild_only()
@admin()
async def setup_status(interaction: discord.Interaction) -> None:
    """Report the saved setup so a new server knows exactly what to run next."""
    guild = interaction.guild
    if guild is None:
        return await interaction.response.send_message(
            "❌ Setup only applies inside a server.", ephemeral=True
        )
    config = bot.database.config(guild.id)
    labels = ("Owner", "Co-owner", "Head admin", "Admin", "Moderator")
    role_lines = []
    for field, label in zip(bot.database.PERMISSION_ROLE_FIELDS, labels, strict=True):
        role_id = config[field] if config else None
        role_lines.append(
            f"{'✅' if role_id else '❌'} {label}: " + (f"<@&{int(role_id)}>" if role_id else "not set")
        )

    def mark(name: str, ok: bool) -> str:
        return f"{'✅' if ok else '❌'} {name}"

    places = [
        mark("Moderation log channel", bool(config and config["logs_channel"])),
        mark("Report channel", bool(config and config["report_channel"])),
        mark("Ticket category", bool(config and config["ticket_category"])),
        mark("Welcome channel", bool(config and config["welcome_channel"])),
        mark("Staff dashboard panel", bool(config and config["panel_channel"])),
        mark("Anti-links protection", bool(config and config["anti_links_enabled"])),
        mark("Server logo: " + logo.source_label(guild.id, bot.database), True),
    ]
    missing = bot.database.missing_permission_roles(guild.id)
    if missing:
        nxt = (
            "The server owner must run /setup roles and pick all five staff roles — until then no staff "
            "command works for anyone but the server owner."
        )
    else:
        nxt = "All staff roles are saved. Staff commands now answer only members holding one of them."
    result = embed(
        f"🩺 Setup status — {guild.name}",
        "Everything the bot needs is configured with slash commands, and staff access comes from the roles below.",
    )
    result.add_field(name="Staff roles", value="\n".join(role_lines), inline=False)
    result.add_field(name="Places", value="\n".join(places), inline=False)
    result.add_field(name="Next step", value=nxt, inline=False)
    result.set_footer(text="Run /setup roles, /setup tickets, or /setup welcomer to fill in what is missing.")
    await interaction.response.send_message(embed=result, ephemeral=True)


@bot.tree.command(name="verifypanel", description="Post the verification panel")
@app_commands.default_permissions(manage_guild=True)
@app_commands.guild_only()
@admin()
@app_commands.describe(
    channel="Text channel where the public panel will appear",
    role="Role granted after successful verification",
)
async def verifypanel(i: discord.Interaction, channel: discord.TextChannel, role: discord.Role):
    if role.is_default():
        return await i.response.send_message(
            "❌ You cannot use @everyone as the verification role.", ephemeral=True
        )
    if not i.guild.me or role >= i.guild.me.top_role:
        return await i.response.send_message(
            f"❌ Move {BRAND_SHORT}'s bot role above the verification role first.", ephemeral=True
        )
    panel = embed(
        f"💙 {BRAND_SHORT} • Secure Verification",
        "✨ Complete the short verification check to unlock the server.\n\n📜 Rules confirmation\n✅ Verified role for eligible members\n\nDiscord-wide moderation history is private and unavailable to bots.",
        BLUE,
    )
    panel.add_field(
        name="🔐 Verification steps",
        value="1️⃣ Start verification\n2️⃣ Review your result\n3️⃣ Confirm the rules\n4️⃣ Receive access",
        inline=False,
    )
    panel.add_field(
        name="💬 Need help?", value="If you need help, please open a support ticket.", inline=False
    )
    panel.set_footer(text=f"{BRAND_SHORT} • Secure, fair, Discord-only verification")
    await i.response.defer(ephemeral=True)
    message = await channel.send(embed=panel, view=VerifyPanel(bot.database))
    bot.database.upsert_config(
        i.guild.id, verify_panel_channel=channel.id, verify_panel_message=message.id, verify_role=role.id
    )
    await i.followup.send(
        embed=embed(
            "💙 Verification panel created", f"✅ Panel posted in {channel.mention}.\n🎭 Role: {role.mention}"
        ),
        ephemeral=True,
    )


@ticket_group.command(name="add", description="Give a member access to this ticket")
@app_commands.default_permissions(manage_messages=True)
@staff()
@app_commands.describe(user="Member who should see and reply in this ticket")
async def ticket_add(i: discord.Interaction, user: discord.Member):
    if not isinstance(i.channel, discord.TextChannel) or not is_ticket(i.channel):
        return await i.response.send_message("❌ This only works inside an active ticket.", ephemeral=True)
    row = bot.database.ticket_by_channel(i.channel.id)
    if not row:
        return await i.response.send_message(
            "⚠️ This ticket is already closed or unavailable.", ephemeral=True
        )
    if user.bot:
        return await i.response.send_message("❌ Bots cannot be added to tickets.", ephemeral=True)
    if i.channel.permissions_for(user).view_channel:
        return await i.response.send_message(f"ℹ️ {user.mention} can already see this ticket.", ephemeral=True)
    await i.response.defer(ephemeral=True)
    try:
        await i.channel.set_permissions(
            user,
            overwrite=discord.PermissionOverwrite(
                view_channel=True, send_messages=True, read_message_history=True, attach_files=True
            ),
            reason=f"Added to ticket by {i.user}",
        )
    except discord.Forbidden:
        return await i.followup.send(
            "❌ I cannot add that member. Check that I have Manage Channels and Manage Permissions.",
            ephemeral=True,
        )
    bot.database.audit(
        i.guild.id, row["ticket_id"], i.user.id, "member_added", json.dumps({"member_id": user.id})
    )
    await i.channel.send(
        f"➕ {user.mention} was added to this ticket by {i.user.mention}.",
        allowed_mentions=discord.AllowedMentions(users=[user]),
    )
    await i.followup.send(f"✅ Added {user.mention} to this ticket.", ephemeral=True)


@ticket_group.command(name="remove", description="Remove a member from this ticket")
@app_commands.default_permissions(manage_messages=True)
@staff()
@app_commands.describe(user="Member who should lose access to this ticket")
async def ticket_remove(i: discord.Interaction, user: discord.Member):
    if not isinstance(i.channel, discord.TextChannel) or not is_ticket(i.channel):
        return await i.response.send_message("❌ This only works inside an active ticket.", ephemeral=True)
    row = bot.database.ticket_by_channel(i.channel.id)
    if not row:
        return await i.response.send_message(
            "⚠️ This ticket is already closed or unavailable.", ephemeral=True
        )
    if user.id == row["owner_id"]:
        return await i.response.send_message("❌ You cannot remove the ticket owner.", ephemeral=True)
    if i.guild.me and user.id == i.guild.me.id:
        return await i.response.send_message("❌ I need to stay in the ticket to run it.", ephemeral=True)
    await i.response.defer(ephemeral=True)
    try:
        await i.channel.set_permissions(
            user,
            overwrite=discord.PermissionOverwrite(
                view_channel=False, send_messages=False, read_message_history=False
            ),
            reason=f"Removed from ticket by {i.user}",
        )
    except discord.Forbidden:
        return await i.followup.send(
            "❌ I cannot remove that member. Check that I have Manage Channels and Manage Permissions.",
            ephemeral=True,
        )
    bot.database.audit(
        i.guild.id, row["ticket_id"], i.user.id, "member_removed", json.dumps({"member_id": user.id})
    )
    await i.followup.send(f"✅ Removed {user.mention} from this ticket.", ephemeral=True)


wipe_group = app_commands.Group(name="wipe", description="Plan and announce wipes")
bot.tree.add_command(wipe_group)


def _wipe_embed(title: str, rows: list, empty: str):
    """Shared listing embed for the wipe commands and the !wipe prefix command."""
    upcoming, past, hidden = wipe_sections(rows)
    result = embed(
        title,
        f"**{len(rows)}** wipe{'s' if len(rows) != 1 else ''} on file. Times below follow each member's own timezone.",
    )
    result.add_field(name="Next wipes", value="\n".join(upcoming) or empty, inline=False)
    if past:
        result.add_field(name="Already wiped", value="\n".join(past), inline=False)
    if hidden:
        result.set_footer(text=f"…and {hidden} more not shown. Raise the limit to see them.")
    return result


@wipe_group.command(name="config", description="Open the wipe settings")
@app_commands.default_permissions(manage_guild=True)
@app_commands.guild_only()
@admin()
async def wipe_config(i: discord.Interaction):
    if not i.guild:
        return await i.response.send_message("❌ The wipe panel only works inside a server.", ephemeral=True)
    view = WipeDashboardView(bot.wipes, i.guild.id, i.user.id, i.guild)
    await i.response.send_message(embed=view.panel(), view=view, ephemeral=True)


@wipe_group.command(name="add", description="Schedule a wipe")
@app_commands.default_permissions(manage_guild=True)
@app_commands.guild_only()
@admin()
@app_commands.describe(
    region="Region code such as EU or NA",
    when="When the wipe happens: +3h, 2026-12-01 18:00 (UTC), or a Unix timestamp",
    title="What this wipe is, for example Weekly wipe",
)
async def wipe_add(i: discord.Interaction, region: str, when: str, title: str):
    if not i.guild:
        return await i.response.send_message(
            "❌ Wipes can only be scheduled inside a server.", ephemeral=True
        )
    try:
        row = bot.wipes.schedule(i.guild.id, region=region, title=title, when_text=when, actor_id=i.user.id)
    except ValueError as error:
        return await i.response.send_message(f"❌ {error}", ephemeral=True)
    moment = parse_wipe_time(row["scheduled_at"])
    stamp = f"<t:{int(moment.timestamp())}:F>" if moment else "soon"
    result = embed(
        "🌍 Wipe scheduled",
        f"**{row['title']}** for {row['region']} at {stamp} ({row['wipe_id']}).\n\nPost it with /wipe announce, or let automatic posting handle it.",
    )
    result.set_footer(text="Members can read the schedule with /wipe list or !wipe.")
    await i.response.send_message(embed=result, ephemeral=True)


@wipe_group.command(name="list", description="Show scheduled wipes")
@app_commands.guild_only()
@app_commands.default_permissions(manage_messages=True)
@app_commands.describe(limit="How many wipes to show (1–50)")
async def wipe_list(i: discord.Interaction, limit: app_commands.Range[int, 1, 50] = 15):
    if not i.guild:
        return await i.response.send_message("❌ Wipe schedules only exist inside a server.", ephemeral=True)
    rows = bot.wipes.listing(i.guild.id, limit=int(limit))
    await i.response.send_message(
        embed=_wipe_embed(
            f"🌍 Wipe schedule — {i.guild.name}",
            rows,
            "Nothing is scheduled yet. Staff can add one with /wipe add.",
        ),
        ephemeral=True,
    )


@wipe_group.command(name="remove", description="Delete a scheduled wipe")
@app_commands.default_permissions(manage_guild=True)
@app_commands.guild_only()
@admin()
@app_commands.describe(wipe_id="Start typing to pick a scheduled wipe, or paste its ID")
async def wipe_remove(i: discord.Interaction, wipe_id: str):
    if not i.guild:
        return await i.response.send_message("❌ Wipes can only be managed inside a server.", ephemeral=True)
    row = bot.database.wipe(i.guild.id, wipe_id)
    if not row:
        return await i.response.send_message(
            "⚠️ I could not find that wipe in this server. Pick one from the autocomplete list.",
            ephemeral=True,
        )

    async def confirmed(interaction: discord.Interaction) -> None:
        removed = bot.wipes.cancel(i.guild.id, row["wipe_id"], interaction.user.id)
        if not removed:
            return await interaction.response.edit_message(
                embed=embed("⚠️ Already gone", "That wipe was removed before this button was pressed."),
                view=None,
            )
        await interaction.response.edit_message(
            embed=embed(
                "🗑️ Wipe removed", f"**{removed['title']}** ({removed['wipe_id']}) is no longer scheduled."
            ),
            view=None,
        )

    prompt = embed(
        "🗑️ Delete this wipe?",
        f"**{row['title']}** for {row['region']}, scheduled {timestamp_marker(row['scheduled_at'])} ({row['wipe_id']}).\n\nThis cannot be undone.",
    )
    prompt.set_footer(text="Only you can answer this prompt, and it expires after 90 seconds.")
    view = ConfirmView(confirmed, author_id=i.user.id, confirm_label="Delete this wipe")
    await i.response.send_message(embed=prompt, view=view, ephemeral=True)
    view.message = await i.original_response()


@wipe_remove.autocomplete("wipe_id")
async def wipe_remove_autocomplete(i: discord.Interaction, current: str):
    if not i.guild:
        return []
    return [
        app_commands.Choice(name=label, value=value)
        for label, value in build_choices(
            bot.database.wipes(i.guild.id, limit=25),
            ("region", "title", "scheduled_at"),
            "wipe_id",
            current,
        )
    ]


@wipe_group.command(name="announce", description="Announce a wipe now")
@app_commands.default_permissions(manage_guild=True)
@app_commands.guild_only()
@admin()
@app_commands.describe(wipe_id="Start typing to pick a wipe, or paste its ID")
async def wipe_announce(i: discord.Interaction, wipe_id: str):
    if not i.guild:
        return await i.response.send_message(
            "❌ Wipes can only be announced inside a server.", ephemeral=True
        )
    row = bot.database.wipe(i.guild.id, wipe_id)
    if not row:
        return await i.response.send_message(
            "⚠️ I could not find that wipe in this server. Pick one from the autocomplete list.",
            ephemeral=True,
        )
    await i.response.defer(ephemeral=True)
    result = await bot.wipes.announce_one(i.guild, row, actor_id=i.user.id)
    await i.followup.send(result["message"], ephemeral=True)


@wipe_announce.autocomplete("wipe_id")
async def wipe_announce_autocomplete(i: discord.Interaction, current: str):
    if not i.guild:
        return []
    return [
        app_commands.Choice(name=label, value=value)
        for label, value in build_choices(
            bot.database.wipes(i.guild.id, limit=25),
            ("region", "title", "scheduled_at"),
            "wipe_id",
            current,
        )
    ]


@bot.command(name="wipe", help="Show every wipe this server has scheduled (staff only).")
async def prefix_wipe(ctx, limit: int = 15):
    if not ctx.guild:
        return await ctx.send("❌ Wipe schedules only exist inside a server.")
    if not await _require_staff_prefix(ctx):
        return
    count = max(1, min(int(limit), 50))
    rows = bot.wipes.listing(ctx.guild.id, limit=count)
    await ctx.send(
        embed=_wipe_embed(
            f"🌍 Wipe schedule — {ctx.guild.name}",
            rows,
            "Nothing is scheduled yet. Staff can add one with /wipe add.",
        )
    )


info_group = app_commands.Group(name="info", description="Server, member and bot info")
bot.tree.add_command(info_group)
register_info_commands(bot, info_group)


@info_group.command(name="server", description="Show this server's members, channels and roles")
@app_commands.checks.cooldown(5, 60.0, key=lambda i: (i.guild_id, i.user.id))
async def info_server(i: discord.Interaction):
    g = i.guild
    if not g:
        return await i.response.send_message(
            "❌ This command can only be used inside a server.", ephemeral=True
        )
    owner = g.owner.mention if g.owner else f"<@{g.owner_id}>"
    created = discord.utils.format_dt(g.created_at, style="F")
    member_count = g.member_count or len(g.members)
    bots = sum(1 for member in g.members if member.bot)
    humans = max(0, member_count - bots)
    text_channels = len(g.text_channels)
    voice_channels = len(g.voice_channels)
    categories = len(g.categories)
    role_count = max(0, len(g.roles) - 1)
    icon = g.icon.url if g.icon else None
    e = embed(
        f"💙 {g.name} • Server information",
        "✨ A detailed overview of this Discord server.",
        BLUE,
    )
    if icon:
        e.set_thumbnail(url=icon)
    e.add_field(name="👑 Owner", value=owner, inline=True)
    e.add_field(name="🆔 Server ID", value=f"`{g.id}`", inline=True)
    e.add_field(name="📅 Created", value=created, inline=True)
    e.add_field(
        name="👥 Members",
        value=f"`{member_count:,}` total\n`{humans:,}` humans • `{bots:,}` bots",
        inline=True,
    )
    e.add_field(
        name="💬 Channels",
        value=f"`{text_channels}` text\n`{voice_channels}` voice\n`{categories}` categories",
        inline=True,
    )
    e.add_field(name="🎭 Roles", value=f"`{role_count}` custom roles", inline=True)
    e.add_field(
        name="🚀 Boosts",
        value=f"Level `{g.premium_tier}`\n`{g.premium_subscription_count or 0}` boosts",
        inline=True,
    )
    mfa_status = "Enabled" if g.mfa_level else "Not required"
    e.add_field(
        name="🛡️ Security",
        value=f"Verification: `{g.verification_level.name.title()}`\n2FA moderation: `{mfa_status}`",
        inline=True,
    )
    e.add_field(name="🧩 Server features", value=f"`{len(g.features)}` enabled Discord features", inline=True)
    e.set_footer(text=f"{BRAND_SHORT} • Server information")
    await i.response.send_message(embed=e)


roles_group = app_commands.Group(name="roles", description="Post the role directory")
bot.tree.add_command(roles_group)


@roles_group.command(name="setchannel", description="Post the role directory in a channel")
@app_commands.default_permissions(manage_guild=True)
@app_commands.guild_only()
@admin()
@app_commands.describe(channel="Text channel where the role directory should be posted")
async def roles_setchannel(i: discord.Interaction, channel: discord.TextChannel):
    roles = [role for role in i.guild.roles if not role.is_default()]
    roles.sort(key=lambda role: role.position, reverse=True)
    lines = [f"{role.mention} — {len(role.members)} members" for role in roles]
    description = "\n".join(lines)[:4000] if lines else "No custom roles found."
    e = embed(
        f"💙 {BRAND_SHORT} • Server role directory",
        "✨ All custom server roles, arranged from highest to lowest.\n\n" + description,
        BLUE,
    )
    e.set_footer(text=f"{len(roles)} custom roles • {BRAND_NAME}")
    await i.response.defer(ephemeral=True)
    try:
        await channel.send(embed=e)
    except discord.Forbidden:
        return await i.followup.send("❌ I cannot post in that channel.", ephemeral=True)
    await i.followup.send(f"✅ Role directory posted in {channel.mention}.", ephemeral=True)


@setup_group.command(name="tickets", description="Set up ticket channels and post the support panel")
@app_commands.default_permissions(manage_guild=True)
@admin()
@app_commands.describe(
    panel_channel="Public channel for the support panel",
    logs_channel="Private channel for ticket logs",
    category="Category used for newly opened tickets",
    inactivity_hours="Hours before the ticket inactivity reminder (1–720)",
)
async def setup_tickets(
    i,
    panel_channel: discord.TextChannel,
    logs_channel: discord.TextChannel,
    category: discord.CategoryChannel,
    inactivity_hours: app_commands.Range[int, 1, 720],
):
    await i.response.defer(ephemeral=True)
    g = guild(i)
    previous = bot.database.config(g.id)
    bot.database.upsert_config(
        g.id,
        panel_channel=panel_channel.id,
        logs_channel=logs_channel.id,
        ticket_category=category.id,
        inactivity_hours=inactivity_hours,
    )
    message = None
    panel = support_panel(bot.tickets, g, bot.database)
    if previous and previous["panel_channel"] == panel_channel.id and previous["panel_message"]:
        try:
            message = await publish_support_panel(panel_channel, panel, previous["panel_message"])
        except discord.DiscordException:
            return await i.followup.send(
                "❌ I could not update the existing panel. Check Manage Messages and Embed Links permissions.",
                ephemeral=True,
            )
    if message is None:
        try:
            message = await panel_channel.send(view=panel)
        except discord.Forbidden:
            return await i.followup.send(
                "⚠️ Settings were saved, but I could not post the support panel. Grant the bot View Channel, Send Messages, and Embed Links in the panel channel, then retry `/setup tickets`.",
                ephemeral=True,
            )
        except discord.HTTPException as error:
            log.exception("Could not publish the support panel in guild %s: %s", g.id, error)
            return await i.followup.send(
                "⚠️ Settings were saved, but Discord could not post the panel. Please retry in a moment or ask an admin to check bot permissions.",
                ephemeral=True,
            )
    bot.database.upsert_config(g.id, panel_message=message.id, panel_fingerprint=panel.fingerprint())
    await i.followup.send(
        f"✅ {BRAND_SHORT} support panel updated in {panel_channel.mention}; logs go to {logs_channel.mention}.",
        ephemeral=True,
    )


@setup_group.command(name="welcomer", description="Choose the welcome, links, shop and verify channels")
@app_commands.default_permissions(manage_guild=True)
@admin()
@app_commands.describe(
    welcome_channel="Channel for new-member greetings",
    link_channel="Channel containing server links",
    bot_commands_channel="Channel for bot commands",
    shop_channel="Channel for store information",
    verify_channel="Channel for verification guidance",
)
async def setup_welcomer(
    i,
    welcome_channel: discord.TextChannel,
    link_channel: discord.TextChannel,
    bot_commands_channel: discord.TextChannel,
    shop_channel: discord.TextChannel,
    verify_channel: discord.TextChannel,
):
    bot.database.upsert_config(
        guild(i).id,
        welcome_channel=welcome_channel.id,
        link_channel=link_channel.id,
        bot_commands_channel=bot_commands_channel.id,
        shop_channel=shop_channel.id,
        verify_channel=verify_channel.id,
    )
    await i.response.send_message(f"✅ Welcomer configured for {welcome_channel.mention}.", ephemeral=True)


@welcomer_group.command(name="preview", description="Preview the welcome message privately")
@app_commands.default_permissions(manage_guild=True)
@admin()
async def welcomer_preview(i):
    config = bot.database.config(guild(i).id)
    problems = missing(guild(i), config)
    if problems:
        return await i.response.send_message(
            embed=embed("⚠️ Welcomer is not set up", "\n".join(f"• {p}" for p in problems), DANGER),
            ephemeral=True,
        )
    await i.response.send_message(
        embed=welcome_embed(bot, guild(i), i.user, config),
        file=logo.logo_file(guild(i).id, bot.database),
        ephemeral=True,
    )


@welcomer_group.command(name="test", description="Send a test welcome message to the configured channel")
@app_commands.default_permissions(manage_guild=True)
@admin()
async def welcomer_test(i):
    config = bot.database.config(guild(i).id)
    problems = missing(guild(i), config)
    if problems:
        return await i.response.send_message(
            "⚠️ Welcomer is not configured correctly. Run `/dashboard` and choose Welcome system to review the channel selections.",
            ephemeral=True,
        )
    channel = guild(i).get_channel(config["welcome_channel"])
    if not isinstance(channel, discord.TextChannel):
        return await i.response.send_message(
            "❌ The configured welcome channel is missing. Update it in `/dashboard`.", ephemeral=True
        )
    await i.response.defer(ephemeral=True)
    await channel.send(
        embed=welcome_embed(bot, guild(i), i.user, config), file=logo.logo_file(guild(i).id, bot.database)
    )
    await i.followup.send(f"✅ Welcome test sent to {channel.mention}.", ephemeral=True)


@ticket_group.command(name="claim", description="Claim this ticket")
@app_commands.default_permissions(manage_messages=True)
@staff()
async def ticket_claim(i):
    await claim(i, bot.tickets)


@ticket_group.command(name="transfer", description="Hand this ticket to another staff member")
@app_commands.default_permissions(manage_messages=True)
@staff()
@app_commands.describe(target_member="Staff member who should receive the ticket")
async def ticket_transfer(i, target_member: discord.Member):
    await claim(i, bot.tickets, target_member)


@ticket_group.command(name="requestclose", description="Ask for this ticket to be closed")
@app_commands.describe(reason="Why the ticket can be closed")
async def ticket_requestclose(i, reason: str):
    if not isinstance(i.channel, discord.TextChannel) or not is_ticket(i.channel):
        return await i.response.send_message("❌ This only works inside an active ticket.", ephemeral=True)
    row = bot.database.ticket_by_channel(i.channel.id)
    if not row:
        return await i.response.send_message(
            "⚠️ This ticket is already closed or unavailable.", ephemeral=True
        )
    is_staff = staff_member(i.user, bot.database)
    if not is_staff and not active_ticket_owner(row, i.user.id):
        return await i.response.send_message(
            "🔒 Only the ticket owner or staff can ask for closure.", ephemeral=True
        )
    if row["status"] == "close_requested":
        return await i.response.send_message("⏳ Closure has already been requested.", ephemeral=True)
    if not bot.database.request_ticket_close(row["ticket_id"], i.user.id):
        return await i.response.send_message(
            "⚠️ This ticket closed while the request was being sent.", ephemeral=True
        )
    clean_reason = discord.utils.escape_markdown(reason)[:500]
    bot.database.audit(
        guild(i).id,
        row["ticket_id"],
        i.user.id,
        "close_requested" if is_staff else "owner_close_requested",
        json.dumps({"reason": clean_reason}),
    )
    who = "A staff member" if is_staff else i.user.mention
    await i.response.send_message(
        embed=embed(
            "🔒 Closure requested", f"{who} asked for this ticket to be closed.\n\n**Reason:** {clean_reason}"
        ),
        allowed_mentions=discord.AllowedMentions.none(),
    )
    if not is_staff:
        await bot.tickets.notify_staff(
            i.guild, i.channel, row["ticket_id"], notice="The ticket owner asked to close"
        )


@ticket_group.command(name="close", description="Save the transcript and close this ticket")
@app_commands.default_permissions(manage_messages=True)
@staff()
@app_commands.describe(reason="Resolution or closure reason saved with the transcript")
async def ticket_close(i, reason: str = "No reason provided"):
    await bot.tickets.close(i, reason)


@ticket_group.command(name="priority", description="Set how urgent this ticket is")
@app_commands.default_permissions(manage_messages=True)
@staff()
@app_commands.describe(priority="Priority this ticket should be worked at")
@app_commands.choices(
    priority=[app_commands.Choice(name=PRIORITY_LABELS[value], value=value) for value in PRIORITIES]
)
async def ticket_priority(i: discord.Interaction, priority: app_commands.Choice[str]):
    if not isinstance(i.channel, discord.TextChannel) or not is_ticket(i.channel):
        return await i.response.send_message("❌ This only works inside an active ticket.", ephemeral=True)
    row = bot.database.ticket_by_channel(i.channel.id)
    if not row:
        return await i.response.send_message(
            "⚠️ This ticket is already closed or unavailable.", ephemeral=True
        )
    if row["priority"] == priority.value:
        return await i.response.send_message(
            f"ℹ️ This ticket is already **{PRIORITY_LABELS[priority.value]}**.", ephemeral=True
        )
    if not bot.database.set_priority(row["ticket_id"], priority.value, i.user.id):
        return await i.response.send_message(
            "⚠️ This ticket closed while the priority was being set.", ephemeral=True
        )
    await i.response.send_message(embed=priority_embed(priority.value, i.user))
    if await bot.tickets.sync_channel_name(i.channel, row, priority.value):
        await i.followup.send("🏷️ Renamed the channel to match its new priority.", ephemeral=True)


@ticket_group.command(name="list", description="Show open tickets, most urgent first")
@app_commands.default_permissions(manage_messages=True)
@staff()
@app_commands.checks.cooldown(5, 60.0, key=lambda i: (i.guild_id, i.user.id))
async def ticket_list(i: discord.Interaction):
    if not i.guild:
        return await i.response.send_message("❌ Open the ticket queue inside a server.", ephemeral=True)
    rows = bot.database.open_tickets(i.guild.id)
    lines, hidden = queue_overview(rows)
    result = embed(
        f"🗂️ Open ticket queue — {i.guild.name}",
        f"**{len(rows)}** open ticket{'s' if len(rows) != 1 else ''}, most urgent first, oldest at the top of each priority.",
    )
    result.add_field(
        name="Tickets",
        value="\n".join(lines) or "Nothing is open right now. 🎉",
        inline=False,
    )
    if hidden:
        result.set_footer(text=f"…and {hidden} more not shown. Clear the oldest tickets first.")
    await i.response.send_message(embed=result, ephemeral=True)


@ticket_group.command(name="note", description="Add a staff-only note to this ticket")
@app_commands.default_permissions(manage_messages=True)
@staff()
@app_commands.describe(text="Note only staff can read; the ticket owner never sees it")
async def ticket_note(i: discord.Interaction, text: str):
    if not isinstance(i.channel, discord.TextChannel) or not is_ticket(i.channel):
        return await i.response.send_message("❌ This only works inside an active ticket.", ephemeral=True)
    row = bot.database.ticket_by_channel(i.channel.id)
    if not row:
        return await i.response.send_message(
            "⚠️ This ticket is already closed or unavailable.", ephemeral=True
        )
    try:
        stored = bot.database.add_ticket_note(row["ticket_id"], i.guild.id, i.user.id, text)
    except ValueError as error:
        return await i.response.send_message(f"❌ {error}", ephemeral=True)
    await i.response.send_message(
        embed=embed(
            "🗒️ Note saved",
            f"Internal note recorded on this ticket:\n> {stored}\n\nUse /ticket notes to read the history.",
        ),
        ephemeral=True,
    )


@ticket_group.command(name="notes", description="Read this ticket's staff notes")
@app_commands.default_permissions(manage_messages=True)
@staff()
async def ticket_notes(i: discord.Interaction):
    if not isinstance(i.channel, discord.TextChannel) or not is_ticket(i.channel):
        return await i.response.send_message("❌ This only works inside an active ticket.", ephemeral=True)
    row = bot.database.ticket_by_channel(i.channel.id)
    if not row:
        return await i.response.send_message(
            "⚠️ This ticket is already closed or unavailable.", ephemeral=True
        )
    lines = note_lines(bot.database.ticket_notes(i.guild.id, row["ticket_id"]))
    result = embed("🗂️ Internal ticket notes", f"Staff-only notes on {i.channel.mention}, newest first.")
    result.add_field(
        name="Notes", value="\n".join(lines) or "No notes yet. Add one with /ticket note.", inline=False
    )
    await i.response.send_message(embed=result, ephemeral=True)


@ticket_group.command(name="stats", description="Show ticket workload, response times and top staff")
@app_commands.default_permissions(manage_messages=True)
@staff()
@app_commands.checks.cooldown(5, 60.0, key=lambda i: (i.guild_id, i.user.id))
async def ticket_stats(i: discord.Interaction):
    g = guild(i)
    if g is None:
        return await i.response.send_message(
            "❌ Statistics are only available inside a server.", ephemeral=True
        )
    await i.response.defer(ephemeral=True)
    await i.followup.send(
        embed=ticket_stats_embed(g, collect_ticket_stats(bot.database, g.id)), ephemeral=True
    )


@ticket_group.command(name="transcript", description="Get a transcript without closing the ticket")
@app_commands.default_permissions(manage_messages=True)
@staff()
@app_commands.checks.cooldown(3, 60.0, key=lambda i: (i.guild_id, i.user.id))
async def ticket_transcript(i: discord.Interaction):
    if not isinstance(i.channel, discord.TextChannel) or not is_ticket(i.channel):
        return await i.response.send_message("❌ This only works inside an active ticket.", ephemeral=True)
    await i.response.defer(ephemeral=True)
    try:
        text = await bot.tickets.transcript(i.channel)
    except discord.DiscordException:
        log.warning("Could not render an on-demand transcript for channel %s", i.channel.id)
        return await i.followup.send(
            "❌ I could not read this channel's history. Please retry.", ephemeral=True
        )
    await i.followup.send(
        f"📄 Transcript for {i.channel.mention}. The ticket stays open.",
        file=discord.File(io.BytesIO(text.encode("utf-8")), filename=f"{i.channel.name}-transcript.txt"),
        ephemeral=True,
    )


@ticket_group.command(name="summary", description="Get an AI summary of this ticket")
@app_commands.default_permissions(manage_messages=True)
@staff()
@app_commands.checks.cooldown(3, 60.0, key=lambda i: (i.guild_id, i.user.id))
async def ticket_summary(i: discord.Interaction):
    row = bot.database.ticket_by_channel(i.channel.id) if isinstance(i.channel, discord.TextChannel) else None
    if not row or not is_ticket(i.channel):
        return await i.response.send_message("❌ This only works inside an active ticket.", ephemeral=True)
    if not bot.assistant.available:
        return await i.response.send_message(
            "⚠️ The AI helper is not set up on this bot. Add a free `GROQ_API_KEY` in Railway Variables.",
            ephemeral=True,
        )
    await i.response.defer(ephemeral=True)
    try:
        text = await bot.assistant.summarise(i.channel, row)
    except Exception:
        log.exception("AI summary failed for ticket %s", row["ticket_id"])
        return await i.followup.send(
            "⚠️ The AI helper could not summarise this ticket right now. Please try again shortly.",
            ephemeral=True,
        )
    if not text:
        return await i.followup.send("⚠️ The AI helper had nothing to summarise yet.", ephemeral=True)
    await i.followup.send(embed=embed(f"🤖 Ticket {row['ticket_id']} summary", text[:4000]), ephemeral=True)


@ticket_group.command(name="draft", description="Get an AI-drafted reply to the player")
@app_commands.default_permissions(manage_messages=True)
@staff()
@app_commands.checks.cooldown(5, 60.0, key=lambda i: (i.guild_id, i.user.id))
async def ticket_draft(i: discord.Interaction):
    row = bot.database.ticket_by_channel(i.channel.id) if isinstance(i.channel, discord.TextChannel) else None
    if not row or not is_ticket(i.channel):
        return await i.response.send_message("❌ This only works inside an active ticket.", ephemeral=True)
    if not bot.assistant.available:
        return await i.response.send_message(
            "⚠️ The AI helper is not set up on this bot. Add a free `GROQ_API_KEY` in Railway Variables.",
            ephemeral=True,
        )
    await i.response.defer(ephemeral=True)
    try:
        text = await bot.assistant.draft(i.channel, row)
    except Exception:
        log.exception("AI draft failed for ticket %s", row["ticket_id"])
        return await i.followup.send(
            "⚠️ The AI helper could not draft a reply right now. Please try again shortly.", ephemeral=True
        )
    if not text:
        return await i.followup.send("⚠️ The AI helper had nothing to draft yet.", ephemeral=True)
    await i.followup.send(
        f"✏️ **Suggested reply** — copy, edit and send it yourself:\n```\n{text[:1800]}\n```", ephemeral=True
    )


@ticket_group.command(name="assistant", description="Turn the AI helper on or off in this ticket")
@app_commands.default_permissions(manage_messages=True)
@staff()
@app_commands.describe(enabled="On lets the AI helper keep answering the player until staff claim the ticket")
async def ticket_assistant(i: discord.Interaction, enabled: bool):
    row = bot.database.ticket_by_channel(i.channel.id) if isinstance(i.channel, discord.TextChannel) else None
    if not row or not is_ticket(i.channel):
        return await i.response.send_message("❌ This only works inside an active ticket.", ephemeral=True)
    if enabled:
        bot.database.resume_ticket_ai(row["ticket_id"])
    else:
        bot.database.set_ticket_ai_paused(row["ticket_id"], True)
    bot.database.audit(
        i.guild.id, row["ticket_id"], i.user.id, "ai_ticket_toggle", json.dumps({"enabled": enabled})
    )
    if enabled and row["claimed_by"]:
        note = "on, but it stays quiet while a staff member has the ticket claimed."
    elif enabled:
        note = "back on. It answers the player's next message."
    else:
        note = "off for this ticket. It also turns off by itself when staff reply here."
    await i.response.send_message(f"🤖 AI helper is {note}", ephemeral=True)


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


register_giveaway_commands(bot, giveaway_group, admin=admin)
bot.community_offers = register_community_commands(bot, admin=admin, staff=staff)


register_poll_commands(bot, poll_group, admin=admin, privileged=_privileged)


@bot.event
async def on_command_error(ctx, error):
    """Answer a failed prefix command once, in plain language."""
    if isinstance(error, commands.CommandNotFound):
        return
    prefix = settings.prefix
    if isinstance(error, commands.MissingRequiredArgument):
        await ctx.send(
            f"❌ {prefix}{ctx.command.qualified_name} still needs **{error.param.name}**. Try {prefix}help."
        )
        return
    if isinstance(error, (commands.MemberNotFound, commands.UserNotFound)):
        await ctx.send("❌ I could not find that member. Mention them, or paste their user ID.")
        return
    if isinstance(error, commands.BadArgument):
        await ctx.send(
            f"❌ That argument did not fit {prefix}{ctx.command.qualified_name}. Try {prefix}help."
        )
        return
    if isinstance(error, (commands.MissingPermissions, commands.CheckFailure)):
        await ctx.send(_access_notice(ctx.guild if ctx.guild else None))
        return
    if isinstance(error, commands.NoPrivateMessage):
        await ctx.send("❌ This only works inside a server.")
        return
    if isinstance(error, commands.CommandOnCooldown):
        await ctx.send(f"⏳ Slow down a moment — try again in {error.retry_after:.0f}s.")
        return
    log.exception("Prefix command failed", exc_info=error)
    await ctx.send("❌ That command failed. The details are in my logs.")


@bot.event
async def on_ready():
    await bot.clear_stale_guild_command_copies()


_anti_link_warning_cooldown = {}
_ANTI_LINK_COOLDOWN_SECONDS = 30


def _prune_anti_link_cooldown(now):
    cutoff = now - _ANTI_LINK_COOLDOWN_SECONDS
    for key, seen in list(_anti_link_warning_cooldown.items()):
        if seen < cutoff:
            _anti_link_warning_cooldown.pop(key, None)


async def _scan_link_message(message):
    if (
        message.author.bot
        or not message.guild
        or not isinstance(message.channel, discord.TextChannel)
        or not isinstance(message.author, discord.Member)
    ):
        return
    config = bot.database.config(message.guild.id)
    if not config or not config["anti_links_enabled"]:
        return
    member = message.author
    perms = member.guild_permissions
    bypass = set(safe_json_list(config["anti_links_bypass_roles"], int))
    allowed = set(safe_json_list(config["anti_links_allowed_roles"], int))
    if (
        member.id in {message.guild.owner_id, settings.owner_id}
        or perms.administrator
        or perms.manage_messages
        or any(r.id in bypass for r in member.roles)
    ):
        return
    if any(r.id in allowed for r in member.roles):
        return
    links = detected_external_links(
        message.content or "", tuple(safe_json_list(config["anti_links_whitelist_domains"], str))
    )
    if not links:
        return
    try:
        await message.delete(reason="Anti-links protection")
    except (discord.Forbidden, discord.NotFound, discord.HTTPException):
        log.warning("Could not delete anti-link message %s", message.id)
    mode = (
        config["anti_links_action"]
        if config["anti_links_action"] in {"delete", "delete_warn", "delete_log"}
        else "delete_warn"
    )
    key = (message.guild.id, message.channel.id, member.id)
    now = time.monotonic()
    _prune_anti_link_cooldown(now)
    if mode == "delete_log" and config["anti_links_log_channel"]:
        log_channel = message.guild.get_channel(config["anti_links_log_channel"])
        if isinstance(log_channel, discord.TextChannel):
            try:
                safe_domains = discord.utils.escape_markdown(", ".join(links))[:900]
                await log_channel.send(
                    f"🛡️ Deleted external link from {member.mention} in {message.channel.mention}. Domains: `{safe_domains}`",
                    allowed_mentions=discord.AllowedMentions.none(),
                )
            except discord.DiscordException:
                log.warning("Could not write anti-link log for %s", message.id)
    if mode == "delete_warn" and now - _anti_link_warning_cooldown.get(key, 0) > _ANTI_LINK_COOLDOWN_SECONDS:
        _anti_link_warning_cooldown[key] = now
        try:
            await message.channel.send(
                f"{member.mention}, external links are not allowed here.",
                delete_after=8,
                allowed_mentions=discord.AllowedMentions(users=[member]),
            )
        except discord.DiscordException:
            pass


@bot.event
async def on_message(message: discord.Message):
    if not message.author.bot and isinstance(message.channel, discord.TextChannel):
        await _scan_link_message(message)
        row = bot.database.ticket_by_channel(message.channel.id)
        if row:
            bot.database.mark_activity(row["ticket_id"])
            if not message.content.startswith(settings.prefix):
                bot.tickets.on_ticket_message(message, row)
        elif bot_was_tagged(message):
            await _tickets_only_hint(message)
    elif (
        not message.author.bot
        and isinstance(message.channel, discord.DMChannel)
        and not message.content.startswith(settings.prefix)
    ):
        await _tickets_only_hint(message)
    await bot.process_commands(message)


_HINT_COOLDOWN_SECONDS = 120.0
_hinted_at: dict[int, float] = {}


async def _tickets_only_hint(message: discord.Message) -> None:
    """Someone tagged or DMed the bot outside a ticket: point them to the ticket panel (rate limited)."""
    now = time.monotonic()
    if now - _hinted_at.get(message.author.id, -_HINT_COOLDOWN_SECONDS) < _HINT_COOLDOWN_SECONDS:
        return
    _hinted_at[message.author.id] = now
    where = "the support panel"
    if message.guild is not None:
        config = bot.database.config(message.guild.id)
        if config and config["panel_channel"]:
            where = f"<#{config['panel_channel']}>"
    text = (
        f"🎟️ Hi {message.author.display_name}! I only answer inside tickets. "
        f"Open one from {where} and I'll help you there straight away."
    )
    try:
        if message.guild is None:
            await message.channel.send(text)
        else:
            await message.reply(text, mention_author=False, delete_after=30)
    except discord.DiscordException:
        log.debug("Could not send the tickets-only hint to %s", message.author.id)


@bot.event
async def on_message_edit(before, after):
    if after.content != before.content:
        await _scan_link_message(after)


@bot.event
async def on_member_join(member):
    await send_welcome(bot, bot.database, member)


@bot.event
async def on_member_remove(member):
    ticket_ids = bot.database.mark_owner_left(member.guild.id, member.id)
    for ticket_id in ticket_ids:
        bot.database.audit(member.guild.id, ticket_id, 0, "owner_left")


def _wait_text(seconds: float) -> str:
    """Short human duration used by cooldown feedback."""
    total = max(1, int(round(seconds)))
    minutes, remaining = divmod(total, 60)
    return f"{minutes}m {remaining}s" if minutes else f"{remaining}s"


def command_path(command) -> str:
    """Full slash path of a command object, including its parent groups."""
    names = [getattr(command, "name", "") or ""]
    parent = getattr(command, "parent", None)
    while parent is not None:
        names.append(getattr(parent, "name", "") or "")
        parent = getattr(parent, "parent", None)
    return " ".join(name for name in reversed(names) if name)


def _help_pointer(error) -> str:
    """Link a failed command to its own help entry when the command is known."""
    command = getattr(error, "command", None)
    path = command_path(command) if command is not None else ""
    if path:
        return f" Run `/help` and type `{path}` on its panel for what it needs."
    return " Run `/help` to see what you can use."


@bot.tree.error
async def on_app_command_error(i, error):
    """Answer every failed application command with one clear, ephemeral message."""
    original = getattr(error, "original", error)
    if isinstance(original, discord.NotFound) and getattr(original, "code", None) == 10062:
        log.warning("Application interaction expired or is unknown; response could not be delivered")
        return
    expected = (
        app_commands.CommandOnCooldown,
        app_commands.MissingPermissions,
        app_commands.BotMissingPermissions,
        app_commands.NoPrivateMessage,
        app_commands.CheckFailure,
        OwnerConfigurationError,
        OwnerOnlyError,
    )
    if isinstance(error, expected):
        log.info("Application command declined: %s", error)
    else:
        log.exception("Application command failed", exc_info=error)
    if isinstance(error, app_commands.CommandOnCooldown):
        msg = f"⏳ That command is on cooldown. Try again in {_wait_text(error.retry_after)}."
    elif isinstance(original, discord.HTTPException) and original.status == 429:
        msg = "⏳ Discord rate-limited this request. Please wait a moment and try again."
    elif isinstance(error, app_commands.BotMissingPermissions):
        needed = ", ".join(error.missing_permissions) or "the required permission"
        msg = (
            f"🔒 I am missing **{needed}** here, so I cannot do that. A server administrator can grant it."
            + _help_pointer(error)
        )
    elif isinstance(error, app_commands.NoPrivateMessage):
        msg = "❌ This only works inside a server."
    elif isinstance(error, app_commands.MissingPermissions):
        msg = "🔒 You do not have the Discord permissions required for that command." + _help_pointer(error)
    elif isinstance(error, (OwnerConfigurationError, OwnerOnlyError)):
        msg = f"⚠️ {error}"
    elif (
        isinstance(error, app_commands.CheckFailure)
        and getattr(error, "command", None)
        and error.command.name == "dashboard"
    ):
        msg = "🔒 Dashboard access requires the configured Owner or Co-owner role. The server owner can initialize them with `/setup roles`."
    elif isinstance(error, StaffAccessError):
        msg = f"{error}" + _help_pointer(error)
    elif isinstance(error, app_commands.CheckFailure):
        msg = "🔒 You do not have access to this command." + _help_pointer(error)
    elif isinstance(original, RuntimeError):
        msg = f"⚠️ {error}"
    else:
        msg = (
            "❌ That command could not be completed. Check its setup, your permissions, and the bot's "
            "channel/role permissions; run `/help` for guidance."
        )
    try:
        if i.response.is_done():
            await i.followup.send(msg, ephemeral=True)
        else:
            await i.response.send_message(msg, ephemeral=True)
    except discord.NotFound:
        log.warning("Could not deliver application-command error response; interaction expired")


# --- Suggestions and reimbursement -------------------------------------------
suggestion_group = app_commands.Group(name="suggestion", description="Share and vote on ideas")
bot.tree.add_command(suggestion_group)


@suggestion_group.command(name="send", description="Suggest an idea for the server to vote on")
@app_commands.guild_only()
@app_commands.checks.cooldown(3, 600.0, key=lambda i: (i.guild_id, i.user.id))
async def suggestion_send(i: discord.Interaction):
    """Open the suggestion form; the result is posted for public voting."""
    await i.response.send_modal(SuggestionModal(bot.suggestions))


@suggestion_group.command(name="list", description="Show the newest suggestions and votes")
@app_commands.default_permissions(manage_messages=True)
@app_commands.guild_only()
@app_commands.checks.cooldown(4, 60.0, key=lambda i: (i.guild_id, i.user.id))
async def suggestion_list(i: discord.Interaction):
    if not i.guild:
        return await i.response.send_message("💡 Suggestions only exist inside a server.", ephemeral=True)
    rows = bot.suggestions.listing(i.guild.id, limit=10)
    if not rows:
        return await i.response.send_message(
            "💡 No suggestions yet. Use /suggestion send to add the first one.", ephemeral=True
        )
    counts = bot.database.suggestion_votes_many([row["suggestion_id"] for row in rows])
    panel = embed(
        f"💡 Suggestions — {i.guild.name}",
        f"The **{len(rows)}** newest ideas, newest first, with the votes they have collected.",
    )
    blocks = [suggestion_line(row, counts[row["suggestion_id"]]) for row in rows]
    fields: list[str] = []
    current = ""
    for item in blocks:
        if current and len(current) + len(item) + 2 > 1000:
            fields.append(current)
            current = ""
        current = f"{current}\n\n{item}".strip() if current else item
    if current:
        fields.append(current)
    for index, value in enumerate(fields):
        panel.add_field(
            name="Newest first" if index == 0 else f"More suggestions ({index + 1})",
            value=value[:1024],
            inline=False,
        )
    panel.set_footer(text="Vote on a suggestion in the channel where it was posted")
    await i.response.send_message(embed=panel)


@suggestion_group.command(name="config", description="Choose the suggestions channel")
@app_commands.default_permissions(manage_guild=True)
@admin()
@app_commands.guild_only()
@app_commands.describe(channel="Text channel where new suggestions should be posted for voting")
async def suggestion_config(i: discord.Interaction, channel: discord.TextChannel):
    await i.response.defer(ephemeral=True)
    bot.database.upsert_config(i.guild.id, suggestion_channel=channel.id)
    await i.followup.send(
        f"✅ Suggestions will be posted in {channel.mention}. Members submit them with the suggestion send "
        "command and everyone can vote with the buttons on each post.",
        ephemeral=True,
    )


@bot.tree.command(name="reimburse", description="Ask staff to reimburse lost items or progress")
@app_commands.guild_only()
@app_commands.checks.cooldown(3, 900.0, key=lambda i: (i.guild_id, i.user.id))
async def reimburse(i: discord.Interaction):
    """Public entry point: everyone gets the reimbursement form and a private ticket."""
    await i.response.send_modal(ReimburseModal(bot.tickets))


# --- Rules panel (SpinBack branding) -----------------------------------------
rules_group = app_commands.Group(name="rules", description="Post and edit the rules panel")
bot.tree.add_command(rules_group)


@rules_group.command(name="post", description="Post the rules panel")
@app_commands.default_permissions(manage_guild=True)
@admin()
@app_commands.guild_only()
@app_commands.describe(channel="Text channel that should hold the rules panel")
async def rules_post(i: discord.Interaction, channel: discord.TextChannel):
    await bot.rules.post(i, channel)


@rules_group.command(name="edit", description="Rewrite one rules section")
@app_commands.default_permissions(manage_guild=True)
@admin()
@app_commands.guild_only()
@app_commands.describe(section="Which set of rules to rewrite")
@app_commands.choices(
    section=[
        app_commands.Choice(name=f"{label} {emoji}".strip(), value=key)
        for key, label, emoji, _summary in RULES_SECTIONS
    ]
)
async def rules_edit(i: discord.Interaction, section: app_commands.Choice[str]):
    if not i.guild:
        return await i.response.send_message("❌ Edit the rules inside a server.", ephemeral=True)
    current = bot.rules.text(i.guild.id, section.value)
    await i.response.send_modal(RulesEditModal(bot.rules, section.value).with_current_text(current))


@rules_group.command(name="preview", description="Preview the rules panel privately")
@app_commands.default_permissions(manage_guild=True)
@admin()
@app_commands.guild_only()
async def rules_preview(i: discord.Interaction):
    await i.response.send_message(
        view=bot.rules.panel(i.guild),
        file=logo.logo_file(getattr(i.guild, "id", 0), bot.database),
        ephemeral=True,
    )


def run():
    if not settings.token:
        raise RuntimeError("DISCORD_TOKEN is missing. Copy .env.example to .env and set it outside Discord.")
    bot.run(settings.token, log_handler=None)


if __name__ == "__main__":
    run()
