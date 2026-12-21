"""Staff roles: which Discord roles count as staff and which can see tickets."""

from __future__ import annotations


class StaffRolesMixin:
    """Database methods for staff roles. Mixed into `Database`, which provides `connect()`."""

    def staff_role_ids(self, guild_id: int) -> list[int]:
        """Return configured extra ticket-viewer roles in their saved order."""
        row = self.config(guild_id)
        if not row:
            return []
        return [int(row[f"staff_role_{slot}"]) for slot in range(1, 11) if row[f"staff_role_{slot}"]]

    def add_staff_role(self, guild_id: int, role_id: int) -> bool:
        """Add a ticket-viewer role atomically, preserving concurrent selections."""
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                db.execute(
                    "INSERT INTO guild_config(guild_id) VALUES(?) ON CONFLICT DO NOTHING",
                    (guild_id,),
                )
                row = db.execute(
                    "SELECT * FROM guild_config WHERE guild_id=?",
                    (guild_id,),
                ).fetchone()
                current_roles = [
                    int(row[f"staff_role_{slot}"]) for slot in range(1, 11) if row[f"staff_role_{slot}"]
                ]
                if role_id in current_roles:
                    db.execute("COMMIT")
                    return False
                if len(current_roles) >= 10:
                    raise ValueError("You can configure up to 10 staff roles.")

                free_slot = next(slot for slot in range(1, 11) if not row[f"staff_role_{slot}"])
                db.execute(
                    f"UPDATE guild_config SET staff_role_{free_slot}=? WHERE guild_id=?",
                    (role_id, guild_id),
                )
                db.execute("COMMIT")
                return True
            except Exception:
                db.execute("ROLLBACK")
                raise

    def remove_staff_role(self, guild_id: int, role_id: int) -> bool:
        """Remove an extra ticket-viewer role while keeping other slots unchanged."""
        row = self.config(guild_id)
        if not row:
            return False

        for slot in range(1, 11):
            if row[f"staff_role_{slot}"] == role_id:
                self.upsert_config(guild_id, **{f"staff_role_{slot}": None})
                return True
        return False

    def configured_permission_role_ids(self, guild_id):
        row = self.config(guild_id)
        return [int(row[n]) for n in self.PERMISSION_ROLE_FIELDS if row and row[n]]

    def configured_admin_role_ids(self, guild_id):
        """Role IDs that satisfy the elevated setup and moderation commands."""
        row = self.config(guild_id)
        return [int(row[n]) for n in self.ADMIN_ROLE_FIELDS if row and row[n]]

    def missing_permission_roles(self, guild_id) -> list[str]:
        """Names of the staff tiers that still need configuring."""
        row = self.config(guild_id)
        return [name for name in self.PERMISSION_ROLE_FIELDS if not row or not row[name]]

    def permission_roles_ready(self, guild_id) -> bool:
        """True only when /setup roles has configured every staff tier."""
        return not self.missing_permission_roles(guild_id)

    def ticket_access_role_ids(self, guild_id):
        """Role IDs allowed to view tickets, deduplicated in permission-first order."""
        return list(
            dict.fromkeys(self.configured_permission_role_ids(guild_id) + self.staff_role_ids(guild_id))
        )
