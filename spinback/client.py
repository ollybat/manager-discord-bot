"""The SpinBack Manager bot itself: settings, intents, start-up (setup_hook) and the background loops."""

from __future__ import annotations

import asyncio
import logging
import os
import time
import warnings
from datetime import UTC, timedelta

import discord
from discord.ext import commands, tasks

from spinback.ai import providers as ai_providers
from spinback.ai.actions import AiActionView
from spinback.ai.assistant import AssistantReplyView, TicketAssistant
from spinback.brand import banners
from spinback.commands.general import (
    register_commands,
)
from spinback.commands.panels import panelize
from spinback.community.boards import start_community
from spinback.community.giveaways import GiveawayEntryView, GiveawayService
from spinback.community.polls import PollService, PollVoteView
from spinback.community.rules import RulesService
from spinback.community.suggestions import (
    SuggestionService,
    SuggestionVoteView,
)
from spinback.community.wipes import WipeService, announce_for_guilds
from spinback.core import snapshots
from spinback.core.bucket import Bucket
from spinback.core.config import Settings, configure_logging, validate_runtime
from spinback.core.database import SCHEMA_VERSION, Database
from spinback.core.health import HealthServer
from spinback.core.rce import RceLink
from spinback.core.utils import (
    legacy_custom_id,
    utcnow,
)
from spinback.staff import weekly_report
from spinback.tickets.service import TicketService
from spinback.tickets.tools import TicketControls
from spinback.ui.embeds import inactivity_indicator
from spinback.ui.views import (
    LegacyTicketControls,
    OwnerInactivityView,
    TicketFeedbackView,
    TicketPanel,
    VerifyPanel,
    publish_support_panel,
    support_panel,
)

# A harmless notice from inside discord.py (its own re.sub call) that Railway shows as a red "error".
warnings.filterwarnings(
    "ignore", message="'count' is passed as positional argument", category=DeprecationWarning
)

settings = Settings.from_env()
configure_logging(settings.log_level)
log = logging.getLogger("spinback-manager")


def member_status(guilds) -> str:
    """The bot's status, like "👥 3,253 ⭐ 12 🌐 1": members (not counting bots where Discord says who they are),
    server boosts, and how many servers the bot is in."""
    total = boosts = 0
    for guild in guilds:
        humans = [m for m in getattr(guild, "members", []) if not m.bot]
        total += len(humans) if humans else (getattr(guild, "member_count", 0) or 0)
        boosts += getattr(guild, "premium_subscription_count", 0) or 0
    return f"👥 {total:,} ⭐ {boosts:,} 🌐 {len(guilds):,}"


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
        # The AI's own closes get the same Keep it open countdown as typed ones.
        self.assistant.close_ticket = lambda channel, reason: self.tickets.close_on_request(
            channel, self.database.ticket_by_channel(channel.id), from_ai=True
        )
        self.assistant.is_closing = lambda channel_id: channel_id in self.tickets._closing
        self._global_sync_last_at = 0.0
        self.settings_owner_id = settings.owner_id
        self.started_at = time.time()
        self._global_sync_in_progress = False
        self._stale_guild_commands_cleared = False
        self.health_server = HealthServer(self.health_report)
        self.offsite = snapshots.Offsite(Bucket.from_env())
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
        self.banner_loop.start()
        self.refresh_panels.start()
        self.inactivity_loop.start()
        self.poll_expiration_loop.start()
        self.giveaway_expiration_loop.start()
        self.wipe_announcer.start()
        self.ai_followup_loop.start()
        self.weekly_report_loop.start()
        self.member_status_loop.start()
        if snapshots.enabled():
            self.snapshot_loop.start()
        # Imported here, not at the top: the command modules import this file for the bot object.
        from spinback.commands.access import PLAYER_COMMANDS, hide_from_players, lock_to_staff

        locked = lock_to_staff(self.tree)
        hidden = hide_from_players(self.tree)
        log.info(
            "Staff lock: hid %s staff-only command group(s) from players: %s", len(hidden), ", ".join(hidden)
        )
        log.info(
            "Staff lock: %s command(s) are staff-only; players keep %s",
            locked,
            ", ".join(sorted(PLAYER_COMMANDS)),
        )
        panelled = panelize(self.tree)
        log.info(
            "Command panels ready: %s command(s) now open a panel instead of asking for options", panelled
        )
        # Publish the global command tree during setup. Guild-specific stale
        # copies are cleared after the gateway is ready, when self.guilds is populated.
        try:
            synced = await self.tree.sync()
            log.info("Command startup sync complete: published %s global command(s)", len(synced))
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
    async def banner_loop(self):
        """Ask the website which banners it has, and which holiday they are dressed for."""
        try:
            await banners.refresh()
        except Exception:
            log.exception("Could not read the banners")

    @tasks.loop(minutes=10)
    async def member_status_loop(self):
        """Show members, boosts and servers as the bot's status, like "👥 3,253 ⭐ 12 🌐 1"."""
        try:
            await self.change_presence(activity=discord.CustomActivity(name=member_status(self.guilds)))
        except Exception:
            log.exception("Member count status failed")

    @member_status_loop.before_loop
    async def _before_member_status(self):
        await self.wait_until_ready()

    @tasks.loop(hours=1)
    async def snapshot_loop(self):
        """Keep a daily copy of the database on the volume and one in the Railway bucket."""
        try:
            await asyncio.to_thread(snapshots.take, self.database)
        except Exception:
            log.exception("Database snapshot failed")
        try:
            await asyncio.to_thread(self.offsite.sync, self.database)
        except Exception:
            log.exception("Backup to the Railway bucket failed")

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
        from datetime import datetime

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
