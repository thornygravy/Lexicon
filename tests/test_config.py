from pathlib import Path

from app.config import default_library, load_settings


def _folder(root: Path, name: str, files: int) -> Path:
    folder = root / name
    folder.mkdir()
    for i in range(files):
        (folder / f"doc{i}.pdf").write_bytes(b"%PDF-1.4")
    return folder


def test_library_defaults_to_manuals(tmp_path):
    manuals = _folder(tmp_path, "manuals", 1)
    legacy = tmp_path / "pdfs"  # not there
    assert default_library(manuals, legacy) == manuals


def test_nothing_mounted_uses_manuals(tmp_path):
    assert default_library(tmp_path / "manuals", tmp_path / "pdfs") == tmp_path / "manuals"


def test_an_old_pdfs_mount_is_still_found(tmp_path):
    manuals = _folder(tmp_path, "manuals", 0)  # the empty folder the image ships with
    legacy = _folder(tmp_path, "pdfs", 2)
    assert default_library(manuals, legacy) == legacy


def test_manuals_wins_when_both_have_files(tmp_path):
    manuals = _folder(tmp_path, "manuals", 1)
    legacy = _folder(tmp_path, "pdfs", 1)
    assert default_library(manuals, legacy) == manuals


def test_environment_setting_always_wins(monkeypatch, tmp_path):
    monkeypatch.setenv("LEXICON_LIBRARY", str(tmp_path / "elsewhere"))
    assert load_settings().library == tmp_path / "elsewhere"
    monkeypatch.setenv("LEXICON_LIBRARY", "")  # set but empty counts as not set
    assert load_settings().library == default_library()
