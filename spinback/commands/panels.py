"""Every slash command opens a SpinBack panel instead of asking for options.

`panelize(tree)` takes each command that has options and removes them from what Discord shows. Running
the command opens a private, branded panel: members, channels and roles are picked from menus, choices
and yes/no answers from dropdowns, and text, numbers and images go in a form. When everything required is
filled in, **Run** calls the command's own code with exactly the values Discord would have passed, so
every command keeps working the way it did; only the way you fill it in changes.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any

import discord
from discord import AppCommandOptionType as Opt
from discord import app_commands

from spinback.brand.identity import BRAND_FOOTER, BRAND_NAME
from spinback.brand.theme import BLUE, CYAN, MUTED

log = logging.getLogger(__name__)

PANEL_TIMEOUT = 600
SELECTS_PER_PAGE = 3
TEXT_PER_FORM = 5
LONG_TEXT = {"description", "text", "reason", "note", "options", "proof_link", "message"}
PICKERS = {Opt.user, Opt.channel, Opt.role, Opt.mentionable, Opt.boolean}
UNSET = object()


@dataclass
class Field:
    """One option of the original command, as the panel asks for it."""

    param: Any  # discord.py CommandParameter

    @property
    def name(self) -> str:
        return self.param.name

    @property
    def label(self) -> str:
        return self.param.display_name.replace("_", " ").capitalize()

    @property
    def kind(self) -> Opt:
        return self.param.type

    @property
    def required(self) -> bool:
        return bool(self.param.required)

    @property
    def help(self) -> str:
        text = str(self.param.description or "")
        return "" if text == "…" else text

    @property
    def picker(self) -> bool:
        return self.kind in PICKERS or bool(self.param.choices)


def panel_fields(command: app_commands.Command) -> list[Field]:
    params = getattr(command, "__panel_params__", None)
    if params is None:
        params = list(command._params.values())
    return [Field(param) for param in params]


def show(value: Any) -> str:
    """A short, readable version of a chosen value for the panel."""
    if value is UNSET or value is None:
        return "—"
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, app_commands.Choice):
        return value.name
    if isinstance(value, discord.Attachment):
        return f"📎 {value.filename}"
    mention = getattr(value, "mention", None)
    if mention:
        return mention
    text = " ".join(str(value).split())
    return text if len(text) <= 80 else text[:79] + "…"


def parse_text(field: Field, raw: str) -> Any:
    """Turn what was typed in the form into the option's type, or raise ValueError with a clear reason."""
    raw = raw.strip()
    if not raw:
        return UNSET
    param = field.param
    if field.kind in (Opt.integer, Opt.number):
        try:
            value: Any = int(raw) if field.kind is Opt.integer else float(raw)
        except ValueError:
            raise ValueError(f"**{field.label}** must be a number.") from None
        if param.min_value is not None and value < param.min_value:
            raise ValueError(f"**{field.label}** must be at least {param.min_value:g}.")
        if param.max_value is not None and value > param.max_value:
            raise ValueError(f"**{field.label}** must be at most {param.max_value:g}.")
        return value
    if param.min_value is not None and len(raw) < param.min_value:
        raise ValueError(f"**{field.label}** needs at least {int(param.min_value)} characters.")
    if param.max_value is not None and len(raw) > param.max_value:
        raise ValueError(f"**{field.label}** can be at most {int(param.max_value)} characters.")
    return raw


def command_path(command: app_commands.Command) -> str:
    return "/" + command.qualified_name


class SavedChannel:
    """A saved channel pick, brought back so the command's own channel check still runs on it."""

    def __init__(self, channel: Any) -> None:
        self.channel = channel
        self.id = channel.id
        self.mention = channel.mention

    def resolve(self) -> Any:
        return self.channel


def pack(field: Field, value: Any) -> dict[str, Any] | None:
    """A pick as plain JSON, or None for what can't be saved (files)."""
    if value is UNSET or value is None or field.kind is Opt.attachment:
        return None
    if field.kind is Opt.user:
        return {"user": value.id}
    if field.kind is Opt.role:
        return {"role": value.id}
    if field.kind is Opt.channel:
        return {"channel": value.id}
    if field.kind is Opt.mentionable:
        return {"role": value.id} if isinstance(value, discord.Role) else {"user": value.id}
    if isinstance(value, (str, int, float, bool)):
        return {"value": value}
    return None


