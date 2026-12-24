"""The bot's own icons, in place of ordinary emoji.

A Discord bot can own pictures that it may use as emoji in any message, without a permission or a server's emoji slots.
At the start `ensure()` puts the ones that are missing on this bot; from then on every card shows them (spinback/ui/kit.py
calls `dress()`). The code keeps writing ordinary emoji, and those are what people see until then.

The pictures are in brand/icons/. They are the same ones the RCE bot has, drawn there with `node scripts/draw-icons.js`
from Phosphor Icons (MIT, see brand/icons/LICENSE.txt). A changed picture needs a new name: Discord keeps the old one
under the name it has.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

FOLDER = Path(__file__).parent / "icons"
PREFIX = "sb_"
GIVE_UP_AFTER = 5  # refusals in a row
MAX_TEXT = 4000

ICONS: dict[str, str] = {
    "ok": "✅ ✔",
    "no": "❌",
    "warn": "⚠",
    "info": "ℹ",
    "unset": "⬜ ▫",
    "on": "🟢",
    "off": "🔴",
    "part": "🟡 🟠",
    "idle": "⚫ ⚪",
    "dot": "🔵 🔹",
    "blue": "🟦",
    "red": "🟥",
    "green": "🟩",
    "wait": "⏳ ⌛",
    "test": "🧪",
    "refresh": "🔄 ♻",
    "swap": "🔁",
    "back": "↩ ⬅",
    "next": "➡",
    "play": "▶",
    "prev": "◀",
    "close": "✖",
    "bin": "🗑",
    "edit": "✏",
    "note": "📝",
    "plus": "➕",
    "minus": "➖",
    "search": "🔎 🔍",
    "list": "📋",
    "pages": "📑",
    "file": "📄",
    "receipt": "🧾",
    "send": "📤",
    "receive": "📥",
    "up": "⬆ 🔼",
    "down": "⬇ 🔽",
    "pause": "⏸",
    "end": "⏹",
    "stop": "🛑",
    "block": "⛔ 🚫",
    "skip": "⏭",
    "save": "💾",
    "number": "🔢",
    "eye": "👁 👀",
    "pin": "📌",
    "place": "📍",
    "point": "👉",
    "hand": "✋",
    "wave": "👋",
    "shield": "🛡 🔰",
    "rookie": "🐣",
    "guard": "👮",
    "swords": "⚔",
    "key": "🔑",
    "lock": "🔒",
    "unlock": "🔓",
    "trophy": "🏆",
    "crown": "👑",
    "medal": "🎖 🏅",
    "first": "🥇",
    "second": "🥈",
    "third": "🥉",
    "bag": "🎒",
    "crate": "📦",
    "gift": "🎁",
    "people": "👥",
    "person": "👤 🧍",
    "skull": "💀 ☠",
    "blood": "🩸",
    "link": "🔗",
    "clock": "🕒",
    "timer": "⏱",
    "alarm": "⏰",
    "finish": "🏁",
    "flag": "🚩",
    "pad": "🎮",
    "chat": "💬",
    "target": "🎯",
    "tools": "🛠 🔧",
    "hammer": "🔨",
    "home": "🏠 🏡",
    "nuke": "☢",
    "maze": "🌀",
    "ship": "🚢",
    "ticket": "🎟 🎫",
    "scroll": "📜",
    "book": "📚 📖",
    "log": "📒",
    "door": "🚪",
    "gem": "💎 💠",
    "coins": "🪙 💰",
    "money": "💷",
    "card": "💳",
    "dome": "🫧",
    "spark": "✨",
    "server": "🖥",
    "cart": "🛒",
    "shop": "🏪",
    "camp": "🏕",
    "mask": "🎭",
    "star": "⭐",
    "horn": "📣 📢",
    "gear": "⚙",
    "id": "🪪",
    "date": "📅 🗓",
    "ruler": "📏",
    "fire": "🔥",
    "tag": "🏷",
    "bell": "🔔",
    "wall": "🧱",
    "console": "📟",
    "keys": "⌨",
    "globe": "🌐 🌍",
    "broom": "🧹",
    "heart": "❤",
    "radio": "📻",
    "signal": "📡 🛰",
    "mail": "✉ 📨 📭",
    "rocket": "🚀",
    "bolt": "⚡",
    "plug": "🔌",
    "scales": "⚖",
    "storm": "🌪",
    "spy": "🕵",
    "chip": "🎰",
    "party": "🎉",
    "paint": "🎨 🌈",
    "map": "🗺",
    "compass": "🧭",
    "hill": "⛰",
    "plane": "✈",
    "chute": "🪂",
    "heli": "🚁",
    "rig": "🛢",
    "bomb": "💥",
    "robot": "🤖",
    "siren": "🚨",
    "cap": "🎓",
    "forever": "♾",
    "video": "🎥",
    "ask": "❓ ❔",
    "idea": "💡",
    "puzzle": "🧩",
    "memory": "🧠",
    "rise": "📈",
    "fall": "📉",
    "hat": "🏗",
    "plan": "🏟 🎪",
    "moon": "🌗",
    "bed": "🛏",
    "boot": "👢",
    "sad": "😢",
    "gun": "🔫",
    "snow": "❄ 🧊",
    "paw": "🐻 🐾",
    "toolbox": "🧰",
    "thumb": "👍",
    "thumbdown": "👎",
}
"""Name → the emoji it stands for."""

WHITE = {"ok", "no", "test", "stop", "block"}
"""These have a white one as well, for a button of the same colour."""

BAR = ("bar_l", "bar_m", "bar_r", "bar_l0", "bar_m0", "bar_r0")
"""The pieces of a progress bar: left end, middle and right end, full and empty (0)."""

_ids: dict[str, int] = {}
_names = {emoji: name for name, words in ICONS.items() for emoji in words.split()}
# Not one that is part of a longer emoji: joined to another, or with a skin tone.
_EMOJI = re.compile(
    "(?<!\u200d)(?:" + "|".join(map(re.escape, _names)) + ")(?!\ufe0f?[\u200d\U0001f3fb-\U0001f3ff])\ufe0f?"
)
_BAR = re.compile("[▰▱]{2,}")
# Left alone: code, links and icons that are there already.
_KEEP = re.compile(r"(```[\s\S]*?```|`[^`\n]*`|\[[^\]\n]*\]\(<?https?:[^)\s]+\)|<a?:\w+:\d+>)")
_COLOURED = {1, 3, 4}  # button styles


def names() -> list[str]:
    """Every picture this bot puts on Discord."""
    return [*ICONS, *(f"{name}_w" for name in ICONS if name in WHITE), *BAR]


def path(name: str) -> Path:
    return FOLDER / f"{name}.png"


def use(found: Mapping[str, Any]) -> None:
    """The icons this bot has on Discord, {"sb_ok": 123…}; without any it writes ordinary emoji."""
    _ids.clear()
    _ids.update({name: int(id) for name, id in found.items()})


def _written(name: str) -> str | None:
    full = PREFIX + name
    return f"<:{full}:{_ids[full]}>" if full in _ids else None


def _bar(found: re.Match[str]) -> str:
    run = found.group()
    ends = {0: "l", len(run) - 1: "r"}
    pieces = [_written(f"bar_{ends.get(n, 'm')}{'' if ch == '▰' else '0'}") for n, ch in enumerate(run)]
    return "".join(pieces) if all(pieces) else run


def _dress(words: str) -> str:
    """A text with icons for its emoji, outside code and links."""
    parts = _KEEP.split(words)
    for n in range(0, len(parts), 2):
        swapped = _EMOJI.sub(
            lambda m: _written(_names[m.group().replace("\ufe0f", "")]) or m.group(), parts[n]
        )
        parts[n] = _BAR.sub(_bar, swapped)
    return "".join(parts)


def _dress_headings(words: str) -> str:
    return re.sub(r"^#{1,3} .*$", lambda line: _dress(line.group()), words, flags=re.M)


def _dress_emoji(part: dict[str, Any], white: bool = False) -> None:
    emoji = part.get("emoji")
    if not emoji or emoji.get("id"):
        return
    name = _names.get(str(emoji.get("name")).replace("\ufe0f", ""))
    if name is None:
        return
    full = PREFIX + (f"{name}_w" if white and name in WHITE else name)
    if full in _ids:
        part["emoji"] = {"id": str(_ids[full]), "name": full}


def dress(components: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Puts the icons on a message, in place. All words together never get longer than Discord takes."""
    if not _ids:
        return components
    texts: list[dict[str, Any]] = []

    def visit(part: dict[str, Any]) -> None:
        if part["type"] == 10:
            texts.append(part)
        elif part["type"] == 2:
            _dress_emoji(part, part.get("style") in _COLOURED)
        elif part["type"] == 3:
            for option in part.get("options", ()):
                _dress_emoji(option)
        for child in part.get("components") or ():
            visit(child)
        if part.get("accessory"):
            visit(part["accessory"])

    for part in components:
        visit(part)
    for change in (_dress, _dress_headings):
        new = [change(t["content"]) for t in texts]
        if sum(map(len, new)) <= MAX_TEXT:
            for t, words in zip(texts, new, strict=True):
                t["content"] = words
            break
    return components


