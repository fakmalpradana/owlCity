"""Remove one dataset: its features in citydb, its rows in app, its tiles on disk.

Re-importing a dataset means deleting the old one first, and doing that by hand
takes three different tools in the right order. Features go through the official
`citydb_pkg.delete_feature`, which owns the cascade across property, geometry,
appearance and address; deleting from `citydb.feature` directly hits a foreign
key and leaves the schema half-emptied.

    python3 scripts/delete_dataset.py --dataset-id <uuid>

A legacy dataset (geometry_source = 'legacy-lxml') has no features in citydb;
only its app rows and any tiles are removed.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path
from uuid import UUID

from sqlalchemy import create_engine, text

ROOT = Path(__file__).resolve().parent.parent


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
            text("""SELECT display_name, upload_id, geometry_source FROM app.dataset
                    WHERE dataset_id = :id"""),
            {"id": dataset_id}).mappings().one_or_none()
        if dataset is None:
            raise SystemExit(f"dataset {dataset_id} not found")

        # Count first: delete_feature returns the features it was handed, while
        # the boundary surfaces below them go with the cascade and are not in
        # that count. Reporting the return value would understate the deletion.
        features = connection.execute(
            text("SELECT count(*) FROM citydb.feature WHERE lineage = :lineage"),
            {"lineage": str(dataset_id)}).scalar_one()
        connection.execute(
            text("""SELECT citydb_pkg.delete_feature(
                        (SELECT array_agg(id) FROM citydb.feature WHERE lineage = :lineage))"""),
            {"lineage": str(dataset_id)})

        tile_paths = connection.execute(
            text("SELECT root_path FROM app.visual_cache WHERE dataset_id = :id"),
            {"id": dataset_id}).scalars().all()

        # app.job references the dataset and is deliberately not ON DELETE
        # CASCADE: an import's history outlives the import. It goes with the
        # dataset it describes.
        connection.execute(
            text("""DELETE FROM app.job_event WHERE job_id IN
                    (SELECT job_id FROM app.job WHERE dataset_id = :id)"""),
            {"id": dataset_id})
        connection.execute(text("DELETE FROM app.job WHERE dataset_id = :id"),
                           {"id": dataset_id})
        connection.execute(text("DELETE FROM app.export WHERE dataset_id = :id"),
                           {"id": dataset_id})
        # Everything else in app cascades from the dataset row.
        connection.execute(text("DELETE FROM app.dataset WHERE dataset_id = :id"),
                           {"id": dataset_id})
        connection.execute(
            text("""DELETE FROM app.upload u WHERE u.upload_id = :upload_id
                    AND NOT EXISTS (SELECT 1 FROM app.dataset d
                                     WHERE d.upload_id = u.upload_id)"""),
            {"upload_id": dataset["upload_id"]})

    removed_tiles = 0
    for root_path in tile_paths:
        target = (storage_root / root_path).resolve()
        # Only ever inside the tiles cache, whatever the database says.
        if target.is_relative_to((storage_root / "tiles").resolve()) and target.exists():
            shutil.rmtree(target, ignore_errors=True)
            removed_tiles += 1
    dataset_tiles = (storage_root / "tiles" / str(dataset_id))
    if dataset_tiles.is_dir() and not any(dataset_tiles.iterdir()):
        dataset_tiles.rmdir()

    print(json.dumps({
        "datasetId": str(dataset_id),
        "displayName": dataset["display_name"],
        "geometrySource": dataset["geometry_source"],
        "featuresDeleted": int(features),
        "tileRevisionsDeleted": removed_tiles,
    }, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
