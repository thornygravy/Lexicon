"""Word files, pictures and text files: they are indexed, searchable and readable page by page.

Run with:  pytest -q        (needs tesseract on PATH for the picture-of-text assertions)
"""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pymupdf
import pytest
from fastapi.testclient import TestClient

from app import formats
from app.main import create_app
from tests.test_smoke import HAS_TESSERACT, make_text_pdf, settings_for, wait_idle

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def make_docx(path: Path, paragraphs: list[str], table: list[list[str]] | None = None) -> None:
    """A minimal but valid .docx, built by hand so the tests need no Word library."""
    body = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs)
    if table:
        rows = "".join(
            "<w:tr>" + "".join(f"<w:tc><w:p><w:r><w:t>{c}</w:t></w:r></w:p></w:tc>" for c in row) + "</w:tr>"
            for row in table
        )
        body += f"<w:tbl>{rows}</w:tbl>"
    files = {
        "[Content_Types].xml": (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/word/document.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
            "</Types>"
        ),
        "_rels/.rels": (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
            'Target="word/document.xml"/></Relationships>'
        ),
        "word/document.xml": (
            f'<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="{W_NS}"><w:body>{body}</w:body></w:document>'
        ),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)


def make_picture(path: Path, text: str, fmt: str = "png") -> None:
    """A picture of text (no text layer anywhere), like a screenshot or a phone photo of a page."""
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=300)
    page.insert_textbox(pymupdf.Rect(30, 40, 570, 280), text, fontsize=30)
    page.get_pixmap(dpi=150).save(path, output=fmt)


@pytest.fixture()
def library(tmp_path: Path) -> Path:
    lib = tmp_path / "docs"
    make_text_pdf(lib / "Manuals" / "router.pdf", ["Router manual: reset the device."])
    make_docx(
        lib / "Manuals" / "warranty.docx",
        ["Extended warranty terms", "The warranty covers the compressor for five years."],
        table=[["Part", "Cover"], ["Compressor", "Sixty months"]],
    )
    (lib / "Notes").mkdir(parents=True)
    (lib / "Notes" / "shopping.txt").write_text("Buy a thermostat and some copper fittings.\n" + "filler line\n" * 200)
    (lib / "Notes" / "windows.txt").write_bytes("Crème brûlée recipe, saved by Notepad".encode("cp1252"))
    make_picture(lib / "Receipts" / "hardware-store.png", "Invoice for galvanized fittings")
    make_picture(lib / "Receipts" / "phone-photo.jpg", "Boiler service certificate", fmt="jpeg")
    (lib / "Manuals" / "broken.docx").write_bytes(b"this is not a word file")
    (lib / "Manuals" / "old.docx").write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 64)
    (lib / "Receipts" / "broken.png").write_bytes(b"not a picture")
    (lib / "Notes" / "empty.txt").write_text("")
    (lib / "Notes" / "ignored.rtf").write_text("{\\rtf1 not supported yet}")
    return lib


@pytest.fixture()
def client(tmp_path: Path, library: Path):
    with TestClient(create_app(settings_for(tmp_path, library))) as c:
        wait_idle(c)
        yield c


def by_filename(client: TestClient, filename: str) -> dict:
    for folder in ("Manuals", "Notes", "Receipts"):
        for d in client.get("/api/browse", params={"path": folder}).json()["documents"]:
            if d["filename"] == filename:
                return d
    raise AssertionError(filename)


def test_every_supported_kind_is_listed_and_unsupported_ones_are_not(client):
    status = client.get("/api/status").json()
    # router.pdf, warranty.docx, three text files, two pictures, and three files that can't be read; not the .rtf
    assert status["documents"] == 10
    kinds = {d["filename"]: d["kind"] for d in client.get("/api/browse", params={"path": "Manuals"}).json()["documents"]}
    assert kinds == {"router.pdf": "pdf", "warranty.docx": "docx", "broken.docx": "docx", "old.docx": "docx"}
    assert by_filename(client, "hardware-store.png")["kind"] == "image"
    assert by_filename(client, "shopping.txt")["kind"] == "text"
    assert not any(d["filename"].endswith(".rtf") for d in client.get("/api/browse", params={"path": "Notes"}).json()["documents"])


