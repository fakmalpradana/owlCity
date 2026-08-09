"""Give the platform accounts, so import and delete stop being open to anyone.

Until this revision every route was unauthenticated. A visitor could POST a
CityGML upload or DELETE a whole dataset, which on a public host means the demo
data survives exactly as long as nobody tries.

The reader role gets SELECT on app.user because login runs before a session
exists and reads nothing but the row it is authenticating; owlcity_api keeps the
write side (last_login_at, and account management by an admin).

Revision ID: 0004_user_auth
Revises: 0003_building_footprint
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004_user_auth"
down_revision: str | None = "0003_building_footprint"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UTC_NOW = sa.text("timezone('utc', now())")
ROLES = "'viewer','editor','admin'"


def upgrade() -> None:
    op.create_table(
        "user",
        sa.Column("user_id", postgresql.UUID(as_uuid=True), primary_key=True),
        # Case-insensitive by construction: the application lowercases before it
        # writes, and the unique constraint then means what people expect.
        sa.Column("email", sa.Text(), nullable=False),
        # scrypt from hashlib, stored as "scrypt$n$r$p$salt$hash" in hex. The
        # parameters travel with the hash so they can be raised later without
        # invalidating every existing password.
        sa.Column("password_hash", sa.Text(), nullable=False),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=UTC_NOW),
        sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(f"role IN ({ROLES})", name="ck_user_role"),
        sa.CheckConstraint("email = lower(email)", name="ck_user_email_lowercase"),
        sa.CheckConstraint("position('@' in email) > 1", name="ck_user_email_shape"),
        sa.UniqueConstraint("email", name="uq_user_email"),
        schema="app",
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON app.user TO owlcity_api")
    op.execute("GRANT SELECT ON app.user TO owlcity_reader")


def downgrade() -> None:
    op.drop_table("user", schema="app")
