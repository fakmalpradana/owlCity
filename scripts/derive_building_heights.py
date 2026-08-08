"""Derive building heights from CityGML boundary surfaces.

The AS 18 A source splits every real building into three `bldg:Building`
features that share a base name (`<base>_FLOOR`, `<base>_WALL`, `<base>_ROOF`).
Height comes from the geometry, not from an attribute:

    height = max(z of RoofSurface) - min(z of GroundSurface)

Each group becomes one `app.logical_building` with its three source features as
members, plus an `app.building_profile` row holding the height, the footprint
ring, and the provenance of every number. `bldg:measuredHeight` is recorded for
comparison and disagreements are counted, never silently preferred.

ponytail: heights are relative to the model's own ground plane. This source has
GroundSurface z = 0, so there is no absolute elevation to report and none is
invented.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

from lxml import etree
from pyproj import Transformer
from sqlalchemy import create_engine, text

GML = "http://www.opengis.net/gml"
BLDG = "http://www.opengis.net/citygml/building/2.0"
GENERATOR_VERSION = "owlcity-height-deriver/0.1.0"
HEIGHT_TOLERANCE_M = 0.5
REASONS = {
    "shared_name_prefix": "FLOOR, WALL, and ROOF features that share a gml:name prefix "
                          "are one building.",
    "single_feature": "One CityGML feature that already carries both a GroundSurface and "
                      "a RoofSurface is one building.",
}


def rings_of(element: etree._Element) -> list[list[tuple[float, float, float]]]:
    """Exterior rings of every polygon below `element`, as (x, y, z) triples."""
    rings = []
    for exterior in element.iter(f"{{{GML}}}exterior"):
        for pos in exterior.iter(f"{{{GML}}}posList"):
            values = [float(v) for v in (pos.text or "").split()]
            rings.append(list(zip(values[0::3], values[1::3], values[2::3], strict=True)))
    return rings


def surfaces_of(feature: etree._Element, kind: str) -> list[etree._Element]:
    return list(feature.iter(f"{{{BLDG}}}{kind}"))


def measured_height_of(feature: etree._Element) -> float | None:
    element = feature.find(f"{{{BLDG}}}measuredHeight")
    return float(element.text) if element is not None and element.text else None


def collect(path: Path) -> dict[str, dict[str, Any]]:
    """Group the source features by base name and keep only what heights need."""
    groups: dict[str, dict[str, Any]] = {}
    for _, member in etree.iterparse(str(path), events=("end",), tag="{*}cityObjectMember"):
        feature = next((child for child in member if isinstance(child.tag, str)), None)
        if feature is None:
            member.clear()
            continue
        name_element = feature.find(f"{{{GML}}}name")
        name = (name_element.text or "").strip() if name_element is not None else ""
        base, _, part = name.rpartition("_")
        if base and part in {"FLOOR", "WALL", "ROOF"}:
            method = "shared_name_prefix"
        elif name and surfaces_of(feature, "GroundSurface") and surfaces_of(feature, "RoofSurface"):
            # Some sources ship one complete LOD2 feature per building instead of
            # splitting it into FLOOR/WALL/ROOF. That feature is its own building.
            base, part, method = name, "WHOLE", "single_feature"
        else:
            member.clear()
            continue
        group = groups.setdefault(base, {"parts": {}, "measuredHeights": [], "method": method})
        group["parts"][part] = feature.get(f"{{{GML}}}id")
        measured = measured_height_of(feature)
        if measured is not None:
            group["measuredHeights"].append(measured)
        for kind, key in (("GroundSurface", "ground"), ("RoofSurface", "roof")):
            for surface in surfaces_of(feature, kind):
                rings = rings_of(surface)
                if not rings:
                    continue
                group.setdefault(key, []).extend(rings)
        member.clear()
        while member.getprevious() is not None:
            del member.getparent()[0]
    return groups


def polygon_wkt(ring: list[tuple[float, float, float]], z: float,
                transformer: Transformer) -> str:
    points = ", ".join(
        f"{lon} {lat} {z}" for lon, lat in (transformer.transform(x, y) for x, y, _ in ring)
    )
    return f"SRID=4326;POLYGONZ(({points}))"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--file", required=True, type=Path)
    parser.add_argument("--source-filename", required=True,
                        help="app.dataset.source_filename of the already loaded dataset")
    arguments = parser.parse_args()

    path: Path = arguments.file.resolve()
    if not path.is_file():
        raise SystemExit(f"{path} is not a file")
    url = os.environ.get("MIGRATION_DATABASE_URL")
    if not url:
        raise SystemExit("MIGRATION_DATABASE_URL must be set")

    engine = create_engine(url)
    with engine.connect() as connection:
        dataset = connection.execute(
            text("""SELECT dataset_id, revision, source_crs FROM app.dataset
                    WHERE source_filename = :filename AND archived_at IS NULL"""),
            {"filename": arguments.source_filename},
        ).mappings().first()
        if dataset is None:
            raise SystemExit(f"no loaded dataset named {arguments.source_filename}")
        cityobjects = dict(connection.execute(
            text("""SELECT gml_id, cityobject_id FROM app.dataset_cityobject
                    WHERE dataset_id = :dataset_id"""),
            {"dataset_id": dataset["dataset_id"]},
        ).all())

    transformer = Transformer.from_crs(dataset["source_crs"], "EPSG:4326", always_xy=True)
    groups = collect(path)
    logical_rows: list[dict[str, Any]] = []
    member_rows: list[dict[str, Any]] = []
    profile_rows: list[dict[str, Any]] = []
    incomplete: list[str] = []
    inverted: list[str] = []
    disagreements = 0

    for base, group in sorted(groups.items()):
        ground_rings = group.get("ground") or []
        roof_rings = group.get("roof") or []
        if not ground_rings or not roof_rings:
            incomplete.append(base)
            continue
        ground_z = min(z for ring in ground_rings for _, _, z in ring)
        roof_z = max(z for ring in roof_rings for _, _, z in ring)
        height = round(roof_z - ground_z, 3)
        if height <= 0:
            # The source labelled this roof below its own ground. Extruding it
            # would draw an inside-out box, so record it instead of guessing.
            inverted.append(base)
            continue
        footprint = max(ground_rings, key=len)
        measured = group["measuredHeights"]
        measured_max = max(measured) if measured else None
        agrees = measured_max is not None and abs(measured_max - height) <= HEIGHT_TOLERANCE_M
        if measured_max is not None and not agrees:
            disagreements += 1
        logical_id = f"logical:{base}"
        xs = [x for x, _, _ in footprint]
        ys = [y for _, y, _ in footprint]
        extent = {
            "crs": dataset["source_crs"],
            "lowerCorner": [min(xs), min(ys), ground_z],
            "upperCorner": [max(xs), max(ys), roof_z],
        }
        box = polygon_wkt(footprint, ground_z, transformer)
        logical_rows.append({
            "dataset_id": dataset["dataset_id"], "logical_id": logical_id,
            "logical_name": base, "method": group["method"],
            "reason": REASONS[group["method"]],
            "extent": json.dumps(extent), "box": box,
            "provenance": json.dumps({
                "sourceFilename": path.name,
                "generatorVersion": GENERATOR_VERSION,
                "parts": group["parts"],
            }),
        })
        member_rows.extend(
            {"dataset_id": dataset["dataset_id"], "logical_id": logical_id,
             "cityobject_id": cityobjects[gml_id], "member_order": order}
            for order, gml_id in enumerate(
                value for value in group["parts"].values() if value in cityobjects
            )
        )
        profile_rows.append({
            "dataset_id": dataset["dataset_id"], "object_id": logical_id,
            "dataset_revision": dataset["revision"],
            "profile": json.dumps({
                "logicalName": base,
                "heightM": height,
                "groundZ": round(ground_z, 3),
                "roofZ": round(roof_z, 3),
                "measuredHeightM": measured_max,
                "measuredHeightAgrees": agrees,
                "heightDatum": "relative to the model ground plane; the source carries "
                               "no absolute elevation",
                "footprintCrs": dataset["source_crs"],
                "footprintRing": [[x, y] for x, y, _ in footprint],
                "footprintVertexCount": len(footprint),
            }),
            "provenance": json.dumps({
                "source": "citygml-boundary-surfaces",
                "formula": "max(z of RoofSurface) - min(z of GroundSurface)",
                "sourceFilename": path.name,
                "parts": group["parts"],
            }),
            "generator_version": GENERATOR_VERSION,
            "source_extent": json.dumps(extent),
            "bounding_box": box,
        })

    with engine.begin() as connection:
        connection.execute(
            # Only the methods this script owns; a logical building recorded by the
            # loader (method 'single_file') is not ours to remove.
            text("""DELETE FROM app.logical_building
                    WHERE dataset_id = :dataset_id
                      AND method IN ('shared_name_prefix', 'single_feature')"""),
            {"dataset_id": dataset["dataset_id"]},
        )
        connection.execute(
            text("""DELETE FROM app.building_profile
                    WHERE dataset_id = :dataset_id AND generator_version = :version"""),
            {"dataset_id": dataset["dataset_id"], "version": GENERATOR_VERSION},
        )
        connection.execute(
            text("""INSERT INTO app.logical_building (dataset_id, logical_id, logical_name,
                    method, reason, source_extent, bounding_box, provenance)
                    VALUES (:dataset_id, :logical_id, :logical_name, :method, :reason,
                    CAST(:extent AS jsonb), :box, CAST(:provenance AS jsonb))"""),
            logical_rows,
        )
        connection.execute(
            text("""INSERT INTO app.logical_building_member (dataset_id, logical_id,
                    cityobject_id, member_order)
                    VALUES (:dataset_id, :logical_id, :cityobject_id, :member_order)"""),
            member_rows,
        )
        connection.execute(
            text("""INSERT INTO app.building_profile (dataset_id, object_id, dataset_revision,
                    profile, provenance, generator_version, source_extent, bounding_box)
                    VALUES (:dataset_id, :object_id, :dataset_revision, CAST(:profile AS jsonb),
                    CAST(:provenance AS jsonb), :generator_version,
                    CAST(:source_extent AS jsonb), :bounding_box)"""),
            profile_rows,
        )

    heights = [json.loads(row["profile"])["heightM"] for row in profile_rows]
    print(json.dumps({
        "datasetId": str(dataset["dataset_id"]),
        "buildingsDerived": len(profile_rows),
        "incompleteGroups": incomplete,
        "invertedGroups": inverted,
        "measuredHeightDisagreements": disagreements,
        "heightToleranceM": HEIGHT_TOLERANCE_M,
        "minHeightM": min(heights) if heights else None,
        "maxHeightM": max(heights) if heights else None,
        "medianHeightM": sorted(heights)[len(heights) // 2] if heights else None,
    }, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
