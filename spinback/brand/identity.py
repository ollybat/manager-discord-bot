"""Product branding and the starter rule texts used by the rules panel."""

from __future__ import annotations

import os

BRAND_NAME = "SpinBack Manager"
BRAND_SHORT = "SpinBack"
BRAND_FOOTER = "Powered by SpinBack"

WEBSITE_URL = (os.getenv("SPINBACK_WEBSITE_URL", "").strip() or "https://spinback.up.railway.app").rstrip("/")
"""The SpinBack website (store, Terms, Privacy); set SPINBACK_WEBSITE_URL in Railway to change it."""

BRAND_PRIMARY = (90, 169, 255)  # light blue #5aa9ff
BRAND_ACCENT = (47, 124, 246)  # SpinBack blue #2f7cf6, same as the RCE bot
"""The two brand blues; spinback/brand/theme.py builds the full palette, matching the RCE bot's ui/kit.js."""

RULES_INTRO = (
    "Thank you all for reading and respecting these rules.\n\n"
    "They were established to provide the best gaming experience and were created with the aim of "
    "offering you the best competitive server."
)

RULES_FOOTER = "Powered by SpinBack"

RULES_SECTIONS: tuple[tuple[str, str, str, str], ...] = (
    ("discord", "Discord", "💬", "All Discord related rules."),
    ("game", "Game", "🎮", "General in-game rules."),
    ("store", "Store", "💎", "Official store rules."),
)
"""Every set of rules: its key, its name, its usual icon and the line about it on the panel."""

RULES_EMOJI_NAMES: dict[str, tuple[str, ...]] = {
    "discord": ("discord", "discordlogo", "discord_logo"),
    "game": ("game", "controller", "gamepad"),
    "store": ("store", "gem", "gems", "diamond"),
}
"""Server emoji names searched for each section, in order, before the fallback emoji is used."""

STORE_LINKS: tuple[tuple[str, str, str], ...] = (
    ("Store", "💎", "/store"),
    ("Terms", "📜", "/terms"),
    ("Privacy", "🔒", "/privacy"),
)
"""Link buttons under the Store rules: label, emoji, and the path on the SpinBack website."""

RULES_EMBLEM_NAMES: tuple[str, ...] = ("spinback", "spinbacklogo", "spinback_logo", "s")
"""Server emoji names searched for the footer logo."""

