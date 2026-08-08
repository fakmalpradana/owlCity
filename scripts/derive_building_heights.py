"""Derive building heights and footprints from the geometry in 3DCityDB.

Every number comes from PostGIS over `citydb.geometry_data`, not from parsing
the source file and not from a bounding box:

    height    = max(z of RoofSurface) - min(z of GroundSurface)
    footprint = exterior ring of the merged GroundSurface polygons

Sources that split one real building into `<base>_FLOOR`, `<base>_WALL` and
`<base>_ROOF` features are regrouped by that shared name prefix, so a logical
building is one row with one height. A source whose feature already carries both
a GroundSurface and a RoofSurface is its own building.

`bldg:measuredHeight` survives the import as the `height/value` property and is
recorded next to the derived number for comparison; disagreements are counted,
never silently preferred.

ponytail: heights are relative to the model's own ground plane. These sources
have GroundSurface z near 0, so there is no absolute elevation to report and
none is invented.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from uuid import UUID

from sqlalchemy import create_engine, text

GENERATOR_VERSION = "owlcity-citydb-derive/0.2.0"
# The one grouping rule: a building name ending in _FLOOR, _WALL or _ROOF is
# one part of a split building. infrastructure/database/002-geoms4tiles.sql
# repeats this pattern so tiles group the same way; keep them identical.
PART_SUFFIX = "_(FLOOR|WALL|ROOF)$"
HEIGHT_TOLERANCE_M = 0.5
REASONS = {
    "shared_name_prefix": "FLOOR, WALL, and ROOF features that share a gml:name prefix "
                          "are one building.",
    "single_feature": "One CityGML feature that already carries both a GroundSurface and "
                      "a RoofSurface is one building.",
}

# One pass over the dataset: resolve each Building feature to its boundary
# surfaces, group the split features back together, and reduce the geometry.
BUILDINGS = text("""
WITH building AS (
    SELECT f.id,
           f.objectid,
           COALESCE((SELECT n.val_string FROM citydb.property n
                      WHERE n.feature_id = f.id AND n.name = 'name'
                        AND n.parent_id IS NULL LIMIT 1), f.objectid) AS name
      FROM citydb.feature f
      JOIN citydb.objectclass o ON o.id = f.objectclass_id
     WHERE f.lineage = :lineage AND o.classname = 'Building'
       AND f.termination_date IS NULL
), grouped AS (
    SELECT b.*,
           regexp_replace(b.name, :part_suffix, '') AS base,
           b.name ~ :part_suffix AS is_part
      FROM building b
), surface AS (
    -- Boundary surfaces are separate features linked from the building by the
    -- 'boundary' property; their geometry is what carries roof and ground z.
    SELECT g.base, g.id AS building_id, o.classname, gd.geometry
      FROM grouped g
      JOIN citydb.property p ON p.feature_id = g.id AND p.name = 'boundary'
      JOIN citydb.feature s ON s.id = p.val_feature_id
      JOIN citydb.objectclass o ON o.id = s.objectclass_id
      JOIN citydb.geometry_data gd ON gd.feature_id = s.id
     WHERE gd.geometry IS NOT NULL
), own_geometry AS (
    -- LOD1 and other sources hang the geometry off the building itself.
    SELECT g.base, g.id AS building_id, 'Self'::text AS classname, gd.geometry
      FROM grouped g
      JOIN citydb.geometry_data gd ON gd.feature_id = g.id
     WHERE gd.geometry IS NOT NULL
), geometry AS (
    SELECT * FROM surface UNION ALL SELECT * FROM own_geometry
), measured AS (
    SELECT g.base, max(v.val_double) AS measured_height
      FROM grouped g
      JOIN citydb.property h ON h.feature_id = g.id AND h.name = 'height'
      JOIN citydb.property v ON v.parent_id = h.id AND v.name = 'value'
     GROUP BY g.base
), reduced AS (
    SELECT g.base,
           bool_or(g.is_part) AS split_source,
           count(DISTINCT g.id) AS member_count,
           array_agg(DISTINCT g.id) AS member_ids,
           max(CASE WHEN x.classname = 'RoofSurface' THEN ST_ZMax(x.geometry) END) AS roof_top,
           min(CASE WHEN x.classname = 'GroundSurface' THEN ST_ZMin(x.geometry) END) AS ground_low,
           max(ST_ZMax(x.geometry)) AS any_top,
           min(ST_ZMin(x.geometry)) AS any_low,
           ST_Force2D(ST_UnaryUnion(ST_Collect(
               CASE WHEN x.classname = 'GroundSurface' THEN ST_Force2D(x.geometry) END))
           ) AS ground_footprint,
           ST_Force2D(ST_Envelope(ST_Collect(x.geometry))) AS fallback_footprint
      FROM grouped g
      LEFT JOIN geometry x ON x.base = g.base
     GROUP BY g.base
)
SELECT r.base,
       r.split_source,
       r.member_count,
       r.member_ids,
       r.roof_top, r.ground_low, r.any_top, r.any_low,
       m.measured_height,
       -- The storage CRS is metric, so this is square metres with no conversion.
       ST_Area(CASE WHEN r.ground_footprint IS NULL OR ST_IsEmpty(r.ground_footprint)
                    THEN r.fallback_footprint ELSE r.ground_footprint END) AS footprint_area,
       CASE WHEN r.ground_footprint IS NULL OR ST_IsEmpty(r.ground_footprint)
            THEN r.fallback_footprint ELSE r.ground_footprint END AS footprint
  FROM reduced r
  LEFT JOIN measured m ON m.base = r.base
 ORDER BY r.base
