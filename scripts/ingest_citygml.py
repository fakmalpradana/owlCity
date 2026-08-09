"""Import a CityGML file into 3DCityDB and index it in the OwlCity app schema.

The official `citydb-tool` writes the features and their geometry into the
`citydb` schema; this script owns everything around that:

    reproject if needed -> citydb-tool import --lineage <dataset id>
        -> app.dataset / app.dataset_cityobject / app.dataset_statistics

`app` never becomes a second copy of the city model. It holds the dataset
identity, the object index that the Copilot tools page through, and the
statistics they summarise. Geometry stays in `citydb`.

Dataset scoping uses `citydb.feature.lineage`, set to the dataset UUID at import
time. It is the one per-feature column citydb-tool lets us control, so it is how
`app` addresses a dataset without adding a column to the official schema.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from uuid import UUID, uuid4

from lxml import etree
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Connection, Engine

GML = "http://www.opengis.net/gml"
GENERATOR_VERSION = "owlcity-citydb-indexer/0.2.0"
ROOT = Path(__file__).resolve().parent.parent
IMPORT_SCRIPT = ROOT / "scripts" / "citydb_import.sh"
REPROJECT_SCRIPT = ROOT / "scripts" / "reproject_citygml.py"


def source_crs_of(path: Path) -> str:
    """Read srsName from the document envelope and normalise it to EPSG:<code>."""
    # Same reason as reproject_citygml.SAFE_PARSER: this file is an upload.
    for _, element in etree.iterparse(
        str(path), events=("start",), tag=f"{{{GML}}}Envelope",
        resolve_entities=False, no_network=True, load_dtd=False, huge_tree=False,
    ):
        srs = element.get("srsName") or ""
        element.clear()
        code = srs.rstrip("/").rsplit("/", 1)[-1].rsplit(":", 1)[-1]
        return f"EPSG:{code}" if code.isdigit() else srs
    raise SystemExit("no gml:Envelope with srsName found")


def checksum_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def database_crs(connection: Connection) -> str:
    srid = connection.execute(text("SELECT srid FROM citydb.database_srs")).scalar_one()
    return f"EPSG:{srid}"


def run(command: list[str]) -> None:
    """Run a fixed command and fail loudly.

    Child output goes to stderr: this script's stdout is the JSON summary that
    app/importer.py parses, and a chatty subprocess must not land in it.
    """
    completed = subprocess.run(  # noqa: S603 - fixed argument vector
        command, check=False, stdout=sys.stderr.fileno(),
    )
    if completed.returncode != 0:
        raise SystemExit(f"command failed ({completed.returncode}): {' '.join(command)}")


def reprojected(path: Path, source_crs: str, target_crs: str, storage_root: Path) -> Path:
    """A copy of the source in the database CRS. citydb-tool cannot reproject."""
    destination = storage_root / "reprojected" / f"{uuid4()}" / path.name
    run([sys.executable, str(REPROJECT_SCRIPT), "--file", str(path),
         "--to", target_crs, "--from", source_crs, "--out", str(destination)])
    return destination


INDEX_OBJECTS = text("""
    INSERT INTO app.dataset_cityobject (dataset_id, cityobject_id, dataset_revision,
                gml_id, object_class, lod, display_name, has_geometry,
                source_extent, bounding_box)
    -- Some sources repeat a gml:id. citydb keeps every feature; the app index is
    -- keyed by gml_id, so the first one wins and the rest are reported as a
    -- dataset finding rather than hidden.
    SELECT DISTINCT ON (f.objectid)
           :dataset_id, f.id, 1, f.objectid, o.classname,
           -- 'lod2', not '2': the app index has always spelled it that way.
           (SELECT 'lod' || max(p.val_lod) FROM citydb.property p WHERE p.feature_id = f.id),
           (SELECT n.val_string FROM citydb.property n
             WHERE n.feature_id = f.id AND n.name = 'name' AND n.parent_id IS NULL LIMIT 1),
           EXISTS (SELECT 1 FROM citydb.geometry_data g WHERE g.feature_id = f.id),
           CASE WHEN f.envelope IS NULL THEN NULL ELSE jsonb_build_object(
               'crs', CAST(:storage_crs AS text),
               'lowerCorner', jsonb_build_array(ST_XMin(f.envelope), ST_YMin(f.envelope),
                                                ST_ZMin(f.envelope)),
               'upperCorner', jsonb_build_array(ST_XMax(f.envelope), ST_YMax(f.envelope),
                                                ST_ZMax(f.envelope))) END,
           CASE WHEN f.envelope IS NULL THEN NULL
                ELSE ST_Transform(ST_Force3D(ST_Envelope(ST_Force2D(f.envelope))), 4326) END
      FROM citydb.feature f
      JOIN citydb.objectclass o ON o.id = f.objectclass_id
     WHERE f.lineage = :lineage AND f.termination_date IS NULL
     ORDER BY f.objectid, f.id
