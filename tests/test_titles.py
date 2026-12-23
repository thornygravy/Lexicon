"""File names read as words: air-compressor-manual.pdf shows as Air Compressor Manual, the real name stays available."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import create_app, doc_json
from app.titles import tidy_title
from tests.test_smoke import make_text_pdf, settings_for, wait_idle


@pytest.mark.parametrize(
    "name, expected",
    [
        ("air-compressor-manual", "Air Compressor Manual"),
        ("air_compressor_manual", "Air Compressor Manual"),
        ("air%20compressor%20manual", "Air Compressor Manual"),  # how some websites save a name with spaces
        ("__air--compressor__", "Air Compressor"),
        ("the-art-of-war", "The Art of War"),
        ("page-1-of-3", "Page 1 of 3"),
        ("20-ton-jack", "20 Ton Jack"),
        ("01_intro", "01 Intro"),
        ("owner's-manual", "Owner's Manual"),
        ("manuel-d'utilisation", "Manuel d'utilisation"),
        ("руководство-пользователя", "Руководство Пользователя"),
        # a dash that belongs to a model number stays
        ("TL-WR841N-user-guide", "TL-WR841N User Guide"),
        ("RT-AC68U_manual", "RT-AC68U Manual"),
        ("ford-f-150-owners-manual-2015", "Ford F-150 Owners Manual 2015"),
        ("12-24V-charger-manual", "12-24V Charger Manual"),
        # words with a capital or a digit are left exactly as written
        ("DeWalt-DWE7491RS-manual", "DeWalt DWE7491RS Manual"),
        ("manual-v2.1-FINAL", "Manual v2.1 FINAL"),
        ("AIR_COMPRESSOR_MANUAL", "AIR COMPRESSOR MANUAL"),
        ("craftsman-table-saw-113.299", "Craftsman Table Saw 113.299"),
    ],
)
def test_names_written_with_dashes_or_underscores_read_as_words(name, expected):
    assert tidy_title(name) == expected
    assert tidy_title(expected) == expected  # tidying is stable: a tidied name is already readable


@pytest.mark.parametrize("name", ["Air Compressor Manual", "air-compressor manual", "Warranty Registration (1)", "dishwasher", "manual.final", "-", "_", ""])
def test_names_that_already_read_fine_are_left_alone(name):
    assert tidy_title(name) == name


def test_the_document_carries_both_names():
    def row(filename):
        return {"id": 1, "indexed_at": 5, "filename": filename, "path": filename, "folder": "", "size": 1, "page_count": 1, "status": "ready",
                "ocr_done": 0, "ocr_total": 0, "error": None, "added_at": 1, "mtime_ns": 1_000_000_000}

    tidied = doc_json(row("air-compressor-manual.pdf"))
    assert tidied["title"] == "air-compressor-manual" and tidied["tidy"] == "Air Compressor Manual" and tidied["filename"] == "air-compressor-manual.pdf"
    plain = doc_json(row("Warranty Registration.pdf"))
    assert plain["title"] == "Warranty Registration" and plain["tidy"] is None


@pytest.fixture()
def client(tmp_path: Path):
    lib = tmp_path / "docs"
    make_text_pdf(lib / "air-compressor-manual.pdf", ["Drain the tank after every use."])
    make_text_pdf(lib / "Warranty Registration.pdf", ["Keep this page with the receipts."])
    with TestClient(create_app(settings_for(tmp_path, lib, ocr_enabled=False))) as c:
        wait_idle(c)
        yield c


def test_the_library_lists_the_tidied_name_next_to_the_real_one(client):
    docs = {d["filename"]: d for d in client.get("/api/browse", params={"path": ""}).json()["documents"]}
    assert docs["air-compressor-manual.pdf"]["tidy"] == "Air Compressor Manual"
    assert docs["Warranty Registration.pdf"]["tidy"] is None


@pytest.mark.parametrize("query", ["air compressor", "air-compressor", "compressor manual", '"air compressor"', "AIR-COMPRESSOR-MANUAL"])
def test_search_finds_a_dashed_file_name_however_it_is_typed(client, query):
    found = client.get("/api/search", params={"q": query}).json()["results"]
    assert [d["filename"] for d in found] == ["air-compressor-manual.pdf"], query
    assert found[0]["tidy"] == "Air Compressor Manual"
