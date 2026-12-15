"""Scans the library, extracts text, runs OCR on pages that need it, makes thumbnails.

The library is only ever read. Everything Lexicon produces (the search index, OCR text,
thumbnails, PDF versions of Word files and images) lives in the config directory, so the
library can be mounted read-only and Lexicon can be removed without leaving a trace in your folders.

Work happens in two phases so a big library shows up quickly:

1. Index (fast): read each document's text layer, store it, make a thumbnail. The document is
   searchable from this point on. Files that aren't PDFs are turned into one first (see formats.py).
2. OCR (slow): pages with no usable text are rendered and read with Tesseract. Each page is
   saved as it finishes, so search results improve while OCR is still running.
"""

from __future__ import annotations

import json
import logging
import os
import queue
import shutil
import subprocess
import threading
import time

import pymupdf

from . import formats
from .config import Settings
from .db import Database
from .find import parse_tsv
from .formats import FITZ_LOCK, ConversionError

log = logging.getLogger("lexicon.indexer")

IGNORED_DIRS = {"@eaDir", "#recycle", "$RECYCLE.BIN", "lost+found", "System Volume Information"}
THUMB_WIDTH = 360
MAX_OCR_SIDE_PX = 6000  # keeps a poster-sized page from eating all the memory at 300 dpi

pymupdf.TOOLS.mupdf_display_errors(False)


class _Unreadable(Exception):
    """The file cannot be opened (corrupt, password protected, ...)."""


class _Stale(Exception):
    """The file changed on disk while it was being processed."""


class _Stopped(Exception):
    """Lexicon is shutting down."""


def _clean(text: str) -> str:
    return text.replace("\x00", "")


def _short(exc: BaseException) -> str:
    return (str(exc).strip().splitlines() or [type(exc).__name__])[0][:200]


