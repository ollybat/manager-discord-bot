"""Shared ticket metadata, time, naming, and access-control helpers."""

from __future__ import annotations

import json
import os
import re
import unicodedata
from datetime import UTC, datetime
from typing import Any, TypeVar
from urllib.parse import quote, unquote, urlsplit

import discord

TICKET_TOPIC_PREFIX = "spinback-ticket"
CUSTOM_ID_PREFIX = "spinback:"
# Panels, buttons, and ticket channels created before the SpinBack rename still carry the
# old prefixes. They are read (never written) so nothing posted earlier stops working.
LEGACY_CUSTOM_ID_PREFIX = "grid-a1:"
LEGACY_TICKET_TOPIC_PREFIXES = ("grid-a1-ticket",)
FEEDBACK_SCORES = (1, 2, 3, 4, 5)
PRIORITIES = ("low", "normal", "high", "urgent")
DEFAULT_PRIORITY = "normal"
PRIORITY_LABELS = {"low": "🟢 Low", "normal": "🔵 Normal", "high": "🟠 High", "urgent": "🔴 Urgent"}

T = TypeVar("T")

_ZERO_WIDTH = dict.fromkeys(map(ord, "\u200b\u200c\u200d\ufeff"), None)
_LINK_TRANSLATION = str.maketrans(
    {
        "。": ".",
        "．": ".",
        "／": "/",
        "：": ":",
    }
)
_DOMAIN_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_DOMAIN_TLD = r"(?:[a-z]{2,63}|xn--[a-z0-9-]{2,59})"
_LINK_DOMAIN_RE = re.compile(
    r"(?<![\w@])"
    r"(?:https?://|www\.)?"
    + _DOMAIN_LABEL
    + r"(?:\."
    + _DOMAIN_LABEL
    + r")*\."
    + _DOMAIN_TLD
    + r"(?:[/:?#][^\s<>]*)?",
    re.IGNORECASE,
)
_OBFUSCATED_DOMAIN_RE = re.compile(
    r"(?<![\w@])"
    r"(?:https?://|www\.)?"
    + _DOMAIN_LABEL
    + r"(?:\s+\.\s+"
    + _DOMAIN_LABEL
    + r")*\s+\.\s+"
    + _DOMAIN_TLD
    + r"(?:[/:?#][^\s<>]*)?",
    re.IGNORECASE,
)
_INVITE_RE = re.compile(
    r"(?:discord(?:app)?\s*\.\s*(?:gg|com\s*/\s*invite)|discord\s*\.\s*gg)",
    re.IGNORECASE,
)
_DOMAIN_RE = re.compile(
    _DOMAIN_LABEL + r"(?:\." + _DOMAIN_LABEL + r")*\." + _DOMAIN_TLD,
    re.IGNORECASE,
)


ISSUE_NAMES = {
    "ingame": "In-game inquiry",
    "billing": "Billing",
    "bounty": "Bounty claim",
    "general": "General",
    # Older ticket types, kept so tickets opened before the panel change still read well.
    "base": "Base",
    "clan": "Clan",
    "shop": "Shop",
    "raid": "Raid",
    "bug": "Bug",
    "reimburse": "Reimbursement",
}


def issue_name(issue: str) -> str:
    """How a ticket type reads to people: "ingame" becomes "In-game inquiry"."""
    return ISSUE_NAMES.get(issue, issue.replace("_", " ").title())


def utcnow() -> datetime:
    """Return the current time as an aware UTC datetime."""
    return datetime.now(UTC)


PRIORITY_MARKERS = {"low": "🟢", "normal": "🔵", "high": "🟠", "urgent": "🔴"}
TICKET_REGIONS: tuple[tuple[str, str, str], ...] = (
    ("EU", "🇪🇺", "European servers and players"),
    ("NA", "🇺🇸", "North American servers and players"),
)
"""Supported ticket regions: value, flag, and the hint the picker shows."""
TICKET_REGION_VALUES = frozenset(value for value, _, _ in TICKET_REGIONS)


