"""Read-only semantic tools the Copilot is allowed to execute.

The model never sees SQL, credentials, or raw CityGML. It may only name one of
the tools below with JSON arguments; every query runs on the reader role and
every result is row-limited here, not by the model.
"""

from __future__ import annotations

from functools import lru_cache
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
        "Cari objek kota berdasarkan potongan nama, kelas objek, dan/atau nilai atribut, "
        "lalu sorot hasilnya di viewer 3D. Gunakan tool ini untuk pertanyaan tentang "
        "atribut, misalnya 'kos yang berstatus sewa dan dibangun setelah 2020' -> "
        "{attributeFilters: [{name: 'peruntukan', value: 'kos'}, "
        "{name: 'statusKepemilikan', value: 'sewa'}], "
        "numericAttributeName: 'tahunDibuat', minValue: 2021}. "
        "Nama atribut TIDAK boleh ditebak: panggil get_dataset_summary lebih dulu dan "
        "pakai persis nama serta nilai yang ada di attributeVocabulary. "
        f"Semua yang cocok ikut tersorot; hanya {MAX_ROWS} baris pertama yang dirinci, "
        "dan matchCount adalah jumlah yang sebenarnya."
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
        "'antara 10 dan 20 meter' -> {minHeightM: 10, maxHeightM: 20}. "
        "Untuk superlatif, JANGAN karang angka ambang: "
        "'bangunan tertinggi', 'yang paling tinggi' -> {extreme: 'tallest'}. "
        "'bangunan terpendek', 'yang paling rendah' -> {extreme: 'shortest'}. "
        "'5 bangunan tertinggi' -> {extreme: 'tallest', count: 5}."
    ),
    "select_buildings_near": (
        "Pilih bangunan yang berada dalam radius tertentu dari satu bangunan acuan, "
        "urut dari yang terdekat, dan sorot hasilnya di viewer 3D. Pakai ini untuk "
        "'bangunan di dekat X', 'apa saja dalam radius 50 meter dari X', atau "
        "'tetangga bangunan X'. ofBuildingId diisi buildingId dari hasil tool "
        "sebelumnya; kalau pengguna hanya menyebut nama, cari dulu dengan "
        "search_buildings atau select_buildings_by_height. Jarak diukur dalam meter "
        "antar bounding box footprint, bukan antar titik pusat."
    ),
    "get_building_statistics": (
        "Ambil statistik agregat bangunan pada satu dataset: jumlah, tinggi "
        "(minimum, maksimum, rata-rata, median), dan luas footprint (total, "
        "rata-rata, maksimum) dalam meter persegi. Pakai ini untuk 'berapa "
        "rata-rata tinggi bangunan', 'total luas footprint', atau 'sebaran tinggi'. "
        "Tinggi dan luas SELALU ikut tanpa argumen tambahan: untuk 'rata-rata tinggi "
        "bangunan' atau 'total luas footprint', panggil tanpa attributeName. "
        "attributeName HANYA untuk atribut generik CityGML dari attributeVocabulary, "
        "misalnya 'berapa rata-rata tahun dibangun' -> {attributeName: 'tahunDibuat'}. "
        "JANGAN mengisi attributeName dengan 'tinggi', 'height', 'luas', atau nama "
        "yang tidak ada di attributeVocabulary. "
        "JANGAN menghitung sendiri dari daftar bangunan; pakai tool ini."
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
            "nameContains": {
                "type": "string",
                "description": "Potongan nama objek (gml:name), yang biasanya berupa kode "
                               "seperti 'RM_BO_FT_00_A_430839_9141191' atau 'Tangga'. "
                               "JANGAN isi dengan kata sifat/jenis seperti 'kos' atau 'ruko' "
                               "— itu nilai atribut, taruh di attributeFilters. Mengisi "
                               "keduanya mempersempit hasil menjadi kosong.",
            },
            "objectClass": {"type": "string",
                            "description": "misal Building atau GenericCityObject"},
            "attributeFilters": {
                "type": "array",
                "description": "Syarat atribut teks yang HARUS terpenuhi semuanya. Nama dan "
                               "nilai wajib persis seperti attributeVocabulary dari "
                               "get_dataset_summary, jangan ditebak. Contoh untuk 'kos yang "
                               "disewakan': [{name: 'peruntukan', value: 'kos'}, "
                               "{name: 'statusKepemilikan', value: 'sewa'}].",
                "items": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string", "description": "nama atribut"},
                        "value": {"type": "string", "description": "nilai yang dicari"},
                    },
                    "required": ["name", "value"],
                    "additionalProperties": False,
                },
            },
            "numericAttributeName": {
                "type": "string",
                "description": "Nama atribut angka yang dibatasi minValue/maxValue. "
                               "Contoh: tahunDibuat.",
            },
            "minValue": {
                "type": "number",
                "description": "Batas BAWAH numericAttributeName. 'setelah 2020' berarti "
                               "minValue 2021; 'mulai 2020' berarti minValue 2020.",
            },
            "maxValue": {
                "type": "number",
                "description": "Batas ATAS numericAttributeName. 'sebelum 2020' berarti "
                               "maxValue 2019.",
            },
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
            "extreme": {
                "type": "string",
                "enum": ["tallest", "shortest"],
                "description": "Untuk pertanyaan superlatif tanpa angka: 'tertinggi' -> "
                               "'tallest', 'terpendek' -> 'shortest'. Pakai ini alih-alih "
                               "menebak minHeightM atau maxHeightM.",
            },
            "count": {
                "type": "integer",
                "description": "Berapa bangunan teratas yang diambil untuk 'extreme'. "
                               "Default 1, jadi 'bangunan tertinggi' mengembalikan satu.",
            },
        },
        "required": ["datasetId"],
        "additionalProperties": False,
    },
    "select_buildings_near": {
        "type": "object",
        "properties": {
            "datasetId": {"type": "string", "description": "UUID dataset"},
            "ofBuildingId": {
                "type": "string",
                "description": "buildingId bangunan acuan, persis seperti yang dikembalikan "
                               "tool lain (boleh dengan atau tanpa awalan 'logical:').",
            },
            "radiusM": {
                "type": "number",
                "description": "Jarak maksimum dalam meter dari bangunan acuan. "
                               "'dalam radius 50 meter' -> 50.",
            },
        },
        "required": ["datasetId", "ofBuildingId", "radiusM"],
        "additionalProperties": False,
    },
    "get_building_statistics": {
        "type": "object",
        "properties": {
            "datasetId": {"type": "string", "description": "UUID dataset"},
            "attributeName": {
                "type": "string",
                "description": "Opsional. Nama atribut numerik CityGML yang ingin "
                               "diringkas, persis seperti di attributeVocabulary.",
            },
        },
        "required": ["datasetId"],
        "additionalProperties": False,
    },
}
# Two writers, two row families in app.building_profile: the indexer owns the
# attribute rows, the deriver owns the height rows. Both lists keep the
# retired lxml pipeline's versions so datasets loaded by it stay readable.
HEIGHT_GENERATORS = ["owlcity-citydb-derive/0.2.0", "owlcity-height-deriver/0.1.0"]
LOADER_GENERATORS = ["owlcity-citydb-indexer/0.2.0", "owlcity-citygml-loader/0.1.0"]
# Above this, listing every value costs more than it tells the model.
EXTREMES = {"tallest", "shortest"}
# A radius wider than this is a whole-dataset query wearing a disguise.
MAX_RADIUS_M = 5000.0
# Height and area are always in the aggregate result, so naming one of them as
# "the attribute" is redundant rather than wrong. Small models say "tinggi"
# because the question does; refusing that costs the user an answer we already
# computed, so the argument is dropped and the drop is reported.
REDUNDANT_ATTRIBUTES = {
    "tinggi", "tinggibangunan", "ketinggian", "height", "heightm", "buildingheight",
    "luas", "luasbangunan", "luasfootprint", "area", "footprint", "footprintarea",
    "footprintaream2",
}
# Above this, listing every value costs more than it tells the model.
MAX_VOCABULARY_VALUES = 12
NUMERIC_TEXT = r"^-?[0-9]+(\.[0-9]+)?$"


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