""")

# The largest exterior ring of a footprint, as [[x, y], ...] in the storage CRS.
RING = text("""
SELECT ST_AsGeoJSON(ST_ExteriorRing(geom))::jsonb -> 'coordinates' AS ring
  FROM (SELECT (ST_Dump(ST_CollectionExtract(CAST(:footprint AS geometry), 3))).geom AS geom) d
 ORDER BY ST_Area(geom) DESC
 LIMIT 1
""")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset-id", required=True, type=UUID)
    arguments = parser.parse_args()

    url = os.environ.get("MIGRATION_DATABASE_URL")
    if not url:
        raise SystemExit("MIGRATION_DATABASE_URL must be set")
    dataset_id = arguments.dataset_id
    engine = create_engine(url)

    with engine.begin() as connection:
        dataset = connection.execute(
            text("""SELECT source_filename, storage_crs, source_crs FROM app.dataset
                    WHERE dataset_id = :dataset_id"""),
            {"dataset_id": dataset_id}).mappings().one_or_none()
        if dataset is None:
            raise SystemExit(f"dataset {dataset_id} not found")

        rows = connection.execute(
            BUILDINGS,
            {"lineage": str(dataset_id), "part_suffix": PART_SUFFIX},
        ).mappings().all()
        profiles: list[dict[str, object]] = []
        logicals: list[dict[str, object]] = []
        members: list[dict[str, object]] = []
        disagreements = 0
        skipped = 0

        for row in rows:
            top = row["roof_top"] if row["roof_top"] is not None else row["any_top"]
            low = row["ground_low"] if row["ground_low"] is not None else row["any_low"]
            if top is None or low is None or row["footprint"] is None:
                skipped += 1
                continue
            height = round(float(top) - float(low), 3)
            ring = connection.execute(RING, {"footprint": row["footprint"]}).scalar()
            if not ring:
                skipped += 1
                continue
            ring = [[round(float(x), 3), round(float(y), 3)] for x, y in ring]

            measured = row["measured_height"]
            if measured is not None and abs(float(measured) - height) > HEIGHT_TOLERANCE_M:
                disagreements += 1

            method = "shared_name_prefix" if row["split_source"] else "single_feature"
            object_id = f"logical:{row['base']}" if row["split_source"] else row["base"]
            profile = {
                "logicalName": row["base"],
                "heightM": height,
                "heightSource": "max(z RoofSurface) - min(z GroundSurface) "
                                "dari citydb.geometry_data",
                "measuredHeightM": float(measured) if measured is not None else None,
                "footprintAreaM2": round(float(row["footprint_area"]), 2)
                if row["footprint_area"] is not None else None,
                "footprintCrs": dataset["storage_crs"],
                "footprintRing": ring,
                # A roof below its own ground plane is a defect in the source, not
                # a number to quietly fix. Flag it and keep what the geometry says.
                "heightSuspect": height <= 0,
                "memberCount": row["member_count"],
                "roofTopZ": float(top),
                "groundZ": float(low),
            }
            profiles.append({
                "dataset_id": dataset_id,
                "object_id": object_id,
                "dataset_revision": 1,
                "profile": json.dumps(profile),
                "provenance": json.dumps({
                    "source": "citydb.geometry_data",
                    "method": method,
                    "reason": REASONS[method],
                    "sourceFilename": dataset["source_filename"],
                    "generatorVersion": GENERATOR_VERSION,
                }),
                "generator_version": GENERATOR_VERSION,
                "footprint": row["footprint"],
            })
            if row["split_source"]:
                logicals.append({
                    "dataset_id": dataset_id,
                    "logical_id": object_id,
                    "logical_name": row["base"],
                    "method": method,
                    "reason": REASONS[method],
                    "footprint": row["footprint"],
                    "provenance": json.dumps({
                        "sourceFilename": dataset["source_filename"],
                        "generatorVersion": GENERATOR_VERSION,
                    }),
                })
                members.extend(
                    {"dataset_id": dataset_id, "logical_id": object_id,
                     "cityobject_id": member_id, "member_order": order}
                    for order, member_id in enumerate(sorted(row["member_ids"]))
                )

        # Only our own rows: the indexer owns the attribute profiles in this
        # same table, keyed by gml_id under its own generator version.
        connection.execute(
            text("""DELETE FROM app.building_profile
                    WHERE dataset_id = :dataset_id AND generator_version = :generator"""),
            {"dataset_id": dataset_id, "generator": GENERATOR_VERSION})
        connection.execute(
            text("DELETE FROM app.logical_building WHERE dataset_id = :dataset_id"),
            {"dataset_id": dataset_id})
        if profiles:
            connection.execute(
                text("""INSERT INTO app.building_profile (dataset_id, object_id, dataset_revision,
                        profile, provenance, generator_version, bounding_box, footprint)
                        VALUES (:dataset_id, :object_id, :dataset_revision,
                        CAST(:profile AS jsonb), CAST(:provenance AS jsonb), :generator_version,
                        ST_Transform(ST_Force3D(ST_Envelope(CAST(:footprint AS geometry))),
                                     4326),
                        -- The outline itself, for distance between buildings
                        -- rather than between their boxes.
                        ST_Multi(ST_Transform(ST_Force2D(CAST(:footprint AS geometry)), 4326)))"""),
                profiles)
        if logicals:
            connection.execute(
                text("""INSERT INTO app.logical_building (dataset_id, logical_id, logical_name,
                        method, reason, bounding_box, provenance)
                        VALUES (:dataset_id, :logical_id, :logical_name, :method, :reason,
                        ST_Transform(ST_Force3D(ST_Envelope(CAST(:footprint AS geometry))), 4326),
                        CAST(:provenance AS jsonb))"""),
                logicals)
            connection.execute(
                text("""INSERT INTO app.logical_building_member (dataset_id, logical_id,
                        cityobject_id, member_order)
                        VALUES (:dataset_id, :logical_id, :cityobject_id, :member_order)"""),
                members)

    parsed = [json.loads(item["profile"]) for item in profiles]
    heights = [item["heightM"] for item in parsed]
    areas = [item["footprintAreaM2"] for item in parsed if item["footprintAreaM2"] is not None]
    print(json.dumps({
        "datasetId": str(dataset_id),
        "buildingsDerived": len(profiles),
        "logicalBuildings": len(logicals),
        "skipped": skipped,
        "suspectHeights": sum(1 for height in heights if height <= 0),
        "measuredHeightDisagreements": disagreements,
        "totalFootprintAreaM2": round(sum(areas), 2) if areas else None,
        "minHeightM": min(heights) if heights else None,
        "maxHeightM": max(heights) if heights else None,
    }, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
