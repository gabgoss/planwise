"""Tests for scripts/lint_task_file_structure.py.

The positive fixtures are built from the live ``templates/task-file.md`` task
body, with its slots filled in, so a rule that the shipped template itself
cannot satisfy shows up here as a failing positive control rather than passing
on a fixture written from the script's own rules.
"""

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = REPO_ROOT / "plugins" / "planwise" / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import lint_task_file_structure as lint
import plan_checks
import scaffold_render as render
from temp_tree import stop_config_walk

SCRIPT = SCRIPTS / "lint_task_file_structure.py"
TEMPLATE = REPO_ROOT / "plugins" / "planwise" / "templates" / "task-file.md"
TASK_NAME = "AB-S01-01-01-Sonnet-Widget.md"

CODE_OUTPUT = "**Output:** `scripts/widget.py` (new), `tests/test_widget.py` (new)"
NOTEBOOK_OUTPUT = "**Output:** `notebooks/report.ipynb` (new)"
SQL_OUTPUT = "**Output:** `db/migrations/0002_add_widget.sql` (new)"

FILLED_SLOTS = {
    "{cmd_before_1}": "ruff check scripts/widget.py",
    "{cmd_before_2}": "wc -l scripts/widget.py",
    "{cmd_after_1}": "ruff check scripts/widget.py",
    "{cmd_after_2}": "pytest -q tests/test_widget.py",
    "{cmd_after_3}": "pytest -q tests/test_widget.py",
}


def _template_body() -> str:
    """Return the task-file body the template wraps in its ```markdown fence."""
    lines = TEMPLATE.read_text(encoding="utf-8").replace("\r\n", "\n").split("\n")
    start = lines.index("```markdown") + 1
    end = lines.index("## Naming Convention")
    while lines[end] != "```":
        end -= 1
    return "\n".join(lines[start:end]) + "\n"


def _with_output(output_line: str) -> str:
    """The template body with its ``**Output:**`` line replaced."""
    return re.sub(r"^\*\*Output:\*\*[^\n]*?(?=\r?$)", lambda _m: output_line, _template_body(),
                  count=1, flags=re.MULTILINE)


def _filled(output_line: str, extra_table_rows: str = "") -> str:
    """The template body with its Output line and Before/After slots filled."""
    body = _with_output(output_line)
    for slot, command in FILLED_SLOTS.items():
        body = body.replace(slot, command)
    if extra_table_rows:
        body = body.replace(
            "| `.{run:other_ext}` | `{run:other_cmd}` |",
            extra_table_rows + "\n| `.{run:other_ext}` | `{run:other_cmd}` |",
        )
    return body


FORMAT_ROW = "| `.py` (format) | `{format-cmd} {path}` |"


def _write(tmp_path: Path, text: str, name: str = TASK_NAME) -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8", newline="\n")
    return path


def _rules(text: str) -> list:
    return [(f.rule, f.message.split(":")[0]) for f in lint.lint_text(text, TASK_NAME)]


E11_INLINE = """# Task: Sonnet-Widget

**Task ID:** AB-S01-01-01
**Output:** `scripts/widget.py` (new)

## Objective

Write the widget.

## Expected Output

- `scripts/widget.py`

## Verification Commands

> [!verify] Before / After Commands
> **Before (runner):**
> ```
> Glob  pattern='**/widget.py'  path='/abs/scripts'
> # pre-edit: No files found → expect 1 file after
> ```
> **After (runner):**
> ```
> python -m ruff check /abs/scripts/widget.py
> # pre-edit: n/a (new file) → expect All checks passed!
> ```

## Success Criteria

- [ ] The widget exists
"""


# --- the template itself ------------------------------------------------------

def test_template_body_with_no_code_output_is_clean():
    assert lint.lint_text(_template_body(), TASK_NAME) == []


# --- verification-section (Reviewer Checks 013, 014) --------------------------

def test_section_positive_template_filled_has_no_section_finding():
    rules = _rules(_filled(CODE_OUTPUT, FORMAT_ROW))
    assert [r for r in rules if r[0] == lint.RULE_SECTION] == []


def test_section_missing_heading_fires_check_013():
    text = E11_INLINE.split("## Verification Commands")[0] + "## Success Criteria\n\n- [ ] x\n"
    rules = _rules(text)
    assert (lint.RULE_SECTION, "Reviewer Check 013") in rules


def test_section_with_only_unfilled_slots_fires_check_014():
    body = _with_output(CODE_OUTPUT)
    # Strip the placeholder vocabulary so only the unfilled slots remain.
    body = lint._CMD_PLACEHOLDER_RE.sub("tool", body)
    messages = [f.message for f in lint.lint_text(body, TASK_NAME) if f.rule == lint.RULE_SECTION]
    assert any("template slot left unfilled" in m for m in messages)
    assert any("no {...-cmd} placeholder row and no concrete command" in m for m in messages)


def test_e11_inline_commands_without_table_are_clean():
    assert lint.lint_text(E11_INLINE, TASK_NAME) == []


# --- per-type-commands (Reviewer Checks 034, 035, 036) -------------------------

def test_per_type_positive_code_notebook_and_db():
    assert _rules(_filled(CODE_OUTPUT, FORMAT_ROW)) == []
    notebook = _filled(NOTEBOOK_OUTPUT, "| `.ipynb` | `{exec-cmd} {path}` |")
    assert _rules(notebook) == []
    db = _filled(SQL_OUTPUT).replace(
        "wc -l scripts/widget.py", "{connectivity-check-cmd}"
    )
    assert _rules(db) == []


def test_per_type_template_table_without_format_row_fires_check_035():
    assert (lint.RULE_PER_TYPE, "Reviewer Check 035") in _rules(_filled(CODE_OUTPUT))


def test_per_type_inline_without_lint_fires_check_035():
    text = E11_INLINE.replace("python -m ruff check", "python -B")
    assert (lint.RULE_PER_TYPE, "Reviewer Check 035") in _rules(text)


def test_per_type_notebook_without_exec_fires_check_034():
    text = _filled(NOTEBOOK_OUTPUT).replace("{run:notebook_exec_cmd}", "tool")
    assert (lint.RULE_PER_TYPE, "Reviewer Check 034") in _rules(text)


def test_per_type_connectivity_only_in_after_fires_check_036():
    text = _filled(SQL_OUTPUT).replace(
        "pytest -q tests/test_widget.py", "{connectivity-check-cmd}", 1
    )
    findings = [f for f in lint.lint_text(text, TASK_NAME) if f.rule == lint.RULE_PER_TYPE]
    assert any("Reviewer Check 036" in f.message and "After block only" in f.message
               for f in findings)


# --- per-type rows as the render writes them ------------------------------------

LINT_CONFIG = {"build_commands": {"lint": "python -m ruff check"}}


