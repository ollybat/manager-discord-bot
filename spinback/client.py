"""The SpinBack Manager bot itself: settings, intents, start-up (setup_hook) and the background loops."""

from __future__ import annotations

import asyncio
import logging
import os
import time
import warnings

import discord
from discord.ext import commands, tasks

from spinback.ai import actions as ai_actions
from spinback.ai import ai_log
from spinback.ai import providers as ai_providers
from spinback.ai.assistant import TicketAssistant
from spinback.brand import banners
from spinback.commands.general import (
    register_commands,
)
from spinback.commands.panels import panelize
from spinback.community import start as community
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
from spinback.tickets import panel, quiet, rating, tools
from spinback.tickets.service import TicketService
from spinback.ui import kit
from spinback.ui.kit import Refused
from spinback.ui.views import VerifyPanel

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
        self.assistant.buttons = lambda kind="answer": ai_actions.buttons(self.tickets, kind)
        # When the AI closes a ticket, the player gets the same seconds to keep it open as after "close it".
        self.assistant.close_ticket = lambda channel, reason: self.tickets.close_on_request(
            channel, from_ai=True, reason=reason
        )
        self.assistant.is_closing = self.tickets.is_closing
        self.panel_trouble: dict[int, str] = {}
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

    def listen(self) -> None:
        """Makes the buttons on messages from before this start work again."""
        tickets, database = self.tickets, self.database
        self.add_persistent_view(lambda: panel.support_panel(tickets))
        self.add_persistent_view(lambda: tools.old_buttons(tickets))
        self.add_persistent_view(lambda: tools.listeners(tickets))
        self.add_view(ai_actions.listeners(tickets))
        self.add_view(ai_log.listeners(database))
        for row in database.open_tickets_all():
            self.add_persistent_view(
                lambda ticket_id=row["ticket_id"]: kit.Card(
                    kit.row(*quiet.buttons(tickets, ticket_id)), timeout=None
                )
            )
        for ticket_id in database.feedback_pending():
            self.add_persistent_view(
                lambda ticket_id=ticket_id: kit.Card(
                    kit.row(*rating.stars(database, ticket_id)), timeout=None
                )
            )
        community.listen(self)
        self.add_persistent_view(lambda: VerifyPanel(database))
        for poll in database.polls_with_messages_all():
            options = database.poll_options(poll["poll_id"])
            if len(options) < 2:
                log.warning("Skipping persistent view for malformed poll %s", poll["poll_id"])
                continue
            self.add_persistent_view(
                lambda poll=poll, options=options: PollVoteView(
                    database,
                    poll["poll_id"],
                    options,
                    disabled=poll["status"] != "open",
                )
            )
        for giveaway in database.open_giveaways_all():
            self.add_persistent_view(
                lambda giveaway=giveaway: GiveawayEntryView(self.giveaways, giveaway["giveaway_id"])
            )
        for row in database.published_suggestions_all():
            self.add_persistent_view(
                lambda row=row: SuggestionVoteView(self.suggestions, row["suggestion_id"])
            )
        self.add_persistent_view(lambda: self.rules.panel())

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
        self.listen()
        self.banner_loop.start()
        self.refresh_panels.start()
        self.inactivity_loop.start()
        self.poll_expiration_loop.start()
        self.giveaway_expiration_loop.start()
        self.wipe_announcer.start()
        self.community_loop.start()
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

    async def sync_commands_on_request(self) -> int:
        """Sends the command list to Discord again, at most once a minute. Gives back how many commands there are."""
        now = time.monotonic()
        wait = 60.0 - (now - self._global_sync_last_at)
        if self._global_sync_in_progress:
            raise Refused("It's busy with that already", "Wait until it's done.", kind="info")
        if self._global_sync_last_at and wait > 0:
            raise Refused("Not so fast", f"Try again in {wait:.0f} seconds.", kind="info")
        self._global_sync_in_progress = True
        self._global_sync_last_at = now
        try:
            # Copies of the commands that belong to one server only would show up twice.
            for existing_guild in self.guilds:
                guild = discord.Object(id=existing_guild.id)
                self.tree.clear_commands(guild=guild)
                await self.tree.sync(guild=guild)
            return len(await self.tree.sync())
        finally:
            self._global_sync_in_progress = False

    @tasks.loop(seconds=60)
    async def refresh_panels(self):
        """Draws the support panel again on servers where it should look different now."""
        for guild in self.guilds:
            trouble = ""
            try:
                await panel.keep_fresh(self.tickets, guild)
            except Refused as no:
                trouble = f"{no.title}. {no.more}"
            except discord.DiscordException as error:
                trouble = f"Discord said: {error}"
            except Exception:
                log.exception("Drawing the support panel of server %s failed", guild.id)
            if trouble and self.panel_trouble.get(guild.id) != trouble:  # once, not every minute
                log.warning("The support panel of server %s is out of date: %s", guild.id, trouble)
            self.panel_trouble[guild.id] = trouble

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
    async def community_loop(self):
        """Opens and closes the clan offers, and draws the other community panels again when they changed."""
        await community.refresh(self)

    @tasks.loop(minutes=5)
    async def inactivity_loop(self):
        """Calls staff again to tickets that wait, asks players who went quiet, and draws the cards again."""
        for guild in list(self.guilds):
            try:
                await self.tickets.look_after(guild)
            except Exception:
                log.exception("Looking after the tickets of server %s failed", guild.id)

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

    @community_loop.before_loop
    async def before_community_loop(self):
        await self.wait_until_ready()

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
