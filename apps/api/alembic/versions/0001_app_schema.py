"""Create the durable OwlCity application schema.

Revision ID: 0001_app_schema
Revises:
Create Date: 2026-07-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001_app_schema"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UTC_NOW = sa.text("timezone('utc', now())")
TOOLS = (
    "'get_dataset_summary','search_buildings','get_building_details',"
    "'compare_buildings','aggregate_buildings'"
)


class Geometry(sa.types.UserDefinedType):
    cache_ok = True

    def __init__(self, geometry_type: str, srid: int) -> None:
        self.geometry_type = geometry_type
        self.srid = srid

    def get_col_spec(self, **_kw: object) -> str:
        return f"geometry({self.geometry_type},{self.srid})"


def upgrade() -> None:
    op.execute("CREATE SCHEMA app")
    op.execute("REVOKE ALL ON SCHEMA app FROM PUBLIC")

    op.create_table(
        "upload",
        sa.Column("upload_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("source_filename", sa.Text(), nullable=False),
        sa.Column("storage_path", sa.Text(), nullable=False),
        sa.Column("detected_content_type", sa.Text(), nullable=False),
        sa.Column("byte_count", sa.BigInteger(), nullable=False),
        sa.Column("checksum_sha256", sa.CHAR(64), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=UTC_NOW,
        ),
        sa.CheckConstraint("byte_count >= 0", name="ck_upload_byte_count"),
        sa.CheckConstraint("status IN ('stored','quarantined')", name="ck_upload_status"),
        sa.UniqueConstraint("storage_path", name="uq_upload_storage_path"),
        sa.UniqueConstraint("checksum_sha256", name="uq_upload_checksum"),
        schema="app",
    )

    op.create_table(
        "dataset",
        sa.Column("dataset_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("upload_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("display_name", sa.Text(), nullable=False),
        sa.Column("source_filename", sa.Text(), nullable=False),
        sa.Column("source_format", sa.Text(), nullable=False),
        sa.Column("source_version", sa.Text()),
        sa.Column("source_crs", sa.Text()),
        sa.Column(
            "storage_crs",
            sa.Text(),
            nullable=False,
            server_default="EPSG:4326",
        ),
        sa.Column("source_extent", postgresql.JSONB()),
        sa.Column("bounding_box", Geometry(geometry_type="POLYGONZ", srid=4326)),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("object_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("building_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "lod_summary",
            postgresql.JSONB(),
            nullable=False,
            server_default="{}",
        ),
        sa.Column("revision", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("source_checksum", sa.CHAR(64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=UTC_NOW,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=UTC_NOW,
        ),
        sa.Column("archived_at", sa.DateTime(timezone=True)),
        sa.ForeignKeyConstraint(
            ["upload_id"],
            ["app.upload.upload_id"],
            name="fk_dataset_upload",
        ),
        sa.CheckConstraint(
            "source_format IN ('citygml','cityjson')",
            name="ck_dataset_source_format",
        ),
        sa.CheckConstraint("storage_crs = 'EPSG:4326'", name="ck_dataset_storage_crs"),
        sa.CheckConstraint(
            "status IN "
            "('uploaded','validating','validation_failed','ready_to_import',"
            "'importing','import_failed','processing_visuals','ready',"
            "'partially_ready','archived')",
            name="ck_dataset_status",
        ),
        sa.CheckConstraint(
            "object_count >= 0 AND building_count >= 0 AND revision > 0",
            name="ck_dataset_counts_revision",
        ),
        sa.UniqueConstraint(
            "source_checksum",
            "revision",
            name="uq_dataset_checksum_revision",
        ),
        schema="app",
    )
    op.create_index(
        "ix_dataset_bounding_box",
        "dataset",
        ["bounding_box"],
        schema="app",
        postgresql_using="gist",
    )

    op.create_table(
        "job",
        sa.Column("job_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("type", sa.Text(), nullable=False),
        sa.Column("dataset_id", postgresql.UUID(as_uuid=True)),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("progress", sa.SmallInteger(), nullable=False, server_default="0"),
        sa.Column("phase", sa.Text(), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column(
            "input_metadata",
            postgresql.JSONB(),
            nullable=False,
            server_default="{}",
        ),
        sa.Column(
            "output_metadata",
            postgresql.JSONB(),
            nullable=False,
            server_default="{}",
        ),
        sa.Column("error", postgresql.JSONB()),
        sa.Column(
            "cancellation_requested",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.Column("retry_of_job_id", postgresql.UUID(as_uuid=True)),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=UTC_NOW,
        ),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.ForeignKeyConstraint(
            ["dataset_id"],
            ["app.dataset.dataset_id"],
            name="fk_job_dataset",
        ),
        sa.ForeignKeyConstraint(
            ["retry_of_job_id"],
            ["app.job.job_id"],
            name="fk_job_retry",
        ),
        sa.CheckConstraint(
            "type IN ('inspect','validate','import','rebuild_tiles','export')",
            name="ck_job_type",
        ),
        sa.CheckConstraint(
            "status IN ('queued','running','failed','cancelled','interrupted','completed')",
            name="ck_job_status",
        ),
        sa.CheckConstraint("progress BETWEEN 0 AND 100", name="ck_job_progress"),
        schema="app",
    )
    op.create_index(
        "uq_job_retry_successor",
        "job",
        ["retry_of_job_id"],
        unique=True,
        schema="app",
        postgresql_where=sa.text("retry_of_job_id IS NOT NULL"),
    )

    op.create_table(
        "job_event",
        sa.Column("event_id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("job_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("progress", sa.SmallInteger(), nullable=False),
        sa.Column("phase", sa.Text(), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("error", postgresql.JSONB()),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=UTC_NOW,
        ),
        sa.ForeignKeyConstraint(
            ["job_id"],
            ["app.job.job_id"],
            ondelete="CASCADE",
            name="fk_job_event_job",
        ),
        sa.CheckConstraint(
            "kind IN ('snapshot','progress','terminal')",
            name="ck_job_event_kind",
        ),
        sa.CheckConstraint("progress BETWEEN 0 AND 100", name="ck_job_event_progress"),
        schema="app",
    )
    op.create_index(
        "ix_job_event_job_cursor",
        "job_event",
        ["job_id", "event_id"],
        schema="app",
    )

    op.create_table(
        "dataset_cityobject",
        sa.Column("dataset_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("cityobject_id", sa.BigInteger(), nullable=False),
        sa.Column("dataset_revision", sa.Integer(), nullable=False),
        sa.Column("gml_id", sa.Text()),
        sa.Column("object_class", sa.Text(), nullable=False),
        sa.Column("lod", sa.Text()),
        sa.Column("display_name", sa.Text()),
        sa.Column(
            "has_geometry",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.Column("source_extent", postgresql.JSONB()),
        sa.Column("bounding_box", Geometry(geometry_type="POLYGONZ", srid=4326)),
        sa.PrimaryKeyConstraint(
            "dataset_id",
            "cityobject_id",
            name="pk_dataset_cityobject",
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id"],
            ["app.dataset.dataset_id"],
            ondelete="CASCADE",
            name="fk_mapping_dataset",
        ),
        sa.UniqueConstraint(
            "dataset_id",
            "gml_id",
            name="uq_mapping_dataset_gml_id",
        ),
        sa.CheckConstraint("dataset_revision > 0", name="ck_mapping_revision"),
        schema="app",
    )
    op.create_index(
        "ix_dataset_cityobject_bounding_box",
        "dataset_cityobject",
        ["bounding_box"],
        schema="app",
        postgresql_using="gist",
    )

    op.create_table(
        "dataset_statistics",
        sa.Column("dataset_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("dataset_revision", sa.Integer(), nullable=False),
        sa.Column("object_count", sa.Integer(), nullable=False),
        sa.Column("building_count", sa.Integer(), nullable=False),
        sa.Column("lod_counts", postgresql.JSONB(), nullable=False),
        sa.Column("class_counts", postgresql.JSONB(), nullable=False),
        sa.Column("source_extent", postgresql.JSONB()),
        sa.Column("bounding_box", Geometry(geometry_type="POLYGONZ", srid=4326)),
        sa.Column("findings", postgresql.JSONB(), nullable=False),
        sa.PrimaryKeyConstraint(
            "dataset_id",
            "dataset_revision",
            name="pk_dataset_statistics",
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id"],
            ["app.dataset.dataset_id"],
            ondelete="CASCADE",
            name="fk_statistics_dataset",
        ),
        sa.CheckConstraint(
            "dataset_revision > 0 AND object_count >= 0 AND building_count >= 0",
            name="ck_statistics_counts_revision",
        ),
        schema="app",
    )
    op.create_index(
        "ix_dataset_statistics_bounding_box",
        "dataset_statistics",
        ["bounding_box"],
        schema="app",
        postgresql_using="gist",
    )

    op.create_table(
        "logical_building",
        sa.Column("dataset_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("logical_id", sa.Text(), nullable=False),
        sa.Column("logical_name", sa.Text(), nullable=False),
        sa.Column("method", sa.Text(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("source_extent", postgresql.JSONB()),
        sa.Column("bounding_box", Geometry(geometry_type="POLYGONZ", srid=4326)),
        sa.Column("provenance", postgresql.JSONB(), nullable=False),
        sa.PrimaryKeyConstraint("dataset_id", "logical_id", name="pk_logical_building"),
        sa.ForeignKeyConstraint(
            ["dataset_id"],
            ["app.dataset.dataset_id"],
            ondelete="CASCADE",
            name="fk_logical_building_dataset",
        ),
        sa.CheckConstraint("logical_id LIKE 'logical:%'", name="ck_logical_building_id"),
        schema="app",
    )
    op.create_index(
        "ix_logical_building_bounding_box",
        "logical_building",
        ["bounding_box"],
        schema="app",
        postgresql_using="gist",
    )

    op.create_table(
        "logical_building_member",
        sa.Column("dataset_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("logical_id", sa.Text(), nullable=False),
        sa.Column("cityobject_id", sa.BigInteger(), nullable=False),
        sa.Column("member_order", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint(
            "dataset_id",
            "logical_id",
            "cityobject_id",
            name="pk_logical_building_member",
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id", "logical_id"],
            [
                "app.logical_building.dataset_id",
                "app.logical_building.logical_id",
            ],
            ondelete="CASCADE",
            name="fk_logical_member_building",
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id", "cityobject_id"],
            [
                "app.dataset_cityobject.dataset_id",
                "app.dataset_cityobject.cityobject_id",
            ],
            ondelete="CASCADE",
            name="fk_logical_member_mapping",
        ),
        sa.UniqueConstraint(
            "dataset_id",
            "logical_id",
            "member_order",
            name="uq_logical_member_order",
        ),
        sa.CheckConstraint("member_order >= 0", name="ck_logical_member_order"),
        schema="app",
    )

    op.create_table(
        "field_provenance",
        sa.Column(
            "provenance_id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
        ),
        sa.Column("dataset_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("target_kind", sa.Text(), nullable=False),
        sa.Column("target_id", sa.Text(), nullable=False),
        sa.Column("field_name", sa.Text(), nullable=False),
        sa.Column("original_value", postgresql.JSONB()),
        sa.Column("normalized_value", postgresql.JSONB()),
        sa.Column("type", sa.Text(), nullable=False),
        sa.Column("method", sa.Text()),
        sa.Column("source", postgresql.JSONB(), nullable=False),
        sa.Column("confidence", sa.Double()),
        sa.Column("generator_version", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["dataset_id"],
            ["app.dataset.dataset_id"],
            ondelete="CASCADE",
            name="fk_field_provenance_dataset",
        ),
        sa.CheckConstraint(
            "target_kind IN ('dataset','cityobject','logical_building')",
            name="ck_field_provenance_target_kind",
        ),
        sa.CheckConstraint(
            "type IN ('source','derived','synthetic','user-entered','external')",
            name="ck_field_provenance_type",
        ),
        sa.CheckConstraint(
            "confidence IS NULL OR confidence BETWEEN 0 AND 1",
            name="ck_field_provenance_confidence",
        ),
        sa.UniqueConstraint(
            "dataset_id",
            "target_kind",
            "target_id",
            "field_name",
            name="uq_field_provenance_target",
        ),
        schema="app",
    )

    op.create_table(
        "visual_cache",
        sa.Column("dataset_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_revision", sa.Integer(), nullable=False),
        sa.Column("tile_revision", sa.Integer(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("root_path", sa.Text(), nullable=False),
        sa.Column("metadata_schema_version", sa.Integer(), nullable=False),
        sa.Column("generated_at", sa.DateTime(timezone=True)),
        sa.Column("error", postgresql.JSONB()),
        sa.PrimaryKeyConstraint(
            "dataset_id",
            "source_revision",
            "tile_revision",
            name="pk_visual_cache",
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id"],
            ["app.dataset.dataset_id"],
            ondelete="CASCADE",
            name="fk_visual_cache_dataset",
        ),
        sa.CheckConstraint(
            "source_revision > 0 AND tile_revision > 0 AND metadata_schema_version > 0",
            name="ck_visual_cache_revisions",
        ),
        sa.CheckConstraint(
            "status IN ('generating','ready','stale','failed')",
            name="ck_visual_cache_status",
        ),
        schema="app",
    )
    op.create_index(
        "uq_visual_cache_ready_dataset",
        "visual_cache",
        ["dataset_id"],
        unique=True,
        schema="app",
        postgresql_where=sa.text("status = 'ready'"),
    )

    op.create_table(
        "conversation",
        sa.Column(
            "conversation_id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
        ),
        sa.Column("dataset_id", postgresql.UUID(as_uuid=True)),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("locale", sa.Text(), nullable=False, server_default="id"),
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("active_turn_message_id", postgresql.UUID(as_uuid=True)),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=UTC_NOW,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=UTC_NOW,
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id"],
            ["app.dataset.dataset_id"],
            ondelete="SET NULL",
            name="fk_conversation_dataset",
        ),
        sa.CheckConstraint("locale IN ('id','en')", name="ck_conversation_locale"),
        schema="app",
    )

    op.create_table(
        "message",
        sa.Column("message_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "conversation_id",
            postgresql.UUID(as_uuid=True),
            nullable=False,
        ),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column("locale", sa.Text(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("content_summary", sa.Text()),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=UTC_NOW,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=UTC_NOW,
        ),
        sa.ForeignKeyConstraint(
            ["conversation_id"],
            ["app.conversation.conversation_id"],
            ondelete="CASCADE",
            name="fk_message_conversation",
        ),
        sa.CheckConstraint("role IN ('user','assistant','tool')", name="ck_message_role"),
        sa.CheckConstraint("locale IN ('id','en')", name="ck_message_locale"),
        schema="app",
    )
    op.create_foreign_key(
        "fk_conversation_active_turn",
        "conversation",
        "message",
        ["active_turn_message_id"],
        ["message_id"],
        source_schema="app",
        referent_schema="app",
        ondelete="SET NULL",
    )

    op.create_table(
        "tool_run",
        sa.Column("tool_run_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "conversation_id",
            postgresql.UUID(as_uuid=True),
            nullable=False,
        ),
        sa.Column(
            "user_message_id",
            postgresql.UUID(as_uuid=True),
            nullable=False,
        ),
        sa.Column("tool_name", sa.Text(), nullable=False),
        sa.Column("validated_arguments", postgresql.JSONB(), nullable=False),
        sa.Column("result_summary", postgresql.JSONB(), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column("result_count", sa.Integer(), nullable=False),
        sa.Column("correlation_id", sa.Text(), nullable=False),
        sa.Column("error", postgresql.JSONB()),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=UTC_NOW,
        ),
        sa.ForeignKeyConstraint(
            ["conversation_id"],
            ["app.conversation.conversation_id"],
            ondelete="CASCADE",
            name="fk_tool_run_conversation",
        ),
        sa.ForeignKeyConstraint(
            ["user_message_id"],
            ["app.message.message_id"],
            ondelete="CASCADE",
            name="fk_tool_run_user_message",
        ),
        sa.CheckConstraint(f"tool_name IN ({TOOLS})", name="ck_tool_run_tool"),
        sa.CheckConstraint(
            "duration_ms >= 0 AND result_count >= 0",
            name="ck_tool_run_counts",
        ),
        schema="app",
    )

    op.create_table(
        "export",
        sa.Column("export_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("job_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("dataset_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("format", sa.Text(), nullable=False),
        sa.Column("scope", sa.Text(), nullable=False),
        sa.Column("object_ids", postgresql.JSONB(), nullable=False),
        sa.Column("filters", postgresql.JSONB(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("artifact_path", sa.Text()),
        sa.Column("artifact_sha256", sa.CHAR(64)),
        sa.Column("manifest_path", sa.Text()),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=UTC_NOW,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=UTC_NOW,
        ),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        sa.ForeignKeyConstraint(["job_id"], ["app.job.job_id"], name="fk_export_job"),
        sa.ForeignKeyConstraint(
            ["dataset_id"],
            ["app.dataset.dataset_id"],
            name="fk_export_dataset",
        ),
        sa.CheckConstraint(
            "format IN ('json','csv','geojson','cityjson','citygml')",
            name="ck_export_format",
        ),
        sa.CheckConstraint(
            "scope IN ('dataset','result','selection')",
            name="ck_export_scope",
        ),
        sa.CheckConstraint(
            "status IN ('queued','running','completed','failed','cancelled')",
            name="ck_export_status",
        ),
        sa.UniqueConstraint("job_id", name="uq_export_job"),
        schema="app",
    )

    op.create_table(
        "saved_query",
        sa.Column(
            "saved_query_id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
        ),
        sa.Column("dataset_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("tool_name", sa.Text(), nullable=False),
        sa.Column("arguments", postgresql.JSONB(), nullable=False),
        sa.Column("locale", sa.Text(), nullable=False, server_default="id"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=UTC_NOW,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=UTC_NOW,
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id"],
            ["app.dataset.dataset_id"],
            ondelete="CASCADE",
            name="fk_saved_query_dataset",
        ),
        sa.CheckConstraint(f"tool_name IN ({TOOLS})", name="ck_saved_query_tool"),
        sa.CheckConstraint("locale IN ('id','en')", name="ck_saved_query_locale"),
        sa.UniqueConstraint("dataset_id", "name", name="uq_saved_query_dataset_name"),
        schema="app",
    )

    op.create_table(
        "building_profile",
        sa.Column("dataset_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("object_id", sa.Text(), nullable=False),
        sa.Column("dataset_revision", sa.Integer(), nullable=False),
        sa.Column("profile", postgresql.JSONB(), nullable=False),
        sa.Column("provenance", postgresql.JSONB(), nullable=False),
        sa.Column("generator_version", sa.Text(), nullable=False),
        sa.Column("source_extent", postgresql.JSONB()),
        sa.Column("bounding_box", Geometry(geometry_type="POLYGONZ", srid=4326)),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=UTC_NOW,
        ),
        sa.PrimaryKeyConstraint(
            "dataset_id",
            "object_id",
            "dataset_revision",
            name="pk_building_profile",
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id"],
            ["app.dataset.dataset_id"],
            ondelete="CASCADE",
            name="fk_building_profile_dataset",
        ),
        sa.CheckConstraint(
            "object_id <> '' AND dataset_revision > 0",
            name="ck_building_profile_identity",
        ),
        schema="app",
    )
    op.create_index(
        "ix_building_profile_bounding_box",
        "building_profile",
        ["bounding_box"],
        schema="app",
        postgresql_using="gist",
    )

    op.execute("REVOKE ALL ON ALL TABLES IN SCHEMA app FROM PUBLIC")
    op.execute("REVOKE ALL ON ALL SEQUENCES IN SCHEMA app FROM PUBLIC")
    op.execute("GRANT USAGE ON SCHEMA app TO owlcity_api, owlcity_worker, owlcity_reader")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA app TO owlcity_api")
    op.execute("GRANT SELECT ON app.upload, app.dataset TO owlcity_worker")
    op.execute(
        "GRANT UPDATE (status, object_count, building_count, revision) "
        "ON app.dataset TO owlcity_worker"
    )
    op.execute(
        "GRANT SELECT, INSERT, UPDATE, DELETE ON "
        "app.job, app.job_event, app.dataset_cityobject, "
        "app.dataset_statistics, app.logical_building, "
        "app.logical_building_member, app.field_provenance, "
        "app.visual_cache, app.export, app.building_profile "
        "TO owlcity_worker"
    )
    op.execute("GRANT USAGE ON SEQUENCE app.job_event_event_id_seq TO owlcity_api, owlcity_worker")
    op.execute("GRANT SELECT ON ALL TABLES IN SCHEMA app TO owlcity_reader")
    op.execute(
        """
        DO $owlcity$
        BEGIN
          EXECUTE format(
            'GRANT CONNECT, TEMP ON DATABASE %I TO owlcity_reader, owlcity_tool',
            current_database()
          );
        END
        $owlcity$
        """
    )
    op.execute("GRANT USAGE ON SCHEMA citydb, citydb_pkg, public TO owlcity_worker, owlcity_reader")
    op.execute("GRANT SELECT ON ALL TABLES IN SCHEMA citydb TO owlcity_worker, owlcity_reader")
    op.execute("GRANT SELECT ON ALL TABLES IN SCHEMA citydb_pkg TO owlcity_worker, owlcity_reader")
    op.execute("GRANT SELECT ON ALL TABLES IN SCHEMA public TO owlcity_worker, owlcity_reader")
    op.execute("GRANT USAGE, CREATE ON SCHEMA citydb TO owlcity_tool")
    op.execute("GRANT ALL PRIVILEGES ON ALL TABLES IN SCHEMA citydb TO owlcity_tool")
    op.execute("GRANT USAGE ON SCHEMA citydb_pkg, public TO owlcity_tool")
    op.execute("GRANT ALL PRIVILEGES ON ALL TABLES IN SCHEMA citydb_pkg TO owlcity_tool")
    op.execute("GRANT ALL PRIVILEGES ON ALL TABLES IN SCHEMA public TO owlcity_tool")
    op.execute("GRANT ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA citydb TO owlcity_tool")


def downgrade() -> None:
    op.execute("REVOKE ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA citydb FROM owlcity_tool")
    op.execute("REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA public FROM owlcity_tool")
    op.execute("REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA citydb_pkg FROM owlcity_tool")
    op.execute("REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA citydb FROM owlcity_tool")
    op.execute("REVOKE USAGE ON SCHEMA citydb_pkg, public FROM owlcity_tool")
    op.execute("REVOKE USAGE, CREATE ON SCHEMA citydb FROM owlcity_tool")
    op.execute("REVOKE SELECT ON ALL TABLES IN SCHEMA public FROM owlcity_worker, owlcity_reader")
    op.execute(
        "REVOKE SELECT ON ALL TABLES IN SCHEMA citydb_pkg FROM owlcity_worker, owlcity_reader"
    )
    op.execute("REVOKE SELECT ON ALL TABLES IN SCHEMA citydb FROM owlcity_worker, owlcity_reader")
    op.execute(
        "REVOKE USAGE ON SCHEMA citydb, citydb_pkg, public FROM owlcity_worker, owlcity_reader"
    )
    op.execute(
        """
        DO $owlcity$
        BEGIN
          EXECUTE format(
            'REVOKE CONNECT, TEMP ON DATABASE %I FROM owlcity_reader, owlcity_tool',
            current_database()
          );
        END
        $owlcity$
        """
    )
    op.drop_constraint(
        "fk_conversation_active_turn",
        "conversation",
        schema="app",
        type_="foreignkey",
    )
    for table in (
        "building_profile",
        "saved_query",
        "export",
        "tool_run",
        "message",
        "conversation",
        "visual_cache",
        "field_provenance",
        "logical_building_member",
        "logical_building",
        "dataset_statistics",
        "dataset_cityobject",
        "job_event",
        "job",
        "dataset",
        "upload",
    ):
        op.drop_table(table, schema="app")
    op.execute("DROP SCHEMA app")
