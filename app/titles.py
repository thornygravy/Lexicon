"""Reads a file name the way a person would: air-compressor-manual -> Air Compressor Manual.

Only names written as words joined by underscores or dashes (and %20, as some websites save them) are touched. A name
that already has spaces is left alone, because somebody chose how it reads. The real file name is always kept and
shown next to the tidied one, so a wrong guess costs nothing.
"""

from __future__ import annotations

import re

_SEPARATOR = re.compile(r"([_-]+)")
_LOWER_WORDS = {"a", "an", "and", "as", "at", "but", "by", "for", "in", "of", "on", "or", "the", "to", "vs", "with"}
_APOSTROPHES = ("'", "\u2019")


def _has_digit(token: str) -> bool:
    return any(ch.isdigit() for ch in token)


def _model_like(token: str) -> bool:
    """Part of a model number: it has a digit, is a lone letter, or is a short run of capitals (TL, WR, RT, AC)."""
    if _has_digit(token):
        return True
    return token.isalpha() and (len(token) == 1 or (len(token) <= 3 and token.isupper()))


def _joins_with_dash(left: str, right: str) -> bool:
    """TL-WR841N, RT-AC68U, F-150 and 12-24V keep their dash, because it is part of the model number."""
    return _model_like(left) and _model_like(right) and (_has_digit(left) or _has_digit(right))


def _capitalise(token: str, first: bool) -> str:
    """Capitalise a word that is all lowercase letters. Anything with a capital or a digit (DeWalt, MK3S, v2.1) is left."""
    base = token
    for mark in _APOSTROPHES:
        base = base.replace(mark, "")
    if not base or not base.isalpha() or token != token.lower():
        return token
    for mark in _APOSTROPHES:  # d'utilisation, l'appareil: not a name, so not capitalised
        if mark in token and len(token.split(mark)[0]) < 3:
            return token
    if not first and token in _LOWER_WORDS:
        return token
    return token[:1].upper() + token[1:]


def tidy_title(stem: str) -> str:
    """The readable form of a file name without its extension, or the name itself when there is nothing to improve."""
    if not stem or any(ch.isspace() for ch in stem):
        return stem
    name = stem.replace("%20", "_")
    if not _SEPARATOR.search(name):
        return stem  # one word: nothing to split, and capitalising it alone isn't worth a second line

    words: list[tuple[str, str]] = []  # (word, the separator that came before it)
    separator = ""
    for part in _SEPARATOR.split(name):
        if not part:
            continue
        if set(part) <= {"_", "-"}:
            separator = part
        else:
            words.append((part, separator))
            separator = ""
    if not words:
        return stem

    out: list[str] = []
    for index, (word, before) in enumerate(words):
        if index:
            joined = before == "-" and _joins_with_dash(words[index - 1][0], word)
            out.append("-" if joined else " ")
        out.append(_capitalise(word, first=index == 0))
    return "".join(out)