def region_flag(region: str) -> str:
    """Flag for a ticket region, or a globe when the value is unknown."""
    code = str(region or "").strip().upper()
    return next((flag for value, flag, _ in TICKET_REGIONS if value == code), "🌍")


def region_display(region: str) -> str:
    """Flag plus region code, for panels, embeds, and transcripts."""
    code = str(region or "").strip().upper()
    return f"{region_flag(code)} {code}".strip()


def region_hint(region: str) -> str:
    """Short description of a ticket region for pickers and prompts."""
    code = str(region or "").strip().upper()
    return next((hint for value, _, hint in TICKET_REGIONS if value == code), "Support region")


"""Leading marker so the ticket list groups itself by urgency at a glance."""


def sanitize_channel_name(*parts: str, limit: int = 90) -> str:
    """Build a Discord-safe, bounded name from any number of parts."""
    raw_name = "-".join(str(part) for part in parts if part)
    sanitized = re.sub(r"[^a-z0-9-]+", "-", raw_name.lower()).strip("-")
    sanitized = re.sub(r"-+", "-", sanitized).strip("-")
    return (sanitized or "ticket")[: max(1, int(limit))]


def ticket_channel_name(
    issue: str,
    username: str,
    ticket_id: str,
    priority: str = DEFAULT_PRIORITY,
    region: str | None = None,
) -> str:
    """Readable ticket channel name: urgency marker, region, category, owner, reference."""
    marker = PRIORITY_MARKERS.get(priority, PRIORITY_MARKERS[DEFAULT_PRIORITY])
    parts = (region, issue, username, ticket_id) if region else (issue, username, ticket_id)
    body = sanitize_channel_name(*parts, limit=84)
    return f"{marker}-{body}"[:99]


def ticket_status_title(title: str | None, indicator: str) -> str:
    """Replace any existing status prefix without accumulating decorations."""
    base_title = re.sub(
        r"^(?:(?:🟢|🟡|🔴|🟣|💜|💙|🎫)\s*)+",
        "",
        title or "",
    ).strip()
    return f"{indicator} 🎫 {base_title}"[:256]


def inactivity_custom_id(action: str, ticket_id: str) -> str:
    """Give inactivity controls unique, persistent IDs for their ticket."""
    if action not in {"keep", "staff", "close"}:
        raise ValueError("unknown inactivity action")

    safe_ticket_id = re.sub(r"[^A-Za-z0-9_-]", "", str(ticket_id))[:32]
    if not safe_ticket_id:
        raise ValueError("ticket_id is required")

    return f"spinback:inactive:{safe_ticket_id}:{action}"[:100]


def feedback_custom_id(score: int, ticket_id: str) -> str:
    """Give each rating button a persistent ID tied to its ticket."""
    if score not in FEEDBACK_SCORES:
        raise ValueError("unknown feedback score")

    safe_ticket_id = re.sub(r"[^A-Za-z0-9_-]", "", str(ticket_id))[:32]
    if not safe_ticket_id:
        raise ValueError("ticket_id is required")

    return f"spinback:feedback:{safe_ticket_id}:{score}"[:100]


def server_emoji(guild: Any, names: tuple[str, ...]) -> str:
    """The first of these emoji names the server itself defines, as Discord markup, else an empty string."""
    emojis = getattr(guild, "emojis", None) or ()
    for name in names:
        for candidate in emojis:
            if str(getattr(candidate, "name", "")).lower() == str(name).lower():
                return str(candidate)
    return ""


def rules_custom_id(section: str) -> str:
    """Give each rules panel button a persistent ID tied to its section."""
    safe_section = re.sub(r"[^A-Za-z0-9_-]", "", str(section)).lower()[:32]
    if not safe_section:
        raise ValueError("section is required")

    return f"spinback:rules:{safe_section}"[:100]