def test_word_files_are_searchable_including_tables(client):
    hit = client.get("/api/search", params={"q": "compressor"}).json()
    assert hit["total"] == 1 and hit["results"][0]["filename"] == "warranty.docx"
    assert client.get("/api/search", params={"q": "sixty months"}).json()["total"] == 1  # from the table
    doc = by_filename(client, "warranty.docx")
    assert doc["status"] == "ready" and doc["pages"] == 1 and doc["thumb"]
    assert client.get(doc["thumb"]).content[:3] == b"\xff\xd8\xff"


def test_text_files_are_searchable_whatever_their_encoding(client):
    assert client.get("/api/search", params={"q": "thermostat"}).json()["total"] == 1
    assert client.get("/api/search", params={"q": "brulee"}).json()["total"] == 1  # cp1252 file, accents folded
    shopping = by_filename(client, "shopping.txt")
    assert shopping["pages"] >= 2  # 200 lines don't fit on one page
    assert shopping["ocr_total"] == 0  # text files are never run through OCR


@pytest.mark.skipif(not HAS_TESSERACT, reason="tesseract is not installed")
def test_pictures_become_searchable_through_ocr(client):
    png = client.get("/api/search", params={"q": "galvanized fittings"}).json()
    assert png["total"] == 1 and png["results"][0]["filename"] == "hardware-store.png"
    jpg = client.get("/api/search", params={"q": "boiler certificate"}).json()
    assert jpg["total"] == 1 and jpg["results"][0]["filename"] == "phone-photo.jpg"
    assert by_filename(client, "hardware-store.png")["ocr_done"] == 1


def test_bad_files_say_what_is_wrong(client):
    assert "Can't read this Word file" in by_filename(client, "broken.docx")["error"]
    assert "password" in by_filename(client, "old.docx")["error"].lower()
    assert "Can't read this image" in by_filename(client, "broken.png")["error"]
    assert by_filename(client, "empty.txt")["status"] in ("ready", "error")  # one blank page, nothing to find
    assert client.get(f"/api/documents/{by_filename(client, 'broken.docx')['id']}/pdf").status_code == 422


def test_the_original_is_served_untouched_with_its_own_type(client, library):
    cases = {
        "warranty.docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "hardware-store.png": "image/png",
        "phone-photo.jpg": "image/jpeg",
        "shopping.txt": "text/plain",
        "router.pdf": "application/pdf",
    }
    for filename, media in cases.items():
        doc = by_filename(client, filename)
        r = client.get(f"/api/documents/{doc['id']}/file")
        assert r.status_code == 200 and r.headers["content-type"].startswith(media), filename
        assert r.content == (library / doc["path"]).read_bytes(), filename
        assert client.get(f"/api/documents/{doc['id']}/file", params={"download": "true"}).headers[
            "content-disposition"
        ].startswith("attachment")


def test_the_pdf_view_of_every_kind_is_a_real_pdf(client):
    for filename in ("warranty.docx", "hardware-store.png", "shopping.txt", "router.pdf"):
        doc = by_filename(client, filename)
        r = client.get(f"/api/documents/{doc['id']}/pdf")
        assert r.status_code == 200 and r.headers["content-type"] == "application/pdf", filename
        assert r.content.startswith(b"%PDF"), filename
        assert pymupdf.open(stream=r.content, filetype="pdf").page_count == doc["pages"], filename


