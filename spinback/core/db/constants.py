"""Role fields and audit action names the database parts share."""

PERMISSION_ROLE_FIELDS = (
    "owner_role",
    "co_owner_role",
    "head_admin_role",
    "admin_role",
    "moderator_role",
)
ADMIN_ROLE_FIELDS = PERMISSION_ROLE_FIELDS[:4]
NOTE_ACTION = "note"
MODERATION_ACTIONS = ("kick", "ban", "warn", "timeout", "unban", "untimeout")
