from __future__ import annotations

import base64
import logging
import re
import secrets
from collections import defaultdict
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles

from . import __version__, find, formats, pages
from .config import Settings, load_settings
from .db import Database
from .indexer import Indexer
from .search import matching_pages, search_documents

log = logging.getLogger("lexicon")

STATIC_DIR = Path(__file__).parent / "static"
NO_CACHE = {"Cache-Control": "no-cache"}  # keep a copy, but ask the server before using it
_DIGITS = re.compile(r"(\d+)")


def natural_key(text: str) -> list:
    """Sort 'Chapter 2' before 'Chapter 10'."""
    return [(0, int(t), "") if t.isdigit() else (1, 0, t.casefold()) for t in _DIGITS.split(text) if t]


def clean_folder(path: str) -> str:
    parts = [p for p in path.replace("\\", "/").split("/") if p not in ("", ".")]
    if ".." in parts:
        raise HTTPException(400, "Invalid folder")
    return "/".join(parts)


class StaticFilesNoCache(StaticFiles):
    """Static files that are re-checked on every load (a cheap 304 when unchanged).

    Without a Cache-Control header, phones keep an old app.js for days and run it against a new page.
    """

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-cache"
        return response


def doc_json(row) -> dict:
    indexed = row["indexed_at"]
    return {
        "id": row["id"],
        "kind": formats.kind_of(row["filename"]) or "pdf",
        "version": f"{indexed or 0}.{formats.CONVERTER_VERSION}",  # changes whenever the pictures of its pages would
        "title": Path(row["filename"]).stem,
        "filename": row["filename"],
        "path": row["path"],
        "folder": row["folder"],
        "size": row["size"],
        "pages": row["page_count"],
        "status": row["status"],
        "ocr_done": row["ocr_done"],
        "ocr_total": row["ocr_total"],
        "error": row["error"],
        "added_at": row["added_at"],
        "modified": row["mtime_ns"] // 1_000_000_000,
        "thumb": f"/api/documents/{row['id']}/thumb?v={indexed}" if indexed and row["status"] != "error" else None,
    }


def folder_counts(conn) -> dict[str, int]:
    """Documents per folder, counting everything below it. Key '' is the whole library."""
    counts: dict[str, int] = defaultdict(int)
    for r in conn.execute("SELECT folder, COUNT(*) AS n FROM documents GROUP BY folder"):
        parts = r["folder"].split("/") if r["folder"] else []
        for depth in range(len(parts) + 1):
            counts["/".join(parts[:depth])] += r["n"]
    return counts


def children_of(counts: dict[str, int]) -> dict[str, list[str]]:
    kids: dict[str, list[str]] = defaultdict(list)
    for path in counts:
        if path:
            kids[path.rpartition("/")[0]].append(path)
    for siblings in kids.values():
        siblings.sort(key=lambda p: natural_key(p.rpartition("/")[2]))
    return kids


