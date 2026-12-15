"""Find inside one document, like Ctrl+F in a PDF viewer, but it works in Lexicon's own page reader too.

A search finds every place a typed word or phrase appears and says where on the page it is, as fractions of
the page's width and height, so the reader can draw a box over the picture at any size. It matches the text
exactly as typed, ignoring capital letters (no word stemming, unlike the library search), which is what a
browser's Find does.

Pages with a text layer are searched with PyMuPDF. Scanned pages have no text layer, so the boxes come from
Tesseract's word positions instead; the page list and counts for those come from the text OCR already stored,
and the boxes are worked out for a page only when someone looks at it (see `Indexer.words_on_page`).
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Iterable

import pymupdf

from .formats import FITZ_LOCK

MAX_MATCHES = 1000  # past this the list stops growing ("1000+"), so a single letter can't make a huge answer
_NOT_ALNUM = re.compile(r"[\W_]+", re.UNICODE)

Rect = list  # [x0, y0, x1, y1], each 0..1


def clean_query(query: str) -> str:
    return " ".join(query.split())


def _loose(text: str) -> str:
    """Letters and digits only, lower-cased: a cheap test that can only err by letting a page through."""
    return _NOT_ALNUM.sub("", text.casefold())


def _unit(value: float) -> float:
    return round(max(0.0, min(1.0, value)), 4)


def merge_overlaps(rects: list[Rect]) -> list[Rect]:
    """One box per place on the page. Some PDFs print text twice (fake bold, a shadow, an invisible OCR layer
    under the visible words), and every copy would otherwise count as its own match at the same spot."""
    if len(rects) < 2:
        return rects
    order = sorted(range(len(rects)), key=lambda i: (rects[i][1], rects[i][0]))
    merged: list[list] = []  # [first index, x0, y0, x1, y1]
    active: list[list] = []  # the merged boxes that reach down to the one being looked at
    for i in order:
        x0, y0, x1, y1 = rects[i]
        active = [m for m in active if m[4] > y0]
        area = (x1 - x0) * (y1 - y0)
        for m in active:
            w = min(x1, m[3]) - max(x0, m[1])
            h = min(y1, m[4]) - max(y0, m[2])
            if w > 0 and h > 0 and w * h >= 0.3 * min(area, (m[3] - m[1]) * (m[4] - m[2])):
                m[0] = min(m[0], i)
                m[1], m[2], m[3], m[4] = min(m[1], x0), min(m[2], y0), max(m[3], x1), max(m[4], y1)
                break
        else:
            box = [i, x0, y0, x1, y1]
            merged.append(box)
            active.append(box)
    merged.sort(key=lambda m: m[0])  # back to the order the search found them in
    return [m[1:] for m in merged]


def text_rects(page, query: str) -> list[Rect]:
    """Where `query` appears on a page that has a text layer, in the page as it is drawn (turned, cropped)."""
    hits = page.search_for(query)
    if not hits:
        return []
    matrix = page.rotation_matrix
    width, height = page.rect.width, page.rect.height
    if width <= 0 or height <= 0:
        return []
    out: list[Rect] = []
    for hit in hits:
        r = hit * matrix
        r.normalize()
        out.append([_unit(r.x0 / width), _unit(r.y0 / height), _unit(r.x1 / width), _unit(r.y1 / height)])
    return merge_overlaps(out)


def parse_tsv(tsv: str) -> dict | None:
    """Tesseract's `tsv` output as {"w", "h", "words": [[line, left, top, width, height, text], ...]}."""
    words: list[list] = []
    size = [0, 0]
    lines: dict[tuple, int] = {}
    for row in tsv.splitlines()[1:]:
        cols = row.split("\t")
        if len(cols) < 12:
            continue
        try:
            level = int(cols[0])
            left, top, width, height = (int(c) for c in cols[6:10])
            conf = float(cols[10])
        except ValueError:
            continue
        if level == 1:
            size = [width, height]
        elif level == 5 and conf >= 0 and cols[11].strip():
            line = lines.setdefault((cols[2], cols[3], cols[4]), len(lines))
            words.append([line, left, top, width, height, cols[11].strip()])
    if not size[0] or not size[1]:
        return None
    return {"w": size[0], "h": size[1], "words": words}