def _render_spec(outputs: list) -> dict:
    """Invented sample vocabulary: one sprint, one session, one task."""
    task = {
        "number": 1, "name": "Widget", "title": "Step 1 of the widget", "agent": "Sonnet",
        "estimate_k": 21, "depends_on": [], "outputs": outputs,
        "required_context": [{"priority": 1, "path": "src/widget/core.py", "kib": 4.0,
                              "tokens_k": 1.5, "purpose": "the module"}],
    }
    session = {"number": 1, "name": "Build", "objective": "Build the widget", "mode": "DELEGATED",
               "prerequisite": "None (first session)", "tasks": [task]}
    return {
        "plan_name": "WidgetWorks", "abbrev": "AB", "created": "2030-01-15",
        "ordering": "Sprint one only", "resolves": "none",
        "dependencies": [{"dependency": "Widget schema", "required_for": "first session",
                          "status": "Resolved"}],
        "decisions": [{"id": "W1", "decision": "Keep the widget flat", "rationale": "One writer"}],
        "sprints": [{"number": 1, "name": "Core", "purpose": "Build the core",
                     "sessions": [session]}],
    }


def _rendered_task(outputs: list, config, fill: str = "> pytest -q tests/test_widget.py") -> str:
    """The task file the render writes, with each Before/After slot line filled by the author.

    The author replaces the whole slot line, its example comment included, so the
    Per-File-Type rows are the only per-type vocabulary left in the section.
    """
    files, _rec = render.render_all(_render_spec(outputs), project_root=REPO_ROOT, config=config)
    (text,) = [v for k, v in files.items() if k.endswith("-Sonnet-Widget.md")]
    return re.sub(r"^> \{cmd_(?:before|after)_\d+\}[^\n]*?(?=\r?$)", lambda _m: fill,
                  text, flags=re.MULTILINE)


@pytest.mark.parametrize("config", [None, LINT_CONFIG], ids=["config-none", "config-lint"])
def test_rendered_code_rows_credit_only_an_author_lint_command(config):
    messages = _check_035_messages(_rendered_task(["src/widget/core.py"], config))
    # The lint half: the .py row's unfilled author marker, or its configured command.
    assert not [m for m in messages if "lint (" in m]
    # The format half follows an author placeholder, never a {run:...} stock row.
    assert bool([m for m in messages if "format (" in m]) is (config is None)


def _check_035_messages(text: str, **kwargs) -> list:
    return [f.message for f in lint.lint_text(text, TASK_NAME, **kwargs)
            if f.rule == lint.RULE_PER_TYPE and "Reviewer Check 035" in f.message]


# The template's working-directory exemplar quotes a ruff command. An author who
# deletes that exemplar leaves the .py row as the section's only lint command.
_EXEMPLAR_LINT_LINE = "> .venv/Scripts/python.exe -m ruff check src/app.py\n"


def _rendered_without_exemplar(command: str) -> str:
    text = _rendered_task(["src/widget/core.py"], {"build_commands": {"lint": command}})
    assert _EXEMPLAR_LINT_LINE in text
    return text.replace(_EXEMPLAR_LINT_LINE, "")


@pytest.mark.parametrize("command", ["npm run lint", "make lint"])
def test_rendered_code_row_with_the_configured_lint_satisfies_the_lint_half(command):
    text = _rendered_without_exemplar(command)
    assert f"| `.py` | `{command} {{run:py_path}}` |" in text
    assert not [m for m in _check_035_messages(text, lint_command=command) if "lint (" in m]
    # Without the configured command, a tool outside the fixed list is no lint.
    assert [m for m in _check_035_messages(text) if "lint (" in m]


@pytest.mark.parametrize("cell", ["", "n/a", "{FILL: the lint command}"])
def test_rendered_code_row_without_a_command_still_fires_the_lint_half(cell):
    text = _rendered_without_exemplar("npm run lint")
    row = "| `.py` | `npm run lint {run:py_path}` |"
    assert row in text
    text = text.replace(row, f"| `.py` | {cell} |")
    assert [m for m in _check_035_messages(text) if "lint (" in m]


# --- author command evidence: the full rendered template, exemplar fence kept ------

def _authored(outputs: list, config=None, py_cell=None, after=None, fill=None) -> str:
    """A rendered task: the author sets the .py cell and puts one line in the After block."""
    kwargs = {"fill": fill} if fill else {}
    text = _rendered_task(outputs, config, **kwargs)
    assert _EXEMPLAR_LINT_LINE in text
    if py_cell is not None:
        (row,) = [line for line in text.split("\n") if line.startswith("| `.py` |")]
        text = text.replace(row, f"| `.py` | {py_cell} |")
    if after is not None:
        head, tail = text.split("> **After:**\n")
        text = head + "> **After:**\n" + tail.replace(
            "> pytest -q tests/test_widget.py\n", f"> {after}\n", 1)
    return text


def _lint_half(text: str, **kwargs) -> list:
    return [m for m in _check_035_messages(text, **kwargs) if "lint (" in m]


CODE = ["src/widget/core.py"]


def test_exemplar_fence_is_not_a_lint_command():
    text = _authored(CODE, py_cell="`python -B scripts/check.py {run:py_path}`")
    assert _lint_half(text)


def test_configured_lint_command_in_the_after_block_satisfies_the_lint_half():
    text = _authored(CODE, py_cell="`python -B scripts/check.py {run:py_path}`",
                     after="npm run lint src/x.py")
    assert not _lint_half(text, lint_command="npm run lint")
    assert _lint_half(text)


@pytest.mark.parametrize("cell", ["TBD", "—", "`python -m pytest {run:py_path}`"])
def test_filler_or_test_command_in_the_py_row_is_no_lint(cell):
    assert _lint_half(_authored(CODE, py_cell=cell))


def test_filled_rendered_task_with_stock_rows_owes_no_format_command():
    text = _authored(CODE, config=LINT_CONFIG, after="python -m ruff check src/widget/core.py")
    assert _check_035_messages(text) == []


@pytest.mark.parametrize("cell", ["`python -m ruff check --no-cache {path}`",
                                  ("`python -m ruff check --no-cache {path}` then the pytest "
                                   "command above")])
def test_filled_py_cell_with_a_path_variable_credits_the_lint_half(cell):
    assert not _lint_half(_authored(CODE, py_cell=cell))


@pytest.mark.parametrize("cell", ["`python -m pytest {path}`", "`{run:py_lint} {run:py_path}`",
                                  "`<!-- FILL: ruff check the file -->`", "`{lint-tool} {path}`"])
def test_braced_py_cell_without_a_lint_command_earns_no_lint_credit(cell):
    assert _lint_half(_authored(CODE, py_cell=cell))


def test_braced_cell_with_the_configured_lint_credits_the_lint_half():
    text = _authored(CODE, py_cell="`make lint {path}`")
    assert not _lint_half(text, lint_command="make lint")
    assert _lint_half(text)


def _add_fence(text: str, label: str, line: str) -> str:
    """Add a second fence holding ``line`` after the first fence under ``label``."""
    marker = f"> **{label}:**\n"
    head, tail = text.split(marker, 1)
    opening = tail.index("> ```")
    closing = tail.index("> ```", opening + 5)
    end = tail.index("\n", closing) + 1
    return head + marker + tail[:end] + f"> ```\n> {line}\n> ```\n" + tail[end:]


def test_after_label_claims_every_fence_in_its_callout():
    base = _authored(CODE, py_cell="`python -B scripts/check.py {run:py_path}`")
    assert not _lint_half(_add_fence(base, "After", "ruff check src/x.py"))
    # The template's exemplar fence in a later callout still earns nothing.
    assert _lint_half(base)


