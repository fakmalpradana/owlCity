"""Which CityGML features the height deriver treats as one building.

Two conventions exist in the sources we load: AS 18 A splits a building into
`<base>_FLOOR` / `_WALL` / `_ROOF`, while pogung-batch2 ships one complete LOD2
feature per building. Both must group, and neither must swallow the other.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

REPOSITORY = Path(__file__).resolve().parents[2]


def load_deriver():
    specification = importlib.util.spec_from_file_location(
        "derive_building_heights", REPOSITORY / "scripts" / "derive_building_heights.py"
    )
    module = importlib.util.module_from_spec(specification)
    specification.loader.exec_module(module)
    return module


def surfaces(kind: str, z: float) -> str:
    return f"""<bldg:boundedBy><bldg:{kind}><bldg:lod2MultiSurface>
      <gml:MultiSurface><gml:surfaceMember><gml:Polygon><gml:exterior><gml:LinearRing>
        <gml:posList>0 0 {z} 10 0 {z} 10 10 {z} 0 10 {z} 0 0 {z}</gml:posList>
      </gml:LinearRing></gml:exterior></gml:Polygon></gml:surfaceMember></gml:MultiSurface>
    </bldg:lod2MultiSurface></bldg:{kind}></bldg:boundedBy>"""


def document(members: str) -> str:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<CityModel xmlns="http://www.opengis.net/citygml/2.0"
           xmlns:gml="http://www.opengis.net/gml"
           xmlns:bldg="http://www.opengis.net/citygml/building/2.0">
  <gml:boundedBy><gml:Envelope srsName="EPSG:32749">
    <gml:lowerCorner>0 0 0</gml:lowerCorner><gml:upperCorner>10 10 9</gml:upperCorner>
  </gml:Envelope></gml:boundedBy>
  {members}
</CityModel>"""


def write(tmp_path: Path, members: str) -> Path:
    path = tmp_path / "sample.gml"
    path.write_text(document(members))
    return path


@pytest.fixture(scope="module")
def deriver():
    return load_deriver()


def test_split_parts_group_by_shared_name_prefix(deriver, tmp_path: Path) -> None:
    members = "".join(
        f"""<cityObjectMember><bldg:Building gml:id="id_{part}">
              <gml:name>RUMAH_A_{part}</gml:name>
              {surfaces("GroundSurface", 0) if part == "FLOOR" else ""}
              {surfaces("RoofSurface", 9) if part == "ROOF" else ""}
            </bldg:Building></cityObjectMember>"""
        for part in ("FLOOR", "WALL", "ROOF")
    )

    groups = deriver.collect(write(tmp_path, members))

    assert list(groups) == ["RUMAH_A"]
    assert groups["RUMAH_A"]["method"] == "shared_name_prefix"
    assert set(groups["RUMAH_A"]["parts"]) == {"FLOOR", "WALL", "ROOF"}


def test_one_complete_feature_is_its_own_building(deriver, tmp_path: Path) -> None:
    members = f"""<cityObjectMember><bldg:Building gml:id="id_whole">
        <gml:name>RM_BO_FT_00_A_430423_9141794</gml:name>
        <bldg:measuredHeight>9.0</bldg:measuredHeight>
        {surfaces("GroundSurface", 0)}{surfaces("RoofSurface", 9)}
      </bldg:Building></cityObjectMember>"""

    groups = deriver.collect(write(tmp_path, members))

    assert list(groups) == ["RM_BO_FT_00_A_430423_9141794"]
    group = groups["RM_BO_FT_00_A_430423_9141794"]
    assert group["method"] == "single_feature"
    assert group["measuredHeights"] == [9.0]
    ground = min(z for ring in group["ground"] for _, _, z in ring)
    roof = max(z for ring in group["roof"] for _, _, z in ring)
    assert roof - ground == 9.0


def test_a_feature_without_both_surfaces_is_not_a_building(deriver, tmp_path: Path) -> None:
    """No ground or no roof means no derivable height, so it must not group."""
    members = f"""<cityObjectMember><bldg:Building gml:id="id_roof_only">
        <gml:name>TANPA_LANTAI</gml:name>{surfaces("RoofSurface", 9)}
      </bldg:Building></cityObjectMember>"""

    assert deriver.collect(write(tmp_path, members)) == {}


def test_every_method_has_a_recorded_reason(deriver) -> None:
    assert set(deriver.REASONS) == {"shared_name_prefix", "single_feature"}