def word_rects(read: dict, query: str) -> list[Rect]:
    """Where `query` appears among the words Tesseract read on a page. A match that wraps onto a second line
    comes back as one box per line."""
    needle = clean_query(query).casefold()
    words = read.get("words") or []
    if not needle or not words:
        return []
    page_w, page_h = float(read["w"]), float(read["h"])
    texts = [w[5].casefold() for w in words]
    starts: list[int] = []
    pos = 0
    for t in texts:
        starts.append(pos)
        pos += len(t) + 1
    haystack = " ".join(texts)

    out: list[Rect] = []
    at = 0
    while True:
        s = haystack.find(needle, at)
        if s < 0 or len(out) >= MAX_MATCHES:
            break
        e = s + len(needle)
        at = e
        # the words this match touches, and how far into the first and last one it runs
        first = _word_at(starts, s)
        pieces: dict[int, list[float]] = {}
        for i in range(first, len(words)):
            a = starts[i]
            b = a + len(texts[i])
            if a >= e:
                break
            if b <= s:
                continue
            _line, left, top, width, height, _text = words[i]
            lo = (max(s, a) - a) / max(1, b - a)
            hi = (min(e, b) - a) / max(1, b - a)
            x0, x1 = left + width * lo, left + width * hi
            y0, y1 = top, top + height
            box = pieces.get(words[i][0])
            if box is None:
                pieces[words[i][0]] = [x0, y0, x1, y1]
            else:
                box[0], box[1] = min(box[0], x0), min(box[1], y0)
                box[2], box[3] = max(box[2], x1), max(box[3], y1)
        for x0, y0, x1, y1 in pieces.values():
            out.append([_unit(x0 / page_w), _unit(y0 / page_h), _unit(x1 / page_w), _unit(y1 / page_h)])
    return merge_overlaps(out)


def _word_at(starts: list[int], offset: int) -> int:
    lo, hi = 0, len(starts) - 1
    while lo < hi:
        mid = (lo + hi + 1) >> 1
        if starts[mid] <= offset:
            lo = mid
        else:
            hi = mid - 1
    return lo


def _count_in_text(text: str, query: str) -> int:
    """How often the query is in some stored page text (used for scanned pages, before their boxes are known)."""
    flat = " ".join(text.split()).casefold()
    needle = clean_query(query).casefold()
    exact = flat.count(needle) if needle else 0
    if exact:
        return exact
    return 1 if _loose(query) and _loose(query) in _loose(text) else 0


def search_document(pdf: Path, pages: Iterable, query: str) -> dict:
    """Every page of `pdf` the query appears on.

    `pages` are the stored rows (page, source, text). Pages with a text layer come back with their boxes;
    scanned pages come back with `rects: None` and a count from the OCR text, to be filled in on demand.
    """
    query = clean_query(query)
    result: dict = {"q": query, "total": 0, "truncated": False, "pages": []}
    loose = _loose(query)
    if not query:
        return result

    doc = None
    try:
        for row in pages:
            if result["total"] >= MAX_MATCHES:
                result["truncated"] = True
                break
            number, source, text = row["page"], row["source"], row["text"] or ""
            if source == "ocr":
                count = _count_in_text(text, query)
                if count:
                    result["pages"].append({"page": number, "count": count, "rects": None})
                    result["total"] += count
                continue
            # Pages whose stored text can't contain the query are skipped without opening them.
            if loose and loose not in _loose(text):
                continue
            with FITZ_LOCK:
                if doc is None:
                    doc = pymupdf.open(pdf)
                if number < 1 or number > doc.page_count:
                    continue
                rects = text_rects(doc.load_page(number - 1), query)
            if rects:
                result["pages"].append({"page": number, "count": len(rects), "rects": rects})
                result["total"] += len(rects)
    finally:
        if doc is not None:
            with FITZ_LOCK:
                doc.close()
    return result


def page_rects(pdf: Path, number: int, query: str) -> list[Rect]:
    """The boxes for one page that has a text layer."""
    query = clean_query(query)
    if not query:
        return []
    with FITZ_LOCK:
        doc = pymupdf.open(pdf)
        try:
            if number < 1 or number > doc.page_count:
                return []
            return text_rects(doc.load_page(number - 1), query)
        finally:
            doc.close()
