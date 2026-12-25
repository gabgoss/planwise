#!/usr/bin/env python3
"""Contract pins for the three backlog authoring agents.

The preflight writes a fact sheet, the planner reads it and writes a design
file, and the author reads both. The agents are prose, so the field names one
agent writes and the next agent reads can drift apart with no error. These
tests pin the field names each consumer must name, the prohibitions every agent
states in words, the shared process reference, and the model and effort pins.

Run with:  python -m pytest tests/test_backlog_authoring_agents.py -q
"""

import contextlib
import io
import re
import shlex
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import snapshot_hashes

PLUGIN = Path(__file__).resolve().parent.parent / "plugins" / "planwise"
AGENTS = PLUGIN / "agents"
PREFLIGHT = AGENTS / "backlog-preflight.md"
PLANNER = AGENTS / "backlog-planner.md"
AUTHOR = AGENTS / "backlog-author.md"
ALL_AGENTS = [PREFLIGHT, PLANNER, AUTHOR]

PROCESS_REFERENCE = "references/backlog-creation-process.md"
REVIEW_TIER = PLUGIN / "references" / "backlog-review-tier.md"
PIN_SCRIPT = "snapshot_hashes.py"

# agent file -> (model, effort)
PINNED = {
    PREFLIGHT: ("sonnet", "medium"),
    PLANNER: ("opus", "high"),
    AUTHOR: ("sonnet", "medium"),
}


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _frontmatter_keys(path: Path) -> dict:
    """Return the top-level `key: value` pairs of the YAML frontmatter block.

    Comment lines are skipped. A folded or literal block (`key: >` or `key: |`)
    takes its indented continuation lines, joined by single spaces.
    """
    lines = _read(path).splitlines()
    assert lines and lines[0].strip() == "---", f"{path.name} has no frontmatter"
    keys = {}
    block_key = None
    for line in lines[1:]:
        if line.strip() == "---":
            return keys
        if line.lstrip().startswith("#"):
            continue
        if line[:1].isspace():
            if block_key is not None and line.strip():
                keys[block_key] = f"{keys[block_key]} {line.strip()}".strip()
            continue
        block_key = None
        if ":" in line:
            key, _, value = line.partition(":")
            key, value = key.strip(), value.strip()
            if value[:1] in (">", "|"):
                block_key, value = key, ""
            keys[key] = value
    raise AssertionError(f"{path.name} frontmatter is not closed")


def _tool_list(value: str) -> list:
    """Split a frontmatter tool line such as `Read, Write, Glob` into names."""
    return [name.strip() for name in value.split(",") if name.strip()]


def _section(text: str, heading: str) -> str:
    """Return the body under `heading` up to the next heading of the same or higher level."""
    level = len(heading) - len(heading.lstrip("#"))
    lines = text.splitlines()
    for start, line in enumerate(lines):
        if line.startswith(heading):
            break
    else:
        raise AssertionError(f"heading {heading!r} not found")
    body = []
    for line in lines[start + 1:]:
        stripped = line.lstrip("#")
        line_level = len(line) - len(stripped)
        if 0 < line_level <= level and stripped.startswith(" "):
            break
        body.append(line)
    return "\n".join(body)


DISPOSITIONS = ("HOLDS", "RESOLVED", "DUPLICATE", "ALREADY_MET", "PREMISE_FAILS")


def _pin_commands(path: Path) -> list:
    """Return the fenced lines of a shipped file that call the snapshot script."""
    lines, fenced = [], False
    for line in _read(path).splitlines():
        stripped = line.strip()
        if stripped.startswith("```"):
            fenced = not fenced
        elif fenced and f"scripts/{PIN_SCRIPT}" in stripped:
            lines.append(stripped)
    return lines


def _run_pin_command(command: str, values: dict) -> tuple:
    """Fill a fenced line's placeholders, run it in process, return (code, stdout)."""
    for name, value in values.items():
        command = command.replace("{" + name + "}", value)
    argv = shlex.split(command.split(PIN_SCRIPT, 1)[1])
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        code = snapshot_hashes.main(argv)
    return code, out.getvalue()


def _listed(folder: Path) -> dict:
    """The author's `{files}` and `{pins}`, from its `*-design.*` listing of the folder."""
    names = sorted(p.name for p in folder.glob("*-design.*"))
    pins = [n for n in names if n.endswith(".pin.json")]
    # A pin whose design is gone still adds that design's path.
    designs = sorted({n for n in names if n.endswith(".md")}
                     | {n[: -len(".pin.json")] + ".md" for n in pins})

    def quoted(items):
        return " ".join(f'"{folder.as_posix()}/{name}"' for name in items)

    return {"files": quoted(designs), "pins": quoted(pins)}


