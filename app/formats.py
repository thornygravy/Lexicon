"""Which files Lexicon understands, and how the ones that aren't PDFs become something it can read.

Everything Lexicon does (search, OCR, thumbnails, the page reader) works on PDFs, so a Word file, a
picture or a text file is first turned into a PDF "view" of itself. The view is made once and kept in
the config folder (`converted/`), keyed by the file's path, size and modification time, so it is rebuilt
when the original changes and can be deleted at any time. The original is never touched: the library
can stay mounted read-only, and Download always gives back the real file.
"""

from __future__ import annotations

import hashlib
import html
import io
import logging
import mimetypes
import os
import textwrap
import threading
import time
from pathlib import Path

import pymupdf

log = logging.getLogger("lexicon.formats")

# PyMuPDF is not safe to call from several threads at once, so every call into it holds this lock.
# (Tesseract runs as its own process, outside the lock, which is where the OCR parallelism comes from.)
FITZ_LOCK = threading.RLock()

# extension -> kind. Adding a format starts here, then gets a converter below.
KINDS = {
    ".pdf": "pdf",
    ".docx": "docx",
    ".png": "image",
    ".jpg": "image",
    ".jpeg": "image",
    ".txt": "text",
}
MEDIA_TYPES = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".txt": "text/plain; charset=utf-8",
}
KIND_LABELS = {"pdf": "PDF", "docx": "Word document", "image": "image", "text": "text file"}

MAX_DOCX_BYTES = 64 * 1024 * 1024
MAX_TEXT_BYTES = 8 * 1024 * 1024
MAX_PAGES = 3000  # a safety stop for runaway layouts

# Word and text files are laid out on a page the shape of a paperback, not a sheet of Letter or A4. Lexicon only
# uses the result to show the document, and on a phone a narrower page means bigger, easier-to-read type.
PAGE = pymupdf.Rect(0, 0, 396, 612)  # 5.5 x 8.5 inches
MARGIN = 36
TEXT_COLUMNS = 52  # characters per line of a text file at the size used below (10 pt monospace, 6 pt per character)


class ConversionError(Exception):
    """The file can't be turned into a readable PDF. The message is shown to the person."""


def extension(name: str) -> str:
    return os.path.splitext(name)[1].lower()


def kind_of(name: str) -> str | None:
    return KINDS.get(extension(name))


def is_supported(name: str) -> bool:
    return extension(name) in KINDS


def media_type(name: str) -> str:
    return MEDIA_TYPES.get(extension(name)) or mimetypes.guess_type(name)[0] or "application/octet-stream"


# Raise this when the layout code changes, so copies made by an older version are rebuilt instead of reused.
CONVERTER_VERSION = 1


def converted_name(rel: str, size: int, mtime_ns: int) -> str:
    key = f"v{CONVERTER_VERSION}|{rel}|{size}|{mtime_ns}"
    return hashlib.sha1(key.encode("utf-8", "surrogatepass")).hexdigest()[:24] + ".pdf"


# --------------------------------------------------------------------------- converters

_DOCX_CSS = """
body { font-family: serif; font-size: 12pt; line-height: 1.35; }
h1 { font-size: 22pt; margin: 14pt 0 6pt; }
h1.title { font-size: 28pt; margin: 0 0 10pt; }
h2 { font-size: 17pt; margin: 12pt 0 5pt; }
h3 { font-size: 14pt; margin: 10pt 0 4pt; }
h4, h5, h6 { font-size: 12pt; margin: 8pt 0 3pt; }
p { margin: 0 0 8pt; }
p.subtitle { font-size: 15pt; color: #555555; }
blockquote { margin: 0 0 8pt 20pt; }
table { border-collapse: collapse; margin: 6pt 0 10pt; }
td, th { border: 0.6pt solid #777777; padding: 3pt 5pt; }
th { background-color: #eeeeee; }
img { max-width: 100%; }
"""

_DOCX_STYLES = "\n".join(
    [
        "p[style-name='Title'] => h1.title:fresh",
        "p[style-name='Subtitle'] => p.subtitle:fresh",
        "u => u",
    ]
)

_TEXT_CSS = """
pre { font-family: monospace; font-size: 10pt; line-height: 1.3; white-space: pre-wrap; margin: 0; }
"""


def _story_to_pdf(html_text: str, css: str, archive=None) -> bytes:
    """Lay HTML out on Letter pages with PyMuPDF's Story and return the PDF bytes."""
    with FITZ_LOCK:
        story = pymupdf.Story(html=html_text, user_css=css, archive=archive)
        buf = io.BytesIO()
        writer = pymupdf.DocumentWriter(buf)
        where = PAGE + (MARGIN, MARGIN, -MARGIN, -MARGIN)
        more, pages = 1, 0
        while more:
            device = writer.begin_page(PAGE)
            more, _ = story.place(where)
            story.draw(device)
            writer.end_page()
            pages += 1
            if pages >= MAX_PAGES:
                break
        writer.close()
    return buf.getvalue()


