"""What the Discord server looks like, as text for the ticket AI: categories, channels and roles.

Only channels @everyone can see are listed (so staff-only channels never leak into a player's answer),
with their topics, and roles from the top down with how many members have them. Capped so it fits the
free AI's prompt.
"""

from __future__ import annotations

from typing import Any

LAYOUT_LIMIT = 4000
TOPIC_CHARS = 90
MAX_ROLES = 25


def _public(channel: Any, everyone: Any) -> bool:
    try:
        return bool(channel.permissions_for(everyone).view_channel)
    except Exception:  # an odd channel type: leave it out rather than guess
        return False


def _line(channel: Any) -> str:
    topic = " ".join(str(getattr(channel, "topic", "") or "").split())
    if len(topic) > TOPIC_CHARS:
        topic = topic[: TOPIC_CHARS - 1].rstrip() + "…"
    kind = "🔊 " if getattr(channel, "type", None) is not None and str(channel.type) == "voice" else "#"
    return f"  {kind}{channel.name}" + (f": {topic}" if topic else "")


def layout_text(guild: Any, limit: int = LAYOUT_LIMIT) -> str:
    """Members, the public channels by category, and the roles, at most `limit` characters."""
    if guild is None:
        return ""
    everyone = getattr(guild, "default_role", None)
    parts = [f"Members: {getattr(guild, 'member_count', None) or 'unknown'}"]
    channels: list[str] = []
    try:
        groups = guild.by_category()
    except Exception:
        groups = []
    for category, members in groups:
        visible = [c for c in members if _public(c, everyone)]
        if not visible:
            continue
        channels.append(f"{getattr(category, 'name', None) or 'No category'}:")
        channels.extend(_line(c) for c in visible)
    if channels:
        parts.append("Public channels (point players to these by their exact #name):\n" + "\n".join(channels))
    roles = [
        r
        for r in sorted(getattr(guild, "roles", []), key=lambda r: getattr(r, "position", 0), reverse=True)
        if not getattr(r, "is_default", lambda: False)() and not getattr(r, "managed", False)
    ][:MAX_ROLES]
    if roles:
        parts.append(
            "Roles, highest first:\n"
            + "\n".join(f"  @{r.name} ({len(getattr(r, 'members', []) or [])} members)" for r in roles)
        )
    text = "\n".join(parts)
    if len(text) > limit:
        text = text[: limit - 1].rstrip() + "…"
    return text
