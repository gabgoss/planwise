#!/usr/bin/env python3
"""Every surface that lists the `/planwise` subcommands holds the same set.

Eight places enumerate the subcommand set, and nothing links them:

- the routing table of the skill router (the reference set)
- the skill's `argument-hint`
- the skill's Help usage block
- the plugin README's table of contents, its numbered sections and its quick
  reference
- the `handlers/` line of the plugin README's file-structure tree
- the quick reference of the repo-root README

A landing that adds, renames or drops one subcommand can leave the other
seven stale with every diff-shaped gate green: an absence offers no line to
match, and a stale list is well-formed and merely false. This module compares
the sets, so the failure names the surface and the member.

The data rows in `SURFACES` hold, for each surface, its file, the section it
is bounded to and its extraction pattern. `problems()` is the only comparison.
It takes the three file texts and returns one line per problem, so the tests
run it on in-memory copies of the real files with one edit each. No test
touches a file on disk for writing.

Nothing here types a subcommand name or an expected count into the comparison.
The reference set is read from the routing table, and a changed table changes
what every other surface must hold.

Dev-only gate on our own files. It does not ship with the plugin.

Run with:  python -m pytest tests/test_subcommand_surfaces.py -q
"""

import re
import unittest
from pathlib import Path
from typing import NamedTuple

REPO = Path(__file__).resolve().parents[1]
PLUGIN = REPO / "plugins" / "planwise"

FILES = {
    "skill": PLUGIN / "skills" / "planwise" / "SKILL.md",
    "plugin_readme": PLUGIN / "README.md",
    "root_readme": REPO / "README.md",
}

# A member no surface lists. Added to a copy to prove an unknown member is named.
UNKNOWN = "unknown-subcommand"


class Surface(NamedTuple):
    """One place that lists the subcommands.

    `start` and `stop` are line-anchored patterns. The section runs from the
    line that `start` matches to the first later line that `stop` matches, so
    a row of the same shape elsewhere in the file never counts.
    `pattern` reads one member per matching line (group `m`, and group `n`
    for a numbered entry), or, when `sep` is set, one inline list (group
    `list`, and group `last` for one name written outside the list).
    `shape` is the start of a line that must read in full once it starts like
    an entry. `ordered` marks a surface whose entries carry a number.
    """

    name: str
    file: str
    start: str
    stop: str
    pattern: str
    sep: str = ""
    shape: str = ""
    ordered: bool = False


ROUTING = Surface(
    name="skill routing table",
    file="skill",
    start=r"^## Routing$",
    stop=r"^## ",
    pattern=r"^\| `(?P<m>[a-z-]+)` \| ",
)
ARGUMENT_HINT = Surface(
    name="skill argument-hint",
    file="skill",
    start=r"\A---$",
    stop=r"^---$",
    pattern=r'^argument-hint: "<(?P<list>[a-z|-]+)>',
    sep="|",
)
HELP_BLOCK = Surface(
    name="skill help block",
    file="skill",
    start=r"^Available subcommands:$",
    stop=r"^```$",
    pattern=r"^  (?P<m>[a-z][a-z-]*)(?: |$)",
)
README_CONTENTS = Surface(
    name="plugin README contents",
    file="plugin_readme",
    start=r"^## Table of contents$",
    stop=r"^## ",
    pattern=r"^- \[(?P<n>\d+)\. `(?P<m>[a-z-]+)`",
    shape=r"^- \[\d",
    ordered=True,
)
README_SECTIONS = Surface(
    name="plugin README numbered sections",
    file="plugin_readme",
    start=r"^## 1\. ",
    stop=r"^## Quick reference$",
    pattern=r"^## (?P<n>\d+)\. `/planwise (?P<m>[a-z-]+)`",
    shape=r"^## \d",
    ordered=True,
)
README_QUICK = Surface(
    name="plugin README quick reference",
    file="plugin_readme",
    start=r"^## Quick reference$",
    stop=r"^## ",
    pattern=r"^\| `/planwise (?P<m>[a-z-]+)",
)
README_HANDLERS = Surface(
    name="plugin README handlers line",
    file="plugin_readme",
    start=r"^### Plugin file structure$",
    stop=r"^#{1,3} ",
    pattern=(
        r"^  handlers/ .*# Subcommand handlers "
        r"\((?P<list>[a-z, -]+); (?P<last>[a-z-]+) is served inline"
    ),
    sep=", ",
)
ROOT_QUICK = Surface(
    name="root README quick reference",
    file="root_readme",
    start=r"^## Quick reference$",
    stop=r"^## ",
    pattern=r"^\| `/planwise (?P<m>[a-z-]+)",
)

SURFACES = (
    ROUTING,
    ARGUMENT_HINT,
    HELP_BLOCK,
    README_CONTENTS,
    README_SECTIONS,
    README_QUICK,
    README_HANDLERS,
    ROOT_QUICK,
)
OTHERS = SURFACES[1:]


