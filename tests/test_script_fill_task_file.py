"""The task-file kinds a script fills: one test per kind, each asserting its group, plus one control.

Groups:
- write-back owned: the render keeps the Measured footer literal, and the build write-back
  (`token_saver_writeback.write_estimates`) writes it;
- run-time literal: the render keeps the name literal for the runner, as it keeps `{plugin_root}`;
- derived: the render writes the value from the config, and `keys` asks the author for nothing.

Every fixture is a real render of a minimal spec through `render_all`, never a hand-typed task file.
"""

import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
TESTS = Path(__file__).resolve().parent
SCRIPTS = TESTS.parent / "plugins" / "planwise" / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(TESTS))

import config_loader
import plan_build as pb
import scaffold_plan as sp
import token_saver_writeback as tsw
from test_scaffold_plan import make_spec

TEMPLATE = sp.DEFAULT_TEMPLATES / "task-file.md"
CONFIG_TEMPLATE = TESTS.parent / "plugins" / "planwise" / "config.yaml.template"
LINT = "python -m ruff check"
TODAY = date(2030, 2, 1)

FOOTER = "**Measured:**"
SWEEP = "found "
PY_ROW = "| `.py` |"
IPYNB_ROW = "| `.ipynb` "
SQL_ROW = "| `.sql` |"
OTHER_ROW = "| `.{"


def only_line(text, prefix):
    """The one line of `text` that starts with `prefix`."""
    hits = [ln for ln in text.split("\n") if ln.startswith(prefix)]
    assert len(hits) == 1, (prefix, hits)
    return hits[0]


def template_line(prefix):
    return only_line(sp.extract_body(TEMPLATE), prefix)


def render(config=None):
    files, rec = sp.render_all(make_spec(), sp.DEFAULT_TEMPLATES, config=config)
    name = next(k for k in files if k.endswith("-ParseRows.md"))
    return name, files, rec


def task_text(config=None):
    name, files, _rec = render(config)
    return files[name]


def config_with_lint(tmp_path, value):
    """The shipped config template, loaded, with `build_commands.lint` set to `value`."""
    text = CONFIG_TEMPLATE.read_text(encoding="utf-8")
    assert text.count('  lint: ""') == 1
    path = tmp_path / "config.yaml"
    path.write_text(text.replace('  lint: ""', f"  lint: {json.dumps(value)}"), encoding="utf-8")
    return path


def keys_output(tmp_path, config_path=None):
    spec = tmp_path / "spec.json"
    spec.write_text(json.dumps(make_spec()), encoding="utf-8")
    argv = ["keys", "--spec", str(spec)] + (["--config", str(config_path)] if config_path else [])
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        pb.main(argv)
    return out.getvalue()


def assert_not_asked(name, text, rec, keys_text):
    """The render keeps `name` out of the author's FILL markers and out of `keys`."""
    assert sp.FILL % name not in text
    assert rec.classes("task").get(name) == "inert"
    assert name not in keys_text


@pytest.fixture(scope="module")
def no_config_keys(tmp_path_factory):
    return keys_output(tmp_path_factory.mktemp("keys"))


@pytest.fixture(scope="module")
def written(tmp_path_factory):
    """(task text before, task text after) one `write_estimates` pass over a written render.

    The write-back prices only a task whose cited files exist and whose subtotal the author has
    filled, so the fixture creates the cited module and fills the two author markers of the
    subtotal, as a build's bodies would. Every other byte is the render's.
    """
    root = tmp_path_factory.mktemp("writeback")
    name, files, _rec = render()
    for row in make_spec()["sprints"][0]["sessions"][0]["tasks"][0]["required_context"]:
        cited = root / row["path"]
        cited.parent.mkdir(parents=True, exist_ok=True)
        cited.write_text("x = 1\n", encoding="utf-8")
    for marker in ("O", "W"):
        assert files[name].count(sp.FILL % marker) == 1
        files[name] = files[name].replace(sp.FILL % marker, "5")
    plan = root / "plan"
    sp.write_tree(files, plan)
    path = plan / name
    before = path.read_text(encoding="utf-8")
    tsw.write_estimates([path], plan, root, today=TODAY)
    return before, path.read_text(encoding="utf-8")


FOOTER_RE = re.compile(r"^\*\*Measured:\*\* (\d{4}-\d{2}-\d{2}) by (.+) · (\S+) · ([\d. /]+) B/tok$")


def footer_parts(text):
    m = FOOTER_RE.match(only_line(text, FOOTER))
    assert m, only_line(text, FOOTER)
    return m.groups()


