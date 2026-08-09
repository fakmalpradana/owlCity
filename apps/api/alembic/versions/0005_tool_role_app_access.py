"""Let owlcity_tool run the import and delete scripts, so the API can drop postgres.

The import and delete routes shelled out to the CLI scripts with
MIGRATION_DATABASE_URL, whose own validator requires the `postgres` user. That
put database superuser credentials in the process that faces the internet: an
RCE, a path traversal, or a stray subprocess would have owned the whole cluster
rather than one schema.

owlcity_tool already had everything it needs in citydb (citydb-tool writes
features there). What it lacked was the app-schema index the same scripts
maintain afterwards, and EXECUTE on citydb_pkg.delete_feature. Granting those
two lets the scripts run as a NOSUPERUSER role and leaves MIGRATION_DATABASE_URL
for Alembic alone.

Revision ID: 0005_tool_role_app_access
Revises: 0004_user_auth
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0005_tool_role_app_access"
down_revision: str | None = "0004_user_auth"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Exactly the tables scripts/ingest_citygml.py, derive_building_heights.py, and
# delete_dataset.py read or write. app.user is deliberately absent: nothing the
# tool role runs has any business touching accounts.
TOOL_CRUD_TABLES = (
    "app.upload, app.dataset, app.job, app.job_event, app.dataset_cityobject, "
    "app.dataset_statistics, app.logical_building, app.logical_building_member, "
    "app.field_provenance, app.visual_cache, app.export, app.building_profile"
)


def upgrade() -> None:
    op.execute("GRANT USAGE ON SCHEMA app TO owlcity_tool")
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {TOOL_CRUD_TABLES} TO owlcity_tool")
    op.execute("GRANT USAGE ON SEQUENCE app.job_event_event_id_seq TO owlcity_tool")
    # delete_dataset.py calls this to cascade a feature removal inside citydb.
    op.execute("GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA citydb_pkg TO owlcity_tool")


def downgrade() -> None:
    op.execute("REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA citydb_pkg FROM owlcity_tool")
    op.execute("REVOKE USAGE ON SEQUENCE app.job_event_event_id_seq FROM owlcity_tool")
    op.execute(f"REVOKE SELECT, INSERT, UPDATE, DELETE ON {TOOL_CRUD_TABLES} FROM owlcity_tool")
    op.execute("REVOKE USAGE ON SCHEMA app FROM owlcity_tool")