def test_before_label_claims_fences_up_to_the_after_label():
    db = _add_fence(_filled(SQL_OUTPUT), "Before", "{connectivity-check-cmd}")
    assert [r for r in _rules(db) if "036" in r[1]] == []
    leak = _add_fence(_filled(SQL_OUTPUT), "After", "pg_isready -h db")
    findings = [f.message for f in lint.lint_text(leak, TASK_NAME) if "Check 036" in f.message]
    assert len(findings) == 1 and "After block only" in findings[0]


def _check_034(text: str) -> list:
    return [f for f in lint.lint_text(text, TASK_NAME)
            if f.rule == lint.RULE_PER_TYPE and "Reviewer Check 034" in f.message]


def test_stock_notebook_row_needs_an_author_execution_command():
    notebook = ["notebooks/report.ipynb"]
    assert _check_034(_authored(notebook))
    after = "jupyter nbconvert --to notebook --execute notebooks/report.ipynb"
    assert _check_034(_authored(notebook, after=after)) == []
    filled = _authored(notebook).replace(
        "`{run:notebook_exec_cmd} {run:ipynb_path}`",
        "`jupyter nbconvert --execute {run:ipynb_path}`")
    assert _check_034(filled) == []


def test_needs_command_slots_beside_stock_rows_fire_check_014():
    text = _authored(CODE, config=LINT_CONFIG, fill="> <!-- NEEDS-COMMAND -->")
    messages = [f.message for f in lint.lint_text(text, TASK_NAME) if f.rule == lint.RULE_SECTION]
    assert any("no {...-cmd} placeholder row and no concrete command" in m for m in messages)


OLD_TABLE = ("### Per-File-Type Commands\n\n| File Type | Command |\n|---|---|\n"
             "| `.py` | `{lint-cmd} {path}` |\n| `.py` (format) | `{format-cmd} {path}` |\n"
             "| `.ipynb` | `{notebook-exec-cmd} {path}` |\n\n## Success Criteria")


def test_hand_written_old_vocabulary_table_keeps_its_placeholder_credit():
    code = E11_INLINE.replace("python -m ruff check", "python -B").replace(
        "## Success Criteria", OLD_TABLE)
    assert _rules(code) == []
    notebook = code.replace("`scripts/widget.py` (new)", "`notebooks/report.ipynb` (new)")
    assert _rules(notebook.replace("- `scripts/widget.py`", "- `notebooks/report.ipynb`")) == []


def test_cli_config_credits_the_configured_lint_command(tmp_path, capsys):
    (tmp_path / ".git").mkdir()  # bounds the config discovery walk to this tree
    path = _write(tmp_path, E11_INLINE.replace("python -m ruff check", "make lint"))
    config = tmp_path / "config.yaml"
    config.write_text('build_commands:\n  lint: "make lint"\n', encoding="utf-8")
    assert lint.main([str(path)]) == lint.EXIT_FINDING
    assert lint.main(["--config", str(config), str(path)]) == lint.EXIT_CLEAN
    capsys.readouterr()
    assert lint.main(["--config", str(tmp_path / "absent.yaml"), str(path)]) == lint.EXIT_FINDING
    assert capsys.readouterr().err.count("NOTE") == 1


def test_a_build_counts_as_lint_only_through_the_lint_key(tmp_path, capsys):
    """A build that is the project's lint counts once build_commands.lint names it."""
    (tmp_path / ".git").mkdir()  # bounds the config discovery walk to this tree
    task = (E11_INLINE.replace("widget.py", "Widget.cs")
            .replace("python -m ruff check /abs/scripts/Widget.cs", "dotnet build"))
    assert "dotnet build" in task and ".py" not in task
    path = _write(tmp_path, task)
    config = tmp_path / "config.yaml"
    config.write_text('build_commands:\n  lint: "dotnet build"\n', encoding="utf-8")
    assert lint.main(["--config", str(config), str(path)]) == lint.EXIT_CLEAN
    config.write_text('build_commands:\n  default: "dotnet build"\n', encoding="utf-8")
    capsys.readouterr()
    assert lint.main(["--config", str(config), str(path)]) == lint.EXIT_FINDING
    (line,) = [l for l in capsys.readouterr().out.splitlines() if "Reviewer Check 035" in l]
    assert "once build_commands.lint names it" in line
    assert "a command here starts with that value" in line
    assert "build_commands.default never counts" in line


def test_a_missing_format_half_alone_names_no_lint_key():
    (message,) = [f.message for f in lint.lint_text(_filled(CODE_OUTPUT), TASK_NAME)
                  if "Reviewer Check 035" in f.message]
    assert "no format ({format-cmd}) command" in message
    assert "build_commands" not in message


# --- author placeholders: table cells and labelled lines only ---------------------

_SLOT_RE = re.compile(r"\{cmd_(?:before|after)_\d+\}")


def test_slot_comments_of_a_filled_render_earn_no_placeholder_credit():
    """Each slot token is filled and its example comment kept, as an author may leave it."""
    files, _rec = render.render_all(_render_spec(CODE), project_root=REPO_ROOT, config=None)
    (text,) = [v for k, v in files.items() if k.endswith("-Sonnet-Widget.md")]
    text = _SLOT_RE.sub("pytest -q tests/test_widget.py", text)
    assert "{lint-cmd}" in text and _EXEMPLAR_LINT_LINE in text
    text = text.replace(_EXEMPLAR_LINT_LINE, "")
    (row,) = [line for line in text.split("\n") if line.startswith("| `.py` |")]
    text = text.replace(row, "| `.py` | `pytest` |")
    assert _lint_half(text)


_NO_LINT = E11_INLINE.replace("python -m ruff check", "python -B")


@pytest.mark.parametrize("line", [
    "python -B /abs/scripts/widget.py   # e.g., {lint-cmd} on changed files",
    "# {lint-cmd} {path}",
])
def test_placeholder_in_a_labelled_line_comment_earns_nothing(line):
    text = _NO_LINT.replace("python -B /abs/scripts/widget.py", line)
    assert line in text
    assert _lint_half(text)


def test_placeholder_in_prose_earns_nothing_and_in_a_table_cell_counts():
    prose = _NO_LINT.replace("## Success Criteria",
                             "Run {lint-cmd} {path} on each changed file.\n\n## Success Criteria")
    assert _lint_half(prose)
    table = _NO_LINT.replace("## Success Criteria", OLD_TABLE)
    assert not _lint_half(table)


# --- a callout title that names Before or After labels its fences ------------------

def _with_callout(title: str, line: str) -> str:
    block = f"> [!{title}\n> ```\n> {line}\n> ```\n\n## Success Criteria"
    return _NO_LINT.replace("## Success Criteria", block)


def test_verify_callout_titled_after_credits_its_fence():
    assert _lint_half(_NO_LINT)
    assert not _lint_half(_with_callout("verify] After (owner: runner).", "ruff check src/x.py"))
    assert not _lint_half(_with_callout("verify] Before (owner: runner).", "ruff check src/x.py"))


def test_constraint_callout_titled_after_earns_nothing():
    assert _lint_half(_with_callout("constraint] After the edit, lint", "ruff check src/x.py"))


# --- edge cases of command evidence -------------------------------------------------