""")


# CityGML generic attributes survive the import in the gen namespace. They are
# what the Copilot's attributeVocabulary announces, so the model filters on names
# that exist instead of guessing them.
INDEX_ATTRIBUTES = text("""
    INSERT INTO app.building_profile (dataset_id, object_id, dataset_revision,
                profile, provenance, generator_version, bounding_box)
    SELECT :dataset_id, o.gml_id, 1,
           jsonb_build_object(
               'cityobjectId', o.cityobject_id,
               'objectClass', o.object_class,
               'displayName', o.display_name,
               'lod', o.lod,
               'attributes', a.attributes),
           jsonb_build_object('source', 'citydb.property (gen namespace)',
                              'generatorVersion', CAST(:generator AS text)),
           :generator,
           o.bounding_box
      FROM app.dataset_cityobject o
      JOIN LATERAL (
           SELECT jsonb_object_agg(p.name, COALESCE(
                      to_jsonb(p.val_string), to_jsonb(p.val_int),
                      to_jsonb(p.val_double), to_jsonb(p.val_timestamp::date),
                      to_jsonb(p.val_uri))) AS attributes
             FROM citydb.property p
             JOIN citydb.namespace n ON n.id = p.namespace_id
            -- Nested too: sources wrap attributes in a gen:GenericAttributeSet,
            -- and the flat name is the one the old vocabulary announced.
            WHERE p.feature_id = o.cityobject_id AND n.alias = 'gen'
              AND p.val_geometry_id IS NULL AND p.val_feature_id IS NULL
              AND COALESCE(p.val_string, p.val_int::text, p.val_double::text,
                           p.val_timestamp::text, p.val_uri) IS NOT NULL
      ) a ON a.attributes IS NOT NULL
     WHERE o.dataset_id = :dataset_id
