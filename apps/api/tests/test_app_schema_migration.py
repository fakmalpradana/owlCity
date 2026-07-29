from __future__ import annotations

import os
from pathlib import Path
from uuid import uuid4

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

EXPECTED_TABLES = {
    "upload",
    "dataset",
    "job",
    "job_event",
    "dataset_cityobject",
    "dataset_statistics",
    "logical_building",
    "logical_building_member",
    "field_provenance",
    "visual_cache",
    "conversation",
    "message",
    "tool_run",
    "export",
    "saved_query",
    "building_profile",
}

GEOMETRY_TABLES = {
    "dataset",
    "dataset_cityobject",
    "dataset_statistics",
    "logical_building",
    "building_profile",
}


def test_alembic_environment_is_present() -> None:
    assert {
        Path("alembic.ini"),
        Path("apps/api/alembic/env.py"),
        Path("apps/api/alembic/script.py.mako"),
        Path("apps/api/alembic/versions/0001_app_schema.py"),
    } <= {path for path in Path(".").rglob("*") if path.is_file()}


@pytest.fixture(scope="module")
def migration_url() -> str:
    url = os.environ.get("MIGRATION_DATABASE_URL")
    if not url:
        pytest.skip(
            "live migration verification not run: MIGRATION_DATABASE_URL is not configured"
        )
    return url


@pytest.fixture(scope="module")
def migrated_engine(migration_url: str) -> sa.Engine:
    config = Config("alembic.ini")
    command.downgrade(config, "base")
    command.upgrade(config, "head")
    engine = sa.create_engine(migration_url)
    with engine.connect() as connection:
        connection.execute(text("SELECT postgis_version()"))
    yield engine
    engine.dispose()


@pytest.fixture
def migrated_connection(migrated_engine: sa.Engine) -> sa.Connection:
    with migrated_engine.connect() as connection, connection.begin():
        yield connection


def _insert_upload_and_dataset(connection: sa.Connection) -> tuple[object, object]:
    upload_id = uuid4()
    dataset_id = uuid4()
    connection.execute(
        text(
            "INSERT INTO app.upload("
            "upload_id,source_filename,storage_path,detected_content_type,"
            "byte_count,checksum_sha256,status"
            ") VALUES (:id,'sample.gml',:path,'application/xml',1,:checksum,'stored')"
        ),
        {
            "id": upload_id,
            "path": f"/tmp/{upload_id}.gml",
            "checksum": f"{upload_id.int:064x}",
        },
    )
    connection.execute(
        text(
            "INSERT INTO app.dataset("
            "dataset_id,upload_id,display_name,source_filename,source_format,"
            "status,source_checksum"
            ") VALUES (:dataset_id,:upload_id,'Sample','sample.gml','citygml',"
            "'uploaded',:checksum)"
        ),
        {
            "dataset_id": dataset_id,
            "upload_id": upload_id,
            "checksum": f"{dataset_id.int:064x}",
        },
    )
    return upload_id, dataset_id


def test_upgrade_creates_complete_application_schema(
    migrated_connection: sa.Connection,
) -> None:
    rows = migrated_connection.execute(
        text(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = 'app'"
        )
    ).scalars()
    assert set(rows) == EXPECTED_TABLES


def test_app_schema_never_references_3dcitydb_core(
    migrated_connection: sa.Connection,
) -> None:
    referenced_schemas = set(
        migrated_connection.execute(
            text(
                "SELECT DISTINCT ccu.table_schema "
                "FROM information_schema.table_constraints tc "
                "JOIN information_schema.constraint_column_usage ccu "
                "ON ccu.constraint_name = tc.constraint_name "
                "AND ccu.constraint_schema = tc.constraint_schema "
                "WHERE tc.table_schema = 'app' AND tc.constraint_type = 'FOREIGN KEY'"
            )
        ).scalars()
    )
    assert referenced_schemas == {"app"}


def test_job_and_dataset_status_constraints_reject_unknown_values(
    migrated_connection: sa.Connection,
) -> None:
    with pytest.raises(IntegrityError), migrated_connection.begin_nested():
        migrated_connection.execute(
            text(
                "INSERT INTO app.job("
                "job_id,type,status,progress,phase,message,cancellation_requested"
                ") VALUES (:id,'import','imaginary',0,'queued','queued',false)"
            ),
            {"id": uuid4()},
        )

    upload_id, _ = _insert_upload_and_dataset(migrated_connection)
    with pytest.raises(IntegrityError), migrated_connection.begin_nested():
        migrated_connection.execute(
            text(
                "INSERT INTO app.dataset("
                "dataset_id,upload_id,display_name,source_filename,source_format,"
                "status,source_checksum"
                ") VALUES (:id,:upload_id,'Invalid','invalid.gml','citygml',"
                "'imaginary',:checksum)"
            ),
            {
                "id": uuid4(),
                "upload_id": upload_id,
                "checksum": "f" * 64,
            },
        )


def test_application_envelopes_use_postgis_4326_and_conversation_is_dataset_scoped(
    migrated_connection: sa.Connection,
) -> None:
    for table in GEOMETRY_TABLES:
        assert migrated_connection.scalar(
            text("SELECT Find_SRID('app', :table, 'bounding_box')"),
            {"table": table},
        ) == 4326
        geometry = migrated_connection.execute(
            text(
                "SELECT type, coord_dimension FROM geometry_columns "
                "WHERE f_table_schema='app' AND f_table_name=:table "
                "AND f_geometry_column='bounding_box'"
            ),
            {"table": table},
        ).one()
        assert geometry == ("POLYGON", 3)

    source_extent_tables = set(
        migrated_connection.execute(
            text(
                "SELECT table_name FROM information_schema.columns "
                "WHERE table_schema='app' AND column_name='source_extent'"
            )
        ).scalars()
    )
    assert GEOMETRY_TABLES <= source_extent_tables

    columns = set(
        migrated_connection.execute(
            text(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema='app' AND table_name='conversation'"
            )
        ).scalars()
    )
    assert {"dataset_id", "title"} <= columns