def _with_table(rows: list, heading: str = "### Per-File-Type Commands",
                after: str = "") -> str:
    """``_NO_LINT`` with a table under ``heading`` before Success Criteria."""
    table = "| File Type | Command |\n|---|---|\n" + "\n".join(rows) + "\n"
    block = f"{heading}\n\n{table}\n{after}## Success Criteria"
    return _NO_LINT.replace("## Success Criteria", block)


def _format_half(text: str, **kwargs) -> list:
    return [m for m in _check_035_messages(text, **kwargs) if "format (" in m]


@pytest.mark.parametrize("formatter", ["`black {path}`", "`python -m ruff format {path}`"])
def test_braced_formatter_cell_keeps_format_credit(formatter):
    rows = ["| `.py` | `ruff check {path}` |", f"| `.py` (format) | {formatter} |",
            "| `.ipynb` | `{notebook-exec-cmd} {path}` |"]
    assert _format_half(_with_table(rows)) == []
    rows[1] = "| `.py` (format) | `pytest {path}` |"
    assert _format_half(_with_table(rows))


def _after_line(line: str) -> str:
    return _NO_LINT.replace("python -B /abs/scripts/widget.py", line)


def test_configured_lint_command_matches_as_a_whole_token_prefix():
    assert _lint_half(_after_line("make lint-docs src/x.py"), lint_command="make lint")
    assert _lint_half(_after_line("pytest tests/test_lint.py"), lint_command="lint")
    assert not _lint_half(_after_line("make lint src/x.py"), lint_command="make lint")
    assert not _lint_half(_after_line("make lint"), lint_command="make lint")
    assert not _lint_half(_after_line("make build && make lint src/"), lint_command="make lint")
    # A shell operator ends the command as a space does.
    for line in ("make lint; echo done", "make lint>lint.log", "make lint|tee lint.log",
                 "make lint&& make test", "(cd api && make lint)", "(make lint)"):
        assert not _lint_half(_after_line(line), lint_command="make lint"), line


def test_labelled_line_comment_is_no_command_evidence():
    assert _lint_half(_after_line("pytest -q tests/  # then ruff check"))
    assert not _lint_half(_after_line("ruff check src/x.py  # pre-edit: clean"))


_NO_COMMAND = E11_INLINE.replace("Glob  pattern='**/widget.py'  path='/abs/scripts'",
                                 "# none").replace(
    "python -m ruff check /abs/scripts/widget.py", "# none")


def _check_014(text: str) -> list:
    return [f.message for f in lint.lint_text(text, TASK_NAME)
            if f.rule == lint.RULE_SECTION and "Reviewer Check 014" in f.message]


def test_placeholder_row_outside_the_per_file_type_heading_counts():
    assert _check_014(_NO_COMMAND)
    row = "| `.py` | `{lint-cmd} {path}` |\n"
    table = "| File Type | Command |\n|---|---|\n" + row + "\n"
    other = _NO_COMMAND.replace("## Success Criteria",
                                "### Commands by File Type\n\n" + table + "## Success Criteria")
    direct = _NO_COMMAND.replace("## Verification Commands\n\n",
                                 "## Verification Commands\n\n" + table)
    for text in (other, direct):
        assert _check_014(text) == []
        assert _lint_half(text) == []


def test_member_table_after_the_per_file_type_table_earns_nothing():
    member = "| Linter | ruff check |\n|---|---|\n| widget | flake8 scripts/widget.py |\n\n"
    text = _with_table(["| `.py` | `python -B scripts/widget.py` |"], after=member)
    assert _lint_half(text)
    section = lint._section_starting(lint._sections(text, text.split("\n")),
                                     "verification commands")
    cells = " ".join(lint._per_type_cells(section))
    assert "ruff check" not in cells and "flake8" not in cells


# --- the CLI finds the project config when --config is absent ----------------------

_MARKED_CONFIG = 'project:\n  name: widget\nbuild_commands:\n  lint: "make lint"\n'


def _discovery_tree(tmp_path: Path, config: bool) -> Path:
    (tmp_path / ".git").mkdir()  # the checkout root bounds the walk
    if config:
        (tmp_path / "planwise").mkdir()
        (tmp_path / "planwise" / "config.yaml").write_text(_MARKED_CONFIG, encoding="utf-8")
    plans = tmp_path / "planwise" / "Plans"
    plans.mkdir(parents=True)
    return _write(plans, E11_INLINE.replace("python -m ruff check", "make lint"))


def test_cli_without_config_discovers_the_project_lint_command(tmp_path, capsys):
    path = _discovery_tree(tmp_path, config=True)
    assert lint.main([str(path)]) == lint.EXIT_CLEAN
    assert lint.main([str(path.parent)]) == lint.EXIT_CLEAN
    assert "NOTE" not in capsys.readouterr().err


def test_cli_without_any_config_stays_fixed_list_only(tmp_path, capsys):
    path = _discovery_tree(tmp_path, config=False)
    assert lint.main([str(path)]) == lint.EXIT_FINDING
    err = capsys.readouterr().err
    assert "NOTE" not in err and "error" not in err.lower()


# --- verify-callout (Reviewer Check 015) ---------------------------------------

def test_callout_positive_template_filled():
    rules = _rules(_filled(CODE_OUTPUT, FORMAT_ROW))
    assert [r for r in rules if r[0] == lint.RULE_CALLOUT] == []


def test_callout_absent_fires_check_015():
    text = E11_INLINE.replace("> [!verify] Before / After Commands\n", "")
    assert (lint.RULE_CALLOUT, "Reviewer Check 015") in _rules(text)


def test_callout_without_after_fires_check_015():
    text = E11_INLINE.replace("**After (runner):**", "Then:")
    assert (lint.RULE_CALLOUT, "Reviewer Check 015") in _rules(text)


# --- content rules: used-helper, field-mapping, schema-pin ----------------------

DOC_TEMPLATE = """# Task: Sonnet-Doc

**Task ID:** AB-S01-01-01
**Output:** {output}

## Required Context

{context}

## Execution Steps

{steps}

{extra}
## Expected Output

- the report

{verification}## Notes for Agent

{notes}
"""

VERIFICATION_BLOCK = E11_INLINE.split("## Verification Commands")[1].split("## Success Criteria")[0]


def _doc(context="- `notes/input.md`", steps="1. Write the report.", extra="", notes="- none",
         code=True):
    """A task file. By default it is a code task: a .py output with its verification."""
    output = "`scripts/widget.py` (new)" if code else "`notes/report.md` (new)"
    verification = "## Verification Commands" + VERIFICATION_BLOCK if code else ""
    return DOC_TEMPLATE.format(context=context, steps=steps, extra=extra, notes=notes,
                               output=output, verification=verification)


def _by_rule(text: str, rule: str) -> list:
    return [f for f in lint.lint_text(text, TASK_NAME) if f.rule == rule]


COPY_CONTEXT = "| 1 | `scripts/retry_helpers.py` | copy the backoff helper from it |"
HELPER_HEADING = "### USED-Helper Enumeration\n\n- `backoff` - used\n"


def test_used_helper_known_bad_fires_one_warning():
    findings = _by_rule(_doc(context=COPY_CONTEXT), lint.RULE_USED_HELPER)
    assert len(findings) == 1
    assert findings[0].severity == lint.SEVERITY_WARNING
    assert "verify-before-cite.md §9.B.7" in findings[0].message