def suggestion_custom_id(vote: str, suggestion_id: str) -> str:
    """Give each suggestion vote button a persistent ID tied to its suggestion."""
    if vote not in ("up", "down"):
        raise ValueError("unknown suggestion vote")

    safe_id = re.sub(r"[^A-Za-z0-9_-]", "", str(suggestion_id))[:32]
    if not safe_id:
        raise ValueError("suggestion_id is required")

    return f"spinback:suggestion:{safe_id}:{vote}"[:100]


def legacy_custom_id(custom_id: str | None) -> str | None:
    """Map a current SpinBack component ID to the ID the same control had before the rename."""
    if custom_id and custom_id.startswith(CUSTOM_ID_PREFIX):
        return (LEGACY_CUSTOM_ID_PREFIX + custom_id[len(CUSTOM_ID_PREFIX) :])[:100]
    return None


def ticket_topic(ticket_id: str, owner_id: int, issue: str, region: str) -> str:
    """Encode the minimum routing metadata in a ticket channel topic."""
    encoded_issue = quote(issue, safe="")
    return f"{TICKET_TOPIC_PREFIX};id={ticket_id};owner={owner_id};issue={encoded_issue};region={region}"


def parse_ticket_topic(
    channel: discord.abc.GuildChannel | None,
) -> dict[str, str]:
    """Read ticket routing metadata, returning an empty mapping for other channels."""
    if not isinstance(channel, discord.TextChannel):
        return {}
    topic = channel.topic or ""
    if not any(
        topic.startswith(f"{prefix};") for prefix in (TICKET_TOPIC_PREFIX, *LEGACY_TICKET_TOPIC_PREFIXES)
    ):
        return {}

    result: dict[str, str] = {}
    topic_data = channel.topic.split(";", 1)[1]
    for part in topic_data.split(";"):
        if "=" not in part:
            continue
        key, value = part.split("=", 1)
        result[key] = unquote(value)

    return result


def is_ticket(channel: discord.abc.GuildChannel | None) -> bool:
    """Return whether a channel carries the SpinBack ticket topic marker."""
    return bool(parse_ticket_topic(channel))


def active_ticket_owner(row: Any, user_id: int) -> bool:
    """Return whether user_id owns a ticket that is still open to activity."""
    if not row:
        return False

    try:
        status = row["status"]
        owner_id = int(row["owner_id"])
        requested_user_id = int(user_id)
    except (KeyError, IndexError, TypeError, ValueError):
        return False

    return status in {"open", "close_requested"} and owner_id == requested_user_id


def staff_member(member: discord.Member, database: Any = None) -> bool:
    """Ticket staff access: the roles saved by /setup roles, plus the server and bot owner.

    Discord permissions are deliberately not consulted, so a server decides for itself
    which roles may work tickets by running /setup roles.
    """
    if not isinstance(member, discord.Member):
        return False
    guild = getattr(member, "guild", None)
    if guild is None:
        return False
    if guild.owner_id == member.id:
        return True

    configured_owner_id = (os.getenv("OWNER_ID", "") or "").strip()
    if configured_owner_id and str(member.id) == configured_owner_id:
        return True
    if database is None:
        return False

    # Notification targets and extra viewer roles do not automatically grant staff access.
    staff_role_ids = set(database.configured_permission_role_ids(guild.id))
    if not staff_role_ids:
        return False
    return any(role.id in staff_role_ids for role in member.roles)


def normalize_link_text(text: str) -> str:
    """Normalize Unicode punctuation without joining ordinary sentence fragments."""
    normalized = unicodedata.normalize("NFKC", text)
    normalized = normalized.translate(_ZERO_WIDTH).translate(_LINK_TRANSLATION)
    # Only compact whitespace in explicit URL prefixes. General whitespace around
    # periods is preserved so prose such as "Yes. Thanks" is not turned into a host.
    normalized = re.sub(
        r"\bhttps?\s*:\s*/\s*/\s*",
        lambda match: re.sub(r"\s+", "", match.group(0)),
        normalized,
        flags=re.IGNORECASE,
    )
    return re.sub(r"\bwww\s*\.\s*", "www.", normalized, flags=re.IGNORECASE)


