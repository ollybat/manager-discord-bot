"""Player memory: a player's earlier tickets, for the AI helper and for staff.

Nothing new is stored for this. It reads what the bot already keeps: closed tickets with their close
reason, the AI's hand-over note for staff, staff notes and the player's rating.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from spinback.core.utils import utcnow

RECENT_DAYS = 30


@dataclass
class PlayerTicket:
    ticket_id: str
    issue: str
    region: str
    status: str
    opened_at: str
    close_reason: str = ""
    claimed_by: int | None = None
    ai_summary: str = ""
    staff_note: str = ""
    score: int | None = None


@dataclass
class PlayerHistory:
    tickets: list[PlayerTicket] = field(default_factory=list)
    recent: int = 0  # tickets opened in the last RECENT_DAYS days (this one not counted)
    total: int = 0

    def __bool__(self) -> bool:
        return self.total > 0


def _from_json(raw: Any, key: str) -> str:
    try:
        value = json.loads(raw or "{}").get(key)
    except (TypeError, ValueError, AttributeError):
        return ""
    return " ".join(str(value or "").split())


def ticket_from_row(row: Any) -> PlayerTicket:
    return PlayerTicket(
        ticket_id=str(row["ticket_id"]),
        issue=str(row["issue"] or ""),
        region=str(row["region"] or ""),
        status=str(row["status"] or ""),
        opened_at=str(row["opened_at"] or ""),
        close_reason=" ".join(str(row["close_reason"] or "").split()),
        claimed_by=row["claimed_by"],
        ai_summary=_from_json(row["ai_summary"], "summary"),
        staff_note=_from_json(row["last_note"], "note"),
        score=row["score"],
    )


def when(timestamp: str, now: datetime | None = None) -> str:
    """'today', 'yesterday', '5 days ago', '3 weeks ago', '4 months ago'."""
    try:
        moment = datetime.fromisoformat(timestamp)
    except (TypeError, ValueError):
        return "some time ago"
    now = now or utcnow()
    if moment.tzinfo is None and now.tzinfo is not None:
        moment = moment.replace(tzinfo=now.tzinfo)
    days = max(0, (now - moment).days)
    if days == 0:
        return "today"
    if days == 1:
        return "yesterday"
    if days < 14:
        return f"{days} days ago"
    if days < 60:
        return f"{days // 7} weeks ago"
    return f"{days // 30} months ago"


def _label(text: str) -> str:
    return text.replace("_", " ").replace("-", " ").strip().capitalize() or "Ticket"


def _outcome(ticket: PlayerTicket) -> str:
    if ticket.status in {"open", "close_requested"}:
        return "still open"
    return f'closed: "{ticket.close_reason[:160]}"' if ticket.close_reason else "closed"


def _counts(history: PlayerHistory) -> str:
    total = "1 earlier ticket" if history.total == 1 else f"{history.total} earlier tickets"
    return f"{total}, {history.recent} in the last {RECENT_DAYS} days."


def for_ai(history: PlayerHistory, now: datetime | None = None) -> str:
    """The player's earlier tickets as the AI reads them. Staff notes are left out on purpose: they are
    private, and the AI writes to the player."""
    if not history:
        return ""
    lines = [_counts(history)]
    for ticket in history.tickets:
        parts = [when(ticket.opened_at, now), f"{_label(ticket.issue)} ({ticket.region})", _outcome(ticket)]
        if ticket.ai_summary:
            parts.append(f"AI note at the time: {ticket.ai_summary[:200]}")
        if ticket.score:
            parts.append(f"player rated support {ticket.score}/5")
        lines.append("- " + " · ".join(parts))
    return "\n".join(lines)


def for_staff(history: PlayerHistory, now: datetime | None = None) -> str:
    """The player's earlier tickets for staff, with staff notes and who handled each one."""
    if not history:
        return "First ticket from this player. 🎉"
    lines = [f"**{_counts(history)}**", ""]
    for ticket in history.tickets:
        head = f"**{_label(ticket.issue)}** ({ticket.region}) · {when(ticket.opened_at, now)} · `{ticket.ticket_id}`"
        lines.append(head)
        details = [_outcome(ticket).capitalize()]
        if ticket.claimed_by:
            details.append(f"handled by <@{ticket.claimed_by}>")
        if ticket.score:
            details.append("⭐" * int(ticket.score))
        lines.append("> " + " · ".join(details))
        if ticket.ai_summary:
            lines.append(f"> 🤖 {ticket.ai_summary[:200]}")
        if ticket.staff_note:
            lines.append(f"> 🗒️ {ticket.staff_note[:200]}")
    return "\n".join(lines)
