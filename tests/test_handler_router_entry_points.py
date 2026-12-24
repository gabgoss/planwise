"""A router's "Reading order by mode" line lists every Part step a mode's files link into.

A split handler's router names, per mode, the Part steps a reader follows a link into.
A task that adds a link into a Part step from a file that mode reads owes the router line.
"""

import re
from collections import Counter
from pathlib import Path

HANDLERS = Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "handlers"
LABEL = r"\d+[a-z]?(?:-\d+)?"

# Links into a Part step that a mode reads without following them, keyed by
# (source, part, label) with the mode left out, each mapped to the number of
# places in the source that hold such a link. A gap at a reviewed place is
# accepted in every mode, a mode added later included. A gap at any other place
# fails the test, a second place with a reviewed key included, and so does an
# entry no gap matches any more.
REVIEWED_CROSS_REFERENCES = {
    # The table of contents names where Steps 1-9 live; Discovery and
    # Scaffolding mode read the ToC and do not run those steps.
    ("plan.md", "2", "1"): 1,
    # The Design Document Step names its caller, Standard Step 2, as a citation.
    ("plan.md", "2", "2"): 1,
    # The Design Document Step cites the Standard Master Plan citation for
    # comparison; Discovery mode follows its own Step 4 link instead.
    ("plan.md", "2", "4-7"): 1,
}

# Split handlers that route to their Parts by topic, with no mode line.
UNROUTED_SPLIT_HANDLERS = {
    "backlog.md",  # a list names the flag or mode that reads each Part
    "doctor.md",  # a Parts table names the stages each Part holds
    "plan-scaffolding.md",  # Step 4 names the Part the fan-out path reads
    "run.md",  # Part 2 is read only in an auto run, at the headings each step names
    "upgrade.md",  # a Parts table routes by topic and step range, with no mode
}


FOLLOWS = re.compile(r"Part (\d+) when it follows a Step (.*?) link")
FOR_STEPS = re.compile(rf"Part (\d+) for Steps? ((?:{LABEL}(?:, | and | or )?)+)")
WHOLE = re.compile(r"Part (\d+)(?=,|\.| and |$)")
UNPARSED = "unparsed"
MISSING = "not in handlers"


def _parts_named(sentence):
    """Map each Part a sentence names to its listed steps, None (read whole) or UNPARSED."""
    parts = {}
    for mention in re.finditer(r"Part (\d+)", sentence):
        part, at = mention.group(1), mention.start()
        clause = FOLLOWS.match(sentence, at) or FOR_STEPS.match(sentence, at)
        if clause:
            steps = set(re.findall(LABEL, clause.group(2)))
        elif WHOLE.match(sentence, at):
            steps = None
        else:
            steps = UNPARSED
        known = parts.get(part, set())
        if UNPARSED in (known, steps):
            parts[part] = UNPARSED
        elif known is None or steps is None:
            parts[part] = None
        else:
            parts[part] = known | steps
    return parts


def _numbered(path):
    return list(enumerate(path.read_text(encoding="utf-8").splitlines(), 1))


def _step_sections(lines, labels):
    """Keep the (number, line) pairs inside each `##`/`###` Step(s) section whose label is listed.

    A section runs to the next heading of level 1 to 3. A line inside a code fence is
    never a heading, so a `# comment` in a fenced block does not end the section.
    """
    kept, keep, fenced = [], False, False
    for number, line in lines:
        if re.match(r"\s*(```|~~~)", line):
            fenced = not fenced
        elif not fenced and re.match(r"#{1,3} ", line):
            heading = re.match(rf"#{{2,3}} Steps? ({LABEL})(?![\w-])", line)
            keep = bool(heading) and heading.group(1) in labels
        if keep:
            kept.append((number, line))
    return kept


