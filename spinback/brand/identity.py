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

RULES_TITLE = "SpinBack Rules ✅"
RULES_FOOTER = "Powered by SpinBack"

RULES_SECTIONS: tuple[tuple[str, str, str, str], ...] = (
    ("discord", "Discord", "💬", "All discord related rules."),
    ("game", "Game", "🎮", "General in-game rules."),
    ("store", "Store", "💎", "Official store rules."),
)
"""Section key, button/label text, fallback emoji, and the one-line summary on the panel."""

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
        "**1. Respect everyone.** No harassment, hate speech, threats, or personal attacks — "
        "in channels, in voice, or in DMs to members.\n"
        "**2. No spam or advertising.** No invite links, DM advertising, or promoting other servers "
        "without staff permission.\n"
        "**3. Use the right channel.** Keep chat on topic and take long conversations to the right "
        "channel; use tickets for anything private.\n"
        "**4. No NSFW, illegal, or scam content.** This includes cheating services, account sales, "
        "and real-money trading.\n"
        "**5. Follow Discord's Terms of Service** and Community Guidelines at all times.\n"
        "**6. Staff decisions are final.** If you disagree with a decision, open a ticket instead of "
        "arguing it out in chat."
    ),
    "game": (
        "**1. No cheating.** No third-party tools, macros, exploits, duping, or modified clients.\n"
        "**2. No raid abuse.** No tower camping, spawn killing, or holding monuments against players "
        "who cannot fight back.\n"
        "**3. No teaming outside the rules.** Max group size is enforced; no teaming with another "
        "clan during official events.\n"
        "**4. No base griefing beyond a raid.** Destroy what you must to raid, then leave — no "
        "walling off monuments, and no blocking other players' access to the map.\n"
        "**5. No glitching.** Report any bug or exploitable spot to staff through a ticket instead of "
        "using it.\n"
        "**6. Play fair with the loot economy.** No trading in-game items or accounts for real money, "
        "and no scamming trades."
    ),
    "store": (
        "**1. Everything is digital and for SpinBack only.** VIP, ranks, kits, packs and Gems have no "
        "cash value and can't be traded, transferred or sold, in game or out.\n"
        "**2. Link your own gamer tag first.** Items go to the gamer tag linked to your Discord, so "
        "check it's yours and spelled right before you buy.\n"
        "**3. Be online to claim.** Gem Store items need you in game with space in your inventory. If "
        "a delivery fails, your Gems come back by themselves.\n"
        "**4. Wipes reset everything in game.** Delivered items can be lost to a wipe, a raid or a "
        "death like any other loot. Monthly perks last for the time shown on the product.\n"
        "**5. Refunds are for real problems.** Not delivered and we can't fix it, or charged twice or "
        "the wrong amount: open a ticket within 14 days with your order number (it starts `ord_`).\n"
        "**6. No chargebacks without asking us first.** A chargeback without a ticket can remove the "
        "purchase and your access to the server. Bans for breaking the rules aren't refunded.\n"
        "**7. Payments are handled by Stripe.** We never see your card details. Never pay anyone in "
        "DMs: staff will never ask you to.\n\n"
        "By buying you agree to the full Terms of Service and Privacy Policy below."
    ),
}
