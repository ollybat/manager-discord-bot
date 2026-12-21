"""Tickets: opening, updating, notes, history, feedback, closing and the audit trail."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta
from typing import Any

from spinback.core.db.constants import MODERATION_ACTIONS, NOTE_ACTION
from spinback.core.utils import FEEDBACK_SCORES, PRIORITIES, utcnow


class TicketsMixin:
    """Database methods for tickets. Mixed into `Database`, which provides `connect()`."""

    def open_ticket_for_owner(self, guild_id: int, owner_id: int) -> sqlite3.Row | None:
        """Return the owner's one active ticket, if present."""
        query = (
            "SELECT * FROM tickets WHERE guild_id=? AND owner_id=? AND status IN ('open','close_requested')"
        )
        with self.connect() as db:
            return db.execute(query, (guild_id, owner_id)).fetchone()

    def owner_tickets(self, guild_id: int, owner_id: int, limit: int = 10) -> list[sqlite3.Row]:
        """One member's tickets in this server, open ones first, then the newest closed ones."""
        query = (
            "SELECT * FROM tickets WHERE guild_id=? AND owner_id=? "
            "ORDER BY CASE WHEN status IN ('open','close_requested') THEN 0 ELSE 1 END, opened_at DESC LIMIT ?"
        )
        with self.connect() as db:
            return db.execute(query, (guild_id, owner_id, max(1, min(25, int(limit))))).fetchall()

    def open_tickets(self, guild_id: int) -> list[sqlite3.Row]:
        """Return all open tickets for one guild in database order."""
        query = "SELECT * FROM tickets WHERE guild_id=? AND status IN ('open','close_requested')"
        with self.connect() as db:
            return db.execute(query, (guild_id,)).fetchall()

    def open_tickets_all(self) -> list[sqlite3.Row]:
        """Return active tickets across every configured guild."""
        query = "SELECT * FROM tickets WHERE status IN ('open','close_requested')"
        with self.connect() as db:
            return db.execute(query).fetchall()

    def ticket(self, ticket_id: str) -> sqlite3.Row | None:
        """Fetch a ticket by its stable, generated ID."""
        with self.connect() as db:
            return db.execute(
                "SELECT * FROM tickets WHERE ticket_id=?",
                (ticket_id,),
            ).fetchone()

    def create_ticket(
        self,
        *,
        ticket_id: str,
        guild_id: int,
        channel_id: int,
        owner_id: int,
        issue: str,
        region: str,
        opened_at: str,
        last_activity_at: str,
        details: str | None = None,
    ) -> None:
        """Insert a ticket and its audit event as one all-or-nothing transaction."""
        ticket_values = {
            "ticket_id": ticket_id,
            "guild_id": guild_id,
            "channel_id": channel_id,
            "owner_id": owner_id,
            "issue": issue,
            "region": region,
            "opened_at": opened_at,
            "last_activity_at": last_activity_at,
            "details": (details or "")[:1500],
        }
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                db.execute(
                    "INSERT INTO tickets "
                    "(ticket_id, guild_id, channel_id, owner_id, issue, region, opened_at, last_activity_at, details) "
                    "VALUES (:ticket_id, :guild_id, :channel_id, :owner_id, :issue, :region, :opened_at, :last_activity_at, :details)",
                    ticket_values,
                )
                db.execute(
                    "INSERT INTO audit_log(guild_id, ticket_id, actor_id, action, created_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (guild_id, ticket_id, owner_id, "opened", utcnow().isoformat()),
                )
                db.execute("COMMIT")
            except Exception:
                db.execute("ROLLBACK")
                raise

    def update_ticket(self, ticket_id: str, **values: Any) -> None:
        """Update allowlisted ticket fields without interpolating caller-provided SQL."""
        allowed_fields = {
            "status",
            "claimed_by",
            "close_requested_by",
            "last_activity_at",
            "inactivity_notice_at",
            "owner_left",
            "auto_close_at",
            "auto_close_reason",
            "closed_at",
            "closed_by",
            "close_reason",
            "transcript_filename",
            "urgent_at",
            "urgent_by",
            "priority",
        }
        unknown_fields = set(values) - allowed_fields
        if unknown_fields:
            raise ValueError(f"unknown ticket fields: {unknown_fields}")
        if values.get("priority") is not None and values["priority"] not in PRIORITIES:
            raise ValueError("unknown priority")
        if not values:
            return

        assignments = ", ".join(f"{field}=?" for field in values)
        parameters = (*values.values(), ticket_id)
        with self.connect() as db:
            db.execute(
                f"UPDATE tickets SET {assignments} WHERE ticket_id=?",
                parameters,
            )

    def add_ticket_note(self, ticket_id: str, guild_id: int, actor_id: int, note: str) -> str:
        """Store an internal staff note on a ticket and return the trimmed text."""
        text = " ".join(str(note or "").split())[:500]
        if not text:
            raise ValueError("a note needs some text")
        self.audit(guild_id, ticket_id, actor_id, NOTE_ACTION, json.dumps({"note": text}))
        return text

    def player_history(self, guild_id: int, owner_id: int, *, exclude: str = "", limit: int = 5):
        """A player's earlier tickets on this server, newest first, with how each one ended.

        Returns a player_memory.PlayerHistory. ``exclude`` leaves out the ticket being worked on now.
        """
        from spinback.ai.player_memory import RECENT_DAYS, PlayerHistory, ticket_from_row

        since = (utcnow() - timedelta(days=RECENT_DAYS)).isoformat()
        with self.connect() as db:
            rows = db.execute(
                "SELECT t.ticket_id, t.issue, t.region, t.status, t.opened_at, t.close_reason, t.claimed_by, "
                "f.score, "
                "(SELECT a.metadata FROM audit_log a WHERE a.ticket_id=t.ticket_id AND a.action='ai_staff_summary' "
                "ORDER BY a.id DESC LIMIT 1) AS ai_summary, "
                "(SELECT a.metadata FROM audit_log a WHERE a.ticket_id=t.ticket_id AND a.action=? "
                "ORDER BY a.id DESC LIMIT 1) AS last_note "
                "FROM tickets t LEFT JOIN ticket_feedback f ON f.ticket_id=t.ticket_id "
                "WHERE t.guild_id=? AND t.owner_id=? AND t.ticket_id<>? ORDER BY t.opened_at DESC LIMIT ?",
                (NOTE_ACTION, guild_id, owner_id, exclude, max(1, min(int(limit), 10))),
            ).fetchall()
            counts = db.execute(
                "SELECT COUNT(*) AS total, SUM(CASE WHEN opened_at>=? THEN 1 ELSE 0 END) AS recent "
                "FROM tickets WHERE guild_id=? AND owner_id=? AND ticket_id<>?",
                (since, guild_id, owner_id, exclude),
            ).fetchone()
        return PlayerHistory(
            tickets=[ticket_from_row(row) for row in rows],
            recent=int(counts["recent"] or 0),
            total=int(counts["total"] or 0),
        )

    def has_audit(self, ticket_id: str, action: str) -> bool:
        """True when this ticket already has an audit event of this kind."""
        with self.connect() as db:
            return (
                db.execute(
                    "SELECT 1 FROM audit_log WHERE ticket_id=? AND action=? LIMIT 1", (ticket_id, action)
                ).fetchone()
                is not None
            )

    def ticket_notes(self, guild_id: int, ticket_id: str, limit: int = 10) -> list[sqlite3.Row]:
        """Return a ticket's internal notes newest first."""
        with self.connect() as db:
            return db.execute(
                "SELECT actor_id, metadata, created_at FROM audit_log "
                "WHERE guild_id=? AND ticket_id=? AND action=? ORDER BY id DESC LIMIT ?",
                (guild_id, ticket_id, NOTE_ACTION, max(1, min(int(limit), 25))),
            ).fetchall()

    def member_history(self, guild_id: int, member_id: int, limit: int = 10) -> list[sqlite3.Row]:
        """Return recent moderation actions recorded against one member."""
        placeholders = ", ".join("?" for _ in MODERATION_ACTIONS)
        with self.connect() as db:
            return db.execute(
                "SELECT actor_id, action, metadata, created_at FROM audit_log "
                f"WHERE guild_id=? AND action IN ({placeholders}) AND metadata LIKE ? "
                "ORDER BY id DESC LIMIT ?",
                (guild_id, *MODERATION_ACTIONS, f"%member={int(member_id)}%", max(1, min(int(limit), 25))),
            ).fetchall()

    def moderation_activity(self, guild_id: int, since: str, limit: int = 500) -> list[sqlite3.Row]:
        """Return every recorded moderation action for one server since an ISO-8601 timestamp."""
        placeholders = ", ".join("?" for _ in MODERATION_ACTIONS)
        with self.connect() as db:
            return db.execute(
                "SELECT actor_id, action, metadata, created_at FROM audit_log "
                f"WHERE guild_id=? AND action IN ({placeholders}) AND created_at >= ? "
                "ORDER BY id DESC LIMIT ?",
                (guild_id, *MODERATION_ACTIONS, since, max(1, min(int(limit), 1000))),
            ).fetchall()

    def audit(
        self,
        guild_id: int,
        ticket_id: str | None,
        actor_id: int,
        action: str,
        metadata: str = "{}",
    ) -> None:
        """Append an immutable audit event with an ISO-8601 UTC timestamp."""
        with self.connect() as db:
            db.execute(
                "INSERT INTO audit_log "
                "(guild_id, ticket_id, actor_id, action, metadata, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (guild_id, ticket_id, actor_id, action, metadata, utcnow().isoformat()),
            )

    def closed_count(self, guild_id: int, region: str | None = None) -> int:
        """Count archived tickets, optionally limited to a support region."""
        query = "SELECT COUNT(*) FROM closed_tickets WHERE guild=?"
        parameters: tuple[Any, ...] = (guild_id,)
        if region is not None:
            query += " AND region=?"
            parameters = (guild_id, region)

        with self.connect() as db:
            return int(db.execute(query, parameters).fetchone()[0])

    def save_feedback(
        self,
        ticket_id: str,
        guild_id: int,
        owner_id: int,
        score: int,
        *,
        created_at: str | None = None,
    ) -> int:
        """Store or replace one ticket owner's rating and append an audit event."""
        if score not in FEEDBACK_SCORES:
            raise ValueError("unknown feedback score")
        moment = created_at or utcnow().isoformat()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                db.execute(
                    "INSERT INTO ticket_feedback(ticket_id, guild_id, owner_id, score, created_at) "
                    "VALUES(?,?,?,?,?) "
                    "ON CONFLICT(ticket_id) DO UPDATE SET score=excluded.score, created_at=excluded.created_at",
                    (ticket_id, guild_id, owner_id, score, moment),
                )
                db.execute(
                    "INSERT INTO audit_log(guild_id, ticket_id, actor_id, action, metadata, created_at) "
                    "VALUES(?,?,?,?,?,?)",
                    (
                        guild_id,
                        ticket_id,
                        owner_id,
                        "feedback_recorded",
                        json.dumps({"score": score}),
                        moment,
                    ),
                )
                db.execute("COMMIT")
            except Exception:
                db.execute("ROLLBACK")
                raise
        return score

    def feedback_summary(self, guild_id: int) -> tuple[float | None, int]:
        """Average rating and number of ratings recorded for one guild."""
        with self.connect() as db:
            row = db.execute(
                "SELECT AVG(score) AS average, COUNT(*) AS total FROM ticket_feedback WHERE guild_id=?",
                (guild_id,),
            ).fetchone()
        total = int(row["total"] or 0)
        return (round(float(row["average"]), 2), total) if total else (None, 0)

    def feedback_scores(self, guild_id: int) -> list[int]:
        """Every stored rating for one guild, newest first."""
        with self.connect() as db:
            rows = db.execute(
                "SELECT score FROM ticket_feedback WHERE guild_id=? ORDER BY created_at DESC",
                (guild_id,),
            ).fetchall()
        return [int(row["score"]) for row in rows]

    def feedback_for(self, ticket_id: str) -> sqlite3.Row | None:
        """One ticket's stored rating, if the owner has rated it."""
        with self.connect() as db:
            return db.execute(
                "SELECT * FROM ticket_feedback WHERE ticket_id=?",
                (ticket_id,),
            ).fetchone()

    def feedback_pending(
        self,
        *,
        days: int = 7,
        limit: int = 200,
        now: datetime | None = None,
    ) -> list[str]:
        """Recently closed tickets with no rating yet, for startup view restore."""
        since = ((now or utcnow()) - timedelta(days=max(0, int(days)))).isoformat()
        with self.connect() as db:
            rows = db.execute(
                "SELECT ticket_id FROM tickets WHERE status='closed' AND closed_at >= ? "
                "AND ticket_id NOT IN (SELECT ticket_id FROM ticket_feedback) "
                "ORDER BY closed_at DESC LIMIT ?",
                (since, max(1, int(limit))),
            ).fetchall()
        return [row["ticket_id"] for row in rows]

    def mark_owner_left(self, guild_id, owner_id):
        with self.connect() as db:
            rows = db.execute(
                "SELECT ticket_id FROM tickets WHERE guild_id=? AND owner_id=? AND status IN ('open','close_requested')",
                (guild_id, owner_id),
            ).fetchall()
            db.execute(
                "UPDATE tickets SET owner_left=1,auto_close_reason='owner_left' WHERE guild_id=? AND owner_id=? AND status IN ('open','close_requested')",
                (guild_id, owner_id),
            )
            return [r["ticket_id"] for r in rows]

    def mark_activity(self, ticket_id: str) -> None:
        """Record activity and cancel any pending inactivity auto-close deadline."""
        self.update_ticket(
            ticket_id,
            last_activity_at=utcnow().isoformat(),
            inactivity_notice_at=None,
            auto_close_at=None,
            auto_close_reason=None,
        )

    def mark_inactivity_dm_unavailable(self, ticket_id: str, noticed_at: str) -> bool:
        """Record a permanent DM failure once without scheduling an unannounced close."""
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                row = db.execute(
                    "SELECT guild_id, status, inactivity_notice_at FROM tickets WHERE ticket_id=?",
                    (ticket_id,),
                ).fetchone()
                if (
                    not row
                    or row["status"] not in ("open", "close_requested")
                    or row["inactivity_notice_at"] is not None
                ):
                    db.execute("COMMIT")
                    return False
                db.execute(
                    "UPDATE tickets SET inactivity_notice_at=?, auto_close_at=NULL, "
                    "auto_close_reason='dm_unavailable' WHERE ticket_id=?",
                    (noticed_at, ticket_id),
                )
                db.execute(
                    "INSERT INTO audit_log(guild_id, ticket_id, actor_id, action, metadata, created_at) "
                    "VALUES (?, ?, 0, ?, ?, ?)",
                    (
                        row["guild_id"],
                        ticket_id,
                        "inactivity_notice_dm_unavailable",
                        json.dumps({"auto_close": False}),
                        noticed_at,
                    ),
                )
                db.execute("COMMIT")
                return True
            except Exception:
                db.execute("ROLLBACK")
                raise

    def keep_ticket_open(self, ticket_id: str) -> bool:
        """Restore a live ticket after its owner explicitly checks in."""
        with self.connect() as db:
            changed = db.execute(
                "UPDATE tickets SET status='open', close_requested_by=NULL, last_activity_at=?, inactivity_notice_at=NULL, auto_close_at=NULL, auto_close_reason=NULL WHERE ticket_id=? AND status IN ('open','close_requested')",
                (utcnow().isoformat(), ticket_id),
            ).rowcount
            return bool(changed)

    def ticket_by_channel(self, channel_id):
        with self.connect() as db:
            return db.execute(
                "SELECT * FROM tickets WHERE channel_id=? AND status IN ('open','close_requested')",
                (channel_id,),
            ).fetchone()

    def mark_channel_missing(self, channel_id, reason="channel_missing"):
        with self.connect() as db:
            row = db.execute(
                "SELECT * FROM tickets WHERE channel_id=? AND status IN ('open','close_requested')",
                (channel_id,),
            ).fetchone()
            if not row:
                return None
            now = utcnow().isoformat()
            db.execute(
                "UPDATE tickets SET status='closed', closed_at=?, close_reason=? WHERE ticket_id=?",
                (now, reason, row["ticket_id"]),
            )
            db.execute(
                "INSERT INTO audit_log(guild_id,ticket_id,actor_id,action,metadata,created_at) VALUES(?,?,?,?,?,?)",
                (
                    row["guild_id"],
                    row["ticket_id"],
                    0,
                    "channel_missing",
                    json.dumps({"channel_id": channel_id}),
                    now,
                ),
            )
            return row["ticket_id"]

    def finalize_ticket_close(
        self, ticket_id, *, closed_by, reason, closed_at, region, issue, transcript_filename
    ):
        """Atomically mark a ticket closed and record its archive/audit row."""
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                row = db.execute(
                    "SELECT guild_id, status FROM tickets WHERE ticket_id=?", (ticket_id,)
                ).fetchone()
                if not row or row["status"] not in ("open", "close_requested"):
                    db.execute("COMMIT")
                    return False
                changed = db.execute(
                    "UPDATE tickets SET status='closed', closed_at=?, closed_by=?, close_reason=?, transcript_filename=? "
                    "WHERE ticket_id=? AND status IN ('open','close_requested')",
                    (closed_at, closed_by, reason[:1000], transcript_filename, ticket_id),
                ).rowcount
                if changed:
                    db.execute(
                        "INSERT INTO closed_tickets(guild,region,issue,closed_by,reason,closed_at) VALUES(?,?,?,?,?,?)",
                        (row["guild_id"], region, issue, closed_by, reason[:1000], closed_at),
                    )
                    db.execute(
                        "INSERT INTO audit_log(guild_id,ticket_id,actor_id,action,metadata,created_at) VALUES(?,?,?,?,?,?)",
                        (
                            row["guild_id"],
                            ticket_id,
                            closed_by,
                            "closed",
                            json.dumps({"region": region, "issue": issue, "reason": reason[:1000]}),
                            closed_at,
                        ),
                    )
                db.execute("COMMIT")
                return bool(changed)
            except Exception:
                db.execute("ROLLBACK")
                raise

    def close_orphaned_ticket(self, ticket_id):
        """Close an open ticket whose Discord channel was confirmed missing."""
        now = utcnow().isoformat()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                row = db.execute(
                    "SELECT guild_id, channel_id, status FROM tickets WHERE ticket_id=?", (ticket_id,)
                ).fetchone()
                if not row or row["status"] not in ("open", "close_requested"):
                    db.execute("COMMIT")
                    return False
                changed = db.execute(
                    "UPDATE tickets SET status='closed', closed_at=?, close_reason=? "
                    "WHERE ticket_id=? AND status IN ('open','close_requested')",
                    (now, "Channel missing (auto-cleaned)", ticket_id),
                ).rowcount
                if changed:
                    db.execute(
                        "INSERT INTO audit_log(guild_id,ticket_id,actor_id,action,metadata,created_at) VALUES(?,?,?,?,?,?)",
                        (
                            row["guild_id"],
                            ticket_id,
                            0,
                            "channel_missing_cleanup",
                            json.dumps({"channel_id": row["channel_id"]}),
                            now,
                        ),
                    )
                db.execute("COMMIT")
                return bool(changed)
            except Exception:
                db.execute("ROLLBACK")
                raise

    def request_ticket_close(self, ticket_id: str, requested_by: int) -> bool:
        """Set a close request only if the ticket is still open (idempotent under races)."""
        query = (
            "UPDATE tickets SET status='close_requested', close_requested_by=? "
            "WHERE ticket_id=? AND status='open'"
        )
        with self.connect() as db:
            changed = db.execute(query, (requested_by, ticket_id)).rowcount
        return bool(changed)

    def set_priority(self, ticket_id: str, priority: str, actor_id: int) -> bool:
        """Set an active ticket's priority and audit the change."""
        if priority not in PRIORITIES:
            raise ValueError("unknown priority")
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                row = db.execute(
                    "SELECT guild_id, priority FROM tickets WHERE ticket_id=? "
                    "AND status IN ('open','close_requested')",
                    (ticket_id,),
                ).fetchone()
                if not row:
                    db.execute("COMMIT")
                    return False
                db.execute("UPDATE tickets SET priority=? WHERE ticket_id=?", (priority, ticket_id))
                db.execute(
                    "INSERT INTO audit_log(guild_id, ticket_id, actor_id, action, metadata, created_at) "
                    "VALUES(?,?,?,?,?,?)",
                    (
                        row["guild_id"],
                        ticket_id,
                        actor_id,
                        "priority_changed",
                        json.dumps({"from": row["priority"], "to": priority}),
                        utcnow().isoformat(),
                    ),
                )
                db.execute("COMMIT")
            except Exception:
                db.execute("ROLLBACK")
                raise
        return True

    def priority_counts(self, guild_id: int) -> dict[str, int]:
        """Open-ticket counts keyed by priority."""
        query = (
            "SELECT priority, COUNT(*) AS tickets FROM tickets "
            "WHERE guild_id=? AND status IN ('open','close_requested') GROUP BY priority"
        )
        with self.connect() as db:
            rows = db.execute(query, (guild_id,)).fetchall()
        return {row["priority"]: int(row["tickets"]) for row in rows}

    def set_claim(self, ticket_id: str, claimed_by: int | None) -> None:
        """Set or clear a ticket's current staff assignee."""
        self.update_ticket(ticket_id, claimed_by=claimed_by)

    def assign_ticket(
        self,
        ticket_id: str,
        assignee_id: int,
        *,
        actor_id: int | None = None,
        allow_reassign: bool = False,
    ) -> tuple[str, int | None]:
        """Atomically claim or explicitly reassign an active ticket and audit it."""
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                row = db.execute(
                    "SELECT guild_id, status, claimed_by FROM tickets WHERE ticket_id=?",
                    (ticket_id,),
                ).fetchone()
                if not row or row["status"] not in ("open", "close_requested"):
                    db.execute("COMMIT")
                    return "inactive", None

                current_assignee = row["claimed_by"]
                if current_assignee == assignee_id:
                    db.execute("COMMIT")
                    return "already_assigned", current_assignee
                if current_assignee is not None and not allow_reassign:
                    db.execute("COMMIT")
                    return "already_claimed", current_assignee

                changed = db.execute(
                    "UPDATE tickets SET claimed_by=? WHERE ticket_id=? "
                    "AND status IN ('open','close_requested')",
                    (assignee_id, ticket_id),
                ).rowcount
                if not changed:
                    db.execute("COMMIT")
                    return "inactive", None

                action = "ticket_reassigned" if current_assignee is not None else "ticket_claimed"
                db.execute(
                    "INSERT INTO audit_log(guild_id, ticket_id, actor_id, action, metadata, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        row["guild_id"],
                        ticket_id,
                        assignee_id if actor_id is None else actor_id,
                        action,
                        json.dumps({"previous_assignee": current_assignee, "new_assignee": assignee_id}),
                        utcnow().isoformat(),
                    ),
                )
                db.execute("COMMIT")
                return "assigned", current_assignee
            except Exception:
                db.execute("ROLLBACK")
                raise
