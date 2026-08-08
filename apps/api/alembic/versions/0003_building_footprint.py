"""Keep the real footprint outline, not just its bounding box.

Distance between bounding boxes is not distance between buildings. On AS 18 A
the tallest building's box covers 77,768 m² against a 27,734 m² footprint and is
279 m across, so "buildings within 50 m" measured from the box returned 90 of
150 buildings, most of them at a reported distance of zero.

The outline is stored in 4326 like every other geometry in this schema, and
distance is taken on the spheroid, so a dataset in any CRS still answers in
metres. It is a MultiPolygon because a building with separate wings has a
disjoint footprint, and keeping only the largest part would move it.

Revision ID: 0003_building_footprint
Revises: 0002_geometry_source
"""

from __future__ import annotations

import geoalchemy2
import sqlalchemy as sa
from alembic import op

revision = "0003_building_footprint"
down_revision = "0002_geometry_source"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "building_profile",
        sa.Column("footprint", geoalchemy2.types.Geometry(
            geometry_type="MULTIPOLYGON", srid=4326, spatial_index=False), nullable=True),
        schema="app",
    )
    op.create_index("ix_building_profile_footprint", "building_profile", ["footprint"],
                    unique=False, schema="app", postgresql_using="gist")


def downgrade() -> None:
    op.drop_index("ix_building_profile_footprint", table_name="building_profile", schema="app")
    op.drop_column("building_profile", "footprint", schema="app")
