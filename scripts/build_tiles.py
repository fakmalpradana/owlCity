"""Build the 3D Tiles cache for one dataset and record it in app.visual_cache.

3DCityDB v5's citydb-tool has no glTF or 3D Tiles export yet, so the tiles come
from pg2b3dm reading `citydb.geoms4tiles` straight out of the database. The
tileset is a disposable cache: the city model stays in `citydb`, and deleting
`storage/tiles/<dataset>/` costs nothing but a rebuild.

    python3 scripts/build_tiles.py --dataset-id <uuid>

ponytail: one dataset at a time, in this process, like app/importer.py. A queue
matters when two people import at once, and nobody does yet.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from uuid import UUID

from sqlalchemy import create_engine, text

ROOT = Path(__file__).resolve().parent.parent
VIEW_SQL = ROOT / "infrastructure" / "database" / "002-geoms4tiles.sql"
METADATA_SCHEMA_VERSION = 1
# amd64 only; on arm64 it runs emulated, which is slow but correct.
PG2B3DM_IMAGE = os.environ.get("PG2B3DM_IMAGE", "geodan/pg2b3dm:latest")
ATTRIBUTES = "objectid,classname,building_key"


def compose_project() -> str:
    """The compose project name, which is also the docker network prefix."""
    return os.environ.get("COMPOSE_PROJECT_NAME", ROOT.name.lower())


def tool_connection() -> str:
    password = os.environ.get("OWL_TOOL_DB_PASSWORD", "owlcity-tool-dev")
    database = os.environ.get("POSTGRES_DB", "citydb")
    return (f"Host=db;Port=5432;Username=owlcity_tool;Password={password};"
            f"Database={database};CommandTimeOut=0")


def build(dataset_id: UUID, output: Path) -> None:
    """Run pg2b3dm over one lineage. Fixed arguments; the id is a bound literal."""
    output.mkdir(parents=True, exist_ok=True)
    command = [
        "docker", "run", "--rm", "--platform", "linux/amd64",
        "--network", f"{compose_project()}_default",
        "--volume", f"{output}:/out",
        PG2B3DM_IMAGE,
        "--table", "citydb.geoms4tiles", "--column", "geom",
        "--attributecolumns", ATTRIBUTES,
        "--query", f"lineage = '{dataset_id}'",
        "--output", "/out",
        "--connection", tool_connection(),
    ]
    completed = subprocess.run(  # noqa: S603 - fixed argument vector, id is a UUID
        command, check=False, capture_output=True, text=True)
    if completed.returncode != 0:
        raise SystemExit(f"pg2b3dm failed ({completed.returncode}):\n{completed.stderr[-2000:]}")
    print(completed.stdout, file=sys.stderr)


def write_manifest(output: Path, tiles: list[Path]) -> None:
    """List every tile next to the tileset, for viewers that load the lot.

    tileset.json stays standard 3D Tiles 1.1 with implicit tiling, which is what
    a streaming client such as Cesium wants. Our own viewer loads all of it
    anyway at these dataset sizes, and reading this file beats decoding subtree
    availability bitstreams to rediscover four filenames.
    """
    tileset = json.loads((output / "tileset.json").read_text(encoding="utf-8"))
    root = tileset.get("root", {})
    (output / "tiles.json").write_text(json.dumps({
        "transform": root.get("transform"),
        "boundingVolume": root.get("boundingVolume"),
        "content": [f"content/{tile.name}" for tile in tiles],
    }, indent=2) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset-id", required=True, type=UUID)
    arguments = parser.parse_args()
    dataset_id = arguments.dataset_id

    url = os.environ.get("MIGRATION_DATABASE_URL")
    if not url:
        raise SystemExit("MIGRATION_DATABASE_URL must be set")
    storage_root = Path(os.environ.get("STORAGE_ROOT", ROOT / "storage"))
    engine = create_engine(url)

    with engine.begin() as connection:
        dataset = connection.execute(
            text("SELECT revision FROM app.dataset WHERE dataset_id = :id"),
            {"id": dataset_id}).mappings().one_or_none()
        if dataset is None:
            raise SystemExit(f"dataset {dataset_id} not found")
        # The view is cheap to recreate and must match this code, not whatever
        # an earlier run left behind.
        connection.execute(text(VIEW_SQL.read_text(encoding="utf-8")))
        connection.execute(
            text("GRANT SELECT ON citydb.geoms4tiles TO owlcity_tool, owlcity_reader"))
        revision = connection.execute(
            text("""SELECT COALESCE(max(tile_revision), 0) + 1 FROM app.visual_cache
                    WHERE dataset_id = :id"""), {"id": dataset_id}).scalar_one()
        root_path = f"tiles/{dataset_id}/{revision}"
        connection.execute(
            text("""UPDATE app.visual_cache SET status = 'stale'
                    WHERE dataset_id = :id AND status = 'ready'"""), {"id": dataset_id})
        connection.execute(
            text("""INSERT INTO app.visual_cache (dataset_id, source_revision, tile_revision,
                    status, root_path, metadata_schema_version)
                    VALUES (:id, :source_revision, :revision, 'generating', :root_path,
                    :schema_version)"""),
            {"id": dataset_id, "source_revision": dataset["revision"], "revision": revision,
             "root_path": root_path, "schema_version": METADATA_SCHEMA_VERSION})

    output = storage_root / root_path
    try:
        build(dataset_id, output)
        tileset = output / "tileset.json"
        if not tileset.is_file() or tileset.stat().st_size == 0:
            raise SystemExit("pg2b3dm produced no tileset.json")
        tiles = sorted((output / "content").glob("*.glb"))
        if not tiles:
            raise SystemExit("pg2b3dm produced no tile content")
        write_manifest(output, tiles)
    except SystemExit as error:
        shutil.rmtree(output, ignore_errors=True)
        with engine.begin() as connection:
            connection.execute(
                text("""UPDATE app.visual_cache SET status = 'failed',
                        error = CAST(:error AS jsonb)
                        WHERE dataset_id = :id AND tile_revision = :revision"""),
                {"id": dataset_id, "revision": revision,
                 "error": json.dumps({"code": "TILES_FAILED", "detail": str(error)[:2000]})})
        raise

    with engine.begin() as connection:
        connection.execute(
            text("""UPDATE app.visual_cache SET status = 'ready',
                    generated_at = timezone('utc', now())
                    WHERE dataset_id = :id AND tile_revision = :revision"""),
            {"id": dataset_id, "revision": revision})

    print(json.dumps({
        "datasetId": str(dataset_id),
        "tileRevision": revision,
        "rootPath": root_path,
        "tileCount": len(tiles),
        "byteCount": sum(tile.stat().st_size for tile in tiles),
    }, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