def _gap_sites(handlers, router_name, line):
    """Return (sites, checked): each unlisted link as (source, part, label, line, column).

    A sentence's sources are its backticked files, the router when it says "this
    file", and each Part it names that exists: whole, or only the listed Step
    sections. A link into a Part read whole is never a gap, and a link into a Part
    the sentence does not name is checked against an empty step set. A Part mention
    in neither clause shape nor bare is reported as (router, part, "unparsed"), and
    a backticked file the handlers folder does not hold as (router, name, MISSING).
    """
    stem = router_name[:-3]
    sites, checked = [], 0
    for sentence in re.split(r"(?<=\.)\s+", line):
        parts = _parts_named(sentence)
        sites += [(router_name, part, UNPARSED, None, None)
                  for part, steps in parts.items() if steps == UNPARSED]
        sources = []
        for name in re.findall(r"`([\w-]+\.md)`", sentence):
            if (handlers / name).is_file():
                sources.append((name, _numbered(handlers / name)))
            else:
                sites.append((router_name, name, MISSING, None, None))
        if "this file" in sentence:
            sources.append((router_name, _numbered(handlers / router_name)))
        for part, steps in parts.items():
            if steps == UNPARSED:
                continue
            for path in sorted(handlers.glob(f"{stem}-Part-{part}-*.md")):
                lines = _numbered(path)
                sources.append((path.name, lines if steps is None else _step_sections(lines, steps)))
        # A heading with an em dash gives an anchor with two hyphens.
        pattern = re.compile(rf"{stem}-Part-(\d+)-[\w-]+\.md#steps?-({LABEL})-+[a-z]")
        for source, lines in sources:
            for number, text in lines:
                for link in pattern.finditer(text):
                    part, label = link.groups()
                    steps = parts.get(part, set())
                    if steps == UNPARSED:
                        continue
                    checked += 1
                    if steps is not None and label not in steps:
                        sites.append((source, part, label, number, link.start()))
    return sites, checked


def router_gaps(handlers, router_name, line):
    """Return (gaps, checked): each unlisted (source, part, label), and the links read."""
    sites, checked = _gap_sites(handlers, router_name, line)
    return [site[:3] for site in sites], checked


def gap_site_counts(handlers):
    """Count, per (source, part, label), the distinct places that hold a gap in any mode."""
    sites = set()
    for name, line in _router_lines(handlers):
        sites.update(_gap_sites(handlers, name, line)[0])
    return dict(Counter(site[:3] for site in sites))


def unrouted_split_handlers(handlers):
    """Return the handlers that have a -Part-N- sibling and no "Reading order by mode:" line."""
    unrouted = set()
    for path in sorted(handlers.glob("*.md")):
        if "-Part-" in path.name or not any(handlers.glob(f"{path.stem}-Part-[0-9]*-*.md")):
            continue
        lines = path.read_text(encoding="utf-8").splitlines()
        if not any(line.startswith("Reading order by mode:") for line in lines):
            unrouted.add(path.name)
    return unrouted


def _router_lines(handlers):
    for path in sorted(handlers.glob("*.md")):
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.startswith("Reading order by mode:"):
                yield path.name, line


def test_every_linked_part_step_is_on_the_router_line():
    routers = list(_router_lines(HANDLERS))
    assert routers, "no router line found: the check saw nothing"
    total = sum(router_gaps(HANDLERS, name, line)[1] for name, line in routers)
    assert total > 0, "no link into a routed Part step was read: the check saw nothing"
    assert gap_site_counts(HANDLERS) == REVIEWED_CROSS_REFERENCES


def test_a_link_missing_from_the_router_line_is_reported(tmp_path):
    (tmp_path / "doc.md").write_text(
        "Reading order by mode: Alt mode reads this file, then `doc-alt.md`, "
        "and Part 2 when it follows a Step 3 or Step 8c link.\n", encoding="utf-8")
    (tmp_path / "doc-alt.md").write_text(
        "See [Step 3](doc-Part-2-Gather.md#step-3-create-folders) and "
        "[Steps 4-7](doc-Part-2-Gather.md#steps-4-7-generate-files).\n", encoding="utf-8")
    line = (tmp_path / "doc.md").read_text(encoding="utf-8").splitlines()[0]
    gaps, checked = router_gaps(tmp_path, "doc.md", line)
    assert checked == 2
    assert gaps == [("doc-alt.md", "2", "4-7")]


def test_a_for_steps_clause_and_a_double_hyphen_anchor_are_read(tmp_path):
    line = "Alt mode reads `doc-alt.md`, then Part 3 for Steps 9a and 10."
    (tmp_path / "doc-alt.md").write_text(
        "See [9a](doc-Part-3-End.md#step-9a-emit), [10](doc-Part-3-End.md#step-10-review) "
        "and [8e](doc-Part-3-End.md#step-8e--populate).\n", encoding="utf-8")
    gaps, checked = router_gaps(tmp_path, "doc.md", line)
    assert checked == 3
    assert gaps == [("doc-alt.md", "3", "8e")]