_ICON = re.compile(r"<a?:sb_(\w+):\d+>")
_PIECES = {name: "▱" if name.endswith("0") else "▰" for name in BAR}


def plain(words: str) -> str:
    """The other way round: ordinary emoji for the icons of either SpinBack bot, for a text file or the AI."""

    def emoji(found: re.Match[str]) -> str:
        name = found.group(1)
        return _PIECES.get(name) or ICONS.get(name.removesuffix("_w"), "").split(" ")[0]

    return _ICON.sub(emoji, words)


async def ensure(client: Any) -> None:
    """Puts the missing icons on Discord. That happens once: at every later start they are already there."""
    ids: dict[str, int] = {}
    added = refused = 0
    why = ""
    try:
        have = {emoji.name: emoji.id for emoji in await client.fetch_application_emojis()}
    except Exception as error:  # Discord being down must never stop the bot starting.
        log.warning("The bot's icons could not be read from Discord: %s", error)
        return
    for name in names():
        full = PREFIX + name
        if full in have:
            ids[full] = have[full]
            continue
        try:
            made = await client.create_application_emoji(name=full, image=path(name).read_bytes())
        except Exception as error:
            why = str(error)
            refused += 1
            if refused >= GIVE_UP_AFTER:
                break
            continue
        ids[full] = made.id
        added += 1
        refused = 0
    use(ids)
    if added:
        log.info("Icons: %s put on Discord", added)
    if why:
        log.warning("Not every icon could be put on Discord, so some stay ordinary emoji: %s", why)