def test_used_helper_known_good_with_either_heading_level():
    for heading in (HELPER_HEADING, HELPER_HEADING.replace("###", "##")):
        text = _doc(context=COPY_CONTEXT, extra=heading)
        assert _by_rule(text, lint.RULE_USED_HELPER) == []


def test_used_helper_no_trigger_fires_nothing():
    plain = _doc(context="| 1 | `scripts/retry_helpers.py` | the module this task reads |")
    assert _by_rule(plain, lint.RULE_USED_HELPER) == []
    assert _by_rule(_doc(), lint.RULE_USED_HELPER) == []


def test_used_helper_heading_must_be_line_anchored():
    prose = _doc(context=COPY_CONTEXT, notes="- this task lacks a USED-Helper Enumeration")
    assert len(_by_rule(prose, lint.RULE_USED_HELPER)) == 1


MERGE_STEPS = "1. Write a MERGE statement for the widgets table."
MAPPING_HEADING = "### Field Mapping\n\n| Source | DDL |\n|---|---|\n"


def test_field_mapping_known_bad_fires_one_warning():
    findings = _by_rule(_doc(steps=MERGE_STEPS), lint.RULE_FIELD_MAPPING)
    assert len(findings) == 1
    assert findings[0].severity == lint.SEVERITY_WARNING
    assert "§9.B.8" in findings[0].message


def test_field_mapping_known_good_and_crlf():
    text = _doc(steps=MERGE_STEPS, extra=MAPPING_HEADING)
    assert _by_rule(text, lint.RULE_FIELD_MAPPING) == []
    assert _by_rule(text.replace("\n", "\r\n"), lint.RULE_FIELD_MAPPING) == []


def test_field_mapping_no_trigger_and_fence_and_case():
    assert _by_rule(_doc(steps="1. Write a SELECT statement."), lint.RULE_FIELD_MAPPING) == []
    fenced = _doc(steps="1. Run:\n\n```\nMERGE INTO widgets\n```")
    assert len(_by_rule(fenced, lint.RULE_FIELD_MAPPING)) == 1
    lower_fence = _doc(steps="1. Run:\n\n```\nmerge into widgets\n```")
    assert len(_by_rule(lower_fence, lint.RULE_FIELD_MAPPING)) == 1
    inline = _doc(steps="1. Run `ON CONFLICT DO NOTHING`.")
    assert len(_by_rule(inline, lint.RULE_FIELD_MAPPING)) == 1
    lower_prose = _doc(steps="1. Merge the lists, merge the rows and do an upsert.")
    assert _by_rule(lower_prose, lint.RULE_FIELD_MAPPING) == []
    mention = _doc(steps=MERGE_STEPS, notes="- no ### Field Mapping here")
    assert len(_by_rule(mention, lint.RULE_FIELD_MAPPING)) == 1


SQL_STEPS = "1. Run `INSERT INTO widgets (id) VALUES (1)`."
PIN_HEADING = "### Schema Pin\n\n```sql\nCREATE TABLE widgets (id int);\n```\n"
PRE_SQL = "- Pre-SQL Schema Verification: read the DDL first."


def test_schema_pin_both_absent_is_warning_naming_neither():
    findings = _by_rule(_doc(steps=SQL_STEPS), lint.RULE_SCHEMA_PIN)
    assert len(findings) == 1
    assert findings[0].severity == lint.SEVERITY_WARNING
    assert "§9.B.5" in findings[0].message
    assert "neither" in findings[0].message


def test_schema_pin_exactly_one_absent_is_warning():
    pin_only = _by_rule(_doc(steps=SQL_STEPS, extra=PIN_HEADING), lint.RULE_SCHEMA_PIN)
    block_only = _by_rule(_doc(steps=SQL_STEPS, notes=PRE_SQL), lint.RULE_SCHEMA_PIN)
    for findings in (pin_only, block_only):
        assert len(findings) == 1
        assert findings[0].severity == lint.SEVERITY_WARNING
        assert "one of the two is absent" in findings[0].message


def test_schema_pin_known_good_with_template_heading_and_bold_form():
    good = _doc(steps=SQL_STEPS, extra=PIN_HEADING, notes=PRE_SQL)
    assert _by_rule(good, lint.RULE_SCHEMA_PIN) == []
    bold = _doc(steps=SQL_STEPS, extra="**Schema Pin** - ddl.sql#widgets\n", notes=PRE_SQL)
    assert _by_rule(bold, lint.RULE_SCHEMA_PIN) == []


def test_schema_pin_lower_case_prose_never_triggers():
    prose = _doc(steps="1. Update the docs and insert a note. Merge the lists.")
    assert _by_rule(prose, lint.RULE_SCHEMA_PIN) == []
    assert _by_rule(_doc(), lint.RULE_SCHEMA_PIN) == []


def test_schema_pin_fenced_lower_case_statement_triggers():
    fenced = _doc(steps="1. Run:\n\n```\nalter table widgets add column x int;\n```")
    assert len(_by_rule(fenced, lint.RULE_SCHEMA_PIN)) == 1


def test_structure_subsections_inside_execution_steps_are_not_triggers():
    # DDL inside the Schema Pin subsection is the pin, not a step that emits SQL.
    text = _doc(steps="1. Read the table.\n\n" + PIN_HEADING.replace("```sql", "```"))
    assert _by_rule(text, lint.RULE_SCHEMA_PIN) == []
    steps = "1. Read.\n\n### Field Mapping (Required for MERGE tasks)\n\nMERGE rows map.\n"
    assert _by_rule(_doc(steps=steps), lint.RULE_FIELD_MAPPING) == []


def test_content_rules_honour_exemption():
    bad = _doc(steps=MERGE_STEPS)
    assert _by_rule(bad, lint.RULE_FIELD_MAPPING) != []
    exempt = bad + "<!-- VERIFICATION: not-applicable (doc-only) -->\n"
    assert lint.lint_text(exempt, TASK_NAME) == []


def test_documentation_task_is_outside_every_content_rule():
    steps = "1. Copy `scripts/retry_helpers.py` rows and merge the lists. Run MERGE INTO t."
    text = _doc(context=COPY_CONTEXT, steps=steps + "\n2. Run `INSERT INTO t`.", code=False)
    assert lint.lint_text(text, TASK_NAME) == []


def test_code_task_with_lower_case_prose_merge_has_no_field_mapping_finding():
    text = _doc(steps="1. Merge the two lists, then merge the results.")
    assert _by_rule(text, lint.RULE_FIELD_MAPPING) == []


def test_code_task_with_fenced_merge_and_no_mapping_has_one_finding():
    text = _doc(steps="1. Emit:\n\n```\nMERGE INTO widgets USING src ON (a = b)\n```")
    assert len(_by_rule(text, lint.RULE_FIELD_MAPPING)) == 1


# --- cross-repo fix-task rules (verify-cross-repo-fix-discipline.md §7) ---------

XR_TASK = """# Task: Sonnet-Fix

**Task ID:** AB-S01-01-01
**Output:** {output}

## Required Context

| Priority | File | Purpose |
|----------|------|---------|
{rows}

## Execution Steps

{steps}

## Expected Output

{expected}

## Success Criteria

{criteria}
"""

