"""End-to-end smoke test: builds a small library, runs the real indexer and OCR, queries the API.

Run with:  pytest -q        (needs tesseract on PATH for the OCR assertions)
"""

from __future__ import annotations

import re
import shutil
import time
from pathlib import Path
from urllib.parse import urljoin

import pymupdf
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app

HAS_TESSERACT = shutil.which("tesseract") is not None


def make_text_pdf(path: Path, pages: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open()
    for text in pages:
        page = doc.new_page()
        page.insert_textbox(pymupdf.Rect(72, 72, 540, 760), text, fontsize=16)
    doc.save(path)


def make_scanned_pdf(path: Path, text: str) -> None:
    """A PDF whose only content is a picture of text, so it has no text layer."""
    path.parent.mkdir(parents=True, exist_ok=True)
    src = pymupdf.open()
    page = src.new_page()
    page.insert_textbox(pymupdf.Rect(72, 100, 540, 700), text, fontsize=28)
    pix = page.get_pixmap(dpi=200)
    doc = pymupdf.open()
    new_page = doc.new_page()
    new_page.insert_image(new_page.rect, pixmap=pix)
    doc.save(path)


@pytest.fixture()
def library(tmp_path: Path) -> Path:
    lib = tmp_path / "pdfs"
    make_text_pdf(lib / "Taxes" / "2023" / "invoice-acme.pdf", ["Invoice from Acme Corporation for consulting services."])
    make_text_pdf(lib / "Recipes" / "lasagna.pdf", ["Lasagna: layer the noodles.", "Spread the ricotta between the layers."])
    make_text_pdf(lib / "Books" / "Chapter 10.pdf", ["The tenth chapter."])
    make_text_pdf(lib / "Books" / "Chapter 2.pdf", ["The second chapter."])
    make_text_pdf(lib / ".hidden" / "secret.pdf", ["Should never be indexed."])
    (lib / "notes.rtf").write_text("{\\rtf1 not a supported format yet}")
    (lib / "broken.pdf").write_bytes(b"this is not a pdf at all")
    locked = pymupdf.open()
    locked.new_page().insert_text((72, 72), "classified")
    locked.save(lib / "locked.pdf", encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="hunter2", owner_pw="owner")
    make_scanned_pdf(lib / "Scans" / "manifest.pdf", "Quarterly widget shipment manifest")
    return lib


def settings_for(tmp_path: Path, library: Path, **overrides) -> Settings:
    values = dict(
        library=library,
        config=tmp_path / "config",
        scan_interval=0,
        ocr_enabled=True,
        ocr_langs="eng",
        ocr_dpi=200,
        ocr_workers=1,
        ocr_min_chars=25,
        user=None,
        password=None,
    )
    values.update(overrides)
    return Settings(**values)


def wait_idle(client: TestClient, after_scan: float | None = None, timeout: float = 120) -> dict:
    deadline = time.time() + timeout
    status: dict = {}
    while time.time() < deadline:
        status = client.get("/api/status").json()
        scanned = status["last_scan"] is not None and (after_scan is None or status["last_scan"] > after_scan)
        if scanned and not status["scanning"] and status["queued"] == 0 and status["ocr_pages_left"] == 0:
            return status
        time.sleep(0.25)
    raise AssertionError(f"indexer did not go idle: {status}")


@pytest.fixture()
def client(tmp_path: Path, library: Path):
    app = create_app(settings_for(tmp_path, library))
    with TestClient(app) as c:
        wait_idle(c)
        yield c


def titles(documents: list[dict]) -> list[str]:
    return [d["title"] for d in documents]


def test_works_under_a_path_prefix(client):
    """Home Assistant's ingress (and other proxies) serve Lexicon under a path such as /api/hassio_ingress/<token>/
    and strip it before the request arrives. Anything the page asks for with a leading slash would go to the proxy's
    own root instead, so every address has to be relative: the page, its script and styles, the manifest, the
    thumbnails the server hands out."""
    base = "http://testserver/api/hassio_ingress/abc123/"

    def via_proxy(url):
        assert url.startswith(base), f"{url} would leave the prefix and hit the proxy's own root"
        return client.get("/" + url[len(base):])

    page = client.get("/").text
    for ref in re.findall(r'(?:href|src)="([^"#][^"]*)"', page):
        assert via_proxy(urljoin(base, ref)).status_code == 200, ref
    css_at = urljoin(base, "static/style.css")
    files = [r.strip("'\"") for r in re.findall(r"url\(([^)]+)\)", client.get("/static/style.css").text)]
    files = [r for r in files if not r.startswith("data:")]  # inline images are not files
    assert files, "expected the logo masks"
    for ref in files:
        assert via_proxy(urljoin(css_at, ref)).status_code == 200, ref
    manifest_at = urljoin(base, "static/manifest.webmanifest")
    manifest = via_proxy(manifest_at).json()
    assert urljoin(manifest_at, manifest["start_url"]) == base and urljoin(manifest_at, manifest["scope"]) == base
    for icon in manifest["icons"]:
        assert via_proxy(urljoin(manifest_at, icon["src"])).status_code == 200, icon["src"]
    # the script's own requests, and the thumbnail addresses the server returns
    script = client.get("/static/app.js").text
    assert not re.findall(r"""['"`]/(?:api|static|healthz)\b""", script)
    doc = client.get("/api/browse", params={"path": "Recipes"}).json()["documents"][0]
    assert via_proxy(urljoin(base, doc["thumb"])).headers["content-type"] == "image/jpeg"


def test_can_be_added_to_the_home_screen_as_an_app(client):
    page = client.get("/").text
    assert 'rel="manifest" href="static/manifest.webmanifest"' in page
    assert 'name="apple-mobile-web-app-capable" content="yes"' in page
    r = client.get("/static/manifest.webmanifest")
    assert r.status_code == 200 and "json" in r.headers["content-type"]
    manifest = r.json()
    assert manifest["display"] == "standalone" and manifest["start_url"] == "../" and manifest["name"] == "Lexicon"
    sizes = set()
    for icon in manifest["icons"]:
        got = client.get(urljoin("/static/manifest.webmanifest", icon["src"]))  # icon addresses are relative to the manifest
        assert got.status_code == 200 and got.headers["content-type"] == "image/png", icon["src"]
        sizes.add(icon["sizes"])
    assert {"192x192", "512x512"} <= sizes


def test_scan_ignores_hidden_and_non_pdfs(client):
    status = client.get("/api/status").json()
    assert status["documents"] == 7  # 8 pdf files minus the one in .hidden


def test_browse_folders_and_natural_sort(client):
    root = client.get("/api/browse").json()
    assert [f["name"] for f in root["folders"]] == ["Books", "Recipes", "Scans", "Taxes"]
    assert next(f for f in root["folders"] if f["name"] == "Taxes")["count"] == 1  # counts include subfolders
    assert titles(root["documents"]) == ["broken", "locked"]

    books = client.get("/api/browse", params={"path": "Books"}).json()
    assert titles(books["documents"]) == ["Chapter 2", "Chapter 10"]
    assert [c["name"] for c in books["breadcrumbs"]] == ["Books"]

    nested = client.get("/api/browse", params={"path": "Taxes/2023"}).json()
    assert titles(nested["documents"]) == ["invoice-acme"]
    assert client.get("/api/browse", params={"path": "Nope"}).status_code == 404
    assert client.get("/api/browse", params={"path": "../etc"}).status_code == 400


def test_documents_can_be_fetched_by_id_in_the_order_asked_for(client):
    ids = [d["id"] for d in client.get("/api/recent", params={"limit": 30}).json()["documents"]]
    assert len(ids) >= 3
    ask = [ids[2], ids[0], ids[1]]
    got = client.get("/api/documents", params={"ids": ",".join(map(str, ask))}).json()["documents"]
    assert [d["id"] for d in got] == ask and all("title" in d and "kind" in d for d in got)
    # ids that are gone, repeated or not numbers are skipped instead of failing the request
    messy = f"{ids[1]},999999,abc,,{ids[1]},-3,{ids[0]}"
    assert [d["id"] for d in client.get("/api/documents", params={"ids": messy}).json()["documents"]] == [ids[1], ids[0]]
    assert client.get("/api/documents").json() == {"documents": []}
    assert client.get("/api/documents", params={"ids": ""}).json() == {"documents": []}
    assert client.get("/api/documents", params={"ids": "x" * 500}).status_code == 422


def test_folder_tree(client):
    tree = client.get("/api/folders").json()
    assert tree["total"] == 7
    taxes = next(f for f in tree["folders"] if f["name"] == "Taxes")
    assert taxes["children"][0]["path"] == "Taxes/2023"


def test_unreadable_files_are_reported_not_fatal(client):
    docs = {d["title"]: d for d in client.get("/api/browse").json()["documents"]}
    assert docs["broken"]["status"] == "error" and docs["broken"]["thumb"] is None
    assert docs["locked"]["status"] == "error" and "password" in docs["locked"]["error"].lower()


def test_text_search_finds_page_and_highlights(client):
    hit = client.get("/api/search", params={"q": "ricotta"}).json()
    assert hit["total"] == 1
    result = hit["results"][0]
    assert result["title"] == "lasagna" and result["page"] == 2
    assert "<mark>ricotta</mark>" in result["snippet"].lower()


def test_search_is_stemmed_and_matches_prefixes(client):
    assert client.get("/api/search", params={"q": "consult"}).json()["total"] == 1  # prefix of the last word
    assert client.get("/api/search", params={"q": "noodle"}).json()["total"] == 1  # "noodles" via stemming


def test_search_matches_file_names(client):
    result = client.get("/api/search", params={"q": "acme invoice"}).json()["results"][0]
    assert result["title"] == "invoice-acme" and result["name_match"] is True
    name_only = client.get("/api/search", params={"q": "chapter"}).json()
    assert name_only["total"] == 2


def test_search_can_be_scoped_to_a_folder(client):
    assert client.get("/api/search", params={"q": "acme"}).json()["total"] == 1
    assert client.get("/api/search", params={"q": "acme", "folder": "Recipes"}).json()["total"] == 0
    assert client.get("/api/search", params={"q": "acme", "folder": "Taxes"}).json()["total"] == 1


@pytest.mark.parametrize("q", ['"unterminated', "(((", "-", "AND OR NOT", "a:b", "foo*", "'; DROP TABLE pages;--", '""', ""])
def test_hostile_queries_never_error(client, q):
    assert client.get("/api/search", params={"q": q}).status_code == 200


def test_matching_pages_lists_every_hit_page(client):
    doc_id = client.get("/api/search", params={"q": "lasagna"}).json()["results"][0]["id"]
    pages = client.get(f"/api/documents/{doc_id}/matches", params={"q": "layers"}).json()["pages"]
    assert [p["page"] for p in pages] == [1, 2]


@pytest.mark.skipif(not HAS_TESSERACT, reason="tesseract is not installed")
def test_scanned_pdf_becomes_searchable_through_ocr(client):
    result = client.get("/api/search", params={"q": "widget shipment"}).json()
    assert result["total"] == 1
    doc = result["results"][0]
    assert doc["title"] == "manifest" and doc["page"] == 1
    assert doc["status"] == "ready" and doc["ocr_done"] == doc["ocr_total"] == 1


def _doc_id(client, query: str) -> int:
    return client.get("/api/search", params={"q": query}).json()["results"][0]["id"]


def test_find_lists_each_page_with_boxes_for_text_pages(client):
    doc_id = _doc_id(client, "lasagna")
    found = client.get(f"/api/documents/{doc_id}/find", params={"q": "LAYER"}).json()  # capitals don't matter, and it matches inside words
    assert found["total"] == 2 and not found["truncated"]
    assert [(p["page"], p["count"]) for p in found["pages"]] == [(1, 1), (2, 1)]
    for page in found["pages"]:
        (x0, y0, x1, y1), = page["rects"]
        assert 0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1


def test_find_matches_what_was_typed_not_word_stems(client):
    doc_id = _doc_id(client, "lasagna")
    assert client.get(f"/api/documents/{doc_id}/find", params={"q": "noodle"}).json()["total"] == 1  # inside "noodles"
    assert client.get(f"/api/documents/{doc_id}/find", params={"q": "noodles layer"}).json()["total"] == 0  # not a phrase on the page
    phrase = client.get(f"/api/documents/{doc_id}/find", params={"q": "  the   NOODLES. "}).json()
    assert phrase["q"] == "the NOODLES." and phrase["total"] == 1


@pytest.mark.parametrize("q", ["", "   ", "zzzz-not-here", '"', "%", "a:b", "'; DROP TABLE pages;--"])
def test_find_with_nothing_or_nonsense_finds_nothing(client, q):
    doc_id = _doc_id(client, "lasagna")
    response = client.get(f"/api/documents/{doc_id}/find", params={"q": q})
    assert response.status_code == 200
    assert response.json()["total"] == 0 and response.json()["pages"] == []


def test_find_one_page_gives_the_same_boxes(client):
    doc_id = _doc_id(client, "lasagna")
    whole = client.get(f"/api/documents/{doc_id}/find", params={"q": "ricotta"}).json()["pages"][0]
    one = client.get(f"/api/documents/{doc_id}/pages/{whole['page']}/find", params={"q": "ricotta"}).json()
    assert one["rects"] == whole["rects"]
    assert client.get(f"/api/documents/{doc_id}/pages/9/find", params={"q": "ricotta"}).status_code == 404
    assert client.get("/api/documents/99999/find", params={"q": "x"}).status_code == 404


@pytest.mark.skipif(not HAS_TESSERACT, reason="tesseract is not installed")
def test_find_on_a_scanned_page_places_boxes_from_ocr(client):
    doc_id = _doc_id(client, "widget shipment")
    found = client.get(f"/api/documents/{doc_id}/find", params={"q": "Widget"}).json()
    assert found["total"] == 1 and found["pages"][0]["page"] == 1
    assert found["pages"][0]["rects"] is None  # scans have no text layer; the boxes come per page
    one = client.get(f"/api/documents/{doc_id}/pages/1/find", params={"q": "Widget"}).json()
    (x0, y0, x1, y1), = one["rects"]
    assert 0.05 < x0 < x1 < 0.95 and 0.05 < y0 < y1 < 0.5  # the line of text is near the top of the page
    again = client.get(f"/api/documents/{doc_id}/pages/1/find", params={"q": "shipment manifest"}).json()
    assert len(again["rects"]) == 1 and again["rects"][0][0] > x1 - 0.02  # a phrase on one line is one box, further along


def test_serving_pdf_files_with_range_requests(client):
    doc_id = client.get("/api/search", params={"q": "acme"}).json()["results"][0]["id"]
    full = client.get(f"/api/documents/{doc_id}/file")
    assert full.status_code == 200 and full.headers["content-type"] == "application/pdf"
    assert full.content.startswith(b"%PDF") and full.headers["content-disposition"].startswith("inline")
    part = client.get(f"/api/documents/{doc_id}/file", headers={"Range": "bytes=0-9"})
    assert part.status_code == 206 and len(part.content) == 10
    download = client.get(f"/api/documents/{doc_id}/file", params={"download": "true"})
    assert download.headers["content-disposition"].startswith("attachment")


def test_thumbnails(client):
    doc = client.get("/api/browse", params={"path": "Recipes"}).json()["documents"][0]
    thumb = client.get(doc["thumb"])
    assert thumb.status_code == 200 and thumb.headers["content-type"] == "image/jpeg"
    assert thumb.content[:3] == b"\xff\xd8\xff"


def test_rescan_picks_up_new_changed_and_deleted_files(client, library):
    before = client.get("/api/status").json()["last_scan"]
    make_text_pdf(library / "Recipes" / "tiramisu.pdf", ["Mascarpone and espresso."])
    (library / "Taxes" / "2023" / "invoice-acme.pdf").unlink()
    make_text_pdf(library / "Recipes" / "lasagna.pdf", ["Now with béchamel sauce only."])
    client.post("/api/scan")
    wait_idle(client, after_scan=before)

    assert client.get("/api/search", params={"q": "mascarpone"}).json()["total"] == 1
    assert client.get("/api/search", params={"q": "acme"}).json()["total"] == 0  # deleted file left the index
    assert client.get("/api/search", params={"q": "ricotta"}).json()["total"] == 0  # old text replaced
    assert client.get("/api/search", params={"q": "bechamel"}).json()["total"] == 1  # accents folded
    assert client.get("/api/status").json()["documents"] == 7


def test_missing_library_mount_does_not_wipe_the_index(tmp_path, library):
    app = create_app(settings_for(tmp_path, library))
    with TestClient(app) as c:
        wait_idle(c)
        assert c.get("/api/status").json()["documents"] == 7
        moved = library.with_name("pdfs-away")
        library.rename(moved)
        library.mkdir()  # an empty directory, like a failed bind mount
        before = c.get("/api/status").json()["last_scan"]
        c.post("/api/scan")
        wait_idle(c, after_scan=before)
        assert c.get("/api/status").json()["documents"] == 7


def test_index_survives_restart_without_reprocessing(tmp_path, library):
    settings = settings_for(tmp_path, library)
    with TestClient(create_app(settings)) as c:
        wait_idle(c)
        first = c.get("/api/browse", params={"path": "Recipes"}).json()["documents"][0]["thumb"]
    with TestClient(create_app(settings)) as c:
        wait_idle(c)
        assert c.get("/api/status").json()["documents"] == 7
        assert c.get("/api/browse", params={"path": "Recipes"}).json()["documents"][0]["thumb"] == first


def test_ocr_can_be_turned_off(tmp_path, library):
    with TestClient(create_app(settings_for(tmp_path, library, ocr_enabled=False))) as c:
        status = wait_idle(c)
        assert status["ocr_enabled"] is False
        assert c.get("/api/search", params={"q": "widget"}).json()["total"] == 0
        assert c.get("/api/search", params={"q": "ricotta"}).json()["total"] == 1


def test_web_ui_is_served(client):
    page = client.get("/")
    assert page.status_code == 200 and "Lexicon" in page.text
    for asset in ("/static/app.js", "/static/style.css"):
        assert client.get(asset).status_code == 200, asset
    # every file the page and stylesheet point at (icons, the logo mask) must actually be served
    css = client.get("/static/style.css").text
    # (written without a leading slash, so they also work when Lexicon sits under a path like Home Assistant's ingress)
    referenced = {"/" + u.split("?")[0] for u in re.findall(r'(?:href|src)="(static/[^"]+)"', page.text)}
    referenced |= {"/static/" + u for u in re.findall(r"url\(([^)/]+)\)", css)}
    # the tab icons carry a version, so an old copy kept by the browser is not reused
    assert re.search(r'href="static/favicon-dark\.png\?v=\w+"', page.text) and re.search(r'href="static/apple-touch-icon\.png\?v=\w+"', page.text)
    assert {"/static/favicon-light.png", "/static/favicon-dark.png", "/static/apple-touch-icon.png", "/static/logo-mark.png"} <= referenced
    for asset in sorted(referenced):
        r = client.get(asset)
        assert r.status_code == 200, asset
        if asset.endswith(".png"):
            assert r.headers["content-type"] == "image/png" and r.content.startswith(b"\x89PNG"), asset
