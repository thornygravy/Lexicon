from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _env_int(name: str, default: int, minimum: int = 0) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return max(minimum, int(raw))
    except ValueError:
        return default


def _env_choice(name: str, allowed: tuple[str, ...], default: str) -> str:
    raw = os.environ.get(name, "").strip().lower()
    return raw if raw in allowed else default


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name, "").strip().lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    library: Path  # where the documents live; never written to
    config: Path  # database and thumbnails
    scan_interval: int  # seconds between rescans; 0 = only at startup and on demand
    ocr_enabled: bool
    ocr_langs: str  # tesseract language codes joined with "+", e.g. "eng+deu"
    ocr_dpi: int
    ocr_workers: int
    ocr_min_chars: int  # pages with less text than this are sent to OCR
    user: str | None  # LEXICON_USER and LEXICON_PASSWORD: the first account, made if it doesn't exist yet
    password: str | None
    cookie_secure: str = "auto"  # the sign-in cookie's Secure flag: auto (when the page was loaded over https), true or false

    @property
    def db_path(self) -> Path:
        return self.config / "lexicon.db"

    @property
    def thumbs_dir(self) -> Path:
        return self.config / "thumbs"

    @property
    def converted_dir(self) -> Path:
        return self.config / "converted"  # PDF versions of Word files, images and text files


def default_library(manuals: Path = Path("/manuals"), legacy: Path = Path("/pdfs")) -> Path:
    """The folder documents are mounted at when LEXICON_LIBRARY isn't set: /manuals. Older setups mounted
    theirs at /pdfs, so if nothing is at /manuals but something is at /pdfs, keep using that one."""

    def has_files(folder: Path) -> bool:
        try:
            return any(folder.iterdir())
        except OSError:
            return False

    return legacy if not has_files(manuals) and has_files(legacy) else manuals


def load_settings() -> Settings:
    return Settings(
        library=Path(os.environ.get("LEXICON_LIBRARY") or default_library()),
        config=Path(os.environ.get("LEXICON_CONFIG", "/config")),
        scan_interval=_env_int("LEXICON_SCAN_INTERVAL", 300),
        ocr_enabled=_env_bool("LEXICON_OCR", True),
        ocr_langs=os.environ.get("LEXICON_OCR_LANGS", "eng").strip().replace(",", "+") or "eng",
        ocr_dpi=_env_int("LEXICON_OCR_DPI", 300, minimum=72),
        ocr_workers=_env_int("LEXICON_OCR_WORKERS", 2, minimum=1),
        ocr_min_chars=_env_int("LEXICON_OCR_MIN_CHARS", 25),
        user=os.environ.get("LEXICON_USER") or None,
        password=os.environ.get("LEXICON_PASSWORD") or None,
        cookie_secure=_env_choice("LEXICON_COOKIE_SECURE", ("auto", "true", "false"), "auto"),
    )
