"""Which CityGML features count as one building.

Two conventions exist in the sources we load: AS 18 A splits a building into
`<base>_FLOOR` / `_WALL` / `_ROOF`, while pogung-batch2 ships one complete LOD2
feature per building. Both must group, and neither must swallow the other.

The rule now lives in SQL, in two places that must agree: the height deriver
groups rows by it, and the 3D Tiles view stamps the same key onto every surface
so a highlight from chat lands on the right walls and roof. A drift between them
would show as a selection that colours nothing, which is why this file checks
both the behaviour and the agreement.
"""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path

import pytest

REPOSITORY = Path(__file__).resolve().parents[2]
TILES_VIEW = REPOSITORY / "infrastructure" / "database" / "002-geoms4tiles.sql"


def load_deriver():
    specification = importlib.util.spec_from_file_location(
        "derive_building_heights", REPOSITORY / "scripts" / "derive_building_heights.py"
    )
    module = importlib.util.module_from_spec(specification)
    specification.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def deriver():
    return load_deriver()


@pytest.mark.parametrize(
    ("name", "base", "is_part"),
    [
        ("RM_BO_AS_18_A_701384_9314943_FLOOR", "RM_BO_AS_18_A_701384_9314943", True),
        ("RM_BO_AS_18_A_701384_9314943_WALL", "RM_BO_AS_18_A_701384_9314943", True),
        ("RM_BO_AS_18_A_701384_9314943_ROOF", "RM_BO_AS_18_A_701384_9314943", True),
        # A complete feature keeps its own name and is its own building.
        ("RM_BO_FT_00_A_430451_9141563", "RM_BO_FT_00_A_430451_9141563", False),
        # Only a trailing part counts: a name that merely contains the word does not.
        ("BLOK_ROOF_GARDEN", "BLOK_ROOF_GARDEN", False),
    ],
)
def test_part_suffix_groups_split_features_and_leaves_whole_ones(
    deriver, name: str, base: str, is_part: bool
) -> None:
    pattern = re.compile(deriver.PART_SUFFIX)
    assert bool(pattern.search(name)) is is_part
    assert pattern.sub("", name) == base


def test_split_parts_of_one_building_collapse_to_a_single_key(deriver) -> None:
    pattern = re.compile(deriver.PART_SUFFIX)
    parts = [f"RM_BO_AS_18_A_701384_9314943_{part}" for part in ("FLOOR", "WALL", "ROOF")]
    assert len({pattern.sub("", part) for part in parts}) == 1


def test_the_tiles_view_groups_by_the_same_rule(deriver) -> None:
    # Same literal in both, or a highlight from chat colours the wrong surfaces.
    assert f"'{deriver.PART_SUFFIX}'" in TILES_VIEW.read_text(encoding="utf-8")


def test_search_resolves_highlight_ids_in_the_id_space_the_tiles_use() -> None:
    """search_buildings must find a building for a dataset that never splits.

    Three id spaces meet in that tool. The indexer keys app.building_profile by
    gml:id; the height deriver and citydb.geoms4tiles both key by the feature
    name; app.dataset_cityobject carries the gml:id as gml_id and the name as
    display_name. Only display_name bridges them.

    Getting this wrong is silent. search_buildings used to take highlight ids
    from app.logical_building_member alone, which only exists for split sources
    like AS 18 A. On pogung-batch2 — 755 derived heights, zero logical buildings
    because one feature is already one building — every search matched rows and
    highlighted nothing, while select_buildings_by_height worked fine because it
    reads building_profile directly. The first repair joined the height profile
    on gml_id, which matches exactly nothing, and looked identical from outside.
    """
    source = (REPOSITORY / "apps" / "api" / "app" / "tools.py").read_text(encoding="utf-8")
    search = source.split("def search_buildings", 1)[1].split("\ndef ", 1)[0]

    assert "COALESCE(m.logical_id, h.object_id)" in search, (
        "highlight ids must fall back to the derived building when a dataset "
        "has no logical buildings"
    )
    assert "h.object_id = o.display_name" in search, (
        "the height profile joins on display_name; gml_id is a different id space"
    )
    assert "h.object_id = o.gml_id" not in search
