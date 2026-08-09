"""Rewrite the coordinates of a CityGML file into another CRS.

citydb-tool imports coordinates verbatim, and a 3DCityDB instance has exactly
one SRID. A source in a different CRS therefore has to be reprojected before
import, not during it.

    python3 scripts/reproject_citygml.py --file in.gml --to EPSG:32749 --out out.gml

The source file is never modified. Z is passed through untouched: both CRS in
practice here are metric ellipsoidal-height systems, so only x and y move.

ponytail: a text-level rewrite of gml:pos/posList plus the srsName attributes.
Parsing the full CityGML object model to move points would buy nothing.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from lxml import etree
from pyproj import Transformer

GML = "http://www.opengis.net/gml"
SRS_ATTRIBUTE = "srsName"
# Both spellings in the wild: "EPSG:32749" and the OGC URI
# "http://www.opengis.net/def/crs/EPSG/0/32749", where 0 is the registry version.
EPSG_IN_SRS = re.compile(r"EPSG[:/](?:[\d.]+/)?(\d+)\s*$", re.IGNORECASE)
# CityGML has no legitimate use for entities, DTDs, or network access.
SAFE_PARSER = etree.XMLParser(
    resolve_entities=False, no_network=True, load_dtd=False, huge_tree=False
)


def epsg_of(srs_name: str | None) -> str | None:
    if not srs_name:
        return None
    match = EPSG_IN_SRS.search(srs_name.strip().rstrip("/"))
    return f"EPSG:{match.group(1)}" if match else None


def reproject_text(text: str, transformer: Transformer) -> str:
    """Reproject a whitespace-separated x y z ... coordinate list."""
    values = text.split()
    if not values or len(values) % 3 != 0:
        # Not a 3D coordinate list; leave it exactly as it was.
        return text
    numbers = [float(v) for v in values]
    xs, ys, zs = numbers[0::3], numbers[1::3], numbers[2::3]
    lons, lats = transformer.transform(xs, ys)
    return " ".join(
        f"{x:.6f} {y:.6f} {z:.6f}" for x, y, z in zip(lons, lats, zs, strict=True)
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--file", required=True, type=Path)
    parser.add_argument("--to", required=True, help="Target CRS, e.g. EPSG:32749")
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--from", dest="source", default=None,
                        help="Override the source CRS instead of reading srsName")
    arguments = parser.parse_args()

    # The file can be an upload from a stranger. lxml resolves entities by
    # default, which turns a .gml into an XXE file-read or a billion-laughs
    # memory bomb.
    tree = etree.parse(str(arguments.file), SAFE_PARSER)
    root = tree.getroot()

    source = arguments.source
    if source is None:
        for element in root.iter():
            source = epsg_of(element.get(SRS_ATTRIBUTE))
            if source:
                break
    if source is None:
        print("No srsName found; pass --from explicitly", file=sys.stderr)
        return 2

    target = epsg_of(arguments.to) or arguments.to
    if source == target:
        print(f"Already in {target}, nothing to do", file=sys.stderr)
        return 1

    transformer = Transformer.from_crs(source, target, always_xy=True)
    moved = 0
    for element in root.iter(f"{{{GML}}}posList", f"{{{GML}}}pos"):
        if element.text and element.text.strip():
            element.text = reproject_text(element.text, transformer)
            moved += 1
    for element in root.iter():
        if element.get(SRS_ATTRIBUTE) is not None:
            element.set(SRS_ATTRIBUTE, target)

    arguments.out.parent.mkdir(parents=True, exist_ok=True)
    tree.write(str(arguments.out), xml_declaration=True, encoding="UTF-8")
    print(f"{arguments.file.name}: {source} -> {target}, {moved} coordinate lists")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
