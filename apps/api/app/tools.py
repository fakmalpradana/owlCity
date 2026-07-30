"""Read-only semantic tools the Copilot is allowed to execute.

The model never sees SQL, credentials, or raw CityGML. It may only name one of
the tools below with JSON arguments; every query runs on the reader role and
every result is row-limited here, not by the model.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import Connection

MAX_ROWS = 25
DESCRIPTIONS = {
    "get_dataset_summary": (
        "Ambil ringkasan sebuah dataset CityGML: jumlah objek, jumlah bangunan, "
        "sebaran level of detail (LOD), sebaran kelas objek, CRS sumber, dan extent."
    ),
    "search_buildings": (
        "Cari objek kota di dalam dataset berdasarkan potongan nama atau kelas objek. "
        f"Maksimal {MAX_ROWS} baris dikembalikan."
    ),
    "get_building_details": (
        "Ambil detail satu objek kota berdasarkan gml_id, termasuk atribut generik "
        "CityGML dan extent objek tersebut."
    ),
    "select_buildings_by_height": (
        "Pilih bangunan berdasarkan tinggi dalam meter, kembalikan daftar id bangunannya, "
        "dan sorot bangunan itu di viewer 3D. Pemetaan argumen yang benar: "
        "'di atas 50 meter', 'lebih dari 50 m', 'lebih tinggi dari 50 m', atau "
        "'minimal 50 m' -> {minHeightM: 50}. "
        "'di bawah 10 meter', 'kurang dari 10 m', 'lebih rendah dari 10 m', atau "
        "'maksimal 10 m' -> {maxHeightM: 10}. "
        "'antara 10 dan 20 meter' -> {minHeightM: 10, maxHeightM: 20}."
    ),
}
SCHEMAS: dict[str, dict[str, Any]] = {
    "get_dataset_summary": {
        "type": "object",
        "properties": {"datasetId": {"type": "string", "description": "UUID dataset"}},
        "required": ["datasetId"],
        "additionalProperties": False,
    },
    "search_buildings": {
        "type": "object",
        "properties": {
            "datasetId": {"type": "string", "description": "UUID dataset"},
            "nameContains": {"type": "string", "description": "potongan nama objek"},
            "objectClass": {"type": "string",
                            "description": "misal Building atau GenericCityObject"},
        },
        "required": ["datasetId"],
        "additionalProperties": False,
    },
    "get_building_details": {
        "type": "object",
        "properties": {
            "datasetId": {"type": "string", "description": "UUID dataset"},
            "gmlId": {"type": "string", "description": "gml:id objek kota"},
        },
        "required": ["datasetId", "gmlId"],
        "additionalProperties": False,
    },
    "select_buildings_by_height": {
        "type": "object",
        "properties": {
            "datasetId": {"type": "string", "description": "UUID dataset"},
            "minHeightM": {
                "type": "number",
                "description": "Batas BAWAH tinggi dalam meter. Untuk 'di atas X meter', "
                               "'lebih dari X', 'lebih tinggi dari X', atau 'minimal X', "
                               "isi X di sini. JANGAN pakai maxHeightM untuk kasus ini.",
            },
            "maxHeightM": {
                "type": "number",
                "description": "Batas ATAS tinggi dalam meter. Untuk 'di bawah X meter', "
                               "'kurang dari X', 'lebih rendah dari X', atau 'maksimal X', "
                               "isi X di sini. JANGAN pakai minHeightM untuk kasus ini.",
            },
        },
        "required": ["datasetId"],
        "additionalProperties": False,
    },
}
HEIGHT_GENERATOR = "owlcity-height-deriver/0.1.0"


class ToolError(Exception):
    """A tool call that cannot be answered; the message is shown to the model."""


def specifications() -> list[dict[str, Any]]:
    """Tool declarations in the shape both Ollama and Gemini accept."""
    return [
        {"name": name, "description": DESCRIPTIONS[name], "parameters": SCHEMAS[name]}
        for name in SCHEMAS
    ]


def dataset_uuid(arguments: dict[str, Any]) -> UUID:
    raw = arguments.get("datasetId")
    try:
        return UUID(str(raw))
    except (TypeError, ValueError):
        raise ToolError(f"datasetId '{raw}' bukan UUID yang valid") from None


def list_datasets(connection: Connection) -> list[dict[str, Any]]:
    rows = connection.execute(
        text("""SELECT dataset_id, display_name, source_filename, source_format,
                source_version, source_crs, object_count, building_count, lod_summary, status
                FROM app.dataset WHERE archived_at IS NULL ORDER BY created_at""")
    ).mappings()
    return [
        {
            "datasetId": str(row["dataset_id"]),
            "displayName": row["display_name"],
            "sourceFilename": row["source_filename"],
            "sourceFormat": row["source_format"],
            "sourceVersion": row["source_version"],
            "sourceCrs": row["source_crs"],
            "objectCount": row["object_count"],
            "buildingCount": row["building_count"],
            "lodSummary": row["lod_summary"],
            "status": row["status"],
        }
        for row in rows
    ]


def get_dataset_summary(connection: Connection, arguments: dict[str, Any]) -> dict[str, Any]:
    dataset_id = dataset_uuid(arguments)
    row = connection.execute(
        text("""SELECT d.display_name, d.source_filename, d.source_format, d.source_version,
                d.source_crs, d.storage_crs, d.status, d.revision, d.source_extent,
                s.object_count, s.building_count, s.lod_counts, s.class_counts, s.findings
                FROM app.dataset AS d
                JOIN app.dataset_statistics AS s
                  ON s.dataset_id = d.dataset_id AND s.dataset_revision = d.revision
                WHERE d.dataset_id = :dataset_id"""),
        {"dataset_id": dataset_id},
    ).mappings().first()
    if row is None:
        raise ToolError(f"Dataset {dataset_id} tidak ditemukan")
    logical = connection.execute(
        text("""SELECT logical_name, logical_id FROM app.logical_building
                WHERE dataset_id = :dataset_id ORDER BY logical_name"""),
        {"dataset_id": dataset_id},
    ).mappings()
    return {
        "datasetId": str(dataset_id),
        "displayName": row["display_name"],
        "sourceFilename": row["source_filename"],
        "sourceFormat": row["source_format"],
        "sourceVersion": row["source_version"],
        "sourceCrs": row["source_crs"],
        "storageCrs": row["storage_crs"],
        "status": row["status"],
        "revision": row["revision"],
        "objectCount": row["object_count"],
        "buildingCount": row["building_count"],
        "lodCounts": row["lod_counts"],
        "classCounts": row["class_counts"],
        "sourceExtent": row["source_extent"],
        "findings": row["findings"],
        "logicalBuildings": [
            {"logicalId": item["logical_id"], "logicalName": item["logical_name"]}
            for item in logical
        ],
    }


def search_buildings(connection: Connection, arguments: dict[str, Any]) -> dict[str, Any]:
    dataset_id = dataset_uuid(arguments)
    name_contains = str(arguments.get("nameContains") or "").strip()
    object_class = str(arguments.get("objectClass") or "").strip()
    rows = connection.execute(
        text("""SELECT cityobject_id, gml_id, object_class, lod, display_name, has_geometry
                FROM app.dataset_cityobject
                WHERE dataset_id = :dataset_id
                  AND (:name = '' OR display_name ILIKE '%%' || :name || '%%')
                  AND (:object_class = '' OR object_class = :object_class)
                ORDER BY cityobject_id
                LIMIT :limit"""),
        {"dataset_id": dataset_id, "name": name_contains,
         "object_class": object_class, "limit": MAX_ROWS},
    ).mappings()
    matches = [
        {
            "cityobjectId": row["cityobject_id"],
            "gmlId": row["gml_id"],
            "objectClass": row["object_class"],
            "lod": row["lod"],
            "displayName": row["display_name"],
            "hasGeometry": row["has_geometry"],
        }
        for row in rows
    ]
    total = connection.execute(
        text("""SELECT count(*) FROM app.dataset_cityobject
                WHERE dataset_id = :dataset_id
                  AND (:name = '' OR display_name ILIKE '%%' || :name || '%%')
                  AND (:object_class = '' OR object_class = :object_class)"""),
        {"dataset_id": dataset_id, "name": name_contains, "object_class": object_class},
    ).scalar_one()
    return {
        "datasetId": str(dataset_id),
        "query": {"nameContains": name_contains or None, "objectClass": object_class or None},
        "matchCount": total,
        "returnedCount": len(matches),
        "rowLimit": MAX_ROWS,
        "matches": matches,
    }


def get_building_details(connection: Connection, arguments: dict[str, Any]) -> dict[str, Any]:
    dataset_id = dataset_uuid(arguments)
    gml_id = str(arguments.get("gmlId") or "").strip()
    if not gml_id:
        raise ToolError("gmlId wajib diisi")
    row = connection.execute(
        text("""SELECT o.cityobject_id, o.gml_id, o.object_class, o.lod, o.display_name,
                o.has_geometry, o.source_extent, p.profile, p.provenance
                FROM app.dataset_cityobject AS o
                LEFT JOIN app.building_profile AS p
                  ON p.dataset_id = o.dataset_id AND p.object_id = o.gml_id
                     AND p.dataset_revision = o.dataset_revision
                WHERE o.dataset_id = :dataset_id AND o.gml_id = :gml_id"""),
        {"dataset_id": dataset_id, "gml_id": gml_id},
    ).mappings().first()
    if row is None:
        raise ToolError(f"Objek '{gml_id}' tidak ada di dataset {dataset_id}")
    profile = row["profile"] or {}
    return {
        "datasetId": str(dataset_id),
        "cityobjectId": row["cityobject_id"],
        "gmlId": row["gml_id"],
        "objectClass": row["object_class"],
        "lod": row["lod"],
        "displayName": row["display_name"],
        "hasGeometry": row["has_geometry"],
        "sourceExtent": row["source_extent"],
        "attributes": profile.get("attributes", {}),
        "provenance": row["provenance"] or {"source": "dataset_cityobject"},
    }


def optional_number(arguments: dict[str, Any], key: str) -> float | None:
    raw = arguments.get(key)
    if raw is None or raw == "":
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        raise ToolError(f"{key} harus berupa angka dalam meter, bukan '{raw}'") from None


def select_buildings_by_height(connection: Connection, arguments: dict[str, Any]) -> dict[str, Any]:
    """Select derived logical buildings by height so the viewer can highlight them."""
    dataset_id = dataset_uuid(arguments)
    minimum = optional_number(arguments, "minHeightM")
    maximum = optional_number(arguments, "maxHeightM")
    if minimum is None and maximum is None:
        raise ToolError("Sebutkan minHeightM atau maxHeightM dalam meter")
    if minimum is not None and maximum is not None and minimum > maximum:
        raise ToolError("minHeightM tidak boleh lebih besar dari maxHeightM")
    query = text("""SELECT object_id, profile->>'logicalName' AS logical_name,
                    (profile->>'heightM')::double precision AS height_m
                    FROM app.building_profile
                    WHERE dataset_id = :dataset_id
                      AND generator_version = :generator
                      AND (CAST(:minimum AS double precision) IS NULL
                           OR (profile->>'heightM')::double precision >= :minimum)
                      AND (CAST(:maximum AS double precision) IS NULL
                           OR (profile->>'heightM')::double precision <= :maximum)
                    ORDER BY height_m DESC""")
    parameters = {"dataset_id": dataset_id, "generator": HEIGHT_GENERATOR,
                  "minimum": minimum, "maximum": maximum}
    rows = connection.execute(query, parameters).mappings().all()
    if not rows:
        available = connection.execute(
            text("""SELECT count(*) FROM app.building_profile
                    WHERE dataset_id = :dataset_id AND generator_version = :generator"""),
            {"dataset_id": dataset_id, "generator": HEIGHT_GENERATOR},
        ).scalar_one()
        if available == 0:
            raise ToolError(
                f"Dataset {dataset_id} belum punya tinggi bangunan turunan; "
                "jalankan scripts/derive_building_heights.py lebih dulu"
            )
    selected = [
        {"buildingId": row["object_id"], "logicalName": row["logical_name"],
         "heightM": round(row["height_m"], 2)}
        for row in rows
    ]
    return {
        "datasetId": str(dataset_id),
        "filter": {"minHeightM": minimum, "maxHeightM": maximum},
        "matchCount": len(selected),
        "returnedCount": min(len(selected), MAX_ROWS),
        "rowLimit": MAX_ROWS,
        # Every match is highlighted in the viewer; only the first rows are listed.
        "highlightedBuildingIds": [item["buildingId"] for item in selected],
        "buildings": selected[:MAX_ROWS],
        "heightSource": "max(z RoofSurface) - min(z GroundSurface) dari CityGML sumber",
    }


def building_footprints(connection: Connection, dataset_id: UUID) -> dict[str, Any]:
    """Footprints and heights for the 3D viewer, centred on the dataset origin."""
    rows = connection.execute(
        text("""SELECT object_id, profile FROM app.building_profile
                WHERE dataset_id = :dataset_id AND generator_version = :generator
                ORDER BY object_id"""),
        {"dataset_id": dataset_id, "generator": HEIGHT_GENERATOR},
    ).mappings().all()
    buildings = []
    xs: list[float] = []
    ys: list[float] = []
    for row in rows:
        profile = row["profile"]
        ring = profile.get("footprintRing") or []
        if len(ring) < 3:
            continue
        xs.extend(point[0] for point in ring)
        ys.extend(point[1] for point in ring)
        buildings.append({
            "buildingId": row["object_id"],
            "logicalName": profile.get("logicalName"),
            "heightM": profile.get("heightM"),
            "ring": ring,
        })
    if not buildings:
        return {"datasetId": str(dataset_id), "crs": None, "origin": None, "buildings": []}
    origin = [(min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2]
    for building in buildings:
        # Centimetre precision is plenty for the viewer and keeps the payload small.
        building["ring"] = [[round(point[0] - origin[0], 2), round(point[1] - origin[1], 2)]
                            for point in building["ring"]]
    return {
        "datasetId": str(dataset_id),
        "crs": rows[0]["profile"].get("footprintCrs"),
        "origin": origin,
        "extentM": [max(xs) - min(xs), max(ys) - min(ys)],
        "buildings": buildings,
    }


HANDLERS = {
    "get_dataset_summary": get_dataset_summary,
    "search_buildings": search_buildings,
    "get_building_details": get_building_details,
    "select_buildings_by_height": select_buildings_by_height,
}


def execute(connection: Connection, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    handler = HANDLERS.get(name)
    if handler is None:
        raise ToolError(f"Tool '{name}' tidak tersedia")
    if not isinstance(arguments, dict):
        raise ToolError(f"Argumen untuk '{name}' harus objek JSON")
    unknown = set(arguments) - set(SCHEMAS[name]["properties"])
    if unknown:
        raise ToolError(f"Argumen tidak dikenal untuk '{name}': {sorted(unknown)}")
    return handler(connection, arguments)