class Indexer:
    def __init__(self, settings: Settings, db: Database):
        self.s = settings
        self.db = db
        self.ocr_enabled = settings.ocr_enabled
        self.ocr_langs = settings.ocr_langs

        self.stop_event = threading.Event()
        self.scan_event = threading.Event()
        self.scan_lock = threading.Lock()
        self.scanning = False
        self.last_scan: float | None = None
        self.last_scan_error: str | None = None

        self._index_q: queue.Queue[int] = queue.Queue()
        self._ocr_q: queue.Queue[int] = queue.Queue()
        self._pending: set[tuple[str, int]] = set()
        self._pending_lock = threading.Lock()
        self._threads: list[threading.Thread] = []
        # Find on a scanned page reads that page on demand; two at a time keeps the OCR workers' CPU for themselves.
        self._words_slots = threading.BoundedSemaphore(2)
        self._words_locks: dict[str, threading.Lock] = {}
        self._words_locks_lock = threading.Lock()

    # ------------------------------------------------------------------ lifecycle

    def start(self) -> None:
        self.s.thumbs_dir.mkdir(parents=True, exist_ok=True)
        self._detect_ocr()

        conn = self.db.conn()
        with conn:
            # Anything that was mid-flight when the process stopped starts over.
            conn.execute("UPDATE documents SET status='queued' WHERE status='indexing'")
            if self.ocr_enabled:
                # OCR was switched on after these were indexed: pick their blank pages up.
                conn.execute(
                    """UPDATE documents SET status='ocr'
                       WHERE status='ready' AND EXISTS
                         (SELECT 1 FROM pages p WHERE p.doc_id = documents.id AND p.source='pending')"""
                )
            else:
                conn.execute("UPDATE documents SET status='ready' WHERE status='ocr'")

        workers = [("scan", self._scan_loop), ("index", self._index_loop)]
        if self.ocr_enabled:
            workers += [(f"ocr-{n + 1}", self._ocr_loop) for n in range(self.s.ocr_workers)]
        for name, target in workers:
            thread = threading.Thread(target=target, name=f"lexicon-{name}", daemon=True)
            thread.start()
            self._threads.append(thread)

    def stop(self) -> None:
        self.stop_event.set()
        self.scan_event.set()

    def request_scan(self) -> None:
        self.scan_event.set()

    def _detect_ocr(self) -> None:
        if not self.ocr_enabled:
            log.info("OCR is turned off (LEXICON_OCR=false).")
            return
        if shutil.which("tesseract") is None:
            log.warning("tesseract was not found; scanned pages will not be searchable.")
            self.ocr_enabled = False
            return
        wanted = [code for code in self.s.ocr_langs.split("+") if code]
        try:
            out = subprocess.run(
                ["tesseract", "--list-langs"], capture_output=True, text=True, timeout=30
            ).stdout
            installed = {line.strip() for line in out.splitlines()[1:] if line.strip()}
        except (OSError, subprocess.SubprocessError):
            installed = set(wanted)
        usable = [code for code in wanted if code in installed]
        for code in wanted:
            if code not in installed:
                log.warning("OCR language %r is not installed in this image; skipping it.", code)
        if not usable:
            log.warning("None of the requested OCR languages are installed; OCR is off.")
            self.ocr_enabled = False
            return
        self.ocr_langs = "+".join(usable)
        log.info("OCR is on (languages: %s, %d workers).", self.ocr_langs, self.s.ocr_workers)

    # ------------------------------------------------------------------ queues

    def _enqueue(self, kind: str, doc_id: int) -> None:
        key = (kind, doc_id)
        with self._pending_lock:
            if key in self._pending:
                return
            self._pending.add(key)
        (self._index_q if kind == "i" else self._ocr_q).put(doc_id)

    def _done(self, kind: str, doc_id: int) -> None:
        with self._pending_lock:
            self._pending.discard((kind, doc_id))

    def snapshot(self) -> dict:
        return {
            "scanning": self.scanning,
            "last_scan": self.last_scan,
            "last_scan_error": self.last_scan_error,
            "ocr_enabled": self.ocr_enabled,
            "ocr_langs": self.ocr_langs if self.ocr_enabled else None,
        }

    # ------------------------------------------------------------------ scanning

    def _scan_loop(self) -> None:
        while not self.stop_event.is_set():
            self.scan()
            interval = self.s.scan_interval
            self.scan_event.wait(timeout=interval if interval > 0 else None)
            self.scan_event.clear()

    def scan(self) -> bool:
        if not self.scan_lock.acquire(blocking=False):
            return False
        self.scanning = True
        try:
            self._scan()
        except Exception as exc:  # keep the loop alive whatever happens
            log.exception("Library scan failed")
            self.last_scan_error = _short(exc)
        finally:
            self.last_scan = time.time()  # set before `scanning` clears, so readers never see "idle, never scanned"
            self.scanning = False
            self.scan_lock.release()
        return True

    def _scan(self) -> None:
        root = self.s.library
        if not root.is_dir():
            self.last_scan_error = f"The library folder {root} does not exist. Check the volume mount."
            log.error(self.last_scan_error)
            return
        self.last_scan_error = None

        walk_errors: list[OSError] = []
        found: dict[str, tuple[int, int]] = {}
        for dirpath, dirnames, filenames in os.walk(root, onerror=walk_errors.append):
            if self.stop_event.is_set():
                return
            dirnames[:] = sorted(d for d in dirnames if not d.startswith(".") and d not in IGNORED_DIRS)
            for name in filenames:
                if name.startswith(".") or not formats.is_supported(name):
                    continue
                full = os.path.join(dirpath, name)
                try:
                    st = os.stat(full)
                    rel = os.path.relpath(full, root).replace(os.sep, "/")
                    rel.encode("utf-8")
                except (OSError, UnicodeEncodeError):
                    log.warning("Skipping %r: unreadable or not a valid UTF-8 file name", full)
                    continue
                found[rel] = (st.st_size, st.st_mtime_ns)

        conn = self.db.conn()
        existing = {
            r["path"]: r
            for r in conn.execute("SELECT id, path, size, mtime_ns, status FROM documents")
        }
        first_import = not existing
        now = int(time.time())
        to_index: list[int] = []
        to_ocr: list[int] = []

        with conn:
            for rel, (size, mtime_ns) in found.items():
                row = existing.get(rel)
                if row is None:
                    folder, _, filename = rel.rpartition("/")
                    # On the very first import, "added" means the file's own date, so
                    # "Recently added" is meaningful. After that it means "when Lexicon saw it".
                    added = min(now, mtime_ns // 1_000_000_000) if first_import else now
                    cur = conn.execute(
                        """INSERT INTO documents (path, folder, filename, size, mtime_ns, status, added_at)
                           VALUES (?, ?, ?, ?, ?, 'queued', ?)""",
                        (rel, folder, filename, size, mtime_ns, added),
                    )
                    to_index.append(cur.lastrowid)
                elif row["size"] != size or row["mtime_ns"] != mtime_ns:
                    conn.execute(
                        "UPDATE documents SET size=?, mtime_ns=?, status='queued', error=NULL WHERE id=?",
                        (size, mtime_ns, row["id"]),
                    )
                    to_index.append(row["id"])
                elif row["status"] in ("queued", "indexing"):
                    to_index.append(row["id"])
                elif row["status"] == "ocr":
                    to_ocr.append(row["id"])

            missing = [row for path, row in existing.items() if path not in found]
            if missing:
                if walk_errors:
                    log.warning("Some folders could not be read, so %d missing files are kept for now.", len(missing))
                elif not found:
                    log.warning(
                        "The library looks empty, so the %d indexed documents are kept. "
                        "If the volume is not mounted, fix that; Lexicon will pick up where it left off.",
                        len(missing),
                    )
                else:
                    conn.executemany("DELETE FROM documents WHERE id=?", [(r["id"],) for r in missing])
                    for row in missing:
                        (self.s.thumbs_dir / f"{row['id']}.jpg").unlink(missing_ok=True)
                    log.info("Removed %d documents that no longer exist on disk.", len(missing))

        for doc_id in to_index:
            self._enqueue("i", doc_id)
        if self.ocr_enabled:
            for doc_id in to_ocr:
                self._enqueue("o", doc_id)
        if to_index:
            log.info("Scan found %d new or changed files.", len(to_index))

        # Converted copies only matter for the version of the file that is on record; drop the rest.
        keep = {
            formats.converted_name(r["path"], r["size"], r["mtime_ns"])
            for r in conn.execute("SELECT path, size, mtime_ns FROM documents")
            if formats.kind_of(r["path"]) not in (None, "pdf")
        }
        formats.forget_except(self.s.converted_dir, keep)

    # ------------------------------------------------------------------ phase 1: text

    def _index_loop(self) -> None:
        while not self.stop_event.is_set():
            try:
                doc_id = self._index_q.get(timeout=1)
            except queue.Empty:
                continue
            requeue = False
            try:
                requeue = self._index_doc(doc_id)
            except Exception as exc:
                log.exception("Indexing document %s failed", doc_id)
                self._set_error(doc_id, f"Indexing failed: {_short(exc)}")
            finally:
                self._done("i", doc_id)
            if requeue:
                self._enqueue("i", doc_id)

    def _set_error(self, doc_id: int, message: str) -> None:
        conn = self.db.conn()
        with conn:
            conn.execute(
                "UPDATE documents SET status='error', error=?, indexed_at=? WHERE id=?",
                (message, int(time.time()), doc_id),
            )

    def _index_doc(self, doc_id: int) -> bool:
        """Index one document. Returns True if it changed underneath us and should run again."""
        conn = self.db.conn()
        row = conn.execute(
            "SELECT path, size, mtime_ns FROM documents WHERE id=?", (doc_id,)
        ).fetchone()
        if row is None:
            return False
        size, mtime_ns = row["size"], row["mtime_ns"]
        with conn:
            conn.execute("UPDATE documents SET status='indexing', error=NULL WHERE id=?", (doc_id,))

        try:
            page_count, texts = self._extract(doc_id, row["path"], size, mtime_ns)
        except _Stopped:
            return False
        except _Unreadable as exc:
            with conn:
                cur = conn.execute(
                    """UPDATE documents SET status='error', error=?, page_count=0, ocr_total=0,
                              ocr_done=0, indexed_at=? WHERE id=? AND size=? AND mtime_ns=?""",
                    (str(exc), int(time.time()), doc_id, size, mtime_ns),
                )
                conn.execute("DELETE FROM pages WHERE doc_id=?", (doc_id,))
            return cur.rowcount == 0

        # Text and Word files carry their own text, so only a page with nothing on it is worth reading as a picture.
        threshold = {"text": 0, "docx": 1}.get(formats.kind_of(row["path"]), self.s.ocr_min_chars)
        needs_ocr = [len(t.strip()) < threshold for t in texts]
        pending = sum(needs_ocr)
        status = "ocr" if pending and self.ocr_enabled else "ready"
        try:
            with conn:
                cur = conn.execute(
                    """UPDATE documents SET page_count=?, status=?, ocr_total=?, ocr_done=0,
                              error=NULL, indexed_at=? WHERE id=? AND size=? AND mtime_ns=?""",
                    (page_count, status, pending, int(time.time()), doc_id, size, mtime_ns),
                )
                if cur.rowcount == 0:
                    raise _Stale
                conn.execute("DELETE FROM pages WHERE doc_id=?", (doc_id,))
                conn.executemany(
                    "INSERT INTO pages (doc_id, page, text, source) VALUES (?, ?, ?, ?)",
                    (
                        (doc_id, number, text, "pending" if needs else "text")
                        for number, (text, needs) in enumerate(zip(texts, needs_ocr), start=1)
                    ),
                )
        except _Stale:
            return True

        if status == "ocr":
            self._enqueue("o", doc_id)
        return False

    def _view_path(self, rel: str, size: int, mtime_ns: int):
        """The PDF to read for a document: the file itself, or its converted copy."""
        return formats.ensure_pdf(self.s.converted_dir, self.s.library / rel, rel, size, mtime_ns)

    def _extract(self, doc_id: int, rel: str, size: int, mtime_ns: int) -> tuple[int, list[str]]:
        try:
            path = self._view_path(rel, size, mtime_ns)
        except ConversionError as exc:
            raise _Unreadable(str(exc)) from exc
        try:
            with FITZ_LOCK:
                doc = pymupdf.open(path)
        except Exception as exc:
            raise _Unreadable(f"Can't open this file: {_short(exc)}") from exc
        try:
            with FITZ_LOCK:
                if doc.needs_pass:
                    raise _Unreadable("This PDF is password protected.")
                if doc.page_count == 0:
                    raise _Unreadable("This file has no pages.")
                page_count = doc.page_count
                self._make_thumbnail(doc, doc_id)
            texts: list[str] = []
            for index in range(page_count):
                if self.stop_event.is_set():
                    raise _Stopped
                with FITZ_LOCK:
                    try:
                        texts.append(_clean(doc[index].get_text("text")))
                    except Exception:
                        texts.append("")
            return page_count, texts
        finally:
            with FITZ_LOCK:
                try:
                    doc.close()
                except Exception:
                    pass

    def _make_thumbnail(self, doc, doc_id: int) -> None:
        try:
            if doc.page_count == 0:
                return
            page = doc[0]
            width = page.rect.width
            if width <= 0:
                return
            zoom = min(THUMB_WIDTH / width, 4.0)
            pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
            data = pix.tobytes("jpeg", jpg_quality=82)
            target = self.s.thumbs_dir / f"{doc_id}.jpg"
            tmp = target.with_suffix(".tmp")
            tmp.write_bytes(data)
            tmp.replace(target)
        except Exception as exc:
            log.debug("No thumbnail for document %s: %s", doc_id, exc)

    # ------------------------------------------------------------------ phase 2: OCR

    def _ocr_loop(self) -> None:
        while not self.stop_event.is_set():
            try:
                doc_id = self._ocr_q.get(timeout=1)
            except queue.Empty:
                continue
            try:
                self._ocr_doc(doc_id)
            except Exception as exc:
                log.exception("OCR of document %s failed", doc_id)
                conn = self.db.conn()
                with conn:
                    conn.execute(
                        "UPDATE documents SET status='ready', error=? WHERE id=? AND status='ocr'",
                        (f"OCR stopped early: {_short(exc)}", doc_id),
                    )
            finally:
                self._done("o", doc_id)

    def _ocr_doc(self, doc_id: int) -> None:
        conn = self.db.conn()
        row = conn.execute(
            "SELECT path, size, mtime_ns, status FROM documents WHERE id=?", (doc_id,)
        ).fetchone()
        if row is None or row["status"] != "ocr":
            return
        size, mtime_ns = row["size"], row["mtime_ns"]
        todo = conn.execute(
            "SELECT page, text FROM pages WHERE doc_id=? AND source='pending' ORDER BY page",
            (doc_id,),
        ).fetchall()

        try:
            view = self._view_path(row["path"], size, mtime_ns)
            with FITZ_LOCK:
                doc = pymupdf.open(view)
        except ConversionError as exc:
            raise RuntimeError(str(exc)) from exc
        try:
            for item in todo:
                if self.stop_event.is_set():
                    return
                cur = conn.execute(
                    "SELECT status, size, mtime_ns FROM documents WHERE id=?", (doc_id,)
                ).fetchone()
                if cur is None or cur["status"] != "ocr" or (cur["size"], cur["mtime_ns"]) != (size, mtime_ns):
                    return  # file changed or was removed; the new version gets its own pass
                png = self._render_png(doc, item["page"] - 1)
                text = self._tesseract(png) if png else ""
                if not text.strip():
                    text = item["text"]
                with conn:
                    conn.execute(
                        "UPDATE pages SET text=?, source='ocr' WHERE doc_id=? AND page=? AND source='pending'",
                        (text, doc_id, item["page"]),
                    )
                    conn.execute("UPDATE documents SET ocr_done = ocr_done + 1 WHERE id=?", (doc_id,))
            with conn:
                conn.execute(
                    "UPDATE documents SET status='ready' WHERE id=? AND status='ocr' AND size=? AND mtime_ns=?",
                    (doc_id, size, mtime_ns),
                )
        finally:
            with FITZ_LOCK:
                try:
                    doc.close()
                except Exception:
                    pass

    def _render_png(self, doc, index: int) -> bytes | None:
        try:
            with FITZ_LOCK:
                page = doc[index]
                longest = max(page.rect.width, page.rect.height, 1)
                dpi = max(72, min(self.s.ocr_dpi, int(72 * MAX_OCR_SIDE_PX / longest)))
                pix = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY, alpha=False)
                return pix.tobytes("png")
        except Exception as exc:
            log.warning("Could not render page %d for OCR: %s", index + 1, exc)
            return None

    def words_on_page(self, pdf, number: int, key: str) -> dict | None:
        """Every word Tesseract reads on one page and where it is, for Find on scanned pages.

        Worked out the first time a page is asked for and kept in the config folder (the library is never
        written to). `key` says which version of which file this is, so a changed file starts fresh.
        """
        if not self.ocr_enabled:
            return None
        safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in f"{key}-{self.ocr_langs}")
        cache = self.s.config / "ocr-words" / f"{safe}-{number}.json"
        try:
            return json.loads(cache.read_text("utf-8"))
        except (OSError, ValueError):
            pass
        with self._words_locks_lock:
            lock = self._words_locks.setdefault(str(cache), threading.Lock())
        try:
            with lock:  # two people looking at the same page share one read
                try:
                    return json.loads(cache.read_text("utf-8"))
                except (OSError, ValueError):
                    pass
                with self._words_slots:
                    with FITZ_LOCK:
                        doc = pymupdf.open(pdf)
                    try:
                        png = self._render_png(doc, number - 1)
                    finally:
                        with FITZ_LOCK:
                            doc.close()
                    if not png:
                        return None
                    read = parse_tsv(self._tesseract(png, "tsv"))
                if read is None:
                    return None
                try:
                    cache.parent.mkdir(parents=True, exist_ok=True)
                    tmp = cache.with_suffix(".tmp")
                    tmp.write_text(json.dumps(read, separators=(",", ":")), "utf-8")
                    tmp.replace(cache)
                except OSError as exc:
                    log.warning("Could not keep the word positions for page %d: %s", number, exc)
                return read
        finally:
            with self._words_locks_lock:
                self._words_locks.pop(str(cache), None)

    def _tesseract(self, png: bytes, output: str = "") -> str:
        try:
            proc = subprocess.run(
                ["tesseract", "stdin", "stdout", "-l", self.ocr_langs, *([output] if output else [])],
                input=png,
                capture_output=True,
                timeout=300,
                # One thread per Tesseract process: parallelism comes from the worker pool.
                env={**os.environ, "OMP_THREAD_LIMIT": "1"},
            )
        except subprocess.TimeoutExpired:
            log.warning("Tesseract timed out on a page; skipping it.")
            return ""
        except OSError as exc:
            log.warning("Could not run tesseract: %s", exc)
            return ""
        if proc.returncode != 0:
            log.warning("Tesseract failed: %s", proc.stderr.decode("utf-8", "replace").strip()[-200:])
            return ""
        return _clean(proc.stdout.decode("utf-8", "replace"))
