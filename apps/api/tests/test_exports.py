"""Checks for dataset exports: real coordinates out, valid CityJSON structure."""

from __future__ import annotations

from typing import Any

import pytest
from app import exports

# A 20 m square near the DTETI campus, in the CRS the AS 18 A sample uses.
SQUARE: list[dict[str, Any]] = [
    {
        "buildingId": "logical:bangunan-a",
        "logicalName": "Bangunan A",
        "heightM": 10.0,
        "ring": [[430000.0, 9138000.0], [430020.0, 9138000.0],
                 [430020.0, 9138020.0], [430000.0, 9138020.0]],
    }
]


def test_geojson_reprojects_to_lonlat() -> None:
    collection = exports.to_geojson("ds-1", SQUARE, "EPSG:32749")

    assert collection["type"] == "FeatureCollection"
    assert len(collection["features"]) == 1
    feature = collection["features"][0]
    assert feature["properties"] == {
        "buildingId": "logical:bangunan-a",
        "logicalName": "Bangunan A",
        "heightM": 10.0,
    }
    ring = feature["geometry"]["coordinates"][0]
    assert ring[0] == ring[-1], "GeoJSON rings must be closed"
    longitudes = [point[0] for point in ring]
    latitudes = [point[1] for point in ring]
    # Yogyakarta, not the middle of the ocean and not raw metres.
    assert all(110 < value < 111 for value in longitudes)
    assert all(-8 < value < -7 for value in latitudes)


def test_geojson_without_crs_is_rejected() -> None:
    with pytest.raises(exports.ExportError, match="CRS"):
        exports.to_geojson("ds-1", SQUARE, None)


def test_cityjson_extrudes_one_solid_per_building() -> None:
    city = exports.to_cityjson("ds-1", SQUARE, "EPSG:32749")

    assert city["type"] == "CityJSON"
    assert city["version"] == "1.1"
    assert city["metadata"]["referenceSystem"].endswith("32749")

    building = city["CityObjects"]["logical:bangunan-a"]
    assert building["type"] == "Building"
    assert building["attributes"]["heightM"] == 10.0

    geometry = building["geometry"][0]
    assert geometry["type"] == "Solid"
    assert geometry["lod"] == "1"
    # Ground + roof + one wall per edge.
    shell = geometry["boundaries"][0]
    assert len(shell) == 2 + 4
    # A square footprint becomes 4 ground vertices and 4 roof vertices.
    assert len(city["vertices"]) == 8
    highest = max(index for surface in shell for ring in surface for index in ring)
    assert highest < len(city["vertices"]), "boundaries must index existing vertices"


def test_cityjson_roof_sits_one_height_above_ground() -> None:
    city = exports.to_cityjson("ds-1", SQUARE, "EPSG:32749")

    scale = city["transform"]["scale"][2]
    translate = city["transform"]["translate"][2]
    zs = sorted({round(vertex[2] * scale + translate, 3) for vertex in city["vertices"]})
    assert zs == [0.0, 10.0]


def footprint_reply(*_: object) -> dict[str, Any]:
    """What building_footprints returns: rings recentred on a dataset origin."""
    origin = [430010.0, 9138010.0]
    return {
        "datasetId": "ds-1",
        "crs": "EPSG:32749",
        "origin": origin,
        "buildings": [
            dict(SQUARE[0], ring=[[x - origin[0], y - origin[1]] for x, y in SQUARE[0]["ring"]])
        ],
    }


def test_route_rejects_ids_that_are_not_in_the_dataset(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.routes import api_v1
    from fastapi import HTTPException

    monkeypatch.setattr(api_v1.tools, "building_footprints", footprint_reply)
    body = api_v1.ExportRequest(datasetId="8b1a0e26-0f6c-4a4e-9d0e-1c0f5c2a7d31",
                                format="geojson", buildingIds=["logical:tidak-ada"])
    with pytest.raises(HTTPException) as raised:
        api_v1.create_export(body, connection=None)
    assert raised.value.status_code == 400
    assert "logical:tidak-ada" in raised.value.detail


def test_route_restores_absolute_coordinates(monkeypatch: pytest.MonkeyPatch) -> None:
    """The viewer's origin offset must not leak into the exported file."""
    import json

    from app.routes import api_v1

    monkeypatch.setattr(api_v1.tools, "building_footprints", footprint_reply)
    body = api_v1.ExportRequest(datasetId="8b1a0e26-0f6c-4a4e-9d0e-1c0f5c2a7d31",
                                format="geojson", buildingIds=None)
    response = api_v1.create_export(body, connection=None)

    assert "attachment" in response.headers["content-disposition"]
    ring = json.loads(response.body)["features"][0]["geometry"]["coordinates"][0]
    assert all(110 < point[0] < 111 and -8 < point[1] < -7 for point in ring)


def test_export_rejects_empty_selection() -> None:
    with pytest.raises(exports.ExportError, match="Tidak ada bangunan"):
        exports.to_geojson("ds-1", [], "EPSG:32749")