def test_mapping_and_retry_successor_uniqueness(
    migrated_connection: sa.Connection,
) -> None:
    _, dataset_id = _insert_upload_and_dataset(migrated_connection)
    migrated_connection.execute(
        text(
            "INSERT INTO app.dataset_cityobject("
            "dataset_id,cityobject_id,dataset_revision,gml_id,object_class"
            ") VALUES (:dataset_id,1,1,'same-id','Building')"
        ),
        {"dataset_id": dataset_id},
    )
    with pytest.raises(IntegrityError), migrated_connection.begin_nested():
        migrated_connection.execute(
            text(
                "INSERT INTO app.dataset_cityobject("
                "dataset_id,cityobject_id,dataset_revision,gml_id,object_class"
                ") VALUES (:dataset_id,2,1,'same-id','BuildingPart')"
            ),
            {"dataset_id": dataset_id},
        )

    original_job = uuid4()
    migrated_connection.execute(
        text(
            "INSERT INTO app.job(job_id,type,status,progress,phase,message) "
            "VALUES (:id,'import','failed',100,'terminal','failed')"
        ),
        {"id": original_job},
    )
    migrated_connection.execute(
        text(
            "INSERT INTO app.job("
            "job_id,type,status,progress,phase,message,retry_of_job_id"
            ") VALUES (:id,'import','queued',0,'queued','queued',:retry)"
        ),
        {"id": uuid4(), "retry": original_job},
    )
    with pytest.raises(IntegrityError), migrated_connection.begin_nested():
        migrated_connection.execute(
            text(
                "INSERT INTO app.job("
                "job_id,type,status,progress,phase,message,retry_of_job_id"
                ") VALUES (:id,'import','queued',0,'queued','queued',:retry)"
            ),
            {"id": uuid4(), "retry": original_job},
        )


def test_logical_members_have_both_composite_foreign_keys(
    migrated_connection: sa.Connection,
) -> None:
    foreign_keys = migrated_connection.execute(
        text(
            "SELECT tc.constraint_name, array_agg(kcu.column_name ORDER BY kcu.ordinal_position) "
            "FROM information_schema.table_constraints tc "
            "JOIN information_schema.key_column_usage kcu "
            "ON kcu.constraint_name=tc.constraint_name "
            "AND kcu.constraint_schema=tc.constraint_schema "
            "WHERE tc.table_schema='app' "
            "AND tc.table_name='logical_building_member' "
            "AND tc.constraint_type='FOREIGN KEY' "
            "GROUP BY tc.constraint_name"
        )
    ).all()
    assert {name: tuple(columns) for name, columns in foreign_keys} == {
        "fk_logical_member_building": ("dataset_id", "logical_id"),
        "fk_logical_member_mapping": ("dataset_id", "cityobject_id"),
    }


def test_conversation_active_turn_references_its_own_message(
    migrated_connection: sa.Connection,
) -> None:
    target = migrated_connection.execute(
        text(
            "SELECT ccu.table_name, ccu.column_name "
            "FROM information_schema.table_constraints tc "
            "JOIN information_schema.constraint_column_usage ccu "
            "ON ccu.constraint_name=tc.constraint_name "
            "AND ccu.constraint_schema=tc.constraint_schema "
            "WHERE tc.table_schema='app' "
            "AND tc.table_name='conversation' "
            "AND tc.constraint_name='fk_conversation_active_turn'"
        )
    ).one()
    assert target == ("message", "message_id")


def test_fixed_roles_have_only_their_data_privileges(
    migrated_connection: sa.Connection,
) -> None:
    for role in ("owlcity_api", "owlcity_worker", "owlcity_reader"):
        assert migrated_connection.scalar(
            text("SELECT has_schema_privilege(:role, 'app', 'USAGE')"),
            {"role": role},
        )
        assert not migrated_connection.scalar(
            text("SELECT has_schema_privilege(:role, 'app', 'CREATE')"),
            {"role": role},
        )

    assert migrated_connection.scalar(
        text("SELECT has_table_privilege('owlcity_api', 'app.conversation', 'INSERT')")
    )
    assert migrated_connection.scalar(
        text("SELECT has_table_privilege('owlcity_worker', 'app.job', 'UPDATE')")
    )
    assert migrated_connection.scalar(
        text("SELECT has_table_privilege('owlcity_worker', 'app.dataset', 'SELECT')")
    )
    assert not migrated_connection.scalar(
        text("SELECT has_table_privilege('owlcity_worker', 'app.dataset', 'UPDATE')")
    )
    assert migrated_connection.scalar(
        text("SELECT has_table_privilege('owlcity_reader', 'app.dataset', 'SELECT')")
    )
    assert not migrated_connection.scalar(
        text("SELECT has_table_privilege('owlcity_reader', 'app.dataset', 'INSERT')")
    )


def test_downgrade_and_reupgrade_are_dependency_safe(
    migrated_engine: sa.Engine,
) -> None:
    config = Config("alembic.ini")
    command.downgrade(config, "base")
    with migrated_engine.connect() as connection:
        assert connection.scalar(text("SELECT to_regnamespace('app')")) is None
    command.upgrade(config, "head")
    with migrated_engine.connect() as connection:
        assert (
            connection.scalar(
                text(
                    "SELECT count(*) FROM information_schema.tables "
                    "WHERE table_schema='app'"
                )
            )
            == 16
        )
