"""What the ticket AI learns from the server's own staff.

- Saved replies: the answers staff wrote and use (Staff tools → Saved replies). The AI treats them as the
  server's approved wording and facts, so its answers match what staff would say.
- Knowledge gaps: server questions the AI could not answer, so staff can add a saved reply and the AI
  knows it next time. They show in the weekly report and in !aigaps.
- Solved tickets: recent closed tickets of the same type that went well (rated 4 or 5 stars, or the player
  pressed "That fixed it"), as one line each: what the problem was and how staff solved it. The AI uses
  them to see how this server usually handles a problem, never to talk about other players.

AI_LEARN=0 stops the AI reading saved replies and solved tickets.
"""

from __future__ import annotations

import json
import os
from datetime import timedelta
from typing import Any

from spinback.core.utils import utcnow
from spinback.tickets import saved_replies

SOLVED_DAYS = 90
SOLVED_LIMIT = 6
LINE_CHARS = 260
REPLY_CHARS = 350
REPLIES_TOTAL = 3000


def enabled() -> bool:
    return os.getenv("AI_LEARN", "1").strip().lower() not in {"0", "off", "false", "no"}


def _clean(text: Any, limit: int) -> str:
    flat = " ".join(str(text or "").split())
    return flat if len(flat) <= limit else flat[: limit - 1].rstrip() + "…"


def approved_answers(database: Any, guild_id: int) -> str:
    """The server's saved replies, as the AI reads them."""
    if not enabled():
        return ""
    lines, used = [], 0
    for name, body in saved_replies.all_replies(database, guild_id):
        text = body.replace("{player}", "you").replace("{staff}", "the staff member")
        line = f"- {_clean(name, saved_replies.NAME_CHARS)}: {_clean(text, REPLY_CHARS)}"
        if used + len(line) > REPLIES_TOTAL:
            break
        lines.append(line)
        used += len(line)
    return "\n".join(lines)


def _summary(metadata: Any) -> str:
    try:
        data = json.loads(metadata or "{}")
    except (TypeError, ValueError):
        return ""
    return str(data.get("summary", "")) if isinstance(data, dict) else ""


def solved_examples(database: Any, guild_id: int, issue: str, exclude: str = "") -> str:
    """How staff solved recent, well-received tickets of the same type, one line each."""
    if not enabled():
        return ""
    since = (utcnow() - timedelta(days=SOLVED_DAYS)).isoformat()
    with database.connect() as db:
        rows = db.execute(
            "SELECT t.ticket_id, t.close_reason, f.score, "
            "(SELECT a.metadata FROM audit_log a WHERE a.ticket_id=t.ticket_id AND a.action='ai_staff_summary' "
            "ORDER BY a.id DESC LIMIT 1) AS ai_summary, "
            "EXISTS(SELECT 1 FROM audit_log a WHERE a.ticket_id=t.ticket_id AND a.action='ai_solved') AS ai_solved "
            "FROM tickets t LEFT JOIN ticket_feedback f ON f.ticket_id=t.ticket_id "
            "WHERE t.guild_id=? AND t.issue=? AND t.status='closed' AND t.ticket_id<>? AND t.closed_at>=? "
            "ORDER BY t.closed_at DESC LIMIT 40",
            (guild_id, issue, exclude, since),
        ).fetchall()
    lines = []
    for row in rows:
        good = (row["score"] is not None and int(row["score"]) >= 4) or bool(row["ai_solved"])
        problem = _summary(row["ai_summary"])
        fix = row["close_reason"] or ""
        if not good or not (problem or fix):
            continue
        if row["ai_solved"] and not fix:
            fix = "the AI's answer fixed it"
        parts = []
        if problem:
            parts.append(f"Problem: {_clean(problem, LINE_CHARS // 2)}")
        if fix:
            parts.append(f"Solved: {_clean(fix, LINE_CHARS // 2)}")
        lines.append("- " + " | ".join(parts))
        if len(lines) >= SOLVED_LIMIT:
            break
    return "\n".join(lines)


def knowledge_gaps(database: Any, guild_id: int, days: int = 7, limit: int = 8) -> list[tuple[str, int]]:
    """Questions the AI could not answer lately, most asked first, as (question, times asked)."""
    since = (utcnow() - timedelta(days=days)).isoformat()
    with database.connect() as db:
        rows = db.execute(
            "SELECT metadata FROM audit_log WHERE guild_id=? AND action='ai_knowledge_gap' AND created_at>=? "
            "ORDER BY id DESC LIMIT 300",
            (guild_id, since),
        ).fetchall()
    counts: dict[str, int] = {}
    wording: dict[str, str] = {}
    for row in rows:
        try:
            question = " ".join(str(json.loads(row["metadata"] or "{}").get("question", "")).split())
        except (TypeError, ValueError, AttributeError):
            continue
        if not question:
            continue
        key = question.lower().rstrip("?!. ")
        counts[key] = counts.get(key, 0) + 1
        wording.setdefault(key, question)
    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return [(wording[key], count) for key, count in ranked[:limit]]


def gap_lines(gaps: list[tuple[str, int]]) -> str:
    return "\n".join(
        f"- {_clean(question, 150)}" + (f" (asked {count} times)" if count > 1 else "")
        for question, count in gaps
    )