class BasicAuthMiddleware:
    """Optional single-user login, enabled by setting LEXICON_USER and LEXICON_PASSWORD."""

    def __init__(self, app, username: str, password: str):
        self.app = app
        self.username = username.encode()
        self.password = password.encode()

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"] == "/healthz":
            await self.app(scope, receive, send)
            return
        header = dict(scope["headers"]).get(b"authorization", b"").decode("latin-1")
        ok = False
        if header.lower().startswith("basic "):
            try:
                user, _, pw = base64.b64decode(header[6:]).partition(b":")
                ok = secrets.compare_digest(user, self.username) & secrets.compare_digest(pw, self.password)
            except Exception:
                ok = False
        if ok:
            await self.app(scope, receive, send)
            return
        response = Response(
            "Sign in to continue.", status_code=401, headers={"WWW-Authenticate": 'Basic realm="Lexicon"'}
        )
        await response(scope, receive, send)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or load_settings()
    db = Database(settings.db_path)
    indexer = Indexer(settings, db)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        settings.config.mkdir(parents=True, exist_ok=True)
        db.init()
        indexer.start()
        log.info("Lexicon %s is serving %s", __version__, settings.library)
        if settings.auth_enabled is False:
            log.info("No login is configured (set LEXICON_USER and LEXICON_PASSWORD, or use a reverse proxy).")
        yield
        indexer.stop()

    app = FastAPI(title="Lexicon", version=__version__, lifespan=lifespan)
    if settings.auth_enabled:
        app.add_middleware(BasicAuthMiddleware, username=settings.user, password=settings.password)

    # ------------------------------------------------------------------ pages

    def _asset_stamp(name: str) -> str:
        try:
            return str(int((STATIC_DIR / name).stat().st_mtime))
        except OSError:
            return "0"

    @app.get("/", include_in_schema=False)
    def index():
        # Version the script, stylesheet and tab icon URLs, so a browser that kept an old copy fetches
        # the new one. Browsers hold on to a favicon far longer than to anything else.
        page = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        for name in ("app.js", "style.css", "favicon-light.png", "favicon-dark.png", "apple-touch-icon.png"):
            page = page.replace(f"/static/{name}", f"/static/{name}?v={_asset_stamp(name)}")
        return Response(page, media_type="text/html; charset=utf-8", headers=NO_CACHE)

    app.mount("/static", StaticFilesNoCache(directory=STATIC_DIR), name="static")

    @app.get("/healthz", include_in_schema=False)
    def healthz():
        return {"ok": True}

    # ------------------------------------------------------------------ status

    @app.get("/api/status")
    def status():
        # Read the indexer's state before the database. A scan commits its rows before it
        # reports "finished", so if we see "finished" here the counts below already include
        # those rows. The other order can report "finished, nothing queued" from stale counts.
        snap = indexer.snapshot()
        conn = db.conn()
        counts ={r["status"]: r["n"] for r in conn.execute("SELECT status, COUNT(*) AS n FROM documents GROUP BY status")}
        totals = conn.execute(
            """SELECT COUNT(*) AS docs, COALESCE(SUM(page_count), 0) AS pages,
                      COALESCE(MAX(indexed_at), 0) AS latest,
                      COALESCE(SUM(CASE WHEN status='ocr' THEN ocr_total - ocr_done ELSE 0 END), 0) AS ocr_left
               FROM documents"""
        ).fetchone()
        return {
            "version": __version__,
            "documents": totals["docs"],
            "pages": totals["pages"],
            "counts": counts,
            "queued": counts.get("queued", 0) + counts.get("indexing", 0),
            "ocr_pages_left": totals["ocr_left"] if snap["ocr_enabled"] else 0,
            "revision": f"{totals['docs']}-{totals['latest']}",
            "scan_interval": settings.scan_interval,
            "library": str(settings.library),
            **snap,
        }

    @app.post("/api/scan")
    def scan():
        indexer.request_scan()
        return {"ok": True}

    # ------------------------------------------------------------------ browsing

    @app.get("/api/folders")
    def folders():
        counts = folder_counts(db.conn())
        kids = children_of(counts)

        def build(parent: str) -> list[dict]:
            return [
                {"name": p.rpartition("/")[2], "path": p, "count": counts[p], "children": build(p)}
                for p in kids.get(parent, [])
            ]

        return {"total": counts.get("", 0), "folders": build("")}

    @app.get("/api/browse")
    def browse(
        path: str = "",
        sort: str = Query("name", pattern="^(name|added|size|pages|modified)$"),
        order: str = Query("asc", pattern="^(asc|desc)$"),
    ):
        folder = clean_folder(path)
        conn = db.conn()
        counts = folder_counts(conn)
        if folder and folder not in counts:
            raise HTTPException(404, "That folder has no PDFs in it.")
        kids = children_of(counts).get(folder, [])
        rows = conn.execute("SELECT * FROM documents WHERE folder=?", (folder,)).fetchall()
        keys = {
            "name": lambda r: natural_key(r["filename"]),
            "added": lambda r: (r["added_at"], r["id"]),
            "size": lambda r: r["size"],
            "pages": lambda r: r["page_count"],
            "modified": lambda r: r["mtime_ns"],
        }
        rows.sort(key=keys[sort], reverse=(order == "desc"))
        crumbs, acc = [], []
        for part in folder.split("/") if folder else []:
            acc.append(part)
            crumbs.append({"name": part, "path": "/".join(acc)})
        return {
            "path": folder,
            "breadcrumbs": crumbs,
            "folders": [{"name": p.rpartition("/")[2], "path": p, "count": counts[p]} for p in kids],
            "documents": [doc_json(r) for r in rows],
            "total": counts.get(folder, 0),
        }

    @app.get("/api/recent")
    def recent(limit: int = Query(12, ge=1, le=60)):
        rows = db.conn().execute("SELECT * FROM documents ORDER BY added_at DESC, id DESC LIMIT ?", (limit,))
        return {"documents": [doc_json(r) for r in rows]}

    # ------------------------------------------------------------------ search

    @app.get("/api/search")
    def search(
        q: str = Query("", max_length=300),
        folder: str = "",
        limit: int = Query(30, ge=1, le=100),
        offset: int = Query(0, ge=0),
    ):
        hits = search_documents(db.conn(), q, clean_folder(folder))
        window = hits[offset : offset + limit]
        return {
            "query": q,
            "total": len(hits),
            "results": [
                {
                    **doc_json(h["row"]),
                    "page": h["page"],
                    "snippet": h["snippet"],
                    "matches": h["matches"],
                    "name_match": h["name_match"],
                }
                for h in window
            ],
        }

    @app.get("/api/documents/{doc_id}/matches")
    def matches(doc_id: int, q: str = Query("", max_length=300)):
        return {"pages": matching_pages(db.conn(), doc_id, q)}

    # ------------------------------------------------------------------ documents

    def _row(doc_id: int):
        row = db.conn().execute("SELECT * FROM documents WHERE id=?", (doc_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "Document not found")
        return row

    @app.get("/api/documents")
    def documents_by_id(ids: str = Query("", max_length=400)):
        """Several documents at once, in the order asked for. Ids that no longer exist are left out."""
        wanted = list(dict.fromkeys(int(i) for i in ids.split(",") if i.strip().isdigit() and len(i.strip()) < 10))[:60]
        if not wanted:
            return {"documents": []}
        marks = ",".join("?" * len(wanted))
        rows = {r["id"]: r for r in db.conn().execute(f"SELECT * FROM documents WHERE id IN ({marks})", wanted)}
        return {"documents": [doc_json(rows[i]) for i in wanted if i in rows]}

    @app.get("/api/documents/{doc_id}")
    def document(doc_id: int):
        return doc_json(_row(doc_id))

    def _original(row):
        path = settings.library / row["path"]
        if not path.is_file():
            raise HTTPException(404, "This file is no longer on disk. Rescan the library to refresh it.")
        return path

    def _view(row) -> Path:
        """The PDF form of a document: the file itself, or its converted copy (made now if it's missing)."""
        source = _original(row)
        try:
            return formats.ensure_pdf(settings.converted_dir, source, row["path"], row["size"], row["mtime_ns"])
        except formats.ConversionError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.get("/api/documents/{doc_id}/file")
    def document_file(doc_id: int, download: bool = False):
        """The original file, exactly as it is in the library."""
        row = _row(doc_id)
        return FileResponse(
            _original(row),
            media_type=formats.media_type(row["filename"]),
            filename=row["filename"],
            content_disposition_type="attachment" if download else "inline",
            headers={"X-Content-Type-Options": "nosniff"},
        )

    @app.get("/api/documents/{doc_id}/pdf")
    def document_pdf(doc_id: int):
        """The document as a PDF, for viewing. Word files, images and text files are converted once and kept."""
        row = _row(doc_id)
        return FileResponse(
            _view(row),
            media_type="application/pdf",
            filename=Path(row["filename"]).stem + ".pdf",
            content_disposition_type="inline",
            headers={"X-Content-Type-Options": "nosniff"},
        )

    @app.get("/api/documents/{doc_id}/layout")
    def document_layout(doc_id: int):
        row = _row(doc_id)
        try:
            return {"pages": pages.layout(_view(row))}
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(422, f"Can't read this file: {exc}") from exc

    @app.get("/api/documents/{doc_id}/find")
    def document_find(doc_id: int, q: str = Query("", max_length=200)):
        """Every page a word or phrase is on, for Find in the reader. Scanned pages come back without their
        boxes (`rects` is null) and are filled in per page by the route below as they are looked at."""
        row = _row(doc_id)
        if not find.clean_query(q):
            return {"q": "", "total": 0, "truncated": False, "pages": []}
        view = _view(row)
        stored = db.conn().execute(
            "SELECT page, source, text FROM pages WHERE doc_id=? ORDER BY page", (doc_id,)
        ).fetchall()
        try:
            return find.search_document(view, stored, q)
        except Exception as exc:
            raise HTTPException(422, f"Can't search this file: {exc}") from exc

    @app.get("/api/documents/{doc_id}/pages/{number}/find")
    def document_page_find(doc_id: int, number: int, q: str = Query("", max_length=200)):
        """Where a word or phrase is on one page, as fractions of the page's width and height."""
        row = _row(doc_id)
        if number < 1 or number > max(row["page_count"], 1):
            raise HTTPException(404, "That page doesn't exist.")
        view = _view(row)
        page = db.conn().execute(
            "SELECT source FROM pages WHERE doc_id=? AND page=?", (doc_id, number)
        ).fetchone()
        try:
            if page is not None and page["source"] == "ocr":
                read = indexer.words_on_page(view, number, f"{doc_id}-{row['size']}-{row['mtime_ns']}")
                if read is None:
                    return {"rects": [], "unavailable": True}
                return {"rects": find.word_rects(read, q)}
            return {"rects": find.page_rects(view, number, q)}
        except Exception as exc:
            raise HTTPException(422, f"Can't search this page: {exc}") from exc

    @app.get("/api/documents/{doc_id}/pages/{number}.jpg")
    def document_page(
        doc_id: int,
        number: int,
        w: int = Query(1000, ge=pages.MIN_WIDTH, le=pages.MAX_WIDTH),
        q: str = Query("", max_length=300),
        v: str = "",
    ):
        """One page as a JPEG, drawn at the requested width with the search words marked."""
        row = _row(doc_id)
        try:
            data = pages.render(_view(row), number, w, q)
        except pages.PageError as exc:
            raise HTTPException(404, str(exc)) from exc
        # The picture only changes when the file does, and `v` carries that, so it can be kept for good.
        cache = "private, max-age=31536000, immutable" if v else "no-cache"
        return Response(data, media_type="image/jpeg", headers={"Cache-Control": cache})

    @app.get("/api/documents/{doc_id}/thumb")
    def document_thumb(doc_id: int):
        thumb = settings.thumbs_dir / f"{doc_id}.jpg"
        if not thumb.is_file():
            raise HTTPException(404, "No thumbnail")
        return FileResponse(thumb, media_type="image/jpeg", headers={"Cache-Control": "public, max-age=31536000, immutable"})

    return app


app = create_app()
