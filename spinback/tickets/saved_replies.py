"""Saved replies: ready-made answers staff send in one click from Staff tools.

Each server gets three starters the first time, and staff add, use and remove their own (up to 25).
In a reply, {player} becomes a mention of the ticket owner and {staff} the sender's name.
"""

from __future__ import annotations

from typing import Any

from spinback.core.utils import utcnow

MAX_REPLIES = 25
NAME_CHARS = 100
BODY_CHARS = 1800

STARTERS: tuple[tuple[str, str], ...] = (
    (
        "Need more details",
        "Thanks {player}! So we can look into this, please send:\n"
        "- your **gamertag**\n- the **server** and **grid**\n- roughly **when** it happened (with your timezone)\n"
        "- a clip or screenshot if you have one",
    ),
    (
        "Looking into it",
        "Thanks {player}, I've got everything I need. I'm checking this now and will update you here.",
    ),
    (
        "All sorted",
        "That should be sorted now, {player}. If anything's still wrong just reply here, otherwise "
        "I'll close the ticket shortly. Thanks for your patience!",
    ),
)


def ensure_tables(database: Any) -> None:
    with database.connect() as db:
        db.execute(
            """CREATE TABLE IF NOT EXISTS saved_replies (guild_id INTEGER NOT NULL, name TEXT NOT NULL COLLATE NOCASE,
            body TEXT NOT NULL, created_by INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL,
            PRIMARY KEY (guild_id, name))"""
        )
        db.execute("CREATE TABLE IF NOT EXISTS saved_reply_seeded (guild_id INTEGER PRIMARY KEY)")


def _seed(db: Any, guild_id: int) -> None:
    if db.execute("SELECT 1 FROM saved_reply_seeded WHERE guild_id=?", (guild_id,)).fetchone():
        return
    db.execute("INSERT INTO saved_reply_seeded(guild_id) VALUES (?)", (guild_id,))
    now = utcnow().isoformat()
    for name, body in STARTERS:
        db.execute(
            "INSERT OR IGNORE INTO saved_replies(guild_id, name, body, created_at) VALUES (?,?,?,?)",
            (guild_id, name, body, now),
        )


def all_replies(database: Any, guild_id: int) -> list[tuple[str, str]]:
    """(name, body) pairs, alphabetical. The first call for a server adds the starters."""
    ensure_tables(database)
    with database.connect() as db:
        _seed(db, guild_id)
        rows = db.execute(
            "SELECT name, body FROM saved_replies WHERE guild_id=? ORDER BY name COLLATE NOCASE", (guild_id,)
        ).fetchall()
    return [(str(row["name"]), str(row["body"])) for row in rows]


def get_reply(database: Any, guild_id: int, name: str) -> str | None:
    return dict((key.lower(), body) for key, body in all_replies(database, guild_id)).get(name.lower())


def save_reply(database: Any, guild_id: int, name: str, body: str, actor_id: int) -> str:
    """Add or replace a saved reply. Raises ValueError with a message staff can read."""
    name = " ".join(str(name or "").split())[:NAME_CHARS]
    body = str(body or "").strip()[:BODY_CHARS]
    if not name or not body:
        raise ValueError("A saved reply needs a name and some text.")
    existing = {key.lower() for key, _ in all_replies(database, guild_id)}
    if name.lower() not in existing and len(existing) >= MAX_REPLIES:
        raise ValueError(f"You already have {MAX_REPLIES} saved replies. Remove one first.")
    with database.connect() as db:
        db.execute(
            "INSERT INTO saved_replies(guild_id, name, body, created_by, created_at) VALUES (?,?,?,?,?) "
            "ON CONFLICT(guild_id, name) DO UPDATE SET body=excluded.body, created_by=excluded.created_by",
            (guild_id, name, body, int(actor_id or 0), utcnow().isoformat()),
        )
    return name


def delete_reply(database: Any, guild_id: int, name: str) -> bool:
    ensure_tables(database)
    with database.connect() as db:
        return (
            db.execute("DELETE FROM saved_replies WHERE guild_id=? AND name=?", (guild_id, name)).rowcount > 0
        )


def fill(body: str, owner_id: int, staff_name: str) -> str:
    """Put the player's mention and the sender's name into a saved reply."""
    return body.replace("{player}", f"<@{int(owner_id)}>").replace("{staff}", staff_name)
