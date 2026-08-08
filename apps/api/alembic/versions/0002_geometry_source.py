"""Record where a dataset's geometry came from, and stop pinning storage to 4326.

Datasets imported by citydb-tool live in the citydb schema in the database CRS,
which is metric (EPSG:32749 by default) rather than 4326. Older datasets loaded
by the retired lxml loader hold only bounding boxes and stay readable, so the
column has to distinguish them rather than pretend they are the same thing.

Revision ID: 0002_geometry_source
Revises: 0001_app_schema
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0002_geometry_source"
down_revision = "0001_app_schema"
branch_labels = None
depends_on = None

GEOMETRY_SOURCES = ("legacy-lxml", "citydb-tool")


def upgrade() -> None:
    op.add_column(
        "dataset",
        sa.Column(
            "geometry_source",
            sa.Text(),
            nullable=False,
            server_default="legacy-lxml",
        ),
        schema="app",
    )
    op.create_check_constraint(
        "ck_dataset_geometry_source",
        "dataset",
        sa.text("geometry_source IN ('legacy-lxml','citydb-tool')"),
        schema="app",
    )
    # The storage CRS is now whatever the 3DCityDB instance was created with.
    op.drop_constraint("ck_dataset_storage_crs", "dataset", schema="app", type_="check")
    op.create_check_constraint(
        "ck_dataset_storage_crs",
        "dataset",
        sa.text("storage_crs ~ '^EPSG:[0-9]+$'"),
        schema="app",
    )


def downgrade() -> None:
    op.drop_constraint("ck_dataset_storage_crs", "dataset", schema="app", type_="check")
    op.execute("UPDATE app.dataset SET storage_crs = 'EPSG:4326'")
    op.create_check_constraint(
        "ck_dataset_storage_crs",
        "dataset",
        sa.text("storage_crs = 'EPSG:4326'"),
        schema="app",
    )
    op.drop_constraint("ck_dataset_geometry_source", "dataset", schema="app", type_="check")
    op.drop_column("dataset", "geometry_source", schema="app")