# ---------------------------------------------------------------- write-back owned


def assert_write_back_owned(name, written, no_config_keys):
    before, _after = written
    _name, files, rec = render()
    text = files[_name]
    assert only_line(before, FOOTER) == template_line(FOOTER)
    assert "{" + name + "}" in only_line(before, FOOTER)
    assert not re.search(r"\d{4}-\d{2}-\d{2}", only_line(before, FOOTER))
    assert_not_asked(name, text, rec, no_config_keys)


def test_measured_date_is_write_back_owned(written, no_config_keys):
    """Kind: {writeback:measured_date}"""
    assert_write_back_owned("writeback:measured_date", written, no_config_keys)
    assert footer_parts(written[1])[0] == TODAY.isoformat()


def test_measured_command_is_write_back_owned(written, no_config_keys):
    """Kind: {writeback:measured_command}"""
    assert_write_back_owned("writeback:measured_command", written, no_config_keys)
    assert footer_parts(written[1])[1] == tsw._FOOTER_COMMAND


def test_measured_model_is_write_back_owned(written, no_config_keys):
    """Kind: {writeback:measured_model}"""
    assert_write_back_owned("writeback:measured_model", written, no_config_keys)
    model = footer_parts(written[1])[2]
    assert model == make_spec()["sprints"][0]["sessions"][0]["tasks"][0]["agent"].lower()


def test_measured_ratio_is_write_back_owned(written, no_config_keys):
    """Kind: {writeback:measured_ratio}"""
    assert_write_back_owned("writeback:measured_ratio", written, no_config_keys)
    assert re.fullmatch(r"\d+(\.\d+)?( / \d+(\.\d+)?)*", footer_parts(written[1])[3])
    assert only_line(written[1], FOOTER).endswith(" B/tok")


# ---------------------------------------------------------------- run-time literal


def assert_run_time_literal(prefix, names, no_config_keys):
    _name, files, rec = render()
    text = files[_name]
    assert only_line(text, prefix) == template_line(prefix)
    for name in names:
        assert "{" + name + "}" in only_line(text, prefix)
        assert_not_asked(name, text, rec, no_config_keys)


def test_sweep_counts_stay_literal(no_config_keys):
    """Kind: {run:sweep_found}"""
    assert_run_time_literal(SWEEP, ("run:sweep_found", "run:sweep_corrected", "run:sweep_left"),
                            no_config_keys)


def test_sweep_location_stays_literal(no_config_keys):
    """Kind: {run:sweep_location}"""
    assert_run_time_literal(SWEEP, ("run:sweep_location",), no_config_keys)


def test_sweep_reason_stays_literal(no_config_keys):
    """Kind: {run:sweep_reason}"""
    assert_run_time_literal(SWEEP, ("run:sweep_reason",), no_config_keys)


def test_per_type_paths_stay_literal(tmp_path, no_config_keys):
    """Kind: {run:py_path}"""
    assert_run_time_literal(IPYNB_ROW, ("run:ipynb_path",), no_config_keys)
    assert_run_time_literal(SQL_ROW, ("run:sql_path", "run:sql_driver_path"), no_config_keys)
    py_row = only_line(task_text(config_loader.load_config(config_path=config_with_lint(tmp_path, LINT))),
                       PY_ROW)
    assert py_row.endswith(" {run:py_path}` |")


def test_notebook_exec_cmd_stays_literal(no_config_keys):
    """Kind: {run:notebook_exec_cmd}"""
    assert_run_time_literal(IPYNB_ROW, ("run:notebook_exec_cmd",), no_config_keys)


def test_sql_driver_cli_stays_literal(no_config_keys):
    """Kind: {run:sql_driver_cli}"""
    assert_run_time_literal(SQL_ROW, ("run:sql_driver_cli",), no_config_keys)


def test_other_ext_stays_literal(no_config_keys):
    """Kind: {run:other_ext}"""
    assert_run_time_literal(OTHER_ROW, ("run:other_ext",), no_config_keys)


def test_other_cmd_stays_literal(no_config_keys):
    """Kind: {run:other_cmd}"""
    assert_run_time_literal(OTHER_ROW, ("run:other_cmd",), no_config_keys)


# ---------------------------------------------------------------- derived


