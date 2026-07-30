"""Ingest CityGML metadata into the OwlCity app schema.

Reads a CityGML 2.0 file without modifying it and writes dataset, city object,
statistics, logical-building and per-object profile records. Geometry itself is
not imported; that is the 3DCityDB path. This loader only produces the bounded
semantic metadata the Copilot tools answer from.

ponytail: single-file loader driven by lxml iterparse. When citydb-tool import
lands, this becomes a fallback for datasets 3DCityDB cannot read.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from collections import Counter
from pathlib import Path
from uuid import uuid4

from lxml import etree
from pyproj import Transformer
from sqlalchemy import create_engine, text

GML = "http://www.opengis.net/gml"
GEN = "http://www.opengis.net/citygml/generics/2.0"
GENERATOR_VERSION = "owlcity-citygml-loader/0.1.0"


def local_name(tag: object) -> str:
    return str(tag).rsplit("}", 1)[-1]


def envelope_of(element: etree._Element) -> tuple[float, ...] | None:
    """Return (minx, miny, minz, maxx, maxy, maxz) over every gml:posList."""
    xs: list[float] = []
    ys: list[float] = []
    zs: list[float] = []
    for pos in element.iter(f"{{{GML}}}posList", f"{{{GML}}}pos"):
        values = [float(v) for v in (pos.text or "").split()]
        xs.extend(values[0::3])
        ys.extend(values[1::3])
        zs.extend(values[2::3])
    if not xs:
        return None
    return (min(xs), min(ys), min(zs), max(xs), max(ys), max(zs))


def attributes_of(element: etree._Element) -> dict[str, object]:
    """Collect CityGML generic attributes as a flat, JSON-safe mapping."""
    collected: dict[str, object] = {}
    for attribute in element.iter(
        f"{{{GEN}}}stringAttribute",
        f"{{{GEN}}}intAttribute",
        f"{{{GEN}}}doubleAttribute",
        f"{{{GEN}}}dateAttribute",
        f"{{{GEN}}}uriAttribute",
    ):
        name = attribute.get("name")
        value_element = attribute.find(f"{{{GEN}}}value")
        if not name or value_element is None or value_element.text is None:
            continue
        raw = value_element.text.strip()
        kind = local_name(attribute.tag)
        try:
            collected[name] = int(raw) if kind == "intAttribute" else (
                float(raw) if kind == "doubleAttribute" else raw
            )
        except ValueError:
            collected[name] = raw
    return collected


def lod_of(element: etree._Element) -> str | None:
    explicit = element.find(f"{{{GEN}}}lod")
    if explicit is not None and explicit.text:
        return f"lod{explicit.text.strip()}"
    for child in element.iter():
        name = local_name(child.tag)
        if name.startswith("lod") and len(name) > 3 and name[3].isdigit():
            return f"lod{name[3]}"
    return None


def polygon_wkt(extent: tuple[float, ...], transformer: Transformer) -> str:
    minx, miny, minz, maxx, maxy, maxz = extent
    corners = [(minx, miny), (maxx, miny), (maxx, maxy), (minx, maxy), (minx, miny)]
    z = (minz + maxz) / 2
    lonlat = (transformer.transform(x, y) for x, y in corners)
    points = ", ".join(f"{lon} {lat} {z}" for lon, lat in lonlat)
    return f"SRID=4326;POLYGONZ(({points}))"


def merge(a: tuple[float, ...] | None, b: tuple[float, ...] | None) -> tuple[float, ...] | None:
    if a is None:
        return b
    if b is None:
        return a
    return (min(a[0], b[0]), min(a[1], b[1]), min(a[2], b[2]),
            max(a[3], b[3]), max(a[4], b[4]), max(a[5], b[5]))


def extent_json(extent: tuple[float, ...] | None, crs: str) -> str | None:
    if extent is None:
        return None
    return json.dumps({
        "crs": crs,
        "lowerCorner": [extent[0], extent[1], extent[2]],
        "upperCorner": [extent[3], extent[4], extent[5]],
    })


def source_crs_of(path: Path) -> str:
    """Read srsName from the document envelope and normalise it to EPSG:<code>."""
    for _, element in etree.iterparse(str(path), events=("start",), tag=f"{{{GML}}}Envelope"):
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


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--file", required=True, type=Path)
    parser.add_argument("--display-name", required=True)
    parser.add_argument("--logical-building", help="name of the single logical building to record")
    arguments = parser.parse_args()

    path: Path = arguments.file.resolve()
    if not path.is_file():
        raise SystemExit(f"{path} is not a file")

    url = os.environ.get("MIGRATION_DATABASE_URL")
    if not url:
        raise SystemExit("MIGRATION_DATABASE_URL must be set")

    crs = source_crs_of(path)
    transformer = Transformer.from_crs(crs, "EPSG:4326", always_xy=True)

    dataset_id = uuid4()
    upload_id = uuid4()
    objects: list[dict[str, object]] = []
    profiles: list[dict[str, object]] = []
    classes: Counter[str] = Counter()
    lods: Counter[str] = Counter()
    dataset_extent: tuple[float, ...] | None = None

    seen_gml_ids: set[str] = set()
    duplicate_gml_ids = 0
    index = 0
    context = etree.iterparse(str(path), events=("end",), tag="{*}cityObjectMember")
    for _, member in context:
        feature = next((child for child in member if isinstance(child.tag, str)), None)
        if feature is None:
            member.clear()
            continue
        object_class = local_name(feature.tag)
        gml_id = feature.get(f"{{{GML}}}id")
        if gml_id is not None and gml_id in seen_gml_ids:
            # The source file repeats some gml:id values; the first one wins and
            # the count is reported as a dataset finding rather than hidden.
            duplicate_gml_ids += 1
            member.clear()
            continue
        if gml_id is not None:
            seen_gml_ids.add(gml_id)
        index += 1
        name_element = feature.find(f"{{{GML}}}name")
        display_name = (name_element.text or "").strip() if name_element is not None else None
        lod = lod_of(feature)
        extent = envelope_of(feature)
        dataset_extent = merge(dataset_extent, extent)
        classes[object_class] += 1
        if lod:
            lods[lod] += 1
        objects.append({
            "dataset_id": dataset_id,
            "cityobject_id": index,
            "dataset_revision": 1,
            "gml_id": gml_id,
            "object_class": object_class,
            "lod": lod,
            "display_name": display_name,
            "has_geometry": extent is not None,
            "source_extent": extent_json(extent, crs),
            "bounding_box": polygon_wkt(extent, transformer) if extent else None,
        })
        attributes = attributes_of(feature)
        if attributes:
            profiles.append({
                "dataset_id": dataset_id,
                "object_id": gml_id or f"cityobject:{index}",
                "dataset_revision": 1,
                "profile": json.dumps({
                    "cityobjectId": index,
                    "objectClass": object_class,
                    "displayName": display_name,
                    "lod": lod,
                    "attributes": attributes,
                }),
                "provenance": json.dumps({
                    "source": "citygml-generic-attributes",
                    "sourceFilename": path.name,
                }),
                "generator_version": GENERATOR_VERSION,
                "source_extent": extent_json(extent, crs),
                "bounding_box": polygon_wkt(extent, transformer) if extent else None,
            })
        member.clear()
        while member.getprevious() is not None:
            del member.getparent()[0]

    building_count = classes.get("Building", 0)
    dataset_box = polygon_wkt(dataset_extent, transformer) if dataset_extent else None
    checksum = checksum_of(path)
    engine = create_engine(url)
    with engine.begin() as connection:
        connection.execute(
            text("""INSERT INTO app.upload (upload_id, source_filename, storage_path,
                    detected_content_type, byte_count, checksum_sha256, status)
                    VALUES (:upload_id, :filename, :storage_path, 'application/gml+xml',
                    :byte_count, :checksum, 'stored')"""),
            {"upload_id": upload_id, "filename": path.name, "storage_path": str(path),
             "byte_count": path.stat().st_size, "checksum": checksum},
        )
        connection.execute(
            text("""INSERT INTO app.dataset (dataset_id, upload_id, display_name, source_filename,
                    source_format, source_version, source_crs, source_extent, bounding_box, status,
                    object_count, building_count, lod_summary, revision, source_checksum)
                    VALUES (:dataset_id, :upload_id, :display_name, :filename, 'citygml', '2.0',
                    :crs, CAST(:extent AS jsonb), :box, 'ready', :object_count, :building_count,
                    CAST(:lod_summary AS jsonb), 1, :checksum)"""),
            {"dataset_id": dataset_id, "upload_id": upload_id,
             "display_name": arguments.display_name, "filename": path.name, "crs": crs,
             "extent": extent_json(dataset_extent, crs), "box": dataset_box,
             "object_count": len(objects), "building_count": building_count,
             "lod_summary": json.dumps(dict(lods)), "checksum": checksum},
        )
        connection.execute(
            text("""INSERT INTO app.dataset_cityobject (dataset_id, cityobject_id, dataset_revision,
                    gml_id, object_class, lod, display_name, has_geometry, source_extent,
                    bounding_box)
                    VALUES (:dataset_id, :cityobject_id, :dataset_revision, :gml_id, :object_class,
                    :lod, :display_name, :has_geometry, CAST(:source_extent AS jsonb),
                    :bounding_box)"""),
            objects,
        )
        if profiles:
            connection.execute(
                text("""INSERT INTO app.building_profile (dataset_id, object_id, dataset_revision,
                        profile, provenance, generator_version, source_extent, bounding_box)
                        VALUES (:dataset_id, :object_id, :dataset_revision, CAST(:profile AS jsonb),
                        CAST(:provenance AS jsonb), :generator_version,
                        CAST(:source_extent AS jsonb), :bounding_box)
                        ON CONFLICT DO NOTHING"""),
                profiles,
            )
        connection.execute(
            text("""INSERT INTO app.dataset_statistics (dataset_id, dataset_revision, object_count,
                    building_count, lod_counts, class_counts, source_extent, bounding_box, findings)
                    VALUES (:dataset_id, 1, :object_count, :building_count,
                    CAST(:lod_counts AS jsonb), CAST(:class_counts AS jsonb),
                    CAST(:extent AS jsonb), :box, CAST(:findings AS jsonb))"""),
            {"dataset_id": dataset_id, "object_count": len(objects),
             "building_count": building_count, "lod_counts": json.dumps(dict(lods)),
             "class_counts": json.dumps(dict(classes)), "extent": extent_json(dataset_extent, crs),
             "box": dataset_box,
             "findings": json.dumps({
                 "geometryImported": False,
                 "duplicateGmlIds": duplicate_gml_ids,
                 "note": "Metadata-only load; geometry stays in the source CityGML file.",
             })},
        )
        if arguments.logical_building:
            logical_id = f"logical:{arguments.logical_building}"
            connection.execute(
                text("""INSERT INTO app.logical_building (dataset_id, logical_id, logical_name,
                        method, reason, source_extent, bounding_box, provenance)
                        VALUES (:dataset_id, :logical_id, :logical_name, 'single_file',
                        :reason, CAST(:extent AS jsonb), :box, CAST(:provenance AS jsonb))"""),
                {"dataset_id": dataset_id, "logical_id": logical_id,
                 "logical_name": arguments.logical_building,
                 "reason": "Every city object in the source file belongs to one building.",
                 "extent": extent_json(dataset_extent, crs), "box": dataset_box,
                 "provenance": json.dumps({"sourceFilename": path.name,
                                           "generatorVersion": GENERATOR_VERSION})},
            )
            connection.execute(
                text("""INSERT INTO app.logical_building_member (dataset_id, logical_id,
                        cityobject_id, member_order)
                        VALUES (:dataset_id, :logical_id, :cityobject_id, :member_order)"""),
                [{"dataset_id": dataset_id, "logical_id": logical_id,
                  "cityobject_id": item["cityobject_id"], "member_order": order}
                 for order, item in enumerate(objects)],
            )

    print(json.dumps({
        "datasetId": str(dataset_id),
        "objectCount": len(objects),
        "buildingCount": building_count,
        "profileCount": len(profiles),
        "classCounts": dict(classes),
        "lodCounts": dict(lods),
        "sourceCrs": crs,
        "duplicateGmlIds": duplicate_gml_ids,
    }, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