def load_texts() -> dict:
    """Read the three real files. A missing file fails the test, never skips it."""
    return {key: path.read_text(encoding="utf-8") for key, path in FILES.items()}


def _span(surface: Surface, text: str) -> tuple | None:
    """Offsets of the surface's own section, or None when it cannot be bounded."""
    start = re.search(surface.start, text, re.MULTILINE)
    if start is None:
        return None
    eol = text.find("\n", start.start())
    after = len(text) if eol < 0 else eol + 1
    stop = re.search(surface.stop, text[after:], re.MULTILINE)
    if stop is None:
        return None
    return start.start(), after + stop.start()


def _body(surface: Surface, text: str) -> str | None:
    span = _span(surface, text)
    return None if span is None else text[span[0] : span[1]]


def entries(surface: Surface, text: str) -> list:
    """The surface's (number, member) pairs in file order. The number is "" when it has none."""
    body = _body(surface, text)
    if body is None:
        return []
    if surface.sep:
        match = re.search(surface.pattern, body, re.MULTILINE)
        if match is None:
            return []
        names = match.group("list").split(surface.sep)
        last = match.groupdict().get("last")
        if last:
            names.append(last)
        return [("", name) for name in names]
    found = []
    for match in re.finditer(surface.pattern, body, re.MULTILINE):
        found.append((match.groupdict().get("n") or "", match.group("m")))
    return found


def members(surface: Surface, text: str) -> list:
    return [name for _, name in entries(surface, text)]


def problems(texts: dict) -> list:
    """Compare every surface with the routing table. One line per problem."""
    out = []
    reference = set(members(ROUTING, texts[ROUTING.file]))
    for surface in SURFACES:
        text = texts[surface.file]
        found = members(surface, text)
        if not found:
            out.append(f"{surface.name}: nothing extracted")
            continue
        body = _body(surface, text) or ""
        if surface.shape:
            for line in body.splitlines():
                if re.match(surface.shape, line) and not re.match(surface.pattern, line):
                    out.append(f"{surface.name}: unreadable line {line.strip()}")
        if surface is ROUTING:
            continue
        got = set(found)
        for name in sorted(reference - got):
            out.append(f"{surface.name}: missing {name}")
        for name in sorted(got - reference):
            out.append(f"{surface.name}: unknown {name}")
    contents = entries(README_CONTENTS, texts[README_CONTENTS.file])
    sections = entries(README_SECTIONS, texts[README_SECTIONS.file])
    if contents and sections and contents != sections:
        for index in range(max(len(contents), len(sections))):
            left = contents[index] if index < len(contents) else None
            right = sections[index] if index < len(sections) else None
            if left != right:
                out.append(
                    f"{README_CONTENTS.name}: entry {index + 1} is "
                    f"{_show(left)}, the numbered sections hold {_show(right)}"
                )
                break
    return out


def _show(entry: tuple | None) -> str:
    return "nothing" if entry is None else f"{entry[0]}. {entry[1]}"


def drop(surface: Surface, text: str, member: str) -> str:
    """Return the text with every line (or list slot) that names `member` removed."""
    span = _span(surface, text)
    assert span is not None, f"{surface.name}: section not found"
    head, body, tail = text[: span[0]], text[span[0] : span[1]], text[span[1] :]
    if surface.sep:
        match = re.search(surface.pattern, body, re.MULTILINE)
        assert match is not None, f"{surface.name}: no list to edit"
        names = match.group("list").split(surface.sep)
        assert member in names, f"{surface.name}: {member} is not in the list"
        names.remove(member)
        body = body[: match.start("list")] + surface.sep.join(names) + body[match.end("list") :]
    else:
        kept = []
        for line in body.splitlines(keepends=True):
            match = re.match(surface.pattern, line)
            if match is None or match.group("m") != member:
                kept.append(line)
        body = "".join(kept)
    return head + body + tail


def grow(surface: Surface, text: str, member: str) -> str:
    """Return the text with `member` added to the surface, in the surface's own shape."""
    span = _span(surface, text)
    assert span is not None, f"{surface.name}: section not found"
    head, body, tail = text[: span[0]], text[span[0] : span[1]], text[span[1] :]
    if surface.sep:
        match = re.search(surface.pattern, body, re.MULTILINE)
        assert match is not None, f"{surface.name}: no list to edit"
        names = match.group("list").split(surface.sep) + [member]
        body = body[: match.start("list")] + surface.sep.join(names) + body[match.end("list") :]
    else:
        lines = body.splitlines(keepends=True)
        for index, line in enumerate(lines):
            match = re.match(surface.pattern, line)
            if match is not None:
                copy = line[: match.start("m")] + member + line[match.end("m") :]
                lines.insert(index + 1, copy)
                break
        else:
            raise AssertionError(f"{surface.name}: no line to copy")
        body = "".join(lines)
    return head + body + tail