XR_TARGET = "vendor/upstream/lib/mod.md"
XR_YAML = "vendor/upstream/conf/app.yaml"
XR_GOOD_ROW = (f"| 1 | `{XR_TARGET}` | **BINDING SOURCE — full read required, do not work "
               "from audit excerpts** |")
# A row that names a part of the file, so the rules on the label and the full read apply.
XR_BAD_ROW = f"| 1 | `{XR_TARGET}` lines 1-40 | the module this task edits |"
XR_LABELLED_PART = XR_GOOD_ROW.replace("mod.md`", "mod.md` lines 1-40")
XR_GOOD_STEPS = (f"1. Read `{XR_TARGET}` in full before any fix reasoning. Do NOT begin from "
                 "audit excerpts.\n2. Edit the `## Usage` section.")
XR_BAD_STEPS = "1. Read the audit notes.\n2. Edit the `## Usage` section."


def _xr_text(output=f"`{XR_TARGET}`", rows=XR_GOOD_ROW, steps=XR_GOOD_STEPS,
             expected="- the fixed module", criteria="- [ ] The section is fixed"):
    return XR_TASK.format(output=output, rows=rows, steps=steps, expected=expected,
                          criteria=criteria)


def _xr_file(tmp_path: Path, text: str) -> Path:
    """A plan repository holding a nested repository at vendor/upstream, and the task."""
    root = tmp_path / "proj"
    (root / ".git").mkdir(parents=True)
    (root / "vendor" / "upstream" / ".git").mkdir(parents=True)
    for rel in (XR_TARGET, XR_YAML, "docs/guide.md"):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text("# file\n", encoding="utf-8")
    task_dir = root / "plans" / "s1"
    task_dir.mkdir(parents=True)
    return _write(task_dir, text)


def _xr(tmp_path: Path, rule=None, **parts) -> list:
    path = _xr_file(tmp_path, _xr_text(**parts))
    findings = lint.lint_text(path.read_text(encoding="utf-8"), str(path))
    return [f for f in findings if rule is None or f.rule == rule]


def test_cross_repo_binding_known_bad_is_one_blocker(tmp_path):
    findings = _xr(tmp_path, rows=XR_BAD_ROW)
    assert [(f.rule, f.severity) for f in findings] == [
        (lint.RULE_CROSS_REPO_BINDING, lint.SEVERITY_BLOCKER)]
    assert "verify-cross-repo-fix-discipline.md §7.2" in findings[0].message


def test_cross_repo_known_good_has_no_finding(tmp_path):
    assert _xr(tmp_path) == []


def test_cross_repo_binding_row_must_be_priority_one(tmp_path):
    row = XR_LABELLED_PART.replace("| 1 |", "| 2 |", 1)
    assert len(_xr(tmp_path, lint.RULE_CROSS_REPO_BINDING, rows=row)) == 1


def test_cross_repo_exempt_audit_task_reads_only(tmp_path):
    # A §7.6 audit task: the cross-repo file is read, the output is an in-repo report.
    findings = _xr(tmp_path, output="`plans/s1/Outputs/report.md`", rows=XR_BAD_ROW,
                   steps=XR_BAD_STEPS)
    assert findings == []


def test_cross_repo_in_repo_target_is_not_cross_repo(tmp_path):
    findings = _xr(tmp_path, output="`docs/guide.md`", rows="| 1 | `docs/guide.md` | edit |",
                   steps=XR_BAD_STEPS)
    assert findings == []


def test_cross_repo_undecided_root_is_a_warning_naming_the_path():
    findings = lint.lint_text(_xr_text(rows=XR_BAD_ROW, steps=XR_BAD_STEPS), TASK_NAME)
    assert [(f.rule, f.severity) for f in findings] == [
        (lint.RULE_CROSS_REPO_BINDING, lint.SEVERITY_WARNING)]
    assert XR_TARGET in findings[0].message


def _xr_no_git(tmp_path: Path, output: str, row_path: str, part: str = "") -> list:
    """A project with planwise/config.yaml and no .git anywhere above it."""
    root = tmp_path / "proj"
    (root / "planwise").mkdir(parents=True)
    (root / "planwise" / "config.yaml").write_text("x: 1\n", encoding="utf-8")
    (root / "docs").mkdir()
    (root / "docs" / "guide.md").write_text("# file\n", encoding="utf-8")
    task_dir = root / "planwise" / "Plans" / "s1"
    task_dir.mkdir(parents=True)
    path = _write(task_dir, _xr_text(output=output, rows=f"| 1 | `{row_path}`{part} | edit |",
                                     steps=XR_BAD_STEPS))
    return lint.lint_text(path.read_text(encoding="utf-8"), str(path))


def test_cross_repo_no_git_in_project_path_has_no_finding(tmp_path):
    assert not (tmp_path / ".git").exists()
    assert _xr_no_git(tmp_path, "`docs/guide.md`", "docs/guide.md") == []


def test_cross_repo_no_git_path_outside_project_is_a_warning(tmp_path):
    outside = (tmp_path / "elsewhere" / "mod.md").as_posix()
    findings = _xr_no_git(tmp_path, f"`{outside}`", outside, " lines 1-40")
    assert [(f.rule, f.severity) for f in findings] == [
        (lint.RULE_CROSS_REPO_BINDING, lint.SEVERITY_WARNING)]
    assert outside in findings[0].message


def test_cross_repo_step1_known_bad_is_one_blocker(tmp_path):
    findings = _xr(tmp_path, rows=XR_LABELLED_PART, steps=XR_BAD_STEPS)
    assert [(f.rule, f.severity) for f in findings] == [
        (lint.RULE_CROSS_REPO_STEP_ONE, lint.SEVERITY_BLOCKER)]
    assert "verify-cross-repo-fix-discipline.md §7.3:" in findings[0].message


def test_cross_repo_step1_accepts_bold_read(tmp_path):
    steps = XR_GOOD_STEPS.replace("1. Read", "1. **Read**", 1)
    assert _xr(tmp_path, steps=steps) == []


def test_cross_repo_parser_gate_known_bad_is_one_warning(tmp_path):
    output = f"`{XR_TARGET}`, `{XR_YAML}`"
    rows = XR_GOOD_ROW + f"\n| 1 | `{XR_YAML}` | **BINDING SOURCE — full read required** |"
    findings = _xr(tmp_path, output=output, rows=rows)
    assert [(f.rule, f.severity) for f in findings] == [
        (lint.RULE_CROSS_REPO_PARSER, lint.SEVERITY_WARNING)]
    assert "§7.3d" in findings[0].message
    good = "- [ ] `python -c \"import yaml; yaml.safe_load(open('app.yaml'))\"` exits 0"
    assert _xr(tmp_path / "g", output=output, rows=rows, criteria=good) == []


def test_cross_repo_parser_gate_ignores_expected_output_mention(tmp_path):
    expected = f"- the fix; re-read `{XR_YAML}` for the version"
    assert _xr(tmp_path, expected=expected) == []


def test_cross_repo_naked_line_ref_known_bad_is_one_warning(tmp_path):
    steps = XR_GOOD_STEPS + "\n3. Replace line 40 of the file."
    findings = _xr(tmp_path, steps=steps)
    assert [(f.rule, f.severity) for f in findings] == [
        (lint.RULE_CROSS_REPO_LINE_REF, lint.SEVERITY_WARNING)]
    assert "§7.3a" in findings[0].message


