"""Whether a file holds the section that a citation names.

``check_section_citations.py`` finds the citations and the files. This script reads the
headings of a file and compares them with one citation.

- ``Headings(roots, extras)``: the headings of each file, read once. ``get(path)`` returns
  ``(headings, index by number)``. ``holds(path, cite, prefix_fallback=False)`` returns
  ``(found, note)`` for a citation with the fields ``kind``, ``section`` and ``tail``.
  ``holds_cut(path, cite)`` returns the same for a title that ends before a bracket.
- ``cut_title(heading)``: the title before its first bracket, or ``""``.
- ``cites_cut(tail, cut)``: True when the line text after the sign names that short title.
- ``template_headings(text)``: the headings of a template, those inside its fences included.
- ``rules_folder(project_root)``: the rules folder of a project, or None.
- ``norm(text)`` and ``decode(path)``: the text form in which titles are compared, and the
  text of a file or the reason why it cannot be read.

A title that ends before a bracket: ``§ Read Limits here`` names the heading
``## Read Limits (tokens)``. Only a round or square bracket behind a space cuts a heading,
so ``run(plan)`` stays whole. A citation that goes on with a bracket of its own, such as
``§ Read Limits (lines)``, names another title, unless its code span or bold run closes
before the bracket.

A template is a file below a folder ``templates`` of a root. A heading line inside its fence
counts when each fence around it holds markdown or names no language. So a comment in a
``bash`` fence is no heading.

What it cannot see: whether the words after a short title are prose or a longer title that no
heading has, a fence inside a callout, and a template whose ``templates`` folder stands above
the root.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from pathlib import Path

from markdown_parser import Heading, extract_headings, numbered_heading_index

_LETTER_SUFFIX_RE = re.compile(r"^([0-9]+)[a-z]$")


def norm(text: str) -> str:
    text = text.replace("`", "").replace("*", "")
    text = re.sub(r"\s+", " ", text).strip().rstrip(".:").strip()
    # A heading may carry its own sign ("### § Inference Defaults").
    return text.lstrip("§ ").lower()


def decode(path: Path) -> tuple[str | None, int, str]:
    """Return ``(text, 0, "")``, or ``(None, line, reason)`` for an unreadable file.

    ``line`` is the line that holds the first byte that is not UTF-8, or 0
    when the file cannot be opened.
    """
    try:
        data = path.read_bytes()
    except OSError as exc:
        return None, 0, f"cannot read: {exc}"
    try:
        return data.decode("utf-8"), 0, ""
    except UnicodeDecodeError as exc:
        line = data.count(b"\n", 0, exc.start) + 1
        return None, line, f"not UTF-8: byte 0x{data[exc.start]:02x} at offset {exc.start}"


# The first bracket of a heading that stands behind a space.
_BRACKET_RE = re.compile(r"\s[(\[]")
# What may follow a cited title: the end, a space, or a mark that closes a word.
_TITLE_END_RE = re.compile(r"$|[\s,;:!?|\"'’”<>()\[\]—–…]|\.(?!\w)")
_FENCE_RE = re.compile(r"[ \t]*(`{3,}|~{3,})[ \t]*([^\r\n]*)")
# The info words of a fence whose heading lines are headings of the template.
_TEXT_FENCES = frozenset({"", "md", "markdown", "mdx", "text", "txt", "template"})


def cut_title(heading: str) -> str:
    """The normalised words of ``heading`` before its first bracket, or "" with no such bracket.

    A heading that starts with a bracket has no words before it, and gives "" too.
    """
    m = _BRACKET_RE.search(heading.strip())
    return norm(heading.strip()[:m.start()]) if m else ""


def cites_cut(tail: str, cut: str) -> bool:
    """True when ``tail``, the line text after a "§", starts with the short title ``cut``.

    False when the citation goes on with a bracket of its own, because it then names a title
    that no heading has.
    """
    text = norm(tail)
    if not cut or not text.startswith(cut) or not _TITLE_END_RE.match(text, len(cut)):
        return False
    before = re.split(r"[(\[]", tail, maxsplit=1)
    # An odd mark closes a span that opened before the sign, so the bracket behind it is prose.
    closed = before[0].count("`") % 2 or before[0].count("**") % 2
    return len(before) == 1 or bool(closed) or norm(before[0]) != cut


def template_headings(text: str) -> list[Heading]:
    """Every heading of a template, in file order, with the headings inside its text fences.

    A run of three or more backticks or tildes opens a fence. A bare run closes the innermost
    fence of its own mark that is as long as the run or the longest shorter one, with each
    fence inside it. A run with an info word always opens a fence, and so does a bare run that
    closes none.
    """
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    opened: list[tuple[str, int, bool]] = []
    kept = []
    for line in lines:
        m = _FENCE_RE.fullmatch(line)
        if m is None or (m[1][0] == "`" and "`" in m[2]):
            kept.append(line if all(is_text for _mark, _run, is_text in opened) else "")
            continue
        kept.append("")
        mark, run, info = m[1][0], len(m[1]), m[2].split()
        closes = [k for k, (other, size, _text) in enumerate(opened) if other == mark and size <= run]
        if closes and not info:
            del opened[max(closes, key=lambda k: (opened[k][1], k)):]
        else:
            opened.append((mark, run, (info[0].lower() if info else "") in _TEXT_FENCES))
    return extract_headings("\n".join(kept))


def rules_folder(project_root) -> Path | None:
    """The resolved ``.claude/rules`` folder of ``project_root``, or None when there is none."""
    folder = Path(project_root) / ".claude" / "rules" if project_root else None
    return folder.resolve() if folder is not None and folder.is_dir() else None


class Headings:
    """Cached headings per file.

    ``root`` and ``extras`` are the resolved roots of the check. They decide which file is a
    template. The name of an extra root counts as a folder too, and the name of ``root`` does not.
    """

    def __init__(self, root: Path, extras: Iterable[Path] = ()):
        self._bases = [(root, ())]
        for extra in extras:
            folder = extra.parent if extra.is_file() else extra
            self._bases.append((folder, (folder.name,)))
        self._cache: dict[Path, tuple[list[Heading], dict[str, list[Heading]]]] = {}

    def _is_template(self, path: Path) -> bool:
        return any(
            "templates" in own + path.relative_to(base).parts[:-1] for base, own in self._bases if path.is_relative_to(base)
        )

    def get(self, path: Path) -> tuple[list[Heading], dict[str, list[Heading]]]:
        if path not in self._cache:
            # An unreadable file holds no headings; the scan reports it once.
            text, _, _ = decode(path)
            heads = (template_headings if self._is_template(path) else extract_headings)(text or "")
            self._cache[path] = (heads, numbered_heading_index(heads))
        return self._cache[path]

    def holds(self, path: Path, cite, prefix_fallback: bool = False) -> tuple[bool, str]:
        """True when ``path`` holds the cited section.

        ``prefix_fallback`` allows a one-letter-suffix token (``3k``) to match
        its bare number (``3``), and a title to end before a bracket (see
        ``holds_cut``). Callers pass it only on a second pass, after no
        candidate file held the exact section, and never for siblings.
        """
        heads, index = self.get(path)
        if cite.kind in ("number", "stage"):
            if cite.section in index:
                return True, ""
            m = _LETTER_SUFFIX_RE.match(cite.section)
            if prefix_fallback and cite.kind == "number" and m and m.group(1) in index:
                return True, f"number-prefix fallback to {m.group(1)}"
            if cite.kind == "stage":
                # Stage/step title rule: the index keys "Step N" only before a
                # colon, so a heading "Step N — Title" (dash, period, space or
                # end) also holds the citation when no letter or digit follows.
                n = len(cite.section)
                for h in heads:
                    body = h.raw.lstrip("#").strip().lstrip("§ ")
                    if body.startswith(cite.section) and not body[n:n + 1].isalnum():
                        return True, "stage/step title match"
            return False, ""
        # Full-title rule first: the line text after "§ " starts with the
        # whole title of a heading, which may hold commas, colons, dashes or
        # backticks. The clause-bounded words below are the fallback.
        tail = norm(cite.tail)
        for h in heads:
            for text in (norm(h.title), norm(h.raw.lstrip("#"))):
                if text and tail.startswith(text) and not tail[len(text):len(text) + 1].isalnum():
                    return True, ""
        words = norm(cite.section)
        for h in heads:
            body = norm(h.raw.lstrip("#"))
            for text in {body, norm(h.title)}:
                if not text:
                    continue
                if words == text or words.startswith(text + " "):
                    return True, ""
                if len(words.split()) >= 2 and text.startswith(words + " "):
                    return True, ""
        return self.holds_cut(path, cite) if prefix_fallback else (False, "")

    def holds_cut(self, path: Path, cite) -> tuple[bool, str]:
        """True when a heading of ``path`` goes on with a bracket behind the cited title."""
        if cite.kind == "words":
            for h in self.get(path)[0]:
                if any(cites_cut(cite.tail, cut_title(text)) for text in (h.title, h.raw.lstrip("#"))):
                    return True, f"title before a bracket: {h.title}"
        return False, ""