def test_per_type_lint_cmd_is_derived_from_config(tmp_path, no_config_keys):
    """Kind: {per_type_lint_cmd}"""
    path = config_with_lint(tmp_path, LINT)
    config = config_loader.load_config(config_path=path)
    text = task_text(config)
    assert only_line(text, PY_ROW) == f"| `.py` | `{LINT} {{run:py_path}}` |"
    assert sp.FILL % "per_type_lint_cmd" not in text
    assert "per_type_lint_cmd" not in keys_output(tmp_path, path)
    # No config renders as today: an author FILL marker, which keys asks for.
    none_row = only_line(task_text(None), PY_ROW)
    assert none_row == "| `.py` | `<!-- FILL: {per_type_lint_cmd} --> {run:py_path}` |"
    assert "per_type_lint_cmd" in no_config_keys


SIZE_HEADING = "### Measured Output-Size Gate"
SIZE_ROW = "- [ ] Each markdown file this task writes "


def test_size_gate_names_the_markdown_outputs():
    """Kind: {size_gate_files}. The session `Outputs/` file is named from the run-time plan root,
    and the code output is not measured."""
    name, files, rec = render()
    text = files[name]
    only_line(text, SIZE_HEADING)
    row = only_line(text, SIZE_ROW)
    path = "{run:plan_root}/Sprint-01-LedgerCore/Session-01-ReadPath/Outputs/QZX-parse.md"
    assert f'measure_files.py" "{path}"` exits 0' in row
    assert "parse.py" not in row
    assert rec.classes("task").get("size_gate_files") == "derived"


def test_size_gate_is_absent_without_a_markdown_output():
    _name, files, _rec = render()
    text = next(t for rel, t in files.items() if rel.endswith("-IndexRows.md"))
    assert not any(ln.startswith((SIZE_HEADING, SIZE_ROW)) for ln in text.split("\n"))
    # The section goes with its blank line, so the separator sits where it sat before.
    assert "review`.\n\n---\n" in text


def test_size_gate_leaves_a_glob_for_the_shell():
    spec = make_spec()
    spec["sprints"][0]["sessions"][0]["tasks"][1]["outputs"] = ["docs/*.md", "docs/index.md"]
    files, _rec = sp.render_all(spec, sp.DEFAULT_TEMPLATES)
    text = next(t for rel, t in files.items() if rel.endswith("-IndexRows.md"))
    assert 'measure_files.py" docs/*.md "docs/index.md"` exits 0' in only_line(text, SIZE_ROW)


def test_size_gate_declines_a_template_with_another_layout(tmp_path):
    """A custom template that puts a line between the heading and the row keeps every line."""
    templates = tmp_path / "templates"
    shutil.copytree(sp.DEFAULT_TEMPLATES, templates)
    target = templates / "task-file.md"
    text = target.read_bytes().decode("utf-8")
    end = "\r\n" if "\r\n" in text else "\n"
    heading = next(ln for ln in text.split(end) if ln.startswith(SIZE_HEADING))
    target.write_bytes(text.replace(heading + end, heading + end + end + "An extra line." + end).encode("utf-8"))
    files, _rec = sp.render_all(make_spec(), templates)
    code_only = next(t for rel, t in files.items() if rel.endswith("-IndexRows.md"))
    for line in (SIZE_HEADING, "An extra line.", SIZE_ROW):
        only_line(code_only, line)


def lint_output(plan):
    """What the plan lint prints over `plan`, run as a process the way a session runs it."""
    argv = [sys.executable, "-B", str(SCRIPTS / "lint_verification_gates.py"), str(plan), "--no-execute"]
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    run = subprocess.run(argv, capture_output=True, encoding="utf-8", env=env, check=False, timeout=120)
    assert "Traceback" not in run.stderr, run.stderr
    return run.stdout


def test_size_gate_satisfies_the_plan_lint(tmp_path):
    """Lint Check 32 reports a markdown-producing task with no measured size gate."""
    _name, files, _rec = render()
    plan = tmp_path / "plan"
    sp.write_tree(files, plan)
    assert "Check 32" not in lint_output(plan)
    # Control: the same tree without the row reports it, so the run can see the check.
    target = next(plan.rglob("*-ParseRows.md"))
    kept = [ln for ln in target.read_text(encoding="utf-8").split("\n") if not ln.startswith(SIZE_ROW)]
    target.write_text("\n".join(kept), encoding="utf-8")
    assert "Check 32" in lint_output(plan)


# ---------------------------------------------------------------- control


def test_control_derived_row_differs_from_its_template_line(tmp_path):
    """The derived kind's rendered line is not its template line, so a pass-through render fails the kind test."""
    config = config_loader.load_config(config_path=config_with_lint(tmp_path, LINT))
    rendered = only_line(task_text(config), PY_ROW)
    assert rendered != template_line(PY_ROW)
    assert LINT in rendered and LINT not in template_line(PY_ROW)
