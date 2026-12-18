"""/setup, /dashboard, /welcomer, /roles and /verifypanel: what a server owner uses to set the bot up."""

from __future__ import annotations

import logging

import discord
from discord import app_commands

from spinback.brand import logo
from spinback.brand.identity import BRAND_NAME, BRAND_SHORT
from spinback.brand.theme import BLUE, DANGER
from spinback.client import bot, settings
from spinback.commands.access import _dashboard_access, admin, guild, server_owner_only
from spinback.community.welcomer import missing, welcome_embed
from spinback.ui.embeds import embed
from spinback.ui.views import (
    DashboardView,
    VerifyPanel,
    publish_support_panel,
    support_panel,
)

log = logging.getLogger("spinback-manager")


setup_group = app_commands.Group(
    name="setup", description="Set up staff roles, tickets, welcomes and the logo"
)
welcomer_group = app_commands.Group(name="welcomer", description="Preview and test welcome messages")
bot.tree.add_command(setup_group)
bot.tree.add_command(welcomer_group)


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


@setup_group.command(name="welcomer", description="Choose where new members are welcomed")
@app_commands.default_permissions(manage_guild=True)
@admin()
@app_commands.describe(
    welcome_channel="Channel where the welcome card is posted",
    link_channel="Optional: where players link their gamer tag",
    bot_commands_channel="Optional: channel for bot commands",
    shop_channel="Optional: channel with store information",
    verify_channel="Optional: rules or verify channel, used if the rules panel isn't posted",
)
async def setup_welcomer(
    i,
    welcome_channel: discord.TextChannel,
    link_channel: discord.TextChannel | None = None,
    bot_commands_channel: discord.TextChannel | None = None,
    shop_channel: discord.TextChannel | None = None,
    verify_channel: discord.TextChannel | None = None,
):
    updates = {"welcome_channel": welcome_channel.id}
    for key, channel in (
        ("link_channel", link_channel),
        ("bot_commands_channel", bot_commands_channel),
        ("shop_channel", shop_channel),
        ("verify_channel", verify_channel),
    ):
        if channel is not None:
            updates[key] = channel.id
    bot.database.upsert_config(guild(i).id, **updates)
    await i.response.send_message(
        f"✅ New members are welcomed in {welcome_channel.mention}. Run `/welcomer preview` to see the card.",
        ephemeral=True,
    )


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
        content=i.user.mention,
        embed=welcome_embed(bot, guild(i), i.user, config),
        file=logo.logo_file(guild(i).id, bot.database),
        allowed_mentions=discord.AllowedMentions.none(),
    )
    await i.followup.send(f"✅ Welcome test sent to {channel.mention}.", ephemeral=True)
