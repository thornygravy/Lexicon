"""Settings, categories and the Categories view's API.

Run with:  pytest -q
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.categories import name_pattern, normalize
from app.main import create_app
from app.userdata import parse_keywords
from test_smoke import make_text_pdf, settings_for, wait_idle


@pytest.fixture()
def library(tmp_path: Path) -> Path:
    lib = tmp_path / "pdfs"
    make_text_pdf(lib / "Appliances" / "Dishwasher Manual.pdf", ["Installing the dishwasher."])
    make_text_pdf(lib / "Manuals" / "Car Stereo Head Unit.pdf", ["Wiring the head unit."])
    make_text_pdf(lib / "Manuals" / "Carbon Fiber Guide.pdf", ["Layering carbon cloth."])  # must never match "car"
    make_text_pdf(lib / "Manuals" / "Brakes and Rotors.pdf", ["Replacing pads."])
    make_text_pdf(lib / "Car Stereo" / "Install notes.pdf", ["Fuse locations."])           # matches through its folder
    make_text_pdf(lib / "Misc" / "Notes.pdf", ["Reset the router firmware before you start."])
    make_text_pdf(lib / "Misc" / "Soup.pdf", ["Simmer the soup gently."])
    return lib


@pytest.fixture()
def config_dir(tmp_path: Path) -> Path:
    return tmp_path / "config"


@pytest.fixture()
def client(tmp_path: Path, library: Path):
    with TestClient(create_app(settings_for(tmp_path, library, ocr_enabled=False))) as c:
        wait_idle(c)
        yield c


def ids(client) -> dict[str, int]:
    docs = client.get("/api/recent", params={"limit": 60}).json()["documents"]
    return {d["title"]: d["id"] for d in docs}


def make(client, name, keywords="", in_text=False) -> dict:
    r = client.post("/api/categories", json={"name": name, "keywords": keywords, "in_text": in_text})
    assert r.status_code == 201, r.text
    return r.json()


def members(client, key) -> list[str]:
    r = client.get(f"/api/library/{key}")
    assert r.status_code == 200, r.text
    return sorted(d["title"] for d in r.json()["documents"])


# ---------------------------------------------------------------------- the matching rules


def test_normalize_and_whole_word_patterns():
    assert normalize("Manuals/Head_Unit-Install (2).pdf") == "manuals head unit install 2 pdf"
    car = name_pattern(["car"])
    assert car.search(normalize("Car Stereo Head Unit.pdf"))
    assert car.search(normalize("old-cars/notes.pdf"))        # plural is fine
    assert not car.search(normalize("Carbon Fiber Guide.pdf"))
    assert not car.search(normalize("Cardigan patterns.pdf"))
    assert name_pattern(["head unit"]).search(normalize("Head_Unit-Install.pdf"))  # punctuation between words is ignored
    assert name_pattern(["tv"]).search(normalize("Living room TV setup.pdf"))
    assert not name_pattern(["tv"]).search(normalize("Subtvs.pdf"))
    assert name_pattern([]) is None and name_pattern(["***"]) is None


def test_parse_keywords():
    assert parse_keywords("car, truck\nvan;  Car ,, ") == ["car", "truck", "van"]  # split, trimmed, no duplicates
    assert parse_keywords(["a", " a ", "b"]) == ["a", "b"]
    assert parse_keywords(None) == []


# ---------------------------------------------------------------------- settings


def test_settings_defaults_update_and_validation(client):
    body = client.get("/api/settings").json()
    assert body["settings"] == {"default_view": "folders", "expand_results": False}
    assert body["system"]["login"] is False and body["system"]["ocr_langs"] == ["eng"]

    r = client.put("/api/settings", json={"default_view": "categories"})
    assert r.json()["settings"] == {"default_view": "categories", "expand_results": False}  # the other setting is untouched
    assert client.put("/api/settings", json={"expand_results": True}).json()["settings"]["default_view"] == "categories"
    assert client.put("/api/settings", json={"default_view": "sideways"}).status_code == 422
    assert client.put("/api/settings", json={}).json()["settings"]["expand_results"] is True


# ---------------------------------------------------------------------- categories


def test_name_and_keywords_match_whole_words_in_file_and_folder_names(client):
    auto = make(client, "Automotive", "car, brake")
    assert auto["count"] == 3
    # "car" matches the file and the folder that spell it out, "brake" finds "Brakes", and "Carbon" is left alone
    assert members(client, auto["id"]) == ["Brakes and Rotors", "Car Stereo Head Unit", "Install notes"]

    stereo = make(client, "Car Stereo")  # no keywords: the name itself is the keyword
    assert members(client, stereo["id"]) == ["Car Stereo Head Unit", "Install notes"]
    assert members(client, make(client, "Appliances")["id"]) == ["Dishwasher Manual"]


def test_looking_inside_the_pdfs_is_optional(client):
    net = make(client, "Networking", "router")
    assert members(client, net["id"]) == []
    r = client.patch(f"/api/categories/{net['id']}", json={"in_text": True})
    assert r.status_code == 200 and r.json()["count"] == 1
    assert members(client, net["id"]) == ["Notes"]


def test_uncategorized_holds_everything_else(client):
    total = client.get("/api/categories").json()["total"]
    assert total == 7 and client.get("/api/categories").json()["uncategorized"] == 7
    make(client, "Appliances")
    summary = client.get("/api/categories").json()
    assert summary["uncategorized"] == 6
    assert "Dishwasher Manual" not in members(client, "uncategorized")
    assert client.get("/api/library/uncategorized").json()["category"]["name"] == "Uncategorized"


def test_putting_a_pdf_in_or_out_by_hand(client):
    docs = ids(client)
    auto = make(client, "Automotive", "car, brake")
    cid = auto["id"]

    # in: soup isn't automotive, but you can say it is
    r = client.put(f"/api/documents/{docs['Soup']}/categories/{cid}", json={"member": True})
    row = next(c for c in r.json()["categories"] if c["id"] == cid)
    assert row["member"] and row["how"] == "manual"
    assert "Soup" in members(client, cid)

    # out: the rules take Brakes, but you can keep it out
    r = client.put(f"/api/documents/{docs['Brakes and Rotors']}/categories/{cid}", json={"member": False})
    row = next(c for c in r.json()["categories"] if c["id"] == cid)
    assert not row["member"] and row["kept_out"]
    assert "Brakes and Rotors" not in members(client, cid)

    # undoing a choice that matches what the rules would do anyway leaves no leftover override
    client.put(f"/api/documents/{docs['Soup']}/categories/{cid}", json={"member": False})
    client.put(f"/api/documents/{docs['Brakes and Rotors']}/categories/{cid}", json={"member": True})
    assert "Brakes and Rotors" in members(client, cid) and "Soup" not in members(client, cid)
    got = client.get(f"/api/documents/{docs['Soup']}/categories").json()["categories"][0]
    assert got["member"] is False and got["kept_out"] is False


def test_names_must_be_unique_and_present(client):
    make(client, "Automotive")
    assert client.post("/api/categories", json={"name": "automotive"}).status_code == 409
    assert client.post("/api/categories", json={"name": "   "}).status_code == 400
    other = make(client, "Marine")
    assert client.patch(f"/api/categories/{other['id']}", json={"name": "AUTOMOTIVE"}).status_code == 409
    assert client.patch(f"/api/categories/{other['id']}", json={"name": "Boats"}).json()["name"] == "Boats"
    assert client.patch("/api/categories/9999", json={"name": "x"}).status_code == 404


def test_deleting_a_category(client):
    docs = ids(client)
    cat = make(client, "Automotive")
    client.put(f"/api/documents/{docs['Soup']}/categories/{cat['id']}", json={"member": True})
    assert client.delete(f"/api/categories/{cat['id']}").json() == {"ok": True}
    assert client.delete(f"/api/categories/{cat['id']}").status_code == 404
    assert client.get(f"/api/library/{cat['id']}").status_code == 404
    assert client.get("/api/library/not-a-number").status_code == 404
    assert client.get("/api/categories").json()["categories"] == []


def test_example_categories_are_added_once(client):
    first = client.post("/api/categories/examples").json()
    names = [c["name"] for c in first["categories"]]
    assert names == ["Appliances", "Automotive", "Car Stereo", "Home Theater", "Networking"]  # shown A to Z
    assert next(c for c in first["categories"] if c["name"] == "Appliances")["count"] == 1
    assert len(client.post("/api/categories/examples").json()["categories"]) == 5


def test_shelves_and_category_pages(client):
    make(client, "Automotive", "car, brake")
    make(client, "Appliances")
    shelves = client.get("/api/library", params={"limit": 2}).json()
    assert [c["name"] for c in shelves["categories"]] == ["Appliances", "Automotive"]
    auto = shelves["categories"][1]
    assert auto["count"] == 3 and len(auto["documents"]) == 2  # a shelf shows only the first few; count is the full number
    assert shelves["uncategorized"]["count"] == 3 and shelves["total"] == 7

    by_name = client.get(f"/api/library/{auto['id']}", params={"sort": "name", "order": "desc"}).json()
    assert [d["title"] for d in by_name["documents"]] == ["Install notes", "Car Stereo Head Unit", "Brakes and Rotors"]
    assert client.get(f"/api/library/{auto['id']}", params={"sort": "bogus"}).status_code == 422


# ---------------------------------------------------------------------- where it's kept


def test_settings_and_categories_survive_a_restart_and_an_index_rebuild(tmp_path: Path, library: Path, config_dir: Path):
    settings = settings_for(tmp_path, library, ocr_enabled=False)
    with TestClient(create_app(settings)) as c:
        wait_idle(c)
        c.put("/api/settings", json={"default_view": "categories", "expand_results": True})
        cat = make(c, "Automotive", "car")
        c.put(f"/api/documents/{ids(c)['Soup']}/categories/{cat['id']}", json={"member": True})
    assert (config_dir / "library.json").is_file()

    # the search index can be thrown away; people's choices live in their own file
    for leftover in config_dir.glob("lexicon.db*"):
        leftover.unlink()
    with TestClient(create_app(settings)) as c:
        wait_idle(c)
        assert c.get("/api/settings").json()["settings"] == {"default_view": "categories", "expand_results": True}
        assert "Soup" in members(c, cat["id"])  # placed by hand, remembered by file path, still there after a new index


def test_a_damaged_settings_file_is_kept_aside_and_does_not_stop_the_app(tmp_path: Path, library: Path, config_dir: Path):
    config_dir.mkdir(parents=True)
    (config_dir / "library.json").write_text("{ this is not json")
    with TestClient(create_app(settings_for(tmp_path, library, ocr_enabled=False))) as c:
        wait_idle(c)
        assert c.get("/api/settings").json()["settings"]["default_view"] == "folders"
        make(c, "Automotive")
    assert list(config_dir.glob("library.json.broken-*")), "the unreadable file should be kept, not deleted"
    assert json.loads((config_dir / "library.json").read_text())["categories"][0]["name"] == "Automotive"