def _docx_to_pdf(path: Path) -> bytes:
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise ConversionError(f"Can't read this file: {exc.strerror or exc}") from exc
    if size > MAX_DOCX_BYTES:
        raise ConversionError(f"This Word file is larger than {MAX_DOCX_BYTES // (1024 * 1024)} MB.")
    with open(path, "rb") as fh:
        head = fh.read(8)
    if head.startswith(b"\xd0\xcf\x11\xe0"):
        raise ConversionError("This Word file is password protected or saved in the old .doc format.")

    import mammoth  # imported here so a missing package only affects Word files

    images: dict[str, bytes] = {}

    def keep_image(image) -> dict:
        with image.open() as fh:
            data = fh.read()
        ext = (mimetypes.guess_extension(image.content_type or "") or ".png").lstrip(".")
        name = f"image{len(images)}.{ext}"
        images[name] = data
        return {"src": name}

    try:
        with open(path, "rb") as fh:
            result = mammoth.convert_to_html(
                fh, style_map=_DOCX_STYLES, convert_image=mammoth.images.img_element(keep_image)
            )
        archive = pymupdf.Archive()
        for name, data in images.items():
            archive.add(data, name)
        return _story_to_pdf(result.value or "<p></p>", _DOCX_CSS, archive)
    except ConversionError:
        raise
    except Exception as exc:  # mammoth chokes on some files; PyMuPDF's own reader is rougher but forgiving
        log.info("Falling back to PyMuPDF's reader for %s: %s", path.name, exc)
    try:
        with FITZ_LOCK:
            doc = pymupdf.open(path)
            try:
                doc.layout(rect=PAGE, fontsize=12)
                return doc.convert_to_pdf()
            finally:
                doc.close()
    except Exception as exc:
        raise ConversionError(f"Can't read this Word file: {_first_line(exc)}") from exc


def _decode_text(raw: bytes) -> str:
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16", "replace")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1252", "replace")  # what a "plain text" file from Windows usually is


def _text_to_pdf(path: Path) -> bytes:
    try:
        size = path.stat().st_size
        if size > MAX_TEXT_BYTES:
            raise ConversionError(f"This text file is larger than {MAX_TEXT_BYTES // (1024 * 1024)} MB.")
        raw = path.read_bytes()
    except OSError as exc:
        raise ConversionError(f"Can't read this file: {exc.strerror or exc}") from exc
    text = _decode_text(raw).replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n")
    lines: list[str] = []
    for line in text.expandtabs(4).split("\n"):
        # Break at spaces where possible, and inside a long run (a URL, a blob of base64) where not,
        # because the layout can't wrap those itself and would cut them off at the page edge.
        lines.extend(
            textwrap.wrap(
                line, TEXT_COLUMNS, drop_whitespace=False, break_long_words=True,
                break_on_hyphens=False, replace_whitespace=False,
            ) or [""]
        )
    return _story_to_pdf(f"<pre>{html.escape(chr(10).join(lines))}</pre>", _TEXT_CSS)


def _image_to_pdf(path: Path) -> bytes:
    try:
        with FITZ_LOCK:
            img = pymupdf.open(path)
            try:
                if img.page_count < 1:
                    raise ConversionError("This image has nothing to show.")
                return img.convert_to_pdf()
            finally:
                img.close()
    except ConversionError:
        raise
    except Exception as exc:
        raise ConversionError(f"Can't read this image: {_first_line(exc)}") from exc


def _first_line(exc: BaseException) -> str:
    return (str(exc).strip().splitlines() or [type(exc).__name__])[0][:160]


_CONVERTERS = {"docx": _docx_to_pdf, "text": _text_to_pdf, "image": _image_to_pdf}
_CONVERT_LOCK = threading.Lock()


def ensure_pdf(converted_dir: Path, source: Path, rel: str, size: int, mtime_ns: int) -> Path:
    """The PDF to read for `source`: the file itself if it is a PDF, otherwise its cached conversion."""
    kind = kind_of(rel)
    if kind == "pdf" or kind is None:
        return source
    target = converted_dir / converted_name(rel, size, mtime_ns)
    if target.exists():
        return target
    with _CONVERT_LOCK:
        if target.exists():  # another thread finished it while we waited
            return target
        data = _CONVERTERS[kind](source)
        converted_dir.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(".tmp")
        tmp.write_bytes(data)
        tmp.replace(target)
    return target


def forget_except(converted_dir: Path, keep: set[str]) -> int:
    """Delete cached conversions that no document refers to any more. Returns how many were removed."""
    removed = 0
    try:
        entries = list(converted_dir.iterdir())
    except OSError:
        return 0
    now = time.time()
    for entry in entries:
        if entry.name in keep:
            continue
        try:
            if entry.suffix == ".tmp":  # a conversion in flight; only clear out leftovers from a crash
                if now - entry.stat().st_mtime < 3600:
                    continue
            entry.unlink()
            removed += 1
        except OSError:
            pass
    return removed