def is_http_url(value: str) -> bool:
    """Accept absolute HTTP(S) evidence links without fetching them server-side."""
    try:
        parsed = urlsplit((value or "").strip())
    except ValueError:
        return False

    return parsed.scheme.lower() in {"http", "https"} and bool(parsed.netloc)


def normalize_domain(value: str) -> str | None:
    """Normalize a hostname for the anti-link whitelist, or return None if invalid."""
    domain = value.strip().lower().rstrip(".")
    if not domain or len(domain) > 253 or any(character.isspace() for character in domain):
        return None

    domain = re.sub(r"^https?://", "", domain)
    domain = domain.split("/", 1)[0].split(":", 1)[0].lstrip(".")
    return domain if _DOMAIN_RE.fullmatch(domain) else None


ANTI_LINK_LIST_MAX = 50
ANTI_LINK_STRIKES = 3
ANTI_LINK_STRIKE_WINDOW_SECONDS = 600.0
ANTI_LINK_TIMEOUT_MAX_MINUTES = 1440


def anti_link_strike(
    strikes: dict[Any, list[float]],
    key: Any,
    now: float,
    *,
    window: float = ANTI_LINK_STRIKE_WINDOW_SECONDS,
) -> int:
    """Count one blocked link for key and return how many it has inside the window.

    Old strikes and keys with none left are dropped, so the dict never grows without limit.
    """
    cutoff = now - window
    for other in [k for k, times in strikes.items() if not times or times[-1] < cutoff]:
        strikes.pop(other, None)
    times = [t for t in strikes.get(key, []) if t >= cutoff]
    times.append(now)
    strikes[key] = times
    return len(times)


def anti_link_list_updates(
    config: Any,
    *,
    allow_domain: str | None = None,
    unallow_domain: str | None = None,
    bypass_role_id: int | None = None,
) -> tuple[dict[str, str], list[str]]:
    """Changes to the anti-link allowed sites and bypass roles, and a line saying what changed for each.

    A bypass role is toggled: picking one already on the list takes it off. Raises ValueError for a bad site.
    """
    domains = safe_json_list(config["anti_links_whitelist_domains"] if config else "[]", str)
    roles = safe_json_list(config["anti_links_bypass_roles"] if config else "[]", int)
    updates: dict[str, str] = {}
    notes: list[str] = []
    if allow_domain:
        domain = normalize_domain(allow_domain)
        if domain and domain.startswith("www.") and domain.count(".") > 1:
            domain = domain[4:]
        if not domain:
            raise ValueError(f"`{allow_domain[:60]}` isn't a website address. Type it like `youtube.com`.")
        if domain not in domains:
            if len(domains) >= ANTI_LINK_LIST_MAX:
                raise ValueError(f"Up to {ANTI_LINK_LIST_MAX} allowed sites. Remove one first.")
            domains.append(domain)
        notes.append(f"Allowed `{domain}` (and its subdomains).")
    if unallow_domain:
        domain = normalize_domain(unallow_domain) or unallow_domain.strip().lower()
        if domain not in domains and domain.startswith("www."):
            domain = domain[4:]
        if domain in domains:
            domains.remove(domain)
            notes.append(f"`{domain}` is blocked again.")
        else:
            notes.append(f"`{domain}` wasn't on the allowed list.")
    if allow_domain or unallow_domain:
        updates["anti_links_whitelist_domains"] = json.dumps(sorted(set(domains)))
    if bypass_role_id is not None:
        if bypass_role_id in roles:
            roles.remove(bypass_role_id)
            notes.append(f"<@&{bypass_role_id}> is checked again.")
        else:
            if len(roles) >= ANTI_LINK_LIST_MAX:
                raise ValueError(f"Up to {ANTI_LINK_LIST_MAX} bypass roles. Remove one first.")
            roles.append(bypass_role_id)
            notes.append(f"<@&{bypass_role_id}> can post links now.")
        updates["anti_links_bypass_roles"] = json.dumps(roles)
    return updates, notes


