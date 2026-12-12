"""Page pictures for Lexicon's own reader.

Phones can't be relied on to show a PDF inside a page: iOS draws the first page at its own size and
won't scroll or flip, and Android browsers offer a download instead. So the reader asks the server for
each page as a JPEG that is already the width of the screen, and stacks them in a normal scrolling page.
"""

from __future__ import annotations

import logging
import threading
from collections import OrderedDict
from pathlib import Path

import pymupdf

from .formats import FITZ_LOCK
from .search import highlight_terms

log = logging.getLogger("lexicon.pages")

MIN_WIDTH, MAX_WIDTH = 200, 2400
MAX_SIDE_PX = 6000  # a poster-sized page never gets drawn bigger than this, whatever width was asked for
JPEG_QUALITY = 80
HIGHLIGHT = (1.0, 0.86, 0.2)

_layouts: "OrderedDict[tuple[str, int, int], list[list[float]]]" = OrderedDict()
_layouts_lock = threading.Lock()


class PageError(Exception):
    """The page can't be drawn."""


def layout(pdf: Path) -> list[list[float]]:
    """Page sizes in points, run-length encoded as [width, height, count] so a long book stays small."""
    st = pdf.stat()
    key = (str(pdf), st.st_size, st.st_mtime_ns)
    with _layouts_lock:
        hit = _layouts.get(key)
        if hit is not None:
            _layouts.move_to_end(key)
            return hit
    runs: list[list[float]] = []
    with FITZ_LOCK:
        doc = pymupdf.open(pdf)
        try:
            for index in range(doc.page_count):
                rect = doc.load_page(index).rect
                size = [round(rect.width, 1), round(rect.height, 1)]
                if runs and runs[-1][:2] == size:
                    runs[-1][2] += 1
                else:
                    runs.append([*size, 1])
        finally:
            doc.close()
    with _layouts_lock:
        _layouts[key] = runs
        while len(_layouts) > 64:
            _layouts.popitem(last=False)
    return runs


def render(pdf: Path, number: int, width: int, query: str = "") -> bytes:
    """Page `number` (1-based) as a JPEG about `width` pixels wide, with search matches highlighted."""
    width = max(MIN_WIDTH, min(MAX_WIDTH, width))
    with FITZ_LOCK:
        doc = pymupdf.open(pdf)
        try:
            if number < 1 or number > doc.page_count:
                raise PageError("That page doesn't exist.")
            page = doc.load_page(number - 1)
            rect = page.rect
            if rect.width <= 0 or rect.height <= 0:
                raise PageError("That page is empty.")
            zoom = min(width / rect.width, MAX_SIDE_PX / max(rect.width, rect.height))
            if query:
                for term in highlight_terms(query):
                    quads = page.search_for(term, quads=True)
                    if quads:
                        annot = page.add_highlight_annot(quads)
                        annot.set_colors(stroke=HIGHLIGHT)
                        annot.update()
            pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False, annots=True)
            return pix.tobytes("jpeg", jpg_quality=JPEG_QUALITY)
        except PageError:
            raise
        except Exception as exc:
            raise PageError(f"Can't draw this page: {exc}") from exc
        finally:
            doc.close()