@pytest.mark.parametrize("step, expected", [
    ("3. Replace line 40, the `def load()` function.", 0),
    ('3. Replace line 40 under "## Usage".', 0),
    ("3. Keep the §6 citation (line 40 at audit time).", 0),
    (f"3. Replace `{XR_TARGET}` line 40.", 1),
    ("3. Insert the step at Step 4.4.", 1),
    ("3. Edit L40.", 1),
])
def test_cross_repo_naked_line_ref_content_anchor_precision(tmp_path, step, expected):
    findings = _xr(tmp_path, lint.RULE_CROSS_REPO_LINE_REF, steps=XR_GOOD_STEPS + "\n" + step)
    assert len(findings) == expected


def test_cross_repo_line_ref_in_step_one_is_not_checked(tmp_path):
    steps = XR_GOOD_STEPS.replace("Do NOT begin", "Line 40 is a hint. Do NOT begin", 1)
    assert _xr(tmp_path, steps=steps) == []


def test_cross_repo_rules_survive_the_verification_exemption(tmp_path):
    text = _xr_text(rows=XR_BAD_ROW) + "<!-- VERIFICATION: not-applicable (doc fix) -->\n"
    path = _xr_file(tmp_path, text)
    rules = [f.rule for f in lint.lint_text(text, str(path))]
    assert rules == [lint.RULE_CROSS_REPO_BINDING]


def test_cross_repo_cli_exits_1(tmp_path):
    path = _xr_file(tmp_path, _xr_text(rows=XR_BAD_ROW))
    assert lint.main([str(path.parent)]) == lint.EXIT_FINDING


# --- the kinds come from the outputs, never from the prose ------------------------

BARE_TASK = """# Task

**Task ID:** AB-S01-01-01
**Output:** {output}

## Expected Output

The report names `scripts/a.py`, `nb/rates.ipynb` and `db/migrations/0001.sql`.

## Verification Commands

> [!verify] Before / After Commands
> **After (runner):**
> ```
> grep -c '^## ' report.md
> ```
"""


def _asked(output: str) -> set:
    return {f.rule for f in lint.lint_text(BARE_TASK.format(output=output), TASK_NAME)}


@pytest.mark.parametrize("output", [
    "`report.md`", "`docs/`", "`tools/Makefile`", "`report.md` <!-- not `scripts/a.py` -->", "", "\n\nThe report. See `scripts/a.py`.", "These files: `report.md`\n\n- `scripts/a.py`", "1. `report.md`"])
def test_a_script_that_the_prose_only_mentions_asks_for_no_command(output):
    assert _asked(output) == set()


@pytest.mark.parametrize("output", [
    "`scripts/a.py`", "scripts/a.py (new)", "`report.md`, `.\\scripts\\a.py`", "\n- `report.md`\n  - `scripts/a.py`", "\n\n* `scripts/a.py`",
    "These files:\n- `scripts/a.py`", "\n1. `scripts/a.py`", "\n- `report.md`\n\n- `scripts/a.py`", "\n- `report.md`, which tells\n  how many rows stand\n- `scripts/a.py`"])
def test_a_script_on_the_output_line_asks_for_the_lint_command_and_the_callout(output):
    assert _asked(output) == {lint.RULE_PER_TYPE, lint.RULE_CALLOUT}


# --- run ------------------------------------------------------------------------

PLAN_FOLDER = "Sprint-01-Rows/Session-{:02d}-Read"
CALLOUT_KEYS = {"check", "severity", "file", "line", "command", "message", "field", "session"}


@pytest.fixture
def root(tmp_path, monkeypatch):
    """An empty project that reads no settings of this machine."""
    project = tmp_path / "orchard"
    project.mkdir()
    stop_config_walk(project)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "user"))
    return project


def _plan(*outputs, typed=None):
    """A plan in memory, with a session for each Output line. `typed` maps a session number to the outputs of its fields copy."""
    files = {"AB-Master-Plan.md": "# Plan\n"}
    for number, output in enumerate(outputs, 1):
        folder = PLAN_FOLDER.format(number)
        files[f"{folder}/AB-S01-{number:02d}-Orchestration.md"] = "# Session\n"
        files[f"{folder}/AB-S01-{number:02d}-01-Sonnet-Größe One.md"] = BARE_TASK.format(output=output).replace("S01-01-01", f"S01-{number:02d}-01")
        if number in (typed or {}):
            files[f"{folder}/AB-S01-{number:02d}-Fields.json"] = json.dumps({
                "plan": {"spec_version": 2}, "sprint": {"number": 1},
                "session": {"number": number, "tasks": [{"number": 1, "outputs": typed[number]}]}})
    return files


def _on_disk(root: Path, files: dict, newline: str = "\n") -> Path:
    folder = root / "plans" / "Rows"
    for name, text in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(text, encoding="utf-8", newline=newline)
    return folder


def _hits(found: list) -> list:
    assert all(set(row) == CALLOUT_KEYS and row["severity"] == "WARNING" for row in found), found
    return [(row["session"], row["check"]) for row in found]


BOTH = [lint.RULE_PER_TYPE, lint.RULE_CALLOUT]


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_run_gives_the_same_findings_for_a_folder_and_a_tree_in_memory(root, newline):
    files = _plan("`scripts/a.py`", "`report.md`")
    in_memory = lint.run(files, project_root=root)
    folder = _on_disk(root, files, newline)
    on_disk = lint.run(folder, project_root=root)
    assert _hits(in_memory) == [("S01-01", rule) for rule in BOTH]
    assert [{**row, "file": f"plans/Rows/{row['file']}"} for row in in_memory] == on_disk
    lines = (root / on_disk[0]["file"]).read_bytes().decode("utf-8").split("\n")
    assert all(lines[row["line"] - 1].startswith("## Verification Commands") for row in on_disk)
    assert lint.run({name.replace("/", "\\"): text.replace("\n", newline) for name, text in files.items()}, project_root=root) == in_memory
    assert _hits(lint.run(folder)) == _hits(lint.run(files)) == _hits(on_disk), "without a project root"


def test_run_returns_no_finding_of_another_rule(root):
    files = _plan("`scripts/a.py`")
    name = next(name for name in files if "Sonnet" in name)
    files[name] = (files[name].split("> [!verify]")[0] + "```\n{cmd_after_1}\n```\n\n## Execution Steps\n\n1. Copy `lib/helper.py`. MERGE the rows.\n")
    every = {f.rule for f in lint.lint_text(files[name], TASK_NAME)}
    assert {lint.RULE_SECTION, lint.RULE_USED_HELPER, lint.RULE_FIELD_MAPPING} < every
    assert _hits(lint.run(files, project_root=root)) == [("S01-01", rule) for rule in BOTH]
    files[name] += "\n<!-- VERIFICATION: not-applicable (a sample) -->\n"
    assert lint.run(files, project_root=root) == []


def test_the_typed_outputs_win_over_the_output_line_of_the_same_session_only(root):
    files = _plan("`scripts/a.py`", "`report.md`", "`scripts/a.py`", typed={
        1: [{"path": "report.md", "action": "create"}, {"path": "scripts/old.py", "action": "delete"}], 2: [{"path": "scripts/a.py", "action": "edit"}]})
    wanted = [(name, rule) for name in ("S01-02", "S01-03") for rule in BOTH]
    assert _hits(lint.run(files, project_root=root)) == wanted
    folder = _on_disk(root, files)
    assert _hits(lint.run(folder, project_root=root)) == wanted
    by_file = [f.rule for name in sorted(files) if "Sonnet" in name for f in lint.lint_text(files[name], str(folder / name))]
    assert by_file == BOTH * 2