def test_a_part_mention_in_another_shape_is_reported(tmp_path):
    line = "Alt mode reads `doc-alt.md`, then Part 2 except Step 4."
    (tmp_path / "doc-alt.md").write_text("No link here.\n", encoding="utf-8")
    gaps, _ = router_gaps(tmp_path, "doc.md", line)
    assert gaps == [("doc.md", "2", "unparsed")]
    # A backticked file the handlers folder does not hold is reported, not read.
    gaps, _ = router_gaps(tmp_path, "doc.md", "Alt mode reads `SKILL.md`, then Part 2.")
    assert gaps == [("doc.md", "SKILL.md", "not in handlers")]


def test_a_part_the_sentence_names_without_steps_or_not_at_all_is_read(tmp_path):
    line = ("Alt mode reads `doc-alt.md`, then Part 3 for Step 9. "
            "Std mode reads `doc-std.md`, then Part 2.")
    (tmp_path / "doc-alt.md").write_text(
        "See [4](doc-Part-2-Gather.md#step-4-make) and "
        "[9](doc-Part-3-End.md#step-9-emit).\n", encoding="utf-8")
    (tmp_path / "doc-std.md").write_text(
        "See [5](doc-Part-2-Gather.md#step-5-fill).\n", encoding="utf-8")
    gaps, checked = router_gaps(tmp_path, "doc.md", line)
    assert checked == 3
    assert gaps == [("doc-alt.md", "2", "4")]


def test_links_from_the_router_and_from_a_read_part_step_are_read(tmp_path):
    line = "Alt mode reads this file, then Part 3 for Step 9, and Part 2 for Step 4."
    (tmp_path / "doc.md").write_text(
        f"{line}\n\nSee [4](doc-Part-2-Gather.md#step-4-make).\n", encoding="utf-8")
    (tmp_path / "doc-Part-3-End.md").write_text(
        "# Part 3\n\n"
        "### Step 8: Before\n\nSee [7](doc-Part-2-Gather.md#step-7-late).\n\n"
        "### Step 9: Emit\n\nStep 9 text.\n\n"
        "#### Detail\n\n```bash\n# verify, a comment and not a heading\n```\n\n"
        "Still Step 9: see [6](doc-Part-2-Gather.md#step-6-mid).\n\n"
        "## Checklist\n\nSee [5](doc-Part-2-Gather.md#step-5-fill).\n", encoding="utf-8")
    gaps, checked = router_gaps(tmp_path, "doc.md", line)
    assert checked == 2
    assert gaps == [("doc-Part-3-End.md", "2", "6")]


def test_each_linking_site_counts_once_across_modes(tmp_path):
    (tmp_path / "doc.md").write_text(
        "Reading order by mode: Alt mode reads this file. Std mode reads this file, "
        "then Part 2 for Step 4.\n\n"
        "See [1](doc-Part-2-Gather.md#step-1-ask).\n\n"
        "Again [1](doc-Part-2-Gather.md#step-1-ask).\n", encoding="utf-8")
    assert gap_site_counts(tmp_path) == {("doc.md", "2", "1"): 2}


def test_every_split_handler_has_a_router_line_or_is_reviewed(tmp_path):
    (tmp_path / "x.md").write_text("# X\n\nRead Part 2 for the rest.\n", encoding="utf-8")
    (tmp_path / "x-Part-2-A.md").write_text("# X Part 2\n", encoding="utf-8")
    (tmp_path / "y.md").write_text(
        "Reading order by mode: Alt mode reads this file, then Part 2.\n", encoding="utf-8")
    (tmp_path / "y-Part-2-B.md").write_text("# Y Part 2\n", encoding="utf-8")
    (tmp_path / "z.md").write_text("# Z, not split\n", encoding="utf-8")
    assert unrouted_split_handlers(tmp_path) == {"x.md"}
    assert unrouted_split_handlers(HANDLERS) == UNROUTED_SPLIT_HANDLERS
