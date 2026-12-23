"""What a player has with SpinBack: gamer tag, clan, Gems, VIP and orders. Only they can see it.

It opens with /account, from the player hub and from the button on the Gems and store panels. The game bot knows all of
it (core/rce.py).
"""

from __future__ import annotations

from typing import Any

from spinback.brand.identity import WEBSITE_URL
from spinback.core.rce import PlayerProfile, StoreSummary, day
from spinback.ui import kit
from spinback.ui.kit import Refused

ACCOUNT_ID = "spinback:account:show"


def account_button(label: str = "My account") -> kit.Button:
    """For a panel: whoever presses it sees their own account. It keeps working after a restart."""

    async def pressed(interaction: Any) -> None:
        await show_account(interaction, interaction.client)

    return kit.button(label, pressed, style="blue", emoji="💎", id=ACCOUNT_ID)


async def look_up(bot: Any, guild: Any, user: Any) -> PlayerProfile:
    """The player as the game bot knows them."""
    rce = getattr(bot, "rce", None)
    if guild is None:
        raise Refused("Only on the server", "Use this on the server itself.")
    if rce is None or not rce.configured:
        raise Refused("Not here yet", "This server isn't connected to the game bot.", kind="info")
    profile = await rce.player(guild.id, user.id)
    if profile is None:
        raise Refused("The game bot doesn't answer", "Try again in a minute.")
    return profile


async def show_account(interaction: Any, bot: Any) -> None:
    await interaction.response.defer(ephemeral=True, thinking=True)
    try:
        profile = await look_up(bot, interaction.guild, interaction.user)
    except Refused as no:
        return await kit.answer(interaction, no.card())
    parts = account_parts(bot, interaction.guild, interaction.user, profile)
    await kit.answer(interaction, kit.Card(kit.banner("account", None), *parts))


# ---------------------------------------------------------------- the words


def _vip(store: StoreSummary) -> str:
    if not store.vip_active:
        return "no"
    if store.vip_until == "lifetime":
        return "for life"
    return f"until {day(store.vip_until)}" if store.vip_until else "yes"


def _order(order: Any) -> str:
    paid = f"{day(order.paid_at)}: " if order.paid_at else ""
    return f"- {paid}{kit.escape(order.items)}, {order.money()}, {order.state()}"


def _player(profile: PlayerProfile) -> str:
    clan = "none"
    if profile.clan_name:
        clan = (f"[{kit.escape(profile.clan_tag)}] " if profile.clan_tag else "") + kit.escape(
            profile.clan_name
        )
        clan += f", {profile.clan_rank}" if profile.clan_rank else ""
    platform = f" ({profile.platform_name()})" if profile.platform else ""
    online = {True: "\n🟢 On the server now", False: "\n⚫ Not on the server"}.get(profile.online, "")
    return f"**Gamer tag:** {kit.escape(profile.gamer_tag)}{platform}\n**Clan:** {clan}{online}"


def account_parts(bot: Any, guild: Any, member: Any, profile: PlayerProfile) -> list[Any]:
    """Somebody's account: who they are, with their picture beside it, and everything under it."""
    known = (
        _player(profile)
        if profile.linked
        else "You haven't linked your gamer tag yet. Link it to get what you buy, your stats and your clan."
    )
    parts: list[Any] = [
        kit.section(f"## {kit.escape(member.display_name)}\n{known}", member.display_avatar.url)
    ]
    if not profile.linked:
        config = bot.database.config(guild.id)
        channel = (
            guild.get_channel(int(config["link_channel"])) if config and config["link_channel"] else None
        )
        if channel is not None:
            parts.append(kit.row(kit.link("Link it now", channel.jump_url, "🔗")))
    store = profile.store
    if store is None:
        return parts
    parts += [kit.divider(), f"**Gems:** {store.gems:,}\n**VIP:** {_vip(store)}", kit.divider()]
    parts.append(
        "**Your last orders**\n" + "\n".join(map(_order, store.orders))
        if store.orders
        else "You haven't bought anything yet."
    )
    if store.waiting_for_payment:
        parts.append(
            f"⏳ {kit.plural(store.waiting_for_payment, 'payment')} of the last day didn't come through yet."
        )
    waiting = [order for order in store.orders if order.status == "paid" and not order.delivered]
    if waiting:
        parts.append(
            f"⏳ {kit.plural(len(waiting), 'order')} you paid for {'has' if len(waiting) == 1 else 'have'}n't been "
            "delivered yet. Ranks and packs wait in your Inventory until you claim them in game."
        )
    parts.append(
        kit.row(
            kit.link("My Inventory", f"{WEBSITE_URL}/inventory", "🎒") if waiting else None,
            kit.button("Get help with it", _help(bot, waiting[0]), emoji="🎫") if waiting else None,
            kit.link("My profile", f"{WEBSITE_URL}/account", "🌐") if not waiting else None,
        )
    )
    return parts


def _help(bot: Any, order: Any) -> Any:
    """Opens the ticket form with the order filled in."""

    async def pressed(interaction: Any) -> None:
        from spinback.tickets import panel

        await panel.start(interaction, bot.tickets, "billing", about=f"{order.items}, order {order.id}"[:120])

    return pressed
