"""Works out which PDFs belong in which category.

A category matches a PDF when any of these is true:
  - its name, or one of its keywords, appears as a whole word or phrase in the PDF's file name or
    folder names ("brake" matches "Brake Service.pdf" and "Brakes/..." but not "Brakeman.pdf");
  - the category also looks inside the PDFs, and one of those words is in the PDF's text, including
    text that OCR has read from scans;
  - it was put there by hand.
A PDF can be kept out of a category by hand too. Hand-picked choices always win over the automatic ones.
"""

from __future__ import annotations

import re
import sqlite3
import threading
import time
from dataclasses import dataclass, field

from .db import Database
from .userdata import UserData

_NON_WORD = re.compile(r"[\W_]+", re.UNICODE)
CACHE_SECONDS = 30  # text matches change as OCR finishes pages, so don't trust a result for long


def normalize(text: str) -> str:
    """'Manuals/Dishwasher_Manual-2019.pdf' -> 'manuals dishwasher manual 2019 pdf'"""
    return _NON_WORD.sub(" ", text.casefold()).strip()


def effective_keywords(category: dict) -> list[str]:
    """The category's name counts as a keyword, so a new category finds its own name straight away."""
    seen: set[str] = set()
    out: list[str] = []
    for word in [category["name"], *category["keywords"]]:
        key = word.casefold()
        if key not in seen:
            seen.add(key)
            out.append(word)
    return out


def name_pattern(keywords: list[str]) -> re.Pattern | None:
    """A regex for whole words in already-normalized text. A trailing s or es is allowed ('stereo' finds 'stereos')."""
    alternatives = []
    for word in keywords:
        tokens = normalize(word).split()
        if tokens:
            alternatives.append(r"(?<!\w)" + " ".join(re.escape(t) for t in tokens) + r"(?:e?s)?(?!\w)")
    return re.compile("|".join(alternatives)) if alternatives else None


def fts_expression(keywords: list[str]) -> str | None:
    """Every keyword as a quoted phrase, ORed together. Quoting stops any character being read as an FTS5 operator."""
    phrases = ['"' + w.replace('"', " ") + '"' for w in keywords if re.search(r"\w", w, re.UNICODE)]
    return " OR ".join(phrases) if phrases else None


def text_matches(conn: sqlite3.Connection, keywords: list[str], doc_id: int | None = None) -> set[int]:
    expr = fts_expression(keywords)
    if expr is None:
        return set()
    sql = "SELECT DISTINCT p.doc_id AS id FROM pages_fts JOIN pages p ON p.id = pages_fts.rowid WHERE pages_fts MATCH ?"
    args: list = [expr]
    if doc_id is not None:
        sql += " AND p.doc_id = ?"
        args.append(doc_id)
    try:
        return {r["id"] for r in conn.execute(sql, args)}
    except sqlite3.OperationalError:
        return set()


@dataclass
class Membership:
    by_category: dict[int, set[int]] = field(default_factory=dict)  # category id -> document ids
    uncategorized: set[int] = field(default_factory=set)


class Categorizer:
    def __init__(self, db: Database, userdata: UserData):
        self.db = db
        self.userdata = userdata
        self._lock = threading.Lock()
        self._cached: tuple[tuple, float, Membership] | None = None

    # ------------------------------------------------------------------ rules

    def _rule_ids(self, conn, category: dict, normalized: dict[int, str]) -> set[int]:
        words = effective_keywords(category)
        pattern = name_pattern(words)
        ids = {i for i, text in normalized.items() if pattern.search(text)} if pattern else set()
        if category["in_text"]:
            ids |= text_matches(conn, words)
        return ids

    def rule_matches(self, category: dict, doc_id: int, path: str) -> bool:
        """Would this category take this one PDF on its own, ignoring hand-picked choices?"""
        words = effective_keywords(category)
        pattern = name_pattern(words)
        if pattern and pattern.search(normalize(path)):
            return True
        return bool(category["in_text"] and text_matches(self.db.conn(), words, doc_id))

    # ------------------------------------------------------------------ membership

    def membership(self) -> Membership:
        conn = self.db.conn()
        docs, newest = conn.execute("SELECT COUNT(*), COALESCE(MAX(indexed_at), 0) FROM documents").fetchone()
        stamp = (docs, newest, self.userdata.revision)
        with self._lock:
            if self._cached and self._cached[0] == stamp and time.monotonic() - self._cached[1] < CACHE_SECONDS:
                return self._cached[2]
        rows = conn.execute("SELECT id, path FROM documents").fetchall()
        normalized = {r["id"]: normalize(r["path"]) for r in rows}
        path_to_id = {r["path"]: r["id"] for r in rows}
        result = Membership()
        for category in self.userdata.categories():
            ids = self._rule_ids(conn, category, normalized)
            for path, mode in self.userdata.overrides(category["id"]).items():
                doc_id = path_to_id.get(path)
                if doc_id is None:
                    continue
                if mode == "in":
                    ids.add(doc_id)
                else:
                    ids.discard(doc_id)
            result.by_category[category["id"]] = ids
        covered: set[int] = set().union(*result.by_category.values()) if result.by_category else set()
        result.uncategorized = set(normalized) - covered
        with self._lock:
            self._cached = (stamp, time.monotonic(), result)
        return result

    # ------------------------------------------------------------------ one document

    def for_document(self, doc_id: int, path: str) -> list[dict]:
        """Every category with whether this PDF is in it and why: 'rule', 'manual', or None."""
        member = self.membership()
        out = []
        for category in self.userdata.categories():
            inside = doc_id in member.by_category.get(category["id"], ())
            mode = self.userdata.overrides(category["id"]).get(path)
            out.append({
                "id": category["id"],
                "name": category["name"],
                "member": inside,
                "how": ("manual" if mode == "in" else "rule") if inside else None,
                "kept_out": mode == "out",
            })
        return out

    def set_member(self, category: dict, doc_id: int, path: str, member: bool) -> None:
        """Put a PDF in, or keep it out. If that is what the rules would do anyway, the hand-picked choice is dropped."""
        if member == self.rule_matches(category, doc_id, path):
            self.userdata.set_override(category["id"], path, None)
        else:
            self.userdata.set_override(category["id"], path, "in" if member else "out")