def test_the_endings_of_a_typed_folder_name_its_kinds(root):
    files = _plan("`src/`", typed={1: [{"path": "src/", "action": "create", "endings": [".md", ".d.ts"]}]})
    assert _hits(lint.run(files, project_root=root)) == [("S01-01", rule) for rule in BOTH]


@pytest.mark.parametrize("copy", [
    "{", "[]", "{}", '{"plan": {"spec_version": 2}, "sprint": {}, "session": {}}', '{"plan": {"spec_version": 2}, "sprint": {}, "session": {"tasks": 3}}',
    '{"plan": {"spec_version": 2}, "sprint": {}, "session": {"tasks": [1, {"number": 1, "outputs": 4}]}}',
    '{"plan": {"spec_version": 1}, "sprint": {}, "session": {"tasks": [{"number": 1, "outputs": []}]}}'])
def test_a_copy_without_the_outputs_of_the_task_leaves_the_output_line(root, copy):
    files = _plan("`scripts/a.py`")
    files[f"{PLAN_FOLDER.format(1)}/AB-S01-01-Fields.json"] = copy
    assert _hits(lint.run(files, project_root=root)) == [("S01-01", rule) for rule in BOTH]
    folder = _on_disk(root, files)
    name = next(name for name in files if "Sonnet" in name)
    assert [f.rule for f in lint.lint_text(files[name], str(folder / name))] == BOTH


def test_a_typed_output_without_a_path_is_passed_over(root):
    files = _plan("`scripts/a.py`", typed={1: [{"action": "create"}, 3, {"path": 5}, {"path": "report.md", "endings": 7}]})
    assert lint.run(files, project_root=root) == []


def test_run_goes_on_behind_a_file_that_it_cannot_read(root):
    folder = _on_disk(root, _plan("`report.md`", "`scripts/a.py`"))
    broken = next((folder / PLAN_FOLDER.format(1)).glob("*Sonnet*"))
    broken.write_bytes(b"**Task ID:** AB\xff")
    found = lint.run(folder, project_root=root)
    assert _hits(found) == [("S01-01", lint.RULE_CALLOUT), *(("S01-02", rule) for rule in BOTH)]
    assert "cannot be read" in found[0]["message"] and found[0]["file"].endswith(broken.name)


def test_run_reads_the_lint_command_of_the_project(root):
    files = _plan("`scripts/a.py`")
    name = next(name for name in files if "Sonnet" in name)
    files[name] = files[name].replace("grep -c '^## ' report.md", "make lint")
    assert _hits(lint.run(files, project_root=root)) == [("S01-01", rule) for rule in BOTH]
    (root / "planwise").mkdir()
    (root / "planwise" / "config.yaml").write_text(_MARKED_CONFIG, encoding="utf-8")
    assert _hits(lint.run(files, project_root=root)) == [("S01-01", lint.RULE_CALLOUT)]
    assert _hits(lint.run(_on_disk(root, files))) == [("S01-01", lint.RULE_CALLOUT)]


def test_run_reads_only_the_task_files_of_a_session(root):
    files = _plan("`report.md`")
    folder = PLAN_FOLDER.format(1)
    text = BARE_TASK.format(output="`scripts/a.py`")
    files.update({f"{folder}/Outputs/AB-S01-01-01-Sonnet-Report.md": text, f"{folder}/AB-S01-01-02-Sonnet-Notes.md": text.replace("**Task ID:**", "Task"),
                  f"{folder}/notes.md": text})
    assert lint.run(files, project_root=root) == []
    assert lint.run({f"{folder}/AB-S01-01-Orchestration.md": "# Session\n"}, project_root=root) == [], "a session with no task file"
    assert lint.run({}, project_root=root) == []


def test_run_refuses_a_plan_folder_that_does_not_exist(root):
    with pytest.raises(plan_checks.PlanError, match="absent"):
        lint.run(root / "absent", project_root=root)
    with pytest.raises(plan_checks.PlanError, match="absent"):
        lint.run(root / "absent")


# --- exemption ------------------------------------------------------------------

def test_exemption_comment_silences_the_file():
    bad = E11_INLINE.split("## Verification Commands")[0]
    exempt = bad + "<!-- VERIFICATION: not-applicable (doc-only rename) -->\n"
    assert lint.lint_text(bad, TASK_NAME) != []
    assert lint.lint_text(exempt, TASK_NAME) == []


def test_exemption_with_empty_reason_does_not_exempt():
    bad = E11_INLINE.split("## Verification Commands")[0]
    assert lint.lint_text(bad + "<!-- VERIFICATION: not-applicable () -->\n", TASK_NAME) != []


# --- exit codes -----------------------------------------------------------------

def test_main_exit_codes(tmp_path, capsys):
    clean = _write(tmp_path, E11_INLINE)
    assert lint.main([str(clean)]) == lint.EXIT_CLEAN
    bad = _write(tmp_path, E11_INLINE.replace("python -m ruff check", "python -B"),
                 "AB-S01-01-02-Sonnet-Bad.md")
    assert lint.main([str(bad)]) == lint.EXIT_FINDING
    out = capsys.readouterr().out
    assert re.search(r"AB-S01-01-02-Sonnet-Bad\.md:\d+: ERROR: ", out)


def test_main_exit_2_on_missing_path_and_on_no_task_file(tmp_path):
    assert lint.main([str(tmp_path / "absent")]) == lint.EXIT_USAGE
    (tmp_path / "notes.md").write_text("# Notes\n", encoding="utf-8")
    assert lint.main([str(tmp_path)]) == lint.EXIT_USAGE


def test_directory_walk_keeps_only_task_files(tmp_path):
    _write(tmp_path, E11_INLINE)
    _write(tmp_path, E11_INLINE, "AB-S01-01-Orchestration.md")
    files, missing = lint.collect_task_files([str(tmp_path)])
    assert [p.name for p in files] == [TASK_NAME]
    assert missing == []


# --- the CLI as a subprocess ----------------------------------------------------

@pytest.mark.parametrize(
    "text, expected",
    [
        (E11_INLINE, 0),
        (E11_INLINE.replace("> [!verify] Before / After Commands\n", ""), 1),
    ],
)
def test_cli_subprocess(tmp_path, text, expected):
    path = _write(tmp_path, text)
    result = subprocess.run(
        [sys.executable, "-B", str(SCRIPT), str(tmp_path)],
        capture_output=True, text=True, encoding="utf-8", check=False,
    )
    assert result.returncode == expected, result.stdout + result.stderr
    if expected:
        assert path.as_posix() in result.stdout
        assert "Reviewer Check 015" in result.stdout


def test_cli_subprocess_usage_error(tmp_path):
    result = subprocess.run(
        [sys.executable, "-B", str(SCRIPT), str(tmp_path / "absent")],
        capture_output=True, text=True, encoding="utf-8", check=False,
    )
    assert result.returncode == 2
    assert "path not found" in result.stderr
