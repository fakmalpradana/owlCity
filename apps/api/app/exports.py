"""Turn derived building footprints into files other tools can open.

ponytail: both formats are LOD1 extrusions of the derived footprint, not the
LOD2/LOD3 mesh in the source CityGML. That is what the database actually holds
today; swap the geometry source once import via citydb-tool lands.
"""

from __future__ import annotations

from typing import Any

from pyproj import Transformer

# Millimetres are far finer than the footprints deserve and keep vertices integral.
SCALE = 0.001


class ExportError(Exception):
    """A requested export cannot be produced, with a reason for the user."""


def epsg_code(crs: str | None) -> str:
    if not crs:
        raise ExportError("Dataset ini belum punya CRS footprint, ekspor tidak bisa dibuat")
    code = str(crs).strip().upper().removeprefix("EPSG:")
    if not code.isdigit():
        raise ExportError(f"CRS '{crs}' bukan kode EPSG yang dikenal")
    return code


def open_ring(building: dict[str, Any]) -> list[tuple[float, float]]:
    """The footprint as an open ring of (x, y), rejecting degenerate outlines."""
    points = [(float(point[0]), float(point[1])) for point in building.get("ring") or []]
    if len(points) > 1 and points[0] == points[-1]:
        points.pop()
    if len(points) < 3:
        raise ExportError(f"Bangunan {building.get('buildingId')} tidak punya footprint yang sah")
    return points


def checked(buildings: list[dict[str, Any]], crs: str | None) -> tuple[list[dict[str, Any]], str]:
    if not buildings:
        raise ExportError("Tidak ada bangunan yang bisa diekspor")
    return buildings, epsg_code(crs)


def to_geojson(dataset_id: str, buildings: list[dict[str, Any]], crs: str | None) -> dict[str, Any]:
    """A WGS84 FeatureCollection: what QGIS and web maps expect."""
    buildings, code = checked(buildings, crs)
    transformer = Transformer.from_crs(f"EPSG:{code}", "EPSG:4326", always_xy=True)
    features = []
    for building in buildings:
        ring = [transformer.transform(x, y) for x, y in open_ring(building)]
        closed = [[round(x, 7), round(y, 7)] for x, y in ring]
        closed.append(closed[0])
        features.append({
            "type": "Feature",
            "id": building["buildingId"],
            "geometry": {"type": "Polygon", "coordinates": [closed]},
            "properties": {
                "buildingId": building["buildingId"],
                "logicalName": building.get("logicalName"),
                "heightM": building.get("heightM"),
            },
        })
    return {
        "type": "FeatureCollection",
        "name": f"owlcity-{dataset_id}",
        "features": features,
    }


def to_cityjson(dataset_id: str, buildings: list[dict[str, Any]],
                crs: str | None) -> dict[str, Any]:
    """CityJSON 1.1 with one LOD1 Solid per building, in the dataset's own CRS."""
    buildings, code = checked(buildings, crs)
    rings = {building["buildingId"]: open_ring(building) for building in buildings}
    origin_x = min(x for ring in rings.values() for x, _ in ring)
    origin_y = min(y for ring in rings.values() for _, y in ring)

    vertices: list[list[int]] = []
    city_objects: dict[str, Any] = {}
    for building in buildings:
        ring = rings[building["buildingId"]]
        # A building with no derived height stays flat rather than vanishing from
        # the export; the attribute below says so honestly.
        height = float(building.get("heightM") or 0.0)
        base = len(vertices)
        for x, y in ring:
            vertices.append([round((x - origin_x) / SCALE), round((y - origin_y) / SCALE), 0])
        for x, y in ring:
            vertices.append([round((x - origin_x) / SCALE), round((y - origin_y) / SCALE),
                             round(height / SCALE)])
        count = len(ring)
        ground = list(range(base, base + count))
        roof = list(range(base + count, base + 2 * count))
        # The ground ring is reversed so its normal points down, out of the solid.
        surfaces = [[list(reversed(ground))], [roof]]
        for index in range(count):
            following = (index + 1) % count
            surfaces.append([[ground[index], ground[following],
                              roof[following], roof[index]]])
        city_objects[building["buildingId"]] = {
            "type": "Building",
            "attributes": {
                "logicalName": building.get("logicalName"),
                "heightM": building.get("heightM"),
                "heightSource": "max(z RoofSurface) - min(z GroundSurface) dari CityGML sumber",
            },
            "geometry": [{"type": "Solid", "lod": "1", "boundaries": [surfaces]}],
        }

    return {
        "type": "CityJSON",
        "version": "1.1",
        "metadata": {
            "referenceSystem": f"https://www.opengis.net/def/crs/EPSG/0/{code}",
            "identifier": dataset_id,
        },
        "transform": {"scale": [SCALE, SCALE, SCALE],
                      "translate": [origin_x, origin_y, 0.0]},
        "CityObjects": city_objects,
        "vertices": vertices,
    }


FORMATS = {
    "geojson": (to_geojson, "application/geo+json", "geojson"),
    "cityjson": (to_cityjson, "application/city+json", "city.json"),
}