class BacklogAuthoringAgentContractTests(unittest.TestCase):
    def test_planner_consumes_preflight_fields(self):
        text = _read(PLANNER)
        for literal in ("DISPOSITION", "ANCHORS", "CRITERIA", "HOLDS"):
            with self.subTest(literal=literal):
                self.assertIn(literal, text)
        read_section = _section(text, "## 1. READ")
        for field in ("DISPOSITION", "ANCHORS", "CRITERIA", "SOURCE_PINS"):
            with self.subTest(read_field=field):
                self.assertIn(f"`{field}`", read_section)

    def test_author_consumes_planner_fields(self):
        text = _read(AUTHOR)
        for literal in ("DESIGN", "STEPS", "VERIFICATION", "QUESTIONS", "SUB_ITEMS", "ITEMS_ALREADY_MET"):
            with self.subTest(literal=literal):
                self.assertIn(literal, text)
        # HOLDS reaches the author only through a design file, so the mapping
        # table maps it by its DESIGN rows. The READ section names all five.
        mapping = _section(text, "### Mapping From Inputs to the Item")
        for value in DISPOSITIONS:
            with self.subTest(read_disposition=value):
                self.assertIn(f"`{value}`", _section(text, "## 1. READ"))
            if value != "HOLDS":
                with self.subTest(mapping_disposition=value):
                    self.assertIn(value, mapping)
        status_block = _section(text, "## Status Block")
        for field in ("ITEMS_FILED", "ITEMS_REWRITTEN", "ITEMS_ALREADY_MET", "ITEMS_RETIRED"):
            with self.subTest(status_field=field):
                self.assertRegex(status_block, rf"(?m)^{field}:")

    def test_sub_item_refined_rule_is_stated(self):
        # A DECOMPOSE sub-item's `refined` value, and the sources of the sections
        # the shape gate reads, are stated where each side reads them.
        pins = (
            (AUTHOR, "### Mapping From Inputs to the Item", "a sub-item gets `refined: true` when"),
            (AUTHOR, "### Mapping From Inputs to the Item", "sub-item filed refined: false --"),
            (AUTHOR, "### Mapping From Inputs to the Item", "as one `# user-run:` line, as the"),
            (PLANNER, "## 4. WRITE", "A line with no check is filed `refined: false`"),
            (PLUGIN / PROCESS_REFERENCE, "## 6.", "each filed `refined: true` when the `SUB_ITEMS` line yields"),
        )
        for path, heading, literal in pins:
            with self.subTest(file=path.name, literal=literal):
                self.assertIn(literal, _section(_read(path), heading))

    def test_confirmed_metadata_reaches_the_author(self):
        # A title, priority and abbrev the user confirmed travel by field name:
        # the caller's candidate block, the preflight's fact sheet, the author.
        sheet = _section(_read(PREFLIGHT), "## 3. WRITE")
        author = _read(AUTHOR)
        for field in ("TITLE", "PRIORITY", "ABBREV"):
            with self.subTest(field=field):
                self.assertRegex(sheet, rf"(?m)^{field}: ")
                self.assertIn(f"`{field}`", _section(author, "## 1. READ"))
                self.assertIn(f"`{field}`", _section(author, "## 3. WRITE"))
        self.assertIn(
            "line for each value the user confirmed or the workflow fixes",
            _section(_read(PLUGIN / PROCESS_REFERENCE), "## 3."),
        )

    def test_promote_batch_candidate_block_carries_the_fixed_domain(self):
        # The workflow fixes the domain of a promotion item. Its candidate block
        # must say so, or the author drafts a domain of its own.
        path = PLUGIN / "references" / "lessons-promote-batch-workflow-Part-2-DraftAndWrite.md"
        self.assertIn(
            "candidate block carries the line `abbrev: DOC`",
            _section(_read(path), "### 5.1a"),
        )

    def test_no_agent_names_the_question_tool_or_plan_mode(self):
        for path in ALL_AGENTS:
            text = _read(path)
            for literal in ("AskUserQuestion", "EnterPlanMode"):
                with self.subTest(agent=path.name, literal=literal):
                    self.assertNotIn(literal, text)

    def test_planner_never_authors_a_session_plan(self):
        self.assertIn("never authors a session plan", _read(PLANNER))

    def test_absence_evidence_needs_spellings_and_control(self):
        preflight = _section(_read(PREFLIGHT), "### 2.6")
        for literal in ("searched:", "control:", "absence unproven"):
            with self.subTest(preflight_literal=literal):
                self.assertIn(literal, preflight)
        planner = _section(_read(PLANNER), "## 3. DECIDE")
        for literal in ("rests on an absence claim", "positive control"):
            with self.subTest(planner_literal=literal):
                self.assertIn(literal, planner)

    def test_every_agent_cites_the_creation_process_reference(self):
        for path in ALL_AGENTS:
            with self.subTest(agent=path.name):
                self.assertIn(PROCESS_REFERENCE, _read(path))

    def test_pinned_model_and_effort_per_agent(self):
        for path, (model, effort) in PINNED.items():
            keys = _frontmatter_keys(path)
            with self.subTest(agent=path.name):
                self.assertEqual(keys.get("model"), model)
                self.assertEqual(keys.get("effort"), effort)
                self.assertNotIn("background", keys)
                self.assertTrue(keys.get("description"), "folded description parsed empty")
        preflight = _frontmatter_keys(PREFLIGHT)
        self.assertNotIn("Edit", _tool_list(preflight["tools"]))
        self.assertIn("Edit", _tool_list(preflight["disallowedTools"]))
        planner_denied = _tool_list(_frontmatter_keys(PLANNER)["disallowedTools"])
        for name in ("SendMessage", "ToolSearch"):
            with self.subTest(planner_denied=name):
                self.assertIn(name, planner_denied)

    def test_every_design_is_gate_checked_before_filing(self):
        command = 'lint_item_gates.py" --config "{planwise_root}/config.yaml" --design'
        planner = _read(PLANNER)
        self.assertIn(command, _section(planner, "## 4. WRITE"))
        self.assertIn("`WARNING` lines", _section(planner, "## 5. RESUME"))
        reference = _read(PLUGIN / PROCESS_REFERENCE)
        self.assertIn(command, _section(reference, "## 8."))
        for heading in ("## 3.", "## 4."):
            with self.subTest(path=heading):
                self.assertIn("the gate check of section 8", _section(reference, heading))

    def test_every_caller_that_restates_the_dispatches_names_the_gate_check(self):
        cited = re.compile(
            r"(?i)gate check of \[?`(?:references/)?backlog-creation-process\.md`(?:\]\([^)]*\))? § 8"
        )
        for relative in (
            "handlers/backlog-Part-5-CloseAndFollowUp.md",
            "handlers/backlog-Part-2-LoopMode.md",
            "handlers/backlog-Part-4-Refine.md",
            "handlers/harvest.md",
            "references/lessons-promote-batch-workflow-Part-2-DraftAndWrite.md",
        ):
            with self.subTest(caller=relative):
                self.assertRegex(_read(PLUGIN / relative), cited)

    def test_the_item_template_says_how_to_record_a_count_and_a_control(self):
        template = _read(PLUGIN / "templates" / "backlog-item.md")
        guidance = template.split("\n## Verification\n", 1)[1].split("\n## Open Questions\n", 1)[0]
        for literal in (
            "`pre-edit: {n}`",
            "`control (pattern='…' path='…'): {n}`",
            "`control (sample '{line}'): {n}`",
            "scripts/lint_item_gates.py",
        ):
            with self.subTest(literal=literal):
                self.assertIn(literal, guidance)

    def test_planner_writes_a_provisional_design_and_the_process_routes_no_status_block(self):
        planner = _read(PLANNER)
        self.assertNotIn("exceed `maxTurns`", planner)
        self.assertNotIn("maxTurns", _section(planner, "## Failure Semantics"))
        expected = {
            "## 2. EVALUATE": "DESIGN: PENDING",
            "## 4. WRITE": "overwrites the `DESIGN: PENDING` file",
            "## 5. RESUME": "a starting point, not an answer",
            "## Status Block": "references/backlog-creation-process.md` section 5",
        }
        for heading, literal in expected.items():
            with self.subTest(planner_section=heading):
                self.assertIn(literal, _section(planner, heading))
        reference = _read(PLUGIN / PROCESS_REFERENCE)
        route = _section(reference, "## 5.")
        for literal in ("no status block", "DESIGN: PENDING", "`TASK_STATUS:`", "SendMessage"):
            with self.subTest(route_literal=literal):
                self.assertIn(literal, route)
        for heading in ("## 3.", "## 4."):
            body = _section(reference, heading)
            for literal in ("no status block", "section 5", "DESIGN: PENDING"):
                with self.subTest(path=heading, literal=literal):
                    self.assertIn(literal, body)

    def test_design_file_is_final_after_its_status_block(self):
        planner, author = _read(PLANNER), _read(AUTHOR)
        reference = _read(PLUGIN / PROCESS_REFERENCE)
        final = "does not change after its status block"
        pins = (
            ("planner 5", _section(planner, "## 5. RESUME"), (final, "is not a resume")),
            ("process 5", _section(reference, "## 5."),
             (final, "-design.pin.json", "design changed after its status block", "design pin missing",
              "design file missing", "design pin not run", "design changed after the author read it")),
            ("author 4", _section(author, "## 4. REPORT"), ("design changed after the author read it",)),
        )
        for where, body, literals in pins:
            for literal in literals:
                with self.subTest(where=where, literal=literal):
                    self.assertIn(literal, body)
        # A caller reads the author's ISSUES lines from its own path's steps.
        for heading in ("## 3.", "## 4."):
            with self.subTest(path=heading):
                self.assertIn("line in the author's `ISSUES`", _section(reference, heading))
        self.assertNotIn("holds no messaging tool", reference)
        # A handler row that resumes a failed agent sends a pin finding to the process instead.
        for handler in ("backlog-Part-2-LoopMode.md", "backlog-Part-4-Refine.md"):
            with self.subTest(handler=handler):
                self.assertIn("design-pin line", _read(PLUGIN / "handlers" / handler))

    def test_a_redispatched_author_can_be_limited_to_one_design(self):
        # File mode reads every block and design, so a second dispatch needs a selector.
        author = _read(AUTHOR)
        reference = _read(PLUGIN / PROCESS_REFERENCE)
        self.assertIn("| `only` |", _section(author, "## 1. READ"))
        self.assertIn("only: {", reference)
        self.assertIn("one re-pin round", _section(reference, "## 5."))

    def test_every_design_writer_runs_the_same_pin(self):
        planner = _pin_commands(PLANNER)
        self.assertEqual(len(planner), 1)
        # The main session writes a design with no planner, so it pins it too.
        self.assertEqual(_pin_commands(REVIEW_TIER), [planner[0].replace("{id}", "{label}")])

    def test_pin_commands_detect_every_write_after_the_status_block(self):
        planner, author = _pin_commands(PLANNER), _pin_commands(AUTHOR)
        self.assertEqual((len(planner), len(author)), (1, 5))
        design = "DESIGN:            REFINED\n"
        rewritten = design + "A later write.\n"
        arms = (
            # name, pinned designs, write after the pins, write after the author's read,
            # expected codes, the finding each named design takes, and its label
            ("clean", "ab", {}, {}, [0, 0, 0, 0, 0], {}, None),
            ("rewritten after its pin", "ab", {"b": rewritten}, {}, [0, 0, 1], {"b": "moved:"}, "author-read"),
            ("no pin", "a", {}, {}, [0, 0, 1], {"b": "added:"}, "author-read"),
            ("every design deleted", "ab", {"a": None, "b": None}, {}, [0, 0, 1],
             {"a": "removed:", "b": "removed:"}, "author-read"),
            ("rewritten after the read", "ab", {}, {"b": rewritten}, [0, 0, 0, 0, 1], {"b": "moved:"},
             "author-end"),
        )
        for name, pinned, after_pin, after_read, expected, found, label in arms:
            # A project path can hold a space, so every arm runs in a folder that does.
            with self.subTest(arm=name), tempfile.TemporaryDirectory(prefix="hand over ") as tmp:
                folder = Path(tmp)
                base = {"plugin_root": PLUGIN.as_posix(), "handover_dir": folder.as_posix()}
                for item in "ab":
                    (folder / f"{item}-design.md").write_text(design, encoding="utf-8")
                for item in pinned:
                    self.assertEqual(_run_pin_command(planner[0], {**base, "id": item})[0], 0)
                    self.assertTrue((folder / f"{item}-design.pin.json").is_file())

                def write(changes, folder=folder):
                    for item, text in changes.items():
                        target = folder / f"{item}-design.md"
                        if text is None:
                            target.unlink()
                        else:
                            target.write_text(text, encoding="utf-8")

                write(after_pin)
                values = {**base, **_listed(folder)}
                codes, output = [], ""
                for index, command in enumerate(author[: len(expected)]):
                    if index == 3:
                        write(after_read)
                    code, output = _run_pin_command(command, values)
                    codes.append(code)
                self.assertEqual(codes, expected, output)
                for item, kind in found.items():
                    line = next((ln for ln in output.splitlines()
                                 if ln.startswith(kind) and f"{item}-design.md" in ln), None)
                    self.assertIsNotNone(line, output)
                    self.assertIn(f"label '{label}'", line)


if __name__ == "__main__":
    unittest.main()
