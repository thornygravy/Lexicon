"""Everything a person sets up in Lexicon: settings, categories and hand-picked placements.

It lives in /config/library.json, apart from the search index (lexicon.db). The index can be
deleted and rebuilt whenever you like; this file is the one worth backing up.

Placements are remembered by file path, not by database id, so they survive an index rebuild.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from pathlib import Path

log = logging.getLogger("lexicon")

VIEWS = ("folders", "categories")
DEFAULT_SETTINGS = {
    "default_view": "folders",   # which view opens first: folders | categories
    "expand_results": False,     # search results show their preview without pressing See
}
MAX_CATEGORIES = 200
MAX_KEYWORDS = 60
MAX_NAME = 60
MAX_KEYWORD = 80


class Invalid(ValueError):
    """The request can't be applied as sent. The message is meant to be shown to the person."""


class Conflict(Invalid):
    """The request clashes with something that already exists."""


def parse_keywords(value) -> list[str]:
    """Accepts a list or a block of text (one per line, or separated by commas)."""
    if value is None:
        return []
    items = re.split(r"[\n,;]+", value) if isinstance(value, str) else [str(v) for v in value]
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        word = " ".join(item.split())
        if not word or word.casefold() in seen:
            continue
        if len(word) > MAX_KEYWORD:
            raise Invalid(f"Keywords can be up to {MAX_KEYWORD} characters long.")
        seen.add(word.casefold())
        out.append(word)
    if len(out) > MAX_KEYWORDS:
        raise Invalid(f"A category can have up to {MAX_KEYWORDS} keywords.")
    return out


def clean_name(value) -> str:
    name = " ".join(str(value or "").split())
    if not name:
        raise Invalid("Give the category a name.")
    if len(name) > MAX_NAME:
        raise Invalid(f"Category names can be up to {MAX_NAME} characters long.")
    return name


class UserData:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.RLock()
        self.revision = 0  # bumps on every change to categories or placements, so cached results know to refresh
        self._data = self._load()

    # ------------------------------------------------------------------ storage

    def _blank(self) -> dict:
        return {"version": 1, "next_id": 1, "settings": dict(DEFAULT_SETTINGS), "categories": [], "overrides": []}

    def _load(self) -> dict:
        data = self._blank()
        if not self.path.is_file():
            return data
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("not an object")
        except (OSError, ValueError) as exc:
            backup = self.path.with_name(f"{self.path.name}.broken-{int(time.time())}")
            try:
                self.path.replace(backup)
            except OSError:
                backup = self.path
            log.error("Couldn't read %s (%s). Starting with default settings; the old file was kept as %s.", self.path, exc, backup)
            return data
        saved = raw.get("settings") if isinstance(raw.get("settings"), dict) else {}
        if saved.get("default_view") in VIEWS:
            data["settings"]["default_view"] = saved["default_view"]
        if isinstance(saved.get("expand_results"), bool):
            data["settings"]["expand_results"] = saved["expand_results"]
        for c in raw.get("categories", []):
            try:
                data["categories"].append({
                    "id": int(c["id"]),
                    "name": clean_name(c["name"]),
                    "keywords": parse_keywords(c.get("keywords", [])),
                    "in_text": bool(c.get("in_text", False)),
                })
            except (KeyError, TypeError, ValueError):
                continue
        known = {c["id"] for c in data["categories"]}
        for o in raw.get("overrides", []):
            if isinstance(o, dict) and o.get("category") in known and isinstance(o.get("path"), str) and o.get("mode") in ("in", "out"):
                data["overrides"].append({"category": o["category"], "path": o["path"], "mode": o["mode"]})
        data["next_id"] = max([int(raw.get("next_id", 1))] + [i + 1 for i in known])
        return data

    def _save(self) -> None:
        self.revision += 1
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps(self._data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp, self.path)  # a crash mid-write can never leave half a file

    # ------------------------------------------------------------------ settings

    def settings(self) -> dict:
        with self._lock:
            return dict(self._data["settings"])

    def update_settings(self, patch: dict) -> dict:
        with self._lock:
            current = self._data["settings"]
            if patch.get("default_view") is not None:
                if patch["default_view"] not in VIEWS:
                    raise Invalid("Default view must be folders or categories.")
                current["default_view"] = patch["default_view"]
            if patch.get("expand_results") is not None:
                current["expand_results"] = bool(patch["expand_results"])
            self._save()
            return dict(current)

    # ------------------------------------------------------------------ categories

    def categories(self) -> list[dict]:
        with self._lock:
            return sorted((dict(c, keywords=list(c["keywords"])) for c in self._data["categories"]), key=lambda c: c["name"].casefold())

    def category(self, category_id: int) -> dict | None:
        with self._lock:
            for c in self._data["categories"]:
                if c["id"] == category_id:
                    return dict(c, keywords=list(c["keywords"]))
        return None

    def _name_taken(self, name: str, except_id: int | None = None) -> bool:
        return any(c["name"].casefold() == name.casefold() and c["id"] != except_id for c in self._data["categories"])

    def add_category(self, name, keywords=None, in_text: bool = False) -> dict:
        with self._lock:
            name = clean_name(name)
            if len(self._data["categories"]) >= MAX_CATEGORIES:
                raise Invalid(f"You can have up to {MAX_CATEGORIES} categories.")
            if self._name_taken(name):
                raise Conflict(f"There's already a category called {name}.")
            category = {"id": self._data["next_id"], "name": name, "keywords": parse_keywords(keywords), "in_text": bool(in_text)}
            self._data["next_id"] += 1
            self._data["categories"].append(category)
            self._save()
            return dict(category, keywords=list(category["keywords"]))

    def update_category(self, category_id: int, *, name=None, keywords=None, in_text=None) -> dict | None:
        with self._lock:
            for c in self._data["categories"]:
                if c["id"] != category_id:
                    continue
                if name is not None:
                    new_name = clean_name(name)
                    if self._name_taken(new_name, except_id=category_id):
                        raise Conflict(f"There's already a category called {new_name}.")
                    c["name"] = new_name
                if keywords is not None:
                    c["keywords"] = parse_keywords(keywords)
                if in_text is not None:
                    c["in_text"] = bool(in_text)
                self._save()
                return dict(c, keywords=list(c["keywords"]))
        return None

    def delete_category(self, category_id: int) -> bool:
        with self._lock:
            before = len(self._data["categories"])
            self._data["categories"] = [c for c in self._data["categories"] if c["id"] != category_id]
            if len(self._data["categories"]) == before:
                return False
            self._data["overrides"] = [o for o in self._data["overrides"] if o["category"] != category_id]
            self._save()
            return True

    # ------------------------------------------------------------------ hand-picked placements

    def overrides(self, category_id: int) -> dict[str, str]:
        """{path: 'in' | 'out'} for one category."""
        with self._lock:
            return {o["path"]: o["mode"] for o in self._data["overrides"] if o["category"] == category_id}

    def set_override(self, category_id: int, path: str, mode: str | None) -> None:
        """mode 'in' puts a PDF in by hand, 'out' keeps it out, None goes back to automatic."""
        with self._lock:
            kept = [o for o in self._data["overrides"] if not (o["category"] == category_id and o["path"] == path)]
            if mode in ("in", "out"):
                kept.append({"category": category_id, "path": path, "mode": mode})
            if kept != self._data["overrides"]:
                self._data["overrides"] = kept
                self._save()