""")


def index_dataset(connection: Connection, dataset_id: UUID, storage_crs: str) -> dict[str, object]:
    """Copy the shape of the imported features into the app index and report it."""
    connection.execute(INDEX_OBJECTS, {"dataset_id": dataset_id,
                                       "lineage": str(dataset_id),
                                       "storage_crs": storage_crs})
    attributed = connection.execute(
        INDEX_ATTRIBUTES, {"dataset_id": dataset_id, "generator": GENERATOR_VERSION}).rowcount
    classes = dict(connection.execute(
        text("""SELECT object_class, count(*) FROM app.dataset_cityobject
                WHERE dataset_id = :dataset_id GROUP BY 1"""),
        {"dataset_id": dataset_id}).all())
    lods = dict(connection.execute(
        text("""SELECT lod, count(*) FROM app.dataset_cityobject
                WHERE dataset_id = :dataset_id AND lod IS NOT NULL GROUP BY 1"""),
        {"dataset_id": dataset_id}).all())
    extent = connection.execute(
        text("""SELECT ST_XMin(e), ST_YMin(e), ST_ZMin(e), ST_XMax(e), ST_YMax(e), ST_ZMax(e)
                FROM (SELECT ST_3DExtent(f.envelope) AS e FROM citydb.feature f
                       WHERE f.lineage = :lineage) AS bounds"""),
        {"lineage": str(dataset_id)}).one()
    duplicates = connection.execute(
        text("""SELECT count(*) - count(DISTINCT f.objectid) FROM citydb.feature f
                 WHERE f.lineage = :lineage AND f.termination_date IS NULL"""),
        {"lineage": str(dataset_id)}).scalar_one()
    return {"classes": classes, "lods": lods, "duplicateGmlIds": int(duplicates),
            "attributedObjects": attributed,
            "extent": None if extent[0] is None else [float(v) for v in extent]}


def extent_json(extent: list[float] | None, crs: str) -> str | None:
    if not extent:
        return None
    return json.dumps({"crs": crs,
                       "lowerCorner": extent[0:3],
                       "upperCorner": extent[3:6]})


def utm_scale_factor(extent: list[float] | None) -> float | None:
    """Point scale factor of a UTM easting: how much horizontal distance stretches.

    A dataset reprojected into a neighbouring zone is geometrically valid but no
    longer conformal at 1:1. Heights are untouched (z is not reprojected), areas
    and lengths are not, and the size of that error belongs in the record rather
    than in a footnote nobody reads.
    """
    if not extent:
        return None
    easting = (extent[0] + extent[3]) / 2
    offset = easting - 500_000.0
    earth_radius_m = 6_371_000.0
    return round(0.9996 * (1 + offset**2 / (2 * earth_radius_m**2)), 6)


def extent_box(extent: list[float] | None, srid: int) -> str | None:
    """The dataset envelope as a 4326 polygon, the CRS every app bounding box uses."""
    if not extent:
        return None
    minx, miny, minz, maxx, maxy, maxz = extent
    corners = [(minx, miny), (maxx, miny), (maxx, maxy), (minx, maxy), (minx, miny)]
    z = (minz + maxz) / 2
    ring = ", ".join(f"{x} {y} {z}" for x, y in corners)
    return f"SRID={srid};POLYGONZ(({ring}))"


def finish(engine: Engine, dataset_id: UUID, source_crs: str, storage_crs: str) -> int:
    """Index the imported features, publish the dataset, and report what landed."""
    srid = int(storage_crs.removeprefix("EPSG:"))
    with engine.begin() as connection:
        indexed = index_dataset(connection, dataset_id, storage_crs)
        classes: dict[str, int] = indexed["classes"]  # type: ignore[assignment]
        lods: dict[str, int] = indexed["lods"]  # type: ignore[assignment]
        extent: list[float] | None = indexed["extent"]  # type: ignore[assignment]
        object_count = sum(classes.values())
        building_count = classes.get("Building", 0)
        parameters = {"dataset_id": dataset_id, "object_count": object_count,
                      "building_count": building_count,
                      "extent": extent_json(extent, storage_crs),
                      "box": extent_box(extent, srid),
                      "lod_counts": json.dumps(lods), "class_counts": json.dumps(classes)}
        connection.execute(
            text("""UPDATE app.dataset SET status = 'ready', object_count = :object_count,
                    building_count = :building_count, lod_summary = CAST(:lod_counts AS jsonb),
                    source_extent = CAST(:extent AS jsonb),
                    bounding_box = ST_Transform(CAST(:box AS geometry), 4326),
                    updated_at = timezone('utc', now())
                    WHERE dataset_id = :dataset_id"""), parameters)
        connection.execute(
            text("""INSERT INTO app.dataset_statistics (dataset_id, dataset_revision, object_count,
                    building_count, lod_counts, class_counts, source_extent, bounding_box, findings)
                    VALUES (:dataset_id, 1, :object_count, :building_count,
                    CAST(:lod_counts AS jsonb), CAST(:class_counts AS jsonb),
                    CAST(:extent AS jsonb), ST_Transform(CAST(:box AS geometry), 4326),
                    CAST(:findings AS jsonb))
                    ON CONFLICT (dataset_id, dataset_revision) DO UPDATE
                    SET object_count = EXCLUDED.object_count,
                        building_count = EXCLUDED.building_count,
                        lod_counts = EXCLUDED.lod_counts,
                        class_counts = EXCLUDED.class_counts,
                        source_extent = EXCLUDED.source_extent,
                        bounding_box = EXCLUDED.bounding_box,
                        findings = EXCLUDED.findings"""),
            parameters | {"findings": json.dumps({
                "geometryImported": True,
                "importer": "citydb-tool",
                "generatorVersion": GENERATOR_VERSION,
                "reprojected": source_crs != storage_crs,
                "horizontalScaleFactor": utm_scale_factor(extent),
                "duplicateGmlIds": indexed["duplicateGmlIds"],
                "note": "Features and geometry live in the citydb schema; "
                        "app holds the index only.",
            })})

    print(json.dumps({
        "datasetId": str(dataset_id),
        "objectCount": object_count,
        "buildingCount": building_count,
        "classCounts": classes,
        "lodCounts": lods,
        "sourceCrs": source_crs,
        "storageCrs": storage_crs,
        "duplicateGmlIds": indexed["duplicateGmlIds"],
        "attributedObjects": indexed["attributedObjects"],
        "geometryImported": True,
    }, indent=2))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--file", required=True, type=Path)
    parser.add_argument("--display-name", required=True)
    parser.add_argument("--dataset-id", type=UUID, default=None,
                        help="use this dataset id (and lineage) instead of a new one")
    parser.add_argument("--reindex", action="store_true",
                        help="rebuild the app index for an already imported dataset "
                             "(requires --dataset-id); citydb is left untouched")
    arguments = parser.parse_args()

    path: Path = arguments.file.resolve()
    if not path.is_file():
        raise SystemExit(f"{path} is not a file")
    url = os.environ.get("MIGRATION_DATABASE_URL")
    if not url:
        raise SystemExit("MIGRATION_DATABASE_URL must be set")

    storage_root = Path(os.environ.get("STORAGE_ROOT", ROOT / "storage"))
    dataset_id = arguments.dataset_id or uuid4()
    upload_id = uuid4()
    source_crs = source_crs_of(path)
    checksum = checksum_of(path)
    engine = create_engine(url)

    with engine.connect() as connection:
        storage_crs = database_crs(connection)

    if arguments.reindex:
        if arguments.dataset_id is None:
            raise SystemExit("--reindex needs --dataset-id")
        with engine.begin() as connection:
            connection.execute(
                text("""DELETE FROM app.dataset_cityobject WHERE dataset_id = :dataset_id"""),
                {"dataset_id": dataset_id})
            connection.execute(
                text("""DELETE FROM app.building_profile
                        WHERE dataset_id = :dataset_id AND generator_version = :generator"""),
                {"dataset_id": dataset_id, "generator": GENERATOR_VERSION})
        return finish(engine, dataset_id, source_crs, storage_crs)

    importable = path
    if source_crs != storage_crs:
        importable = reprojected(path, source_crs, storage_crs, storage_root)

    # The upload and dataset rows exist before the import so a failed import
    # leaves a dataset in 'import_failed', not an orphaned pile of features.
    with engine.begin() as connection:
        connection.execute(
            text("""INSERT INTO app.upload (upload_id, source_filename, storage_path,
                    detected_content_type, byte_count, checksum_sha256, status)
                    VALUES (:upload_id, :filename, :storage_path, 'application/gml+xml',
                    :byte_count, :checksum, 'stored')"""),
            {"upload_id": upload_id, "filename": path.name, "storage_path": str(path),
             "byte_count": path.stat().st_size, "checksum": checksum})
        connection.execute(
            text("""INSERT INTO app.dataset (dataset_id, upload_id, display_name, source_filename,
                    source_format, source_version, source_crs, storage_crs, status,
                    revision, source_checksum, geometry_source)
                    VALUES (:dataset_id, :upload_id, :display_name, :filename, 'citygml', '2.0',
                    :source_crs, :storage_crs, 'importing', 1, :checksum, 'citydb-tool')"""),
            {"dataset_id": dataset_id, "upload_id": upload_id,
             "display_name": arguments.display_name, "filename": path.name,
             "source_crs": source_crs, "storage_crs": storage_crs, "checksum": checksum})

    try:
        run(["bash", str(IMPORT_SCRIPT), str(importable), "--lineage", str(dataset_id)])
    except SystemExit:
        with engine.begin() as connection:
            connection.execute(
                text("UPDATE app.dataset SET status = 'import_failed' WHERE dataset_id = :id"),
                {"id": dataset_id})
        raise

    return finish(engine, dataset_id, source_crs, storage_crs)


if __name__ == "__main__":
    sys.exit(main())
