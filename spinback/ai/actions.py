"""Things the AI helper can do in a ticket, each one behind a button the player has to press.

The AI only proposes an action (close the ticket, unlink the gamer tag); nothing changes until the ticket
owner confirms it with a button. Staff may close a ticket from here too, but only the owner can unlink.
"""

from __future__ import annotations

import io
import json
import logging
from typing import Any

import discord

from spinback.core.utils import staff_member

log = logging.getLogger(__name__)

CLOSE_ID = "spinback:ai:close"
UNLINK_ID = "spinback:ai:unlink"
KEEP_ID = "spinback:ai:keep"
ADD_ID = "spinback:ai:add"
COPY_ID = "spinback:ai:copy"

KIND_BUTTONS = {
    "close_ticket": {CLOSE_ID, KEEP_ID},
    "unlink_account": {UNLINK_ID, KEEP_ID},
    "add_teammate": {ADD_ID},
    "send_transcript": {COPY_ID},
}

CLOSE_REASON = "Solved with the AI helper — closed by the player"


class AiActionView(discord.ui.View):
    """Confirm buttons under an AI reply. With kind=None it holds every button (for persistent routing)."""

    def __init__(self, tickets: Any, kind: str | None = None) -> None:
        super().__init__(timeout=None)
        self.tickets = tickets
        keep = KIND_BUTTONS.get(kind or "")
        if keep is not None:
            for item in list(self.children):
                if getattr(item, "custom_id", None) not in keep:
                    self.remove_item(item)

    async def _row(self, interaction: discord.Interaction, *, staff_ok: bool):
        row = self.tickets.db.ticket_by_channel(getattr(interaction.channel, "id", 0))
        if not row or row["status"] not in {"open", "close_requested"}:
            await interaction.response.send_message(
                "⚠️ This ticket is already closed or unavailable.", ephemeral=True
            )
            return None
        is_owner = int(row["owner_id"]) == interaction.user.id
        if not is_owner and not (staff_ok and staff_member(interaction.user, self.tickets.db)):
            await interaction.response.send_message(
                "🔒 Only the player who opened this ticket can use this button.", ephemeral=True
            )
            return None
        return row

    async def _drop_buttons(self, interaction: discord.Interaction) -> None:
        message = getattr(interaction, "message", None)
        if message is None:
            return
        try:
            await message.edit(view=None)
        except discord.DiscordException:
            log.debug("Could not remove the AI action buttons in %s", getattr(interaction.channel, "id", 0))

    @discord.ui.button(
        label="Close ticket", emoji="✅", style=discord.ButtonStyle.success, custom_id=CLOSE_ID
    )
    async def close(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        row = await self._row(interaction, staff_ok=True)
        if row is None:
            return
        self.tickets.db.audit(row["guild_id"], row["ticket_id"], interaction.user.id, "ai_closed")
        await self._drop_buttons(interaction)
        await self.tickets.close(interaction, CLOSE_REASON, allow_owner=True)

    @discord.ui.button(
        label="Unlink my gamer tag", emoji="🔓", style=discord.ButtonStyle.danger, custom_id=UNLINK_ID
    )
    async def unlink(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        row = await self._row(interaction, staff_ok=False)
        if row is None:
            return
        await interaction.response.defer(ephemeral=True)
        rce = getattr(getattr(self.tickets, "assistant", None), "rce", None)
        result = await rce.unlink(row["guild_id"], interaction.user.id) if rce is not None else None
        if result is None:
            await self.tickets.notify_staff(
                interaction.guild,
                interaction.channel,
                row["ticket_id"],
                notice="The player asked to unlink their gamer tag, but the RCE bot could not be reached",
            )
            await interaction.followup.send(
                "⚠️ I couldn't reach the game bot to unlink you, so I've asked staff to do it.",
                ephemeral=True,
            )
            return
        if result.get("unlinked") or result.get("reason") == "not_linked":
            await self._drop_buttons(interaction)
        if result.get("unlinked"):
            tag = str(result.get("gamerTag") or "your gamer tag")
            self.tickets.db.audit(
                row["guild_id"],
                row["ticket_id"],
                interaction.user.id,
                "ai_unlinked",
                json.dumps({"gamer_tag": tag}),
            )
            try:
                await interaction.channel.send(
                    f"🔓 {interaction.user.mention} is no longer linked to **{discord.utils.escape_markdown(tag)}**. "
                    "You can link a new gamer tag the same way you linked before.",
                    allowed_mentions=discord.AllowedMentions.none(),
                )
            except discord.DiscordException:
                log.warning("Could not post the unlink result in %s", interaction.channel.id)
            await interaction.followup.send("✅ Done — your gamer tag is unlinked.", ephemeral=True)
        elif result.get("reason") == "not_linked":
            await interaction.followup.send(
                "ℹ️ Your Discord account isn't linked to a gamer tag, so there's nothing to unlink.",
                ephemeral=True,
            )
        else:
            await interaction.followup.send(
                "⚠️ Your link changed while I was working. Press the button again if you still want to unlink.",
                ephemeral=True,
            )

    @discord.ui.button(
        label="Add a teammate", emoji="👥", style=discord.ButtonStyle.primary, custom_id=ADD_ID
    )
    async def add(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        row = await self._row(interaction, staff_ok=True)
        if row is None:
            return
        from spinback.tickets.tools import PickMemberView

        await interaction.response.send_message(
            "👥 Pick who to add to this ticket:", view=PickMemberView(self.tickets, "add"), ephemeral=True
        )

    @discord.ui.button(
        label="DM me a copy", emoji="📄", style=discord.ButtonStyle.secondary, custom_id=COPY_ID
    )
    async def copy(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        row = await self._row(interaction, staff_ok=False)
        if row is None:
            return
        await interaction.response.defer(ephemeral=True)
        from spinback.tickets.service import transcript_file

        try:
            text = await self.tickets.transcript(interaction.channel)
        except discord.DiscordException:
            log.warning("Could not read the transcript of ticket %s", row["ticket_id"])
            await interaction.followup.send(
                "⚠️ I couldn't read this ticket right now. Try again soon.", ephemeral=True
            )
            return
        filename, payload = transcript_file(f"ticket-{row['ticket_id']}", text, 8_000_000)
        self.tickets.db.audit(row["guild_id"], row["ticket_id"], interaction.user.id, "ai_transcript_sent")
        try:
            await interaction.user.send(
                f"📄 Here's a copy of your ticket `{row['ticket_id']}` so far.",
                file=discord.File(io.BytesIO(payload), filename=filename),
            )
        except (discord.Forbidden, discord.HTTPException, AttributeError):
            await interaction.followup.send(
                "📄 Your DMs are closed, so here it is instead (only you can see this):",
                file=discord.File(io.BytesIO(payload), filename=filename),
                ephemeral=True,
            )
            return
        await interaction.followup.send("📬 Sent! Check your DMs.", ephemeral=True)

    @discord.ui.button(label="Keep it open", style=discord.ButtonStyle.secondary, custom_id=KEEP_ID)
    async def keep(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        row = await self._row(interaction, staff_ok=True)
        if row is None:
            return
        await interaction.response.send_message(
            "👍 No problem — the ticket stays open. Keep typing here.", ephemeral=True
        )
        await self._drop_buttons(interaction)