def edited(texts: dict, key: str, change) -> dict:
    """A copy of the texts with `change` applied to one file. The edit must change it."""
    copy = dict(texts)
    copy[key] = change(texts[key])
    assert copy[key] != texts[key], f"the edit of {key} changed nothing"
    return copy


class SubcommandSurfacesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.texts = load_texts()
        cls.reference = members(ROUTING, cls.texts[ROUTING.file])
        assert len(cls.reference) > 2, "the routing table extracted too few members"
        # A member that every surface lists inside its own list, not in a slot of its own.
        cls.victim = cls.reference[1]

    def test_every_surface_matches_the_routing_table(self):
        self.assertEqual(problems(self.texts), [])

    def test_a_changed_surface_is_named_with_its_member(self):
        for surface in OTHERS:
            with self.subTest(surface=surface.name, change="remove"):
                texts = edited(
                    self.texts,
                    surface.file,
                    lambda text, s=surface: drop(s, text, self.victim),
                )
                self.assertIn(f"{surface.name}: missing {self.victim}", problems(texts))
            with self.subTest(surface=surface.name, change="add"):
                texts = edited(
                    self.texts,
                    surface.file,
                    lambda text, s=surface: grow(s, text, UNKNOWN),
                )
                self.assertIn(f"{surface.name}: unknown {UNKNOWN}", problems(texts))

    def test_a_changed_routing_table_is_reported_by_every_other_surface(self):
        removed = edited(
            self.texts,
            ROUTING.file,
            lambda text: drop(ROUTING, text, self.victim),
        )
        added = edited(
            self.texts,
            ROUTING.file,
            lambda text: grow(ROUTING, text, UNKNOWN),
        )
        for surface in OTHERS:
            with self.subTest(surface=surface.name, change="routing table lost a member"):
                self.assertIn(f"{surface.name}: unknown {self.victim}", problems(removed))
            with self.subTest(surface=surface.name, change="routing table gained a member"):
                self.assertIn(f"{surface.name}: missing {UNKNOWN}", problems(added))

    def test_a_lost_doctor_row_is_reported_by_the_quick_reference_only(self):
        doctor = "doctor"
        rows = [
            m.group("m")
            for m in re.finditer(README_QUICK.pattern, self.texts[README_QUICK.file], re.MULTILINE)
        ]
        self.assertGreater(
            rows.count(doctor),
            1,
            "the plugin README holds no doctor row outside its quick reference; "
            "the whole-file trap this test covers is gone",
        )
        texts = edited(
            self.texts,
            README_QUICK.file,
            lambda text: drop(README_QUICK, text, doctor),
        )
        whole_file = [
            m.group("m") for m in re.finditer(README_QUICK.pattern, texts[README_QUICK.file], re.MULTILINE)
        ]
        self.assertIn(doctor, whole_file, "a whole-file pattern would still read a doctor row")
        self.assertEqual(problems(texts), [f"{README_QUICK.name}: missing {doctor}"])

    def test_a_broken_structure_names_its_surface(self):
        def rename_heading(text):
            return re.sub(r"^## Quick reference$", "## Quick reference card", text, count=1, flags=re.MULTILINE)

        def contents_lines(text):
            return list(re.finditer(r"^- \[\d+\. .*\n", text, re.MULTILINE))

        def duplicate_entry(text):
            first = contents_lines(text)[0]
            return text[: first.end()] + first.group(0) + text[first.end() :]

        def swap_entries(text):
            first, second = contents_lines(text)[:2]
            return (
                text[: first.start()]
                + second.group(0)
                + first.group(0)
                + text[second.end() :]
            )

        def unreadable_heading(text):
            first = re.search(r"^## \d+\. `/planwise [a-z-]+`", text, re.MULTILINE)
            assert first is not None, "no numbered heading to break"
            return text[: first.start()] + first.group(0).replace("`", "") + text[first.end() :]

        arms = (
            ("a renamed section heading", rename_heading, f"{README_QUICK.name}: nothing extracted"),
            ("a duplicated contents entry", duplicate_entry, f"{README_CONTENTS.name}: entry "),
            ("two swapped contents entries", swap_entries, f"{README_CONTENTS.name}: entry "),
            (
                "a numbered heading the pattern cannot read",
                unreadable_heading,
                f"{README_SECTIONS.name}: unreadable line ",
            ),
        )
        for label, change, expected in arms:
            with self.subTest(arm=label):
                texts = edited(self.texts, README_QUICK.file, change)
                self.assertTrue(
                    any(line.startswith(expected) for line in problems(texts)),
                    f"{label}: no problem starts with {expected!r}: {problems(texts)}",
                )


if __name__ == "__main__":
    unittest.main()