def unpack(field: Field, saved: Any, guild: Any) -> Any:
    """A saved pick back as the panel holds it, or UNSET when it is gone (left the server, deleted)."""
    if not isinstance(saved, dict) or guild is None:
        return UNSET
    if "user" in saved:
        return guild.get_member(int(saved["user"])) or UNSET
    if "role" in saved:
        return guild.get_role(int(saved["role"])) or UNSET
    if "channel" in saved:
        channel = guild.get_channel_or_thread(int(saved["channel"]))
        return SavedChannel(channel) if channel is not None else UNSET
    value = saved.get("value", UNSET)
    if value is UNSET:
        return UNSET
    if field.picker and not field.param.choices and field.kind is not Opt.boolean:
        return value  # a suggestion picked from a list
    if field.param.choices and value not in {choice.value for choice in field.param.choices}:
        return UNSET
    if field.kind is Opt.boolean:
        return bool(value)
    if not field.picker:
        try:
            return parse_text(field, str(value))
        except ValueError:
            return UNSET
    return value


class CommandPanel(discord.ui.View):
    """The private panel one person fills in to run one command."""

    def __init__(self, command: app_commands.Command, invoker_id: int, original: Any) -> None:
        super().__init__(timeout=PANEL_TIMEOUT)
        self.command = command
        self.invoker_id = invoker_id
        self.original = original  # the command's own callback
        self.fields = panel_fields(command)
        self.values: dict[str, Any] = {field.name: UNSET for field in self.fields}
        self.pickers = [field for field in self.fields if field.picker]
        self.texts = [field for field in self.fields if not field.picker]
        self.suggestions: dict[str, list[app_commands.Choice]] = {}
        self.page = 0
        self.problem = ""
        self.opener: discord.Interaction | None = None
        self.notice = ""
        self.has_saved = False
        self.build()

    # ----- state -------------------------------------------------------------------------------
    @property
    def pages(self) -> int:
        return max(1, -(-len(self.pickers) // SELECTS_PER_PAGE))

    @property
    def missing(self) -> list[Field]:
        return [field for field in self.fields if field.required and self.values[field.name] is UNSET]

    def embed(self, guild: Any = None, client: Any = None) -> discord.Embed:
        box = discord.Embed(
            title=f"⚙️ {command_path(self.command)}",
            description=(self.command.description or "")[:300],
            colour=BLUE,
        )
        avatar = getattr(getattr(client, "user", None), "display_avatar", None)
        box.set_author(name=BRAND_NAME, icon_url=getattr(avatar, "url", None))
        for field in self.fields[:24]:
            value = self.values[field.name]
            mark = "✅" if value is not UNSET else ("🔸" if field.required else "▫️")
            need = "required" if field.required else "optional"
            detail = show(value) if value is not UNSET else (field.help or need)
            box.add_field(name=f"{mark} {field.label} · {need}", value=detail[:1024], inline=False)
        if self.problem:
            box.add_field(name="⚠️ Check this", value=self.problem[:1024], inline=False)
        if self.notice:
            box.add_field(name="💾 Saved picks", value=self.notice[:1024], inline=False)
        steps = []
        if self.pickers:
            steps.append("pick from the menus")
        if self.texts:
            steps.append("press **✏️ Details** to type the rest")
        steps.append("then **Run** (💾 Save keeps your picks for next time)")
        box.set_footer(text=f"{BRAND_FOOTER} · " + ", ".join(steps).replace("**", ""))
        return box

    # ----- components --------------------------------------------------------------------------
    def build(self) -> None:
        self.clear_items()
        start = self.page * SELECTS_PER_PAGE
        for row, field in enumerate(self.pickers[start : start + SELECTS_PER_PAGE]):
            self.add_item(self.picker_for(field, row))
        forms = [self.texts[i : i + TEXT_PER_FORM] for i in range(0, len(self.texts), TEXT_PER_FORM)]
        for number, group in enumerate(forms[:3]):
            label = "Details" if len(forms) == 1 else f"Details {number + 1}/{len(forms)}"
            button = discord.ui.Button(label=label, emoji="✏️", style=discord.ButtonStyle.primary, row=3)
            button.callback = self._form_opener(group)
            self.add_item(button)
        if self.pages > 1:
            back = discord.ui.Button(label="◀", style=discord.ButtonStyle.secondary, row=3)
            back.disabled = self.page == 0
            back.callback = self._turn(-1)
            ahead = discord.ui.Button(label="▶", style=discord.ButtonStyle.secondary, row=3)
            ahead.disabled = self.page >= self.pages - 1
            ahead.callback = self._turn(1)
            self.add_item(back)
            self.add_item(ahead)
        run = discord.ui.Button(label="Run", emoji="✅", style=discord.ButtonStyle.success, row=4)
        run.disabled = bool(self.missing)
        run.callback = self.run
        save = discord.ui.Button(label="Save", emoji="💾", style=discord.ButtonStyle.primary, row=4)
        save.disabled = not self.packed()
        save.callback = self.save
        cancel = discord.ui.Button(label="Cancel", style=discord.ButtonStyle.secondary, row=4)
        cancel.callback = self.cancel
        self.add_item(run)
        self.add_item(save)
        if self.has_saved:
            forget = discord.ui.Button(
                label="Forget saved", emoji="🧹", style=discord.ButtonStyle.secondary, row=4
            )
            forget.callback = self.forget
            self.add_item(forget)
        self.add_item(cancel)

    def picker_for(self, field: Field, row: int) -> discord.ui.Item:
        current = self.values[field.name]
        placeholder = f"{field.label}{'' if field.required else ' (optional)'}"
        if field.help:
            placeholder += f" · {field.help}"
        placeholder = placeholder[:150]
        listed = self.suggestions.get(field.name)
        if listed or field.param.choices or field.kind is Opt.boolean:
            if listed:
                pairs = [(str(choice.name), choice.value) for choice in listed[:25]]
                placeholder = (f"{field.label} · pick one, or type it under ✏️ Details")[:150]
            elif field.param.choices:
                pairs = [(str(choice.name), choice.value) for choice in field.param.choices[:25]]
            else:
                pairs = [("Yes", True), ("No", False)]
            chosen = current.value if isinstance(current, app_commands.Choice) else current
            options = [
                discord.SelectOption(label=name[:100], value=str(index), default=value == chosen)
                for index, (name, value) in enumerate(pairs)
            ]
            select: discord.ui.Item = discord.ui.Select(placeholder=placeholder, options=options, row=row)

            async def picked_choice(
                interaction: discord.Interaction, field=field, pairs=pairs, select=select
            ):
                self.values[field.name] = pairs[int(select.values[0])][1]
                await self.refresh(interaction)

            select.callback = picked_choice
            return select
        if isinstance(current, SavedChannel):
            current = current.channel
        defaults = [current] if current is not UNSET and hasattr(current, "id") else []
        if field.kind is Opt.user:
            select = discord.ui.UserSelect(placeholder=placeholder, row=row, default_values=defaults)
        elif field.kind is Opt.role:
            select = discord.ui.RoleSelect(placeholder=placeholder, row=row, default_values=defaults)
        elif field.kind is Opt.mentionable:
            select = discord.ui.MentionableSelect(placeholder=placeholder, row=row, default_values=defaults)
        else:
            types = list(field.param.channel_types or [])
            kwargs: dict[str, Any] = {"placeholder": placeholder, "row": row, "default_values": defaults}
            if types:
                kwargs["channel_types"] = types
            select = discord.ui.ChannelSelect(**kwargs)

        async def picked(interaction: discord.Interaction, field=field, select=select):
            self.values[field.name] = select.values[0] if select.values else UNSET
            await self.refresh(interaction)

        select.callback = picked
        return select

    def _form_opener(self, group: list[Field]):
        async def open_form(interaction: discord.Interaction) -> None:
            await interaction.response.send_modal(DetailsForm(self, group))

        return open_form

    def _turn(self, step: int):
        async def turn(interaction: discord.Interaction) -> None:
            self.page = max(0, min(self.pages - 1, self.page + step))
            await self.refresh(interaction)

        return turn

    async def load_suggestions(self, interaction: discord.Interaction) -> None:
        """Options that Discord used to autocomplete (polls, giveaways, wipes, bounties, commands)
        become a dropdown of the same suggestions; typing the value stays possible in the form."""
        for field in self.texts:
            suggest = getattr(field.param, "autocomplete", None)
            if suggest is None:
                continue
            try:
                choices = await asyncio.wait_for(suggest(interaction, ""), timeout=1.5)
            except Exception:
                log.debug("No suggestions for %s %s", command_path(self.command), field.name)
                continue
            choices = [choice for choice in (choices or []) if isinstance(choice, app_commands.Choice)]
            if choices:
                self.suggestions[field.name] = choices[:25]
                if field not in self.pickers:
                    self.pickers.append(field)
        self.build()

    async def refresh(self, interaction: discord.Interaction) -> None:
        self.build()
        await interaction.response.edit_message(
            embed=self.embed(interaction.guild, interaction.client), view=self
        )

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.invoker_id:
            return True
        await interaction.response.send_message("🔒 This panel belongs to someone else.", ephemeral=True)
        return False

    # ----- saving ------------------------------------------------------------------------------
    def packed(self) -> dict[str, Any]:
        picks = {}
        for field in self.fields:
            saved = pack(field, self.values[field.name])
            if saved is not None:
                picks[field.name] = saved
        return picks

    def restore(self, picks: dict[str, Any], guild: Any) -> int:
        """Fill the panel from saved picks; returns how many came back."""
        restored = 0
        for field in self.fields:
            if field.name not in picks:
                continue
            value = unpack(field, picks[field.name], guild)
            if value is not UNSET:
                self.values[field.name] = value
                restored += 1
        return restored

    @staticmethod
    def _store(interaction: discord.Interaction) -> Any:
        return getattr(interaction.client, "database", None)

    async def save(self, interaction: discord.Interaction) -> None:
        store = self._store(interaction)
        picks = self.packed()
        if store is None or interaction.guild is None or not picks:
            self.problem = "Nothing to save yet: pick or type something first."
            return await self.refresh(interaction)
        try:
            store.save_panel_picks(
                interaction.guild.id, interaction.user.id, self.command.qualified_name, picks
            )
        except Exception:
            log.exception("Could not save panel picks for %s", command_path(self.command))
            self.problem = "Saving failed. Your picks are still here; try again."
            return await self.refresh(interaction)
        self.has_saved = True
        self.problem = ""
        skipped = " Files aren't saved." if any(f.kind is Opt.attachment for f in self.fields) else ""
        self.notice = f"Saved {len(picks)} pick(s). This panel opens with them next time.{skipped}"
        await self.refresh(interaction)

    async def forget(self, interaction: discord.Interaction) -> None:
        store = self._store(interaction)
        if store is not None and interaction.guild is not None:
            store.save_panel_picks(interaction.guild.id, interaction.user.id, self.command.qualified_name, {})
        self.has_saved = False
        self.notice = "Forgotten. Next time this panel opens empty."
        await self.refresh(interaction)

    # ----- finishing ---------------------------------------------------------------------------
    async def cancel(self, interaction: discord.Interaction) -> None:
        self.stop()
        box = discord.Embed(description=f"✖ {command_path(self.command)} cancelled.", colour=MUTED)
        await interaction.response.edit_message(embed=box, view=None)

    async def transformed(self, interaction: discord.Interaction) -> dict[str, Any]:
        """The values as the command's own code expects them (members, channels, choices, …)."""
        params: dict[str, Any] = {}
        for field in self.fields:
            value = self.values[field.name]
            if value is UNSET:
                continue
            params[field.name] = await field.param.transform(interaction, value)
        return params

    async def run(self, interaction: discord.Interaction) -> None:
        if self.missing:
            self.problem = "Fill in: " + ", ".join(field.label for field in self.missing)
            return await self.refresh(interaction)
        try:
            params = await self.transformed(interaction)
        except app_commands.AppCommandError:
            self.problem = "One of the picks can't be used here (for example a channel of the wrong type)."
            return await self.refresh(interaction)
        self.stop()
        if self.opener is not None:
            done = discord.Embed(description=f"✅ Running {command_path(self.command)}…", colour=CYAN)
            try:
                await self.opener.edit_original_response(embed=done, view=None)
            except discord.HTTPException:
                pass
        await call_command(self.command, self.original, interaction, params)


class DetailsForm(discord.ui.Modal):
    """The typed part of a panel: text, numbers and images."""

    def __init__(self, panel: CommandPanel, group: list[Field]) -> None:
        super().__init__(title=f"{command_path(panel.command)}"[:45], timeout=PANEL_TIMEOUT)
        self.panel = panel
        self.group = group
        self.inputs: dict[str, Any] = {}
        for field in group:
            current = panel.values[field.name]
            if field.kind is Opt.attachment:
                component: Any = discord.ui.FileUpload(required=field.required, max_values=1)
            else:
                style = discord.TextStyle.paragraph if field.name in LONG_TEXT else discord.TextStyle.short
                component = discord.ui.TextInput(
                    style=style,
                    required=field.required,
                    default=None if current is UNSET else str(current)[:4000],
                    max_length=4000 if style is discord.TextStyle.paragraph else 400,
                )
            self.inputs[field.name] = component
            self.add_item(
                discord.ui.Label(
                    text=field.label[:45],
                    description=(field.help or None) and field.help[:100],
                    component=component,
                )
            )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        problems = []
        for field in self.group:
            component = self.inputs[field.name]
            if isinstance(component, discord.ui.FileUpload):
                files = list(component.values or [])
                if files:
                    self.panel.values[field.name] = files[0]
                continue
            try:
                self.panel.values[field.name] = parse_text(field, str(component.value or ""))
            except ValueError as error:
                problems.append(str(error))
        self.panel.problem = "\n".join(problems)
        await self.panel.refresh(interaction)


async def call_command(command: app_commands.Command, original: Any, interaction: Any, params: dict) -> None:
    """Run the command's own code; failures go to the bot's usual command error handler."""
    try:
        if command.binding is not None:
            await original(command.binding, interaction, **params)
        else:
            await original(interaction, **params)
    except Exception as error:
        wrapped = error if isinstance(error, app_commands.AppCommandError) else None
        if wrapped is None:
            wrapped = app_commands.CommandInvokeError(command, error)
        tree = getattr(getattr(interaction, "client", None), "tree", None)
        if tree is not None:
            await tree.on_error(interaction, wrapped)
        else:
            raise


def _opener(command: app_commands.Command, original: Any):
    async def open_panel(interaction: discord.Interaction, params: dict[str, Any]) -> None:
        panel = CommandPanel(command, interaction.user.id, original)
        panel.opener = interaction
        store = getattr(interaction.client, "database", None)
        if store is not None and interaction.guild is not None:
            try:
                picks = store.panel_picks(interaction.guild.id, interaction.user.id, command.qualified_name)
            except Exception:
                log.exception("Could not load saved picks for %s", command_path(command))
                picks = {}
            if picks:
                panel.has_saved = True
                count = panel.restore(picks, interaction.guild)
                panel.notice = f"Loaded {count} saved pick(s). Change anything, or press 🧹 to forget them."
        await panel.load_suggestions(interaction)
        await interaction.response.send_message(
            embed=panel.embed(interaction.guild, interaction.client), view=panel, ephemeral=True
        )

    return open_panel


def panelize(tree: app_commands.CommandTree) -> int:
    """Turn every command with options into a panel command. Returns how many were changed."""
    changed = 0

    def walk(command: Any) -> None:
        nonlocal changed
        if isinstance(command, app_commands.Group):
            for child in command.commands:
                walk(child)
            return
        if not isinstance(command, app_commands.Command) or getattr(command, "__panel_params__", None):
            return
        if not command._params:
            return
        command.__panel_params__ = list(command._params.values())
        command._params = {}
        command._do_call = _opener(command, command._callback)
        changed += 1

    for command in tree.get_commands():
        walk(command)
    return changed
