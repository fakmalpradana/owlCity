"""Checks for the upload trust boundary: what reaches disk, and under what name."""

from __future__ import annotations

import io
from pathlib import Path

import pytest
from app import importer


def test_rejects_a_non_citygml_extension() -> None:
    with pytest.raises(importer.UploadRejected, match=r"\.gml"):
        importer.safe_filename("payload.exe")


def test_rejects_traversal_and_keeps_only_the_basename() -> None:
    with pytest.raises(importer.UploadRejected, match=r"\.gml"):
        importer.safe_filename("../../etc/passwd")
    assert importer.safe_filename("../../tmp/kota.gml") == "kota.gml"


def test_strips_shell_characters_from_the_name() -> None:
    assert importer.safe_filename("a b;rm -rf *.gml") == "a_b_rm_-rf.gml"


def test_rejects_a_name_that_is_nothing_but_punctuation() -> None:
    with pytest.raises(importer.UploadRejected, match="tidak sah"):
        importer.safe_filename("../.gml")


def test_saves_a_valid_upload_under_the_storage_root(tmp_path: Path) -> None:
    source = io.BytesIO(b"<CityModel/>")

    path = importer.save_upload(source, "lod2 AS 18 A.gml", tmp_path)

    assert path.parent.parent == tmp_path / "uploads"
    assert path.name == "lod2_AS_18_A.gml"
    assert path.read_bytes() == b"<CityModel/>"


def test_rejects_an_empty_upload(tmp_path: Path) -> None:
    with pytest.raises(importer.UploadRejected, match="kosong"):
        importer.save_upload(io.BytesIO(b""), "kota.gml", tmp_path)
    assert list((tmp_path / "uploads").rglob("*.gml")) == []


def test_rejects_an_oversized_upload(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(importer, "MAX_UPLOAD_BYTES", 8)

    with pytest.raises(importer.UploadRejected, match="melebihi batas"):
        importer.save_upload(io.BytesIO(b"x" * 4096), "kota.gml", tmp_path)
    # A refused upload must not leave a partial file behind.
    assert list((tmp_path / "uploads").rglob("*.gml")) == []


def test_scripts_directory_is_the_repository_one() -> None:
    assert (importer.SCRIPTS / "ingest_citygml.py").is_file()
    assert (importer.SCRIPTS / "derive_building_heights.py").is_file()
