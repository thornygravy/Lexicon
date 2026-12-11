from __future__ import annotations

import base64
import logging
import re
import secrets
from collections import defaultdict
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import __version__
from .categories import Categorizer
from .config import Settings, load_settings
from .db import Database
from .indexer import Indexer
from .search import matching_pages, search_documents
from .userdata import Conflict, Invalid, UserData

log = logging.getLogger("lexicon")

STATIC_DIR = Path(__file__).parent / "static"
_DIGITS = re.compile(r"(\d+)")


def natural_key(text: str) -> list:
    """Sort 'Chapter 2' before 'Chapter 10'."""
    return [(0, int(t), "") if t.isdigit() else (1, 0, t.casefold()) for t in _DIGITS.split(text) if t]


def clean_folder(path: str) -> str:
    parts = [p for p in path.replace("\\", "/").split("/") if p not in ("", ".")]
    if ".." in parts:
        raise HTTPException(400, "Invalid folder")
    return "/".join(parts)


def doc_json(row) -> dict:
    indexed = row["indexed_at"]
    return {
        "id": row["id"],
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


SORT_PATTERN = "^(name|added|size|pages|modified)$"
SORT_KEYS = {
    "name": lambda r: natural_key(r["filename"]),
    "added": lambda r: (r["added_at"], r["id"]),
    "size": lambda r: r["size"],
    "pages": lambda r: r["page_count"],
    "modified": lambda r: r["mtime_ns"],
}


def sort_rows(rows: list, sort: str, order: str) -> list:
    return sorted(rows, key=SORT_KEYS[sort], reverse=(order == "desc"))


def rows_by_ids(conn, ids) -> list:
    ids = list(ids)
    rows: list = []
    for start in range(0, len(ids), 500):
        chunk = ids[start : start + 500]
        rows += conn.execute(f"SELECT * FROM documents WHERE id IN ({','.join('?' * len(chunk))})", chunk).fetchall()
    return rows


class SettingsPatch(BaseModel):
    default_view: Literal["folders", "categories"] | None = None
    expand_results: bool | None = None


class CategoryBody(BaseModel):
    name: str
    keywords: str | list[str] = ""
    in_text: bool = False


class CategoryPatch(BaseModel):
    name: str | None = None
    keywords: str | list[str] | None = None
    in_text: bool | None = None


class MemberBody(BaseModel):
    member: bool


# Starter categories for the "Add examples" button. Names are also keywords, so these find PDFs right away.
EXAMPLE_CATEGORIES = [
    ("Automotive", ["truck", "vehicle", "engine", "brake", "tire", "oil change", "obd"]),
    ("Appliances", ["dishwasher", "washer", "dryer", "refrigerator", "oven", "microwave"]),
    ("Networking", ["router", "modem", "switch", "wifi", "ethernet", "firewall", "access point"]),
    ("Car Stereo", ["head unit", "car audio", "amplifier", "subwoofer"]),
    ("Home Theater", ["receiver", "soundbar", "projector", "surround", "hdmi", "tv"]),
]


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
    userdata = UserData(settings.config / "library.json")
    categorizer = Categorizer(db, userdata)

    def invalid(exc: Invalid) -> HTTPException:
        return HTTPException(409 if isinstance(exc, Conflict) else 400, str(exc))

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

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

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
        sort: str = Query("name", pattern=SORT_PATTERN),
        order: str = Query("asc", pattern="^(asc|desc)$"),
    ):
        folder = clean_folder(path)
        conn = db.conn()
        counts = folder_counts(conn)
        if folder and folder not in counts:
            raise HTTPException(404, "That folder has no PDFs in it.")
        kids = children_of(counts).get(folder, [])
        rows = sort_rows(conn.execute("SELECT * FROM documents WHERE folder=?", (folder,)).fetchall(), sort, order)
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

    # ------------------------------------------------------------------ settings

    @app.get("/api/settings")
    def get_settings():
        return {
            "settings": userdata.settings(),
            # Read-only: these come from the container's environment variables, not from this page.
            "system": {
                "version": __version__,
                "library": str(settings.library),
                "config": str(settings.config),
                "scan_interval": settings.scan_interval,
                "ocr_enabled": settings.ocr_enabled,
                "ocr_langs": settings.ocr_langs.split("+"),
                "ocr_workers": settings.ocr_workers,
                "login": settings.auth_enabled,
            },
        }

    @app.put("/api/settings")
    def put_settings(body: SettingsPatch):
        try:
            return {"settings": userdata.update_settings(body.model_dump(exclude_none=True))}
        except Invalid as exc:
            raise invalid(exc)

    # ------------------------------------------------------------------ categories

    def category_json(category: dict, member) -> dict:
        return {**category, "count": len(member.by_category.get(category["id"], ()))}

    def _category(category_id: int) -> dict:
        category = userdata.category(category_id)
        if category is None:
            raise HTTPException(404, "That category doesn't exist any more.")
        return category

    @app.get("/api/categories")
    def list_categories():
        member = categorizer.membership()
        total = db.conn().execute("SELECT COUNT(*) FROM documents").fetchone()[0]
        return {
            "total": total,
            "categories": [category_json(c, member) for c in userdata.categories()],
            "uncategorized": len(member.uncategorized),
        }

    @app.post("/api/categories", status_code=201)
    def add_category(body: CategoryBody):
        try:
            created = userdata.add_category(body.name, body.keywords, body.in_text)
        except Invalid as exc:
            raise invalid(exc)
        return category_json(created, categorizer.membership())

    @app.post("/api/categories/examples")
    def add_example_categories():
        existing = {c["name"].casefold() for c in userdata.categories()}
        for name, keywords in EXAMPLE_CATEGORIES:
            if name.casefold() not in existing:
                userdata.add_category(name, keywords)
        return list_categories()

    @app.patch("/api/categories/{category_id}")
    def edit_category(category_id: int, body: CategoryPatch):
        try:
            updated = userdata.update_category(category_id, name=body.name, keywords=body.keywords, in_text=body.in_text)
        except Invalid as exc:
            raise invalid(exc)
        if updated is None:
            raise HTTPException(404, "That category doesn't exist any more.")
        return category_json(updated, categorizer.membership())

    @app.delete("/api/categories/{category_id}")
    def remove_category(category_id: int):
        if not userdata.delete_category(category_id):
            raise HTTPException(404, "That category doesn't exist any more.")
        return {"ok": True}

    @app.get("/api/library")
    def library_shelves(limit: int = Query(8, ge=1, le=24)):
        """The categories view's home: each category with its newest PDFs."""
        conn = db.conn()
        member = categorizer.membership()
        added = {r["id"]: (r["added_at"], r["id"]) for r in conn.execute("SELECT id, added_at FROM documents")}

        def shelf(ids) -> list[dict]:
            newest = sorted(ids, key=lambda i: added[i], reverse=True)[:limit]
            rows = {r["id"]: r for r in rows_by_ids(conn, newest)}
            return [doc_json(rows[i]) for i in newest if i in rows]

        return {
            "total": len(added),
            "categories": [{**category_json(c, member), "documents": shelf(member.by_category[c["id"]])} for c in userdata.categories()],
            "uncategorized": {"count": len(member.uncategorized), "documents": shelf(member.uncategorized)},
        }

    @app.get("/api/library/{key}")
    def library_category(
        key: str,
        sort: str = Query("name", pattern=SORT_PATTERN),
        order: str = Query("asc", pattern="^(asc|desc)$"),
    ):
        """All the PDFs in one category. The key is a category id, or "uncategorized"."""
        member = categorizer.membership()
        if key == "uncategorized":
            head = {"id": "uncategorized", "name": "Uncategorized", "keywords": [], "in_text": False, "count": len(member.uncategorized)}
            ids = member.uncategorized
        else:
            if not key.isdigit():
                raise HTTPException(404, "That category doesn't exist any more.")
            category = _category(int(key))
            head = category_json(category, member)
            ids = member.by_category.get(category["id"], set())
        rows = sort_rows(rows_by_ids(db.conn(), ids), sort, order)
        return {"category": head, "documents": [doc_json(r) for r in rows], "total": len(rows)}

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

    @app.get("/api/documents/{doc_id}")
    def document(doc_id: int):
        return doc_json(_row(doc_id))

    @app.get("/api/documents/{doc_id}/file")
    def document_file(doc_id: int, download: bool = False):
        row = _row(doc_id)
        path = settings.library / row["path"]
        if not path.is_file():
            raise HTTPException(404, "This file is no longer on disk. Rescan the library to refresh it.")
        return FileResponse(
            path,
            media_type="application/pdf",
            filename=row["filename"],
            content_disposition_type="attachment" if download else "inline",
            headers={"X-Content-Type-Options": "nosniff"},
        )

    @app.get("/api/documents/{doc_id}/categories")
    def document_categories(doc_id: int):
        row = _row(doc_id)
        return {"categories": categorizer.for_document(doc_id, row["path"])}

    @app.put("/api/documents/{doc_id}/categories/{category_id}")
    def set_document_category(doc_id: int, category_id: int, body: MemberBody):
        row = _row(doc_id)
        categorizer.set_member(_category(category_id), doc_id, row["path"], body.member)
        return {"categories": categorizer.for_document(doc_id, row["path"])}

    @app.get("/api/documents/{doc_id}/thumb")
    def document_thumb(doc_id: int):
        thumb = settings.thumbs_dir / f"{doc_id}.jpg"
        if not thumb.is_file():
            raise HTTPException(404, "No thumbnail")
        return FileResponse(thumb, media_type="image/jpeg", headers={"Cache-Control": "public, max-age=31536000, immutable"})

    return app


app = create_app()