RULES_DEFAULTS: dict[str, str] = {
    "discord": (
        "By staying here you agree to these rules and to Discord's "
        "[Terms of Service](https://discord.com/terms) and "
        "[Community Guidelines](https://discord.com/guidelines). Staff decide what breaks a rule, also "
        "when it is not written here word for word. Not having read the rules is no excuse.\n\n"
        "**1. Respect others**\n"
        "- No harassment, personal attacks, slurs or hate speech, about race, religion, nationality, "
        "gender, sexuality, disability or anything else.\n"
        "- Slurs and hate symbols are a ban, most of them without a warning.\n"
        "- Jokes about someone's body or looks, or jokes the other person asked you to stop, are "
        "harassment.\n"
        "- If staff ask you to drop an argument or take it to DMs, do it.\n\n"
        "**2. Safe content only**\n"
        "- No sexual content, NSFW, gore or shock content anywhere in this server: chat, images, voice, "
        "streams, profile pictures, names and bios.\n"
        "- Sending unwanted explicit images, or pressuring someone for them, is an instant ban.\n"
        "- Anything sexual involving minors is an instant ban and is reported to Discord.\n\n"
        "**3. No spam**\n"
        "- No flooding, repeated messages, copy-pastas, walls of text, emojis or stickers, and no "
        "excessive caps.\n"
        "- No mass pings or ghost pings.\n"
        "- Flooding chat is a mute right away; mass pinging members, roles or staff is a 1 hour mute.\n\n"
        "**4. No advertising**\n"
        "- No ads for other servers, socials, products or links without staff permission, in chat or in "
        "members' DMs.\n"
        "- Advertising in DMs, spam bots and hacked accounts are an instant ban.\n\n"
        "**5. No selling or trading in channels**\n"
        "- Nothing is sold or traded in any channel of this server.\n"
        "- Deals happen in DMs between the two people, at your own risk: staff cannot help with a trade "
        "or sale that goes wrong.\n\n"
        "**6. Politics stays calm**\n"
        "- Calm political talk is allowed. Heated arguments, flags or symbols posted to start fights, and "
        "jokes about wars, attacks or deaths are not.\n"
        "- Jokes about a race, religion or nationality count as hate speech.\n"
        "- Praising terrorist groups, Hitler or Nazis is an instant ban.\n\n"
        "**7. No impersonation or ban dodging**\n"
        "- Pretending to be staff, an owner, vize, hushedcorn84 or onix support, or copying another "
        "member's name and profile, is an instant ban.\n"
        "- So is using another account to get around a mute or a ban.\n\n"
        "**8. Voice channels**\n"
        "- Voice follows the same rules as text chat.\n"
        "- Streaming NSFW, gore or shock content is an instant ban.\n"
        "- Following someone from voice channel to voice channel to harass them is a ban.\n\n"
        "**9. Staff**\n"
        "- Follow staff instructions.\n"
        "- Ping a mod first, and the owners only if no mod is around and you really need them.\n"
        "- If you think a decision was wrong, open a ticket in 🎫┃ticket-support instead of arguing in chat."
    ),
    "game": (
        "**1. No cheating**\n"
        "- No third-party tools, macros, exploits, duping or modified clients.\n\n"
        "**2. No raid abuse**\n"
        "- No tower camping, spawn killing, or holding monuments against players who can't fight back.\n\n"
        "**3. No teaming outside the rules**\n"
        "- The group limit counts for everyone.\n"
        "- No teaming with another clan during official events.\n\n"
        "**4. No base griefing beyond a raid**\n"
        "- Destroy what you must to raid, then leave.\n"
        "- No walling off monuments, and no blocking other players' access to the map.\n\n"
        "**5. No glitching**\n"
        "- Found a bug or a spot that can be abused? Tell staff in a ticket and don't use it.\n\n"
        "**6. Play fair with the loot economy**\n"
        "- No trading in-game items or accounts for real money.\n"
        "- No scamming trades."
    ),
    "store": (
        "**1. Everything is digital and for SpinBack only**\n"
        "- VIP, ranks, kits, packs and Gems have no cash value.\n"
        "- They can't be traded, transferred or sold, in game or out.\n\n"
        "**2. Link your own gamer tag first**\n"
        "- Items go to the gamer tag linked to your Discord. Check that it's yours and spelled right "
        "before you buy.\n\n"
        "**3. Be online to claim**\n"
        "- Gem Store items need you in game, with space in your inventory.\n"
        "- If a delivery fails, your Gems come back by themselves.\n\n"
        "**4. Wipes reset everything in game**\n"
        "- Delivered items can be lost to a wipe, a raid or a death like any other loot.\n"
        "- Monthly perks last for the time shown on the product.\n\n"
        "**5. Refunds are for real problems**\n"
        "- Not delivered and we can't fix it, or charged twice or the wrong amount? Open a ticket within "
        "14 days with your order number (it starts with `ord_`).\n\n"
        "**6. No chargebacks without asking us first**\n"
        "- A chargeback without a ticket can remove the purchase and your access to the server.\n"
        "- Bans for breaking the rules aren't refunded.\n\n"
        "**7. Payments are handled by Stripe**\n"
        "- We never see your card details.\n"
        "- Never pay anyone in DMs. Staff will never ask you to.\n\n"
        "By buying you agree to the full Terms of Service and Privacy Policy below."
    ),
}

RULES_UPDATES: tuple[tuple[str, str], ...] = (("2026-12-server-rules", "discord"),)
"""Newly written texts above that replace what a server had: update id and section. Each runs once per server."""
