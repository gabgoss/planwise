"""When a text shows a value or a finding that a blind task must not see. `dispatch_preflight.py` offers the first three functions again.

* `recorded_value(text, is_typed=True)`: the value behind the `=` of a Key Findings line, without its note, its code marks and its bold marks. The `**` of a glob stays.
* `_whole_token(value, text)`: whether the value stands in the text as a token of its own, in exactly this spelling. `_short_number(value)`: a value that asks for a look only.
* `one_spelling(text)`: the one spelling in which a withheld value is compared: small letters, no code or emphasis marks, single blanks, and one blank between a number and
  its unit. So `**512**MB` and `512 mb` are one.
* `is_shown(value, text)`: whether the text shows the value, as `_whole_token` says it or in the one spelling of both. Each guard of a blind task asks this function.
* `is_comparable(value)`: False for a value such as `none` or `-`, which any text can hold. A guard stops at such a value, and never calls a text clean.
* `quotes(text, findings)`: whether the text repeats at least six words of a finding in their order, with 24 characters or more.
* `takes_detour(values, path, real)`: whether a path shows a value that none of the real paths holds, as in `x/<value>/../task.md`.
* `has_fields(folder)`: whether a session has a fields copy of version 2. A session of version 1 keeps the comparison of `_whole_token`.

What it cannot see: a value in other words, a number written as a word, a unit in another form such as `0.5 GB` for `512 MB`, and a quote of fewer than six words.
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path
from types import SimpleNamespace

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

_SPACE_RE = re.compile(r"\s+")
_DIGIT_GROUP_RE = re.compile(r"(?<=\d),(?=\d{3}(?!\d))")
_CENSUS_NOTE_RE = re.compile(r"\s*\((?:scaffold|pinned|producer)\b[^\r\n]*")
_BOLD_RE = re.compile(r"(\*{2,3})(?=[^\s*])([^*\r\n]*?[^\s*])\1(?!\*)")
# Stars that touch a word on one side at most. `2*3` is no emphasis.
_STARS_RE = re.compile(r"(?<![\w*])\*+|\*+(?![\w*])")
# A pair of underscores around some words. The name `__init__` in a program is no emphasis.
_UNDERSCORES_RE = re.compile(r"(?<![\w.\"'])(_{1,3})(?=[^\s_])([^\r\n]*?[^\s_])\1(?![\w\"'(]|\.\w)")
_UNIT_RE = re.compile(r"(?<!\w)(\d[\d.,]*)\s*([^\W\d_]+|%)(?!\w)")
_FIXED_WORDS = frozenset({"none", "n/a"})
_QUOTED_WORDS, _QUOTED_LENGTH = 6, 24


def recorded_value(text: str, is_typed: bool = True) -> str:
    """The value of a Key Findings line. In a session of version 1 a bold part in front of a slash keeps its marks."""
    bare = _CENSUS_NOTE_RE.sub("", text).replace("`", "").strip()
    before, behind = (r"(?<!\w)", r"(?!\w)") if is_typed else (r"(?<![\w/])", r"(?![\w/])")
    first, last = (r"(?![/\s])", r"(?<![/\s])") if is_typed else ("(?!/)", "(?<!/)")
    bare = re.sub(rf"{before}\*\*{first}([^*\r\n]+){last}\*\*{behind}", r"\1", bare)
    return _SPACE_RE.sub(" ", re.sub(r"^\*\*(?!/)|(?<!/)\*\*$", "", bare)).strip()


def _whole_token(value: str, text: str) -> bool:
    """Whether ``value`` stands in ``text`` as a token of its own: 12 is not in 120 or 3.12.

    ``4,127`` reads as 4127 too.
    """
    pattern = rf"(?<!\w)(?<!\d[.,]){re.escape(_DIGIT_GROUP_RE.sub('', value))}(?!\w)(?![.,]\d)"
    return any(re.search(pattern, held) for held in (text, _DIGIT_GROUP_RE.sub("", text)))


def _short_number(value: str) -> bool:
    """An all-digit value under three digits meets step and task numbers, and ``none`` a fixed word, so it only asks for a look."""
    return (value.isdigit() and len(value) < 3) or value.casefold() == "none"


def one_spelling(text: str) -> str:
    """A value or a text without case, code marks and emphasis marks, with one blank between a number and its unit."""
    text = _STARS_RE.sub("", _BOLD_RE.sub(r"\2", text.replace("`", "")))
    text = _UNDERSCORES_RE.sub(r"\2", text)
    return _SPACE_RE.sub(" ", _UNIT_RE.sub(r"\1 \2", text)).strip().casefold()


def is_shown(value: str, text: str) -> bool:
    """Whether a text shows a withheld value."""
    if not value.strip():
        return False
    spelled = one_spelling(value)
    return _whole_token(value, text) or bool(spelled) and _whole_token(spelled, one_spelling(text))


def is_comparable(value: str) -> bool:
    """Whether a guard can look for this value in a text."""
    spelled = one_spelling(value)
    return spelled not in _FIXED_WORDS and re.search(r"\w", spelled) is not None


def _runs(text):
    """Each run of six words of a text, without the marks around a word."""
    words = [word for part in one_spelling(text).split() if (word := re.sub(r"^\W+|\W+$", "", part))]
    runs = (tuple(words[k:k + _QUOTED_WORDS]) for k in range(len(words) - _QUOTED_WORDS + 1))
    return {run for run in runs if len(" ".join(run)) >= _QUOTED_LENGTH}


def quotes(text: str, findings) -> bool:
    """Whether a text repeats a part of one of these findings."""
    own = _runs(text)
    return bool(own) and any(own & _runs(finding) for finding in findings)


def takes_detour(values, path: str, real) -> bool:
    """Whether a path shows a value that no spelling of the real paths holds."""
    known = [spelling for one in real for spelling in (os.path.abspath(one), str(Path(one).resolve()))]
    return any(is_shown(value, path) and not any(is_shown(value, one) for one in known) for value in values)


def has_fields(folder: Path) -> bool:
    """Whether the session in this folder has a fields copy of version 2. A copy that nobody can read counts as one."""
    import typed_surfaces
    context = SimpleNamespace()
    return typed_surfaces.copy_fault(context, folder) is not None or typed_surfaces.copy_of(context, folder) is not None