def anti_link_config_updates(
    enabled: bool | None = None,
    action: str | None = None,
    log_channel_id: int | None = None,
    *,
    clear_log_channel: bool = False,
    timeout_minutes: int | None = None,
) -> dict[str, int | str | None]:
    """Build a partial anti-link settings update without resetting omitted fields."""
    if timeout_minutes is not None and not 0 <= timeout_minutes <= ANTI_LINK_TIMEOUT_MAX_MINUTES:
        raise ValueError(f"the repeat timeout must be 0 (off) to {ANTI_LINK_TIMEOUT_MAX_MINUTES} minutes")
    if action is not None and action not in {"delete", "delete_warn", "delete_log"}:
        raise ValueError("action must be delete, delete_warn, or delete_log")
    if clear_log_channel and log_channel_id is not None:
        raise ValueError("choose a log channel or clear it, not both")

    updates: dict[str, int | str | None] = {}
    if enabled is not None:
        updates["anti_links_enabled"] = int(enabled)
    if action is not None:
        updates["anti_links_action"] = action
    if log_channel_id is not None:
        updates["anti_links_log_channel"] = int(log_channel_id)
    elif clear_log_channel:
        updates["anti_links_log_channel"] = None
    if timeout_minutes is not None:
        updates["anti_links_timeout_minutes"] = int(timeout_minutes)
    return updates


def safe_json_list(value: Any, item_type: type[T]) -> list[T]:
    """Return a bounded typed list; malformed or hostile DB values never break events."""
    try:
        raw = json.loads(value) if isinstance(value, str) else value
    except (TypeError, ValueError, json.JSONDecodeError):
        return []

    if not isinstance(raw, list):
        return []

    result: list[T] = []
    for item in raw:
        try:
            if isinstance(item, bool):
                continue
            converted = item_type(item)
            if item_type is str and not converted.strip():
                continue
            result.append(converted)
        except (TypeError, ValueError):
            continue

    return result[:100]


def detected_external_links(
    text: str,
    whitelist: tuple[str, ...] = (),
) -> list[str]:
    """Find external URLs and Discord invites, ignoring exact/subdomain whitelist entries."""
    normalized_text = normalize_link_text(text or "")
    allowed_domains = {domain for domain in (normalize_domain(item) for item in whitelist) if domain}
    found_links: list[str] = []
    seen_links: set[str] = set()

    candidates = [(match.group(0), False) for match in _LINK_DOMAIN_RE.finditer(normalized_text)]
    candidates.extend((match.group(0), True) for match in _OBFUSCATED_DOMAIN_RE.finditer(normalized_text))

    for matched_text, obfuscated in candidates:
        raw_link = matched_text.rstrip(".,!?;:)]}")
        if obfuscated:
            raw_link = re.sub(r"\s*\.\s*", ".", raw_link)
        candidate = raw_link if raw_link.startswith(("http://", "https://")) else f"https://{raw_link}"
        try:
            host = (urlsplit(candidate).hostname or "").lower().rstrip(".")
        except ValueError:
            continue

        is_whitelisted = any(host == allowed or host.endswith(f".{allowed}") for allowed in allowed_domains)
        if host and not is_whitelisted and raw_link not in seen_links:
            found_links.append(raw_link)
            seen_links.add(raw_link)

    for match in _INVITE_RE.finditer(normalized_text):
        invite = re.sub(r"\s*([./])\s*", r"\1", match.group(0))
        if invite.casefold() not in {link.casefold() for link in found_links}:
            found_links.append(invite)

    return found_links
