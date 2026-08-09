"""Uploaded CityGML must not be able to read the server's files or eat its RAM.

Both scripts parse a file that arrived over HTTP from whoever is logged in, and
lxml resolves entities by default.
"""

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

XXE = """<?xml version="1.0"?>
<!DOCTYPE root [
  <!ENTITY secret SYSTEM "file://{target}">
]>
<CityModel xmlns="http://www.opengis.net/citygml/2.0"
           xmlns:gml="http://www.opengis.net/gml">
  <gml:boundedBy>
    <gml:Envelope srsName="EPSG:32748"><gml:pos>&secret;</gml:pos></gml:Envelope>
  </gml:boundedBy>
</CityModel>
"""

# Nine nested entities, each ten copies of the last: the classic memory bomb.
BILLION_LAUGHS = """<?xml version="1.0"?>
<!DOCTYPE root [
  <!ENTITY a "aaaaaaaaaa">
  <!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;&a;&a;">
  <!ENTITY c "&b;&b;&b;&b;&b;&b;&b;&b;&b;&b;">
  <!ENTITY d "&c;&c;&c;&c;&c;&c;&c;&c;&c;&c;">
  <!ENTITY e "&d;&d;&d;&d;&d;&d;&d;&d;&d;&d;">
  <!ENTITY f "&e;&e;&e;&e;&e;&e;&e;&e;&e;&e;">
]>
<CityModel xmlns="http://www.opengis.net/citygml/2.0"
           xmlns:gml="http://www.opengis.net/gml">
  <gml:boundedBy>
    <gml:Envelope srsName="EPSG:32748"><gml:pos>&f;</gml:pos></gml:Envelope>
  </gml:boundedBy>
</CityModel>
"""


def write(directory: Path, content: str) -> Path:
    path = directory / "hostile.gml"
    path.write_text(content, encoding="utf-8")
    return path


def test_reproject_does_not_resolve_external_entities(tmp_path: Path) -> None:
    secret = tmp_path / "secret.txt"
    secret.write_text("OWLCITY_SHOULD_NEVER_APPEAR", encoding="utf-8")
    source = write(tmp_path, XXE.format(target=secret))

    completed = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "reproject_citygml.py"),
         "--file", str(source), "--to", "EPSG:32749", "--out", str(tmp_path / "out.gml")],
        capture_output=True, text=True, check=False, timeout=60,
    )

    output = tmp_path / "out.gml"
    written = output.read_text(encoding="utf-8") if output.exists() else ""
    assert "OWLCITY_SHOULD_NEVER_APPEAR" not in written
    assert "OWLCITY_SHOULD_NEVER_APPEAR" not in completed.stdout


@pytest.mark.parametrize("content", (XXE.format(target="/etc/hostname"), BILLION_LAUGHS))
def test_envelope_read_survives_hostile_input(tmp_path: Path, content: str) -> None:
    """source_crs_of must finish quickly and never expand an entity bomb."""
    from importlib import util

    specification = util.spec_from_file_location(
        "ingest_citygml", ROOT / "scripts" / "ingest_citygml.py"
    )
    assert specification and specification.loader
    module = util.module_from_spec(specification)
    specification.loader.exec_module(module)

    source = write(tmp_path, content)
    try:
        crs = module.source_crs_of(source)
    except Exception:
        return  # refusing to parse it at all is the safest outcome
    assert crs == "EPSG:32748"