def test_conversions_never_write_to_the_library_and_are_cleaned_up(tmp_path, library):
    def snapshot():
        return {p.relative_to(library): (p.stat().st_size, p.stat().st_mtime_ns) for p in library.rglob("*") if p.is_file()}

    before = snapshot()
    settings = settings_for(tmp_path, library)
    with TestClient(create_app(settings)) as c:
        wait_idle(c)
        assert snapshot() == before
        cached = {p.name for p in settings.converted_dir.glob("*.pdf")}
        assert len(cached) == 6  # warranty, three text files, two pictures; never the plain PDF or the files that failed
        scan_time = c.get("/api/status").json()["last_scan"]
        (library / "Manuals" / "warranty.docx").unlink()
        c.post("/api/scan")
        wait_idle(c, after_scan=scan_time)
        remaining = {p.name for p in settings.converted_dir.glob("*.pdf")}
        assert len(remaining) == len(cached) - 1
        assert c.get("/api/search", params={"q": "compressor"}).json()["total"] == 0


def test_a_deleted_cache_is_rebuilt_when_the_document_is_opened(tmp_path, library):
    settings = settings_for(tmp_path, library)
    with TestClient(create_app(settings)) as c:
        wait_idle(c)
        doc = by_filename(c, "warranty.docx")
        for f in settings.converted_dir.glob("*.pdf"):
            f.unlink()
        assert c.get(f"/api/documents/{doc['id']}/pdf").content.startswith(b"%PDF")


def test_page_pictures_have_the_requested_width(client):
    doc = by_filename(client, "warranty.docx")
    r = client.get(f"/api/documents/{doc['id']}/pages/1.jpg", params={"w": 600, "v": doc["version"]})
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg" and r.content[:3] == b"\xff\xd8\xff"
    assert "immutable" in r.headers["cache-control"]
    pix = pymupdf.Pixmap(r.content)
    assert abs(pix.width - 600) <= 1 and pix.height > pix.width  # pages are taller than wide
    assert client.get(f"/api/documents/{doc['id']}/pages/1.jpg").headers["cache-control"] == "no-cache"  # no version, no long cache
    assert client.get(f"/api/documents/{doc['id']}/pages/2.jpg").status_code == 404
    assert client.get(f"/api/documents/{doc['id']}/pages/0.jpg").status_code == 404
    assert client.get(f"/api/documents/{doc['id']}/pages/1.jpg", params={"w": 50}).status_code == 422


def test_page_pictures_mark_the_search_words(client):
    doc = by_filename(client, "router.pdf")
    plain = client.get(f"/api/documents/{doc['id']}/pages/1.jpg", params={"w": 500}).content
    marked = client.get(f"/api/documents/{doc['id']}/pages/1.jpg", params={"w": 500, "q": "reset"}).content
    miss = client.get(f"/api/documents/{doc['id']}/pages/1.jpg", params={"w": 500, "q": "zebra"}).content
    assert marked != plain and miss == plain

    def yellow(data: bytes) -> int:
        pix = pymupdf.Pixmap(data)
        pixels = (pix.pixel(x, y) for x in range(0, pix.width, 3) for y in range(0, pix.height, 3))
        return sum(1 for r, g, b in (p[:3] for p in pixels) if r > 230 and g > 200 and b < 120)

    assert yellow(marked) > 20 and yellow(plain) == 0


def test_layout_lists_page_sizes_compactly(client):
    shopping = by_filename(client, "shopping.txt")
    runs = client.get(f"/api/documents/{shopping['id']}/layout").json()["pages"]
    assert runs == [[formats.PAGE.width, formats.PAGE.height, shopping["pages"]]]  # every page the same size: one run
    picture = by_filename(client, "hardware-store.png")
    (w, h, n), = client.get(f"/api/documents/{picture['id']}/layout").json()["pages"]
    assert n == 1 and w > 0 and h > 0


def test_stylesheet_and_script_are_revalidated_and_versioned(client):
    page = client.get("/")
    assert page.headers["cache-control"] == "no-cache"
    assert "/static/app.js?v=" in page.text and "/static/style.css?v=" in page.text
    for asset in ("/static/app.js", "/static/style.css"):
        r = client.get(asset)
        assert r.headers["cache-control"] == "no-cache"
        again = client.get(asset, headers={"If-None-Match": r.headers["etag"]})
        assert again.status_code == 304
