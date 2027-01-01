"""Static gate on the /planwise skill's shell-injection lines.

The skill body carries one column-one ``!`` line that runs before the model
sees the prompt, and frontmatter that grants exactly that command. A defect
here aborts every subcommand, so the checks below read the real SKILL.md:

- the ``!`` line starts at column one and ends with ``|| true``, so a failing
  script cannot abort the skill;
- ``allowed-tools`` and the ``!`` line name the identical script token, and
  the grant carries no ``Bash(true)`` (``|| true`` needs none);
- ``arguments:`` declares only ``sub``, and the ``!`` line passes only
  single-quoted named placeholders. An unsupplied positional such as ``$1``
  stays literal and the permission check refuses the whole skill, and a
  second free-text word can carry an apostrophe that ends the quote;
- the skill stays model-invocable, because a handler spawns a subagent that
  runs ``/planwise review``;
- the ``## List`` section names the one-call fallback and ``/planwise init``;
- the routing table and the Help block still list ``list``;
- ``allowed-tools`` holds one exact ``Read`` entry for each handler, handler
  Part and reference on disk, and one entry per folder in ``ROOTED_GRANTS``.
  A permission rule that starts with one slash is not an absolute path. So on
  Linux and macOS, where the plugin root starts with a slash, an exact entry
  matches nothing, and the folder entry with one more slash does;
- the frontmatter stays under ``FRONTMATTER_CAP``. Past about 16,000 bytes
  ``claude plugin validate`` 2.1.357 no longer reads it, so a second exact entry
  for each file does not fit.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

PLUGIN = Path(__file__).resolve().parent.parent / "plugins" / "planwise"
SKILL_MD = PLUGIN / "skills" / "planwise" / "SKILL.md"
SCRIPTS = PLUGIN / "scripts"

EXPECTED_ARGUMENTS = "sub"
SCRIPT_TOKEN_RE = re.compile(r'"\$\{CLAUDE_PLUGIN_ROOT\}/[^"]+"')
PLACEHOLDER_RE = re.compile(r"'\$([A-Za-z_][A-Za-z0-9_]*)'")
READ_ENTRY_RE = re.compile(r"(?<![\w/.-])Read(?:\([^()]*\))?")
ROOTED_GRANTS = [f"Read(/${{CLAUDE_PLUGIN_ROOT}}/{folder}/*)" for folder in ("handlers", "references")]
FRONTMATTER_CAP = 15_800
READ_ORDER_RE = re.compile(r"\bRead \[?(handlers/[\w.-]+\.md)")


def _frontmatter(lines: list[str]) -> dict[str, str] | None:
    if not lines or lines[0] != "---":
        return None
    front: dict[str, str] = {}
    key = ""
    for line in lines[1:]:
        if line == "---":
            return front
        if line.startswith((" ", "\t")):
            front[key] = f"{front.get(key, '')} {line.strip()}".strip()
            continue
        name, sep, value = line.partition(":")
        if sep:
            key = name.strip()
            front[key] = "" if value.strip() in (">", ">-") else value.strip()
    return None


def _section(lines: list[str], heading: str) -> list[str]:
    try:
        start = lines.index(heading)
    except ValueError:
        return []
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
    return lines[start + 1 : end]


def skill_line_failures(text: str) -> list[str]:
    """Return one message per failed check; an empty list means the skill passes."""
    failures: list[str] = []
    lines = text.splitlines()
    front = _frontmatter(lines)
    if front is None:
        return ["SKILL.md has no closed frontmatter block"]

    allowed = front.get("allowed-tools", "")
    if not allowed:
        failures.append("frontmatter has no allowed-tools line")
    if "Bash(true)" in allowed:
        failures.append("allowed-tools grants Bash(true); `|| true` needs no grant")
    if front.get("arguments") != EXPECTED_ARGUMENTS:
        failures.append(f"arguments: is {front.get('arguments')!r}, expected {EXPECTED_ARGUMENTS!r}")
    if front.get("disable-model-invocation") != "false":
        failures.append("disable-model-invocation must stay false")

    indented = [ln for ln in lines if ln.lstrip().startswith("!`") and not ln.startswith("!`")]
    if indented:
        failures.append(f"{len(indented)} injection line(s) do not start at column one")
    bang = [ln for ln in lines if ln.startswith("!`")]
    if len(bang) != 1:
        failures.append(f"expected exactly one column-one `!` line, found {len(bang)}")
        return failures
    line = bang[0]
    if not line.endswith(" || true`"):
        failures.append("the `!` line does not end with `|| true`")

    grant_tokens = SCRIPT_TOKEN_RE.findall(allowed)
    line_tokens = SCRIPT_TOKEN_RE.findall(line)
    if len(grant_tokens) != 1 or grant_tokens != line_tokens:
        failures.append(f"script token differs: allowed-tools {grant_tokens} vs `!` line {line_tokens}")

    names = PLACEHOLDER_RE.findall(line)
    if names != (front.get("arguments") or "").split() or names != EXPECTED_ARGUMENTS.split():
        failures.append(f"`!` line placeholders {names} do not match arguments: {EXPECTED_ARGUMENTS!r}")
    rest = PLACEHOLDER_RE.sub("", SCRIPT_TOKEN_RE.sub("", line))
    if "$" in rest:
        failures.append("the `!` line holds a `$` outside the script token and the quoted placeholders")

    list_section = "\n".join(_section(lines, "## List"))
    if 'skill_preflight.py" list' not in list_section:
        failures.append('## List does not name the one-call command `skill_preflight.py" list`')
    if "/planwise init" not in list_section:
        failures.append("## List does not name `/planwise init`")

    if not any(ln.startswith("| `list` |") for ln in lines):
        failures.append("the routing table has no `list` row")
    if not any(ln.startswith("  list") for ln in _section(lines, "## Help")):
        failures.append("the Help block has no line starting `  list`")
    return failures


def _read_grant(path: str) -> str:
    return f"Read(${{CLAUDE_PLUGIN_ROOT}}/{path})"


def _shipped_files() -> list[str]:
    """Every handler, handler Part and reference on disk, relative to the plugin."""
    return [f"{folder}/{p.name}" for folder in ("handlers", "references") for p in sorted((PLUGIN / folder).glob("*.md"))]


def read_grant_failures(text: str, shipped: list[str]) -> list[str]:
    """Compare the Read entries of ``allowed-tools`` with the shipped files.

    One message per handler that the skill says to Read and no entry covers, per
    shipped file or rooted folder with no entry, and per entry that is repeated
    or is neither.
    """
    entries = READ_ENTRY_RE.findall((_frontmatter(text.splitlines()) or {}).get("allowed-tools", ""))
    wanted = [*(_read_grant(path) for path in shipped), *ROOTED_GRANTS]
    ordered = [path for path in dict.fromkeys(READ_ORDER_RE.findall(text)) if _read_grant(path) not in entries]
    unique = list(dict.fromkeys(entries))
    return [
        *(f"the skill says to Read {path}, and no Read grant covers it" for path in ordered),
        *(f"add to allowed-tools: {grant}" for grant in wanted if grant not in entries),
        *(f"remove from allowed-tools, it is not one shipped file or rooted folder: {entry}" for entry in unique if entry not in wanted),
        *(f"allowed-tools repeats {entry}" for entry in unique if entries.count(entry) > 1),
    ]


def answer_route_failures(text: str) -> list[str]:
    """Check that the ``run`` row sends ``--answer`` to its own handler first."""
    rows = [ln for ln in text.splitlines() if ln.startswith("| `run` |")]
    if len(rows) != 1:
        return [f"expected one `run` row in the routing table, found {len(rows)}"]
    places = [rows[0].find(part) for part in ("`--answer`", "](../../handlers/run-answers.md)", "](../../handlers/run.md)")]
    if -1 in places or places != sorted(places):
        return ["the `run` row does not name --answer, then run-answers.md, then the link to run.md"]
    return []


def answer_help_failures(text: str) -> list[str]:
    """Check that the Help block shows ``--answer`` for ``run`` and says what it does."""
    help_lines = _section(text.splitlines(), "## Help")
    failures: list[str] = []
    if not any(ln.startswith("  run [") and "[--answer [<plan>]]" in ln for ln in help_lines):
        failures.append("the `run` help line does not hold [--answer [<plan>]]")
    if sum(ln.strip().startswith("--answer asks what an unattended run") for ln in help_lines) != 1:
        failures.append("the Help block does not hold one line that explains run --answer")
    return failures


def resume_folder_failures(readme: str) -> list[str]:
    """Check that each README bullet on a resume by hand names the folder to type it in."""
    lines = readme.splitlines()
    try:
        start = lines.index("#### Auto run") + 1
    except ValueError:
        return ["the README has no heading Auto run"]
    end = next((i for i in range(start, len(lines)) if lines[i].startswith("#")), len(lines))
    failures: list[str] = []
    for name, wanted in (
        ("Stop and resume", ("--auto-resume", "`Checkout:`", '"The Checkout of a Run"')),
        ("Graceful degradation", ("--auto-resume", "`Checkout:`")),
    ):
        bullets = [ln for ln in lines[start:end] if ln.startswith(f"- **{name}.**")]
        if len(bullets) != 1:
            failures.append(f"expected one bullet {name}, found {len(bullets)}")
            continue
        failures.extend(f"the bullet {name} does not hold {part}" for part in wanted if part not in bullets[0])
    return failures


class TestRunAnswerSurfaces(unittest.TestCase):
    def test_run_row_routes_answer_before_the_run_handler(self):
        text = SKILL_MD.read_text(encoding="utf-8")
        self.assertEqual(answer_route_failures(text), [])
        row = next(ln for ln in text.splitlines() if ln.startswith("| `run` |"))
        old = text.replace(row, "| `run` | Read [handlers/run.md](../../handlers/run.md) |")
        self.assertTrue(answer_route_failures(old))

    def test_help_shows_the_answer_flag_of_run(self):
        text = SKILL_MD.read_text(encoding="utf-8")
        self.assertEqual(answer_help_failures(text), [])
        self.assertEqual(len(answer_help_failures(text.replace(" [--answer [<plan>]]", ""))), 1)
        self.assertEqual(len(answer_help_failures(text.replace("--answer asks what an unattended run", ""))), 1)

    def test_readme_names_the_folder_of_a_resume_by_hand(self):
        readme = (PLUGIN / "README.md").read_text(encoding="utf-8")
        self.assertEqual(resume_folder_failures(readme), [])
        command = "`/planwise run --auto-resume <run-id>`"
        old = "\n".join(
            ln.partition(command)[0] + command if ln.startswith(("- **Stop and resume.**", "- **Graceful degradation.**")) else ln
            for ln in readme.splitlines()
        )
        self.assertEqual(
            resume_folder_failures(old),
            [
                "the bullet Stop and resume does not hold `Checkout:`",
                'the bullet Stop and resume does not hold "The Checkout of a Run"',
                "the bullet Graceful degradation does not hold `Checkout:`",
            ],
        )


class TestPlanwiseSkillLines(unittest.TestCase):
    def test_real_skill_passes_every_check(self):
        self.assertEqual(skill_line_failures(SKILL_MD.read_text(encoding="utf-8")), [])

    def test_granted_scripts_exist_beside_the_skill(self):
        for name in ("skill_preflight.py", "list_plans.py"):
            self.assertTrue((SCRIPTS / name).is_file(), name)

    def test_gate_rejects_positional_placeholders(self):
        text = SKILL_MD.read_text(encoding="utf-8").replace("'$sub' || true", '"$0" "$1" || true')
        self.assertTrue(skill_line_failures(text))


class TestReadGrants(unittest.TestCase):
    BASH = 'Bash(python -B "${CLAUDE_PLUGIN_ROOT}/scripts/skill_preflight.py" *)'
    ROOTED = " ".join(ROOTED_GRANTS)
    ROW = "| list | if a PLANWISE_LIST_FALLBACK: line is present, Read handlers/list.md and follow it |"

    def _failures(self, allowed: str) -> list[str]:
        return read_grant_failures(f"---\nallowed-tools: {allowed}\n---\n{self.ROW}\n", ["handlers/list.md"])

    def test_real_skill_grants_each_shipped_file(self):
        text = SKILL_MD.read_text(encoding="utf-8")
        self.assertTrue(READ_ORDER_RE.findall(text), "found no line that says to Read a handler")
        failures = read_grant_failures(text, _shipped_files())
        self.assertFalse(failures, "\n" + "\n".join(failures))

    def test_skill_without_a_read_grant_names_the_handler(self):
        self.assertIn("the skill says to Read handlers/list.md, and no Read grant covers it", self._failures(self.BASH))

    def test_exact_file_grant_passes(self):
        grant = _read_grant("handlers/list.md")
        self.assertEqual(self._failures(f"{self.BASH} {grant} {self.ROOTED}"), [])
        self.assertEqual(self._failures(f">-\n  {self.BASH}\n  {grant}\n  " + "\n  ".join(ROOTED_GRANTS)), [])

    def test_a_missing_rooted_folder_is_named(self):
        grant = _read_grant("handlers/list.md")
        for kept, lost in (ROOTED_GRANTS, ROOTED_GRANTS[::-1]):
            with self.subTest(lost=lost):
                self.assertEqual(self._failures(f"{self.BASH} {grant} {kept}"), [f"add to allowed-tools: {lost}"])

    def test_frontmatter_stays_under_the_validator_cap(self):
        front = SKILL_MD.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n").split(b"\r\n---\r\n", 1)[0]
        self.assertGreater(len(front), 5_000, "found no frontmatter to measure")
        self.assertLess(len(front), FRONTMATTER_CAP)

    def test_each_kind_of_file_is_named_when_its_grant_is_lost(self):
        text = SKILL_MD.read_text(encoding="utf-8")
        for path in ("handlers/init.md", "handlers/run-Part-2-AutoRun.md", "references/00-Reference-Library.md"):
            with self.subTest(path=path):
                changed = text.replace(f"  {_read_grant(path)}\n", "")
                self.assertNotEqual(changed, text)
                self.assertIn(f"add to allowed-tools: {_read_grant(path)}", read_grant_failures(changed, _shipped_files()))

    def test_entry_that_is_not_one_shipped_file_is_refused(self):
        grant = _read_grant("handlers/list.md")
        for entry in ("Read", _read_grant("handlers/*"), _read_grant("handlers/gone.md"), "Read(/${CLAUDE_PLUGIN_ROOT}/**)"):
            with self.subTest(entry=entry):
                self.assertEqual(
                    self._failures(f"{self.BASH} {grant} {self.ROOTED} {entry}"),
                    [f"remove from allowed-tools, it is not one shipped file or rooted folder: {entry}"],
                )


if __name__ == "__main__":
    unittest.main()