def require_dataset(connection: Connection, dataset_id: UUID) -> None:
    """Fail loudly when the dataset does not exist.

    A well-formed UUID for a dataset that is not there used to come back as an
    empty result, which reads exactly like a real "none matched". Models mistype
    the 36 character id, so that silence turns into a confident wrong answer.
    """
    exists = connection.execute(
        text("""SELECT 1 FROM app.dataset
                WHERE dataset_id = :dataset_id AND archived_at IS NULL"""),
        {"dataset_id": dataset_id},
    ).first()
    if exists is None:
        raise ToolError(f"Dataset {dataset_id} tidak ditemukan")


def list_datasets(connection: Connection) -> list[dict[str, Any]]:
    rows = connection.execute(
        text("""SELECT d.dataset_id, d.display_name, d.source_filename, d.source_format,
                d.source_version, d.source_crs, d.storage_crs, d.object_count, d.building_count,
                d.lod_summary, d.status, d.geometry_source,
                EXISTS (SELECT 1 FROM app.visual_cache v
                         WHERE v.dataset_id = d.dataset_id AND v.status = 'ready') AS tiles_ready
                FROM app.dataset d WHERE d.archived_at IS NULL ORDER BY d.created_at""")
    ).mappings()
    return [
        {
            "datasetId": str(row["dataset_id"]),
            "geometrySource": row["geometry_source"],
            "storageCrs": row["storage_crs"],
            # The viewer branches on this: real 3D Tiles when they exist,
            # extruded footprints when they do not.
            "tilesReady": row["tiles_ready"],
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
    logical_total = connection.execute(
        text("SELECT count(*) FROM app.logical_building WHERE dataset_id = :dataset_id"),
        {"dataset_id": dataset_id},
    ).scalar_one()
    # Listing every logical building made this result ~19k tokens for a 732
    # building dataset, several times the local models' context window. A summary
    # is a summary: the count is the fact, the names are a sample.
    logical = connection.execute(
        text("""SELECT logical_name, logical_id FROM app.logical_building
                WHERE dataset_id = :dataset_id ORDER BY logical_name LIMIT :limit"""),
        {"dataset_id": dataset_id, "limit": MAX_ROWS},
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
        "logicalBuildingCount": logical_total,
        "logicalBuildingsShown": min(logical_total, MAX_ROWS),
        "logicalBuildings": [
            {"logicalId": item["logical_id"], "logicalName": item["logical_name"]}
            for item in logical
        ],
        "attributeVocabulary": attribute_vocabulary(connection, dataset_id),
    }


def attribute_vocabulary(connection: Connection, dataset_id: UUID) -> list[dict[str, Any]]:
    """The attribute names and values this dataset really has.

    Without this the model guesses field names, and a guess that looks plausible
    is indistinguishable from a fact in the answer it writes.
    """
    rows = connection.execute(
        text("""SELECT key AS name,
                       count(*) AS present,
                       count(DISTINCT value) AS distinct_values,
                       min(value) FILTER (WHERE value ~ :numeric) AS lowest,
                       max(value) FILTER (WHERE value ~ :numeric) AS highest,
                       count(*) FILTER (WHERE value ~ :numeric) AS numeric_values,
                       -- Spaces matter: "[1::sample]" would parse as a cast.
                       (array_agg(DISTINCT value ORDER BY value))[1 : :sample] AS sample
                FROM app.building_profile,
                     LATERAL jsonb_each_text(profile -> 'attributes')
                WHERE dataset_id = :dataset_id AND generator_version = ANY(:generators)
                GROUP BY key ORDER BY key"""),
        {"dataset_id": dataset_id, "generators": LOADER_GENERATORS,
         "numeric": NUMERIC_TEXT, "sample": MAX_VOCABULARY_VALUES},
    ).mappings()
    vocabulary = []
    for row in rows:
        numeric = row["numeric_values"] == row["present"] and row["present"] > 0
        entry: dict[str, Any] = {
            "name": row["name"],
            "kind": "number" if numeric else "text",
            "objectsWithValue": row["present"],
            "distinctValues": row["distinct_values"],
        }
        if numeric:
            # Text ordering is wrong for numbers, so compare the parsed values.
            entry["min"] = min(float(row["lowest"]), float(row["highest"]))
            entry["max"] = max(float(row["lowest"]), float(row["highest"]))
        elif row["distinct_values"] <= MAX_VOCABULARY_VALUES:
            entry["values"] = list(row["sample"] or [])
        vocabulary.append(entry)
    return vocabulary


def attribute_filters(arguments: dict[str, Any]) -> list[tuple[str, str]]:
    """Validate `attributeFilters` into (name, value) pairs, ANDed together."""
    raw = arguments.get("attributeFilters") or []
    if not isinstance(raw, list):
        raise ToolError("attributeFilters harus berupa daftar {name, value}")
    pairs = []
    for item in raw:
        if not isinstance(item, dict):
            raise ToolError("Setiap attributeFilters harus objek {name, value}")
        unknown = set(item) - {"name", "value"}
        if unknown:
            raise ToolError(f"Kunci tidak dikenal di attributeFilters: {sorted(unknown)}")
        name = str(item.get("name") or "").strip()
        value = str(item.get("value") or "").strip()
        if not name or not value:
            raise ToolError("attributeFilters butuh 'name' dan 'value' yang terisi")
        pairs.append((name, value))
    return pairs


def attribute_conditions(arguments: dict[str, Any]) -> tuple[str, dict[str, Any], dict[str, Any]]:
    """SQL for the attribute filters, plus the echo of what was actually applied."""
    pairs = attribute_filters(arguments)
    numeric_name = str(arguments.get("numericAttributeName") or "").strip()
    minimum = optional_number(arguments, "minValue")
    maximum = optional_number(arguments, "maxValue")
    if (minimum is not None or maximum is not None) and not numeric_name:
        # Small models put the numeric attribute in attributeFilters and then set
        # minValue. Say the correction outright; the error goes back to the model.
        raise ToolError(
            "minValue/maxValue perlu numericAttributeName. Atribut angka tidak boleh "
            "ditaruh di attributeFilters; pindahkan namanya ke numericAttributeName, "
            "misalnya numericAttributeName='tahunDibuat' dengan minValue=2021."
        )
    if minimum is not None and maximum is not None and minimum > maximum:
        raise ToolError("minValue tidak boleh lebih besar dari maxValue")

    clauses = []
    parameters: dict[str, Any] = {"numeric": NUMERIC_TEXT}
    for index, (name, value) in enumerate(pairs):
        clauses.append(
            f"p.profile -> 'attributes' ->> :attribute_name_{index}"
            f" ILIKE '%%' || :attribute_value_{index} || '%%'"
        )
        parameters |= {f"attribute_name_{index}": name, f"attribute_value_{index}": value}
    if numeric_name:
        # Guard the cast: one non-numeric value would otherwise fail the query.
        clauses.append("(p.profile -> 'attributes' ->> :numeric_name) ~ :numeric")
        parameters["numeric_name"] = numeric_name
        if minimum is not None:
            clauses.append(
                "(p.profile -> 'attributes' ->> :numeric_name)::numeric >= :minimum"
            )
            parameters["minimum"] = minimum
        if maximum is not None:
            clauses.append(
                "(p.profile -> 'attributes' ->> :numeric_name)::numeric <= :maximum"
            )
            parameters["maximum"] = maximum
    applied = {
        "attributeFilters": [{"name": name, "value": value} for name, value in pairs] or None,
        "numericAttributeName": numeric_name or None,
        "minValue": minimum, "maxValue": maximum,
    }
    return ("".join(f" AND {clause}" for clause in clauses), parameters, applied)


def search_buildings(connection: Connection, arguments: dict[str, Any]) -> dict[str, Any]:
    dataset_id = dataset_uuid(arguments)
    name_contains = str(arguments.get("nameContains") or "").strip()
    object_class = str(arguments.get("objectClass") or "").strip()
    attribute_sql, attribute_parameters, applied = attribute_conditions(arguments)
    require_dataset(connection, dataset_id)
    # Every match is selected in the viewer; only the first rows are listed, the
    # same contract select_buildings_by_height already uses.
    # The viewer key is the logical building where one exists, and the derived
    # building itself where it does not. Only split sources like AS 18 A get
    # logical_building rows — pogung-batch2 ships one whole feature per building,
    # so it has 755 derived heights and zero logical buildings. Highlighting off
    # logical_id alone meant every search on such a dataset selected nothing,
    # while select_buildings_by_height, which keys off building_profile, worked.
    # Both id spaces are the same name that citydb.geoms4tiles stamps as
    # building_key, so either one lands on the right surfaces.
    query = text(f"""SELECT o.cityobject_id, o.gml_id, o.object_class, o.lod,
                            o.display_name, o.has_geometry,
                            COALESCE(m.logical_id, h.object_id) AS building_id,
                            p.profile -> 'attributes' AS attributes
                     FROM app.dataset_cityobject AS o
                     LEFT JOIN app.building_profile AS p
                       ON p.dataset_id = o.dataset_id AND p.object_id = o.gml_id
                      AND p.generator_version = ANY(:loaders)
                     LEFT JOIN app.logical_building_member AS m
                       ON m.dataset_id = o.dataset_id AND m.cityobject_id = o.cityobject_id
                     -- On display_name, not gml_id. Three id spaces meet here:
                     -- the indexer keys its profiles by gml:id, while the height
                     -- deriver and citydb.geoms4tiles both key by the feature
                     -- name. dataset_cityobject carries the name as display_name,
                     -- so it is the only column that bridges them. Joining on
                     -- gml_id matches exactly nothing.
                     LEFT JOIN app.building_profile AS h
                       ON h.dataset_id = o.dataset_id AND h.object_id = o.display_name
                      AND h.generator_version = ANY(:height_generators)
                     WHERE o.dataset_id = :dataset_id
                       AND (:name = '' OR o.display_name ILIKE '%%' || :name || '%%')
                       AND (:object_class = '' OR o.object_class = :object_class)
                       {attribute_sql}
                     ORDER BY o.cityobject_id""")
    rows = connection.execute(
        query,
        {"dataset_id": dataset_id, "name": name_contains, "object_class": object_class,
         "loaders": LOADER_GENERATORS,
         "height_generators": HEIGHT_GENERATORS} | attribute_parameters,
    ).mappings().all()
    matches = [
        {
            "cityobjectId": row["cityobject_id"],
            "gmlId": row["gml_id"],
            "objectClass": row["object_class"],
            "lod": row["lod"],
            "displayName": row["display_name"],
            "hasGeometry": row["has_geometry"],
            "buildingId": row["building_id"],
            "attributes": row["attributes"],
        }
        for row in rows
    ]
    highlighted = list(dict.fromkeys(
        row["building_id"] for row in rows if row["building_id"] is not None
    ))
    result = {
        "datasetId": str(dataset_id),
        "query": {"nameContains": name_contains or None,
                  "objectClass": object_class or None} | applied,
        "matchCount": len(matches),
        "returnedCount": min(len(matches), MAX_ROWS),
        "rowLimit": MAX_ROWS,
        "highlightedBuildingIds": highlighted,
        "matches": matches[:MAX_ROWS],
    }
    # Count the objects that genuinely have nowhere to be drawn, not the gap
    # between matches and highlights: on a split source three features collapse
    # into one building on purpose, and reporting that as "not shown" told the
    # user something was missing when nothing was.
    undrawable = sum(1 for row in rows if row["building_id"] is None)
    if undrawable:
        result["selectionNote"] = (
            f"{undrawable} objek cocok tetapi belum punya tinggi bangunan turunan, "
            "jadi tidak ikut tersorot di viewer."
        )
    return result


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
    # "Bangunan tertinggi" is a rank, not a range. Without a way to say so the
    # model has to invent a threshold, and an invented threshold either selects
    # the whole city or nothing at all.
    extreme = arguments.get("extreme")
    if extreme is not None and extreme not in EXTREMES:
        raise ToolError(f"extreme harus salah satu dari {sorted(EXTREMES)}, bukan '{extreme}'")
    count = arguments.get("count")
    if count is None:
        count = 1
    elif not isinstance(count, int) or isinstance(count, bool) or count < 1:
        raise ToolError(f"count harus bilangan bulat minimal 1, bukan '{count}'")
    count = min(count, MAX_ROWS)
    if minimum is None and maximum is None and extreme is None:
        raise ToolError("Sebutkan minHeightM atau maxHeightM dalam meter, "
                        "atau extreme untuk pertanyaan 'tertinggi'/'terpendek'")
    if minimum is not None and maximum is not None and minimum > maximum:
        raise ToolError("minHeightM tidak boleh lebih besar dari maxHeightM")
    # Arguments first: they need no database, and telling the model its argument
    # is wrong is more useful than telling it the dataset is missing.
    require_dataset(connection, dataset_id)
    # Both come from a validated enum and a bound parameter, never from free text.
    direction = "ASC" if extreme == "shortest" else "DESC"
    limit = "LIMIT :limit" if extreme is not None else ""
    query = text(f"""SELECT object_id, profile->>'logicalName' AS logical_name,
                    (profile->>'heightM')::double precision AS height_m
                    FROM app.building_profile
                    WHERE dataset_id = :dataset_id
                      AND generator_version = ANY(:generators)
                      AND (CAST(:minimum AS double precision) IS NULL
                           OR (profile->>'heightM')::double precision >= :minimum)
                      AND (CAST(:maximum AS double precision) IS NULL
                           OR (profile->>'heightM')::double precision <= :maximum)
                    ORDER BY height_m {direction}
                    {limit}""")
    parameters = {"dataset_id": dataset_id, "generators": HEIGHT_GENERATORS,
                  "minimum": minimum, "maximum": maximum}
    if extreme is not None:
        parameters["limit"] = count
    rows = connection.execute(query, parameters).mappings().all()
    if not rows:
        available = connection.execute(
            text("""SELECT count(*) FROM app.building_profile
                    WHERE dataset_id = :dataset_id AND generator_version = ANY(:generators)"""),
            {"dataset_id": dataset_id, "generators": HEIGHT_GENERATORS},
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
        "filter": {"minHeightM": minimum, "maxHeightM": maximum,
                   "extreme": extreme, "count": count if extreme else None},
        "matchCount": len(selected),
        "returnedCount": min(len(selected), MAX_ROWS),
        "rowLimit": MAX_ROWS,
        # Every match is highlighted in the viewer; only the first rows are listed.
        "highlightedBuildingIds": [item["buildingId"] for item in selected],
        "buildings": selected[:MAX_ROWS],
        "heightSource": "max(z RoofSurface) - min(z GroundSurface) dari citydb.geometry_data",
    }


@lru_cache(maxsize=32)
def _transformer_to_wgs84(crs: str):
    """One transformer per dataset CRS. Building them is the expensive part."""
    from pyproj import Transformer  # noqa: PLC0415 - keeps import cost off startup

    return Transformer.from_crs(crs, "EPSG:4326", always_xy=True)


def to_wgs84(point: list[float], crs: str | None) -> list[float] | None:
    """[easting, northing] -> [lon, lat], or None when the CRS is unusable.

    Returning None rather than guessing: a viewer that cannot place a dataset
    should say so, not draw it in the Gulf of Guinea.
    """
    if not crs or point is None:
        return None
    if crs.upper() in {"EPSG:4326", "CRS84", "OGC:CRS84"}:
        return [round(point[0], 8), round(point[1], 8)]
    try:
        longitude, latitude = _transformer_to_wgs84(crs).transform(point[0], point[1])
    except Exception:  # noqa: BLE001 - an unknown CRS must not break the response
        return None
    if not (-180 <= longitude <= 180 and -90 <= latitude <= 90):
        return None
    return [round(longitude, 8), round(latitude, 8)]


def building_footprints(connection: Connection, dataset_id: UUID) -> dict[str, Any]:
    """Footprints and heights for the 3D viewer, centred on the dataset origin."""
    rows = connection.execute(
        text("""SELECT object_id, profile FROM app.building_profile
                WHERE dataset_id = :dataset_id AND generator_version = ANY(:generators)
                ORDER BY object_id"""),
        {"dataset_id": dataset_id, "generators": HEIGHT_GENERATORS},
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
    crs = rows[0]["profile"].get("footprintCrs")
    return {
        "datasetId": str(dataset_id),
        "crs": crs,
        "origin": origin,
        # Where `origin` actually is on the globe, so the viewer can drop these
        # local metres onto a basemap. Only the origin is converted, not every
        # ring: the viewer places the metres in an east-north-up frame at this
        # point, which is accurate to centimetres across a district.
        "originWgs84": to_wgs84(origin, crs),
        "extentM": [max(xs) - min(xs), max(ys) - min(ys)],
        "buildings": buildings,
    }


# Distance is measured between the footprint outlines on the WGS84 spheroid, so
# it is metres whatever CRS the dataset is stored in, and adjacent buildings
# report the gap between their walls rather than between their bounding boxes.
# Bounding boxes were tried first and were useless: on a dense complex the boxes
# overlap, and two thirds of the dataset came back at "zero metres away".
NEARBY = text("""
WITH reference AS (
    SELECT object_id, footprint, profile->>'logicalName' AS logical_name
      FROM app.building_profile
     WHERE dataset_id = :dataset_id AND generator_version = ANY(:generators)
       AND object_id IN (:reference, 'logical:' || :reference)
     LIMIT 1
)
SELECT p.object_id,
       p.profile->>'logicalName' AS logical_name,
       (p.profile->>'heightM')::double precision AS height_m,
       ST_Distance(p.footprint::geography, r.footprint::geography) AS distance_m,
       r.object_id AS reference_id,
       r.logical_name AS reference_name
  FROM app.building_profile p, reference r
 WHERE p.dataset_id = :dataset_id AND p.generator_version = ANY(:generators)
   AND p.object_id <> r.object_id
   AND p.footprint IS NOT NULL
   AND ST_DWithin(p.footprint::geography, r.footprint::geography, :radius)
 ORDER BY distance_m
""")


def select_buildings_near(connection: Connection, arguments: dict[str, Any]) -> dict[str, Any]:
    """Select the derived buildings within a radius of one reference building."""
    dataset_id = dataset_uuid(arguments)
    reference = str(arguments.get("ofBuildingId") or "").strip()
    if not reference:
        raise ToolError("Sebutkan ofBuildingId, yaitu buildingId bangunan acuan")
    radius = optional_number(arguments, "radiusM")
    if radius is None:
        raise ToolError("Sebutkan radiusM dalam meter")
    if radius <= 0:
        raise ToolError(f"radiusM harus lebih besar dari nol, bukan {radius}")
    if radius > MAX_RADIUS_M:
        raise ToolError(f"radiusM maksimal {MAX_RADIUS_M} meter, bukan {radius}")
    require_dataset(connection, dataset_id)
    # The reference is looked up separately so an unknown id is reported as
    # such, instead of quietly coming back as "no neighbours".
    known = connection.execute(
        text("""SELECT count(*) FROM app.building_profile
                WHERE dataset_id = :dataset_id AND generator_version = ANY(:generators)
                  AND object_id IN (:reference, 'logical:' || :reference)
                  AND footprint IS NOT NULL"""),
        {"dataset_id": dataset_id, "generators": HEIGHT_GENERATORS, "reference": reference},
    ).scalar_one()
    if known == 0:
        raise ToolError(
            f"Bangunan '{reference}' tidak ada di dataset ini; cari dulu id-nya "
            "dengan search_buildings atau select_buildings_by_height"
        )
    rows = connection.execute(
        NEARBY,
        {"dataset_id": dataset_id, "generators": HEIGHT_GENERATORS,
         "reference": reference, "radius": radius},
    ).mappings().all()
    neighbours = [
        {"buildingId": row["object_id"], "logicalName": row["logical_name"],
         "heightM": round(row["height_m"], 2) if row["height_m"] is not None else None,
         "distanceM": round(row["distance_m"], 2)}
        for row in rows
    ]
    return {
        "datasetId": str(dataset_id),
        "reference": {"buildingId": rows[0]["reference_id"] if rows else reference,
                      "logicalName": rows[0]["reference_name"] if rows else None},
        "radiusM": radius,
        "matchCount": len(neighbours),
        "returnedCount": min(len(neighbours), MAX_ROWS),
        "rowLimit": MAX_ROWS,
        # Every neighbour is highlighted; only the nearest rows are listed.
        "highlightedBuildingIds": [item["buildingId"] for item in neighbours],
        "buildings": neighbours[:MAX_ROWS],
        "distanceSource": "jarak terdekat antar outline footprint pada spheroid "
                          "WGS84, dalam meter (0 berarti bersinggungan)",
    }


STATISTICS = text("""
SELECT count(*) AS building_count,
       min(height) AS min_height, max(height) AS max_height, avg(height) AS avg_height,
       percentile_cont(0.5) WITHIN GROUP (ORDER BY height) AS median_height,
       sum(area) AS total_area, avg(area) AS avg_area, max(area) AS max_area,
       count(area) AS with_area
  FROM (SELECT (profile->>'heightM')::double precision AS height,
               (profile->>'footprintAreaM2')::double precision AS area
          FROM app.building_profile
         WHERE dataset_id = :dataset_id AND generator_version = ANY(:generators)) AS derived
""")

ATTRIBUTE_STATISTICS = text("""
SELECT count(*) AS objects_with_value,
       min(value) AS minimum, max(value) AS maximum,
       avg(value) AS average,
       percentile_cont(0.5) WITHIN GROUP (ORDER BY value) AS median
  FROM (SELECT (profile -> 'attributes' ->> :name)::double precision AS value
          FROM app.building_profile
         WHERE dataset_id = :dataset_id AND generator_version = ANY(:loaders)
           AND profile -> 'attributes' ->> :name ~ :numeric) AS values
""")


def rounded(value: object, digits: int = 2) -> float | None:
    return None if value is None else round(float(value), digits)


def get_building_statistics(connection: Connection, arguments: dict[str, Any]) -> dict[str, Any]:
    """Aggregate the derived buildings so the model never has to add up rows itself."""
    dataset_id = dataset_uuid(arguments)
    require_dataset(connection, dataset_id)
    row = connection.execute(
        STATISTICS, {"dataset_id": dataset_id, "generators": HEIGHT_GENERATORS}
    ).mappings().one()
    if row["building_count"] == 0:
        raise ToolError(
            f"Dataset {dataset_id} belum punya bangunan turunan; "
            "jalankan scripts/derive_building_heights.py lebih dulu"
        )
    result: dict[str, Any] = {
        "datasetId": str(dataset_id),
        "buildingCount": row["building_count"],
        "heightM": {
            "min": rounded(row["min_height"]), "max": rounded(row["max_height"]),
            "average": rounded(row["avg_height"]), "median": rounded(row["median_height"]),
        },
        "footprintAreaM2": {
            "total": rounded(row["total_area"]), "average": rounded(row["avg_area"]),
            "max": rounded(row["max_area"]),
            # Datasets loaded before areas were derived have none; say so rather
            # than reporting a total that silently covers part of the dataset.
            "buildingsWithArea": row["with_area"],
        },
        "source": "app.building_profile, diturunkan dari citydb.geometry_data",
    }
    name = str(arguments.get("attributeName") or "").strip()
    if name and name.lower().replace(" ", "").replace("_", "") in REDUNDANT_ATTRIBUTES:
        result["ignoredAttributeName"] = name
        result["note"] = (f"'{name}' diabaikan: tinggi dan luas sudah termasuk di "
                          "heightM dan footprintAreaM2.")
        name = ""
    if name:
        attribute = connection.execute(
            ATTRIBUTE_STATISTICS,
            {"dataset_id": dataset_id, "loaders": LOADER_GENERATORS,
             "name": name, "numeric": NUMERIC_TEXT},
        ).mappings().one()
        if attribute["objects_with_value"] == 0:
            raise ToolError(
                f"Atribut '{name}' tidak punya nilai angka di dataset ini; "
                "periksa attributeVocabulary dari get_dataset_summary"
            )
        result["attribute"] = {
            "name": name,
            "objectsWithValue": attribute["objects_with_value"],
            "min": rounded(attribute["minimum"]), "max": rounded(attribute["maximum"]),
            "average": rounded(attribute["average"]), "median": rounded(attribute["median"]),
        }
    return result


HANDLERS = {
    "get_dataset_summary": get_dataset_summary,
    "search_buildings": search_buildings,
    "get_building_details": get_building_details,
    "select_buildings_by_height": select_buildings_by_height,
    "select_buildings_near": select_buildings_near,
    "get_building_statistics": get_building_statistics,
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
