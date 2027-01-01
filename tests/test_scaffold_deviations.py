"""Tests for scripts/scaffold_deviations.py: a known-good tree and one known-bad case per class."""

import contextlib
import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import render_blocks as rb
import scaffold_deviations as sd
import scaffold_plan as sp
import scaffold_render as sr

SCRIPTS = Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"
# DEV_SCRIPT lets a mutation control aim these tests at a scratch copy of the script.
SCRIPT = Path(os.environ.get("DEV_SCRIPT", SCRIPTS / "scaffold_deviations.py"))
PLAN = SCRIPTS / "scaffold_plan.py"
TEMPLATES = sp.DEFAULT_TEMPLATES
TOTAL_RE = re.compile(r"^deviations: A=(\d+) B=(\d+) C=(\d+)$")


def make_spec():
    """Invented sample vocabulary: one sprint, one delegated session, two tasks."""
    task = {
        "name": "ParseRows", "title": "Parse rows", "agent": "Sonnet", "estimate_k": 20, "number": 1,
        "depends_on": [], "outputs": ["src/orchard/parse.py"],
        "required_context": [{"priority": 1, "path": "src/orchard/ledger.py", "kib": 4.0,
                              "tokens_k": 1.5, "purpose": "the module"}],
    }
    second = dict(task, number=2, name="IndexRows", depends_on=[1], outputs=["src/orchard/index.py"])
    return {
        "plan_name": "OrchardLedger", "abbrev": "QZX", "created": "2030-01-15",
        "ordering": "Sprint one only", "resolves": "none",
        "sprints": [{"number": 1, "name": "LedgerCore", "purpose": "Build the ledger core",
                     "sessions": [{"number": 1, "name": "ReadPath", "objective": "Read the ledger",
                                   "mode": "DELEGATED", "prerequisite": "None (first session)",
                                   "tasks": [task, second]}]}],
    }


def run(*args):
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    return subprocess.run([sys.executable, "-B", str(SCRIPT), *args], capture_output=True, text=True, env=env, check=False)


def check(path):
    proc = run("check", str(path), "--templates", str(TEMPLATES))
    lines = proc.stdout.splitlines()
    return proc.returncode, lines


def totals(lines):
    m = TOTAL_RE.match(lines[-1])
    assert m, lines
    return tuple(int(x) for x in m.groups())


@pytest.fixture(scope="module")
def good_root():
    """A rendered plan under Exec-QZX with its Scaffold-QZX sibling, outside the repo."""
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp) / "good"
        spec = Path(tmp) / "spec.json"
        spec.write_text(json.dumps(make_spec()), encoding="utf-8")
        exec_dir = base / "Exec-QZX"
        proc = subprocess.run([sys.executable, "-B", str(PLAN), "render", "--spec", str(spec),
                               "--out", str(exec_dir)], capture_output=True, text=True, check=False)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        (base / "Scaffold-QZX").mkdir()
        yield exec_dir


@pytest.fixture
def bad_copy(good_root):
    """A fresh copy of the good tree per test, so one mutation never leaks into another."""
    with tempfile.TemporaryDirectory() as tmp:
        dest = Path(tmp) / "copy"
        shutil.copytree(good_root.parent, dest)
        yield dest / "Exec-QZX"


def one(root, pattern):
    hits = sorted(root.rglob(pattern))
    assert len(hits) == 1, hits
    return hits[0]


def edit(path, old, new):
    text = path.read_bytes().decode("utf-8")
    assert old in text, (path, old)
    path.write_bytes(text.replace(old, new, 1).encode("utf-8"))


def test_known_good_tree_is_clean(good_root):
    code, lines = check(good_root)
    assert (code, lines) == (0, ["deviations: A=0 B=0 C=0"])


def test_renamed_heading_is_class_a(bad_copy):
    edit(one(bad_copy, "*-Orchestration.md"), "## Session Objective", "## Session Goal")
    code, lines = check(bad_copy)
    assert code == 1
    assert totals(lines) == (1, 0, 0)
    assert lines[0].startswith("CLASS_A ") and lines[0].endswith('missing "## Session Objective"')
    assert "\\" not in lines[0]


def test_deleted_total_estimated_is_class_b(bad_copy):
    path = one(bad_copy, "*-Orchestration.md")
    text = path.read_bytes().decode("utf-8")
    kept = [ln for ln in text.split("\n") if not ln.startswith("**Total Estimated:**")]
    assert len(kept) < len(text.split("\n"))
    path.write_bytes("\n".join(kept).encode("utf-8"))
    code, lines = check(bad_copy)
    assert code == 1
    assert totals(lines) == (0, 1, 0)
    assert lines[0].startswith("CLASS_B ") and lines[0].endswith('missing "**Total Estimated:**"')


def test_missing_scaffold_sibling_is_class_c(bad_copy):
    (bad_copy.parent / "Scaffold-QZX").rmdir()
    code, lines = check(bad_copy)
    assert code == 1
    assert totals(lines) == (0, 0, 1)
    assert lines[0].startswith("CLASS_C ") and lines[0].endswith("missing Scaffold-QZX/")


def test_nonexistent_path_exits_2(tmp_path):
    code, lines = check(tmp_path / "Exec-NOPE")
    assert code == 2
    assert lines and lines[0].startswith("ERROR")


def test_scaffolding_master_plan_is_not_graded_for_class_a(bad_copy):
    master = one(bad_copy, "*-Master-Plan.md")
    body = sp.extract_body(TEMPLATES / "scaffolding-master-plan.md")
    master.write_bytes(body.encode("utf-8"))
    code, lines = check(bad_copy)
    assert (code, lines) == (0, ["deviations: A=0 B=0 C=0"])


def test_non_exec_folder_does_not_grade_class_c(good_root):
    # The same tree under a folder with no Exec- prefix and no sibling: C is not graded.
    with tempfile.TemporaryDirectory() as tmp:
        dest = Path(tmp) / "StandardPlan"
        shutil.copytree(good_root, dest)
        code, lines = check(dest)
    assert (code, lines) == (0, ["deviations: A=0 B=0 C=0"])


def test_skips_outputs_folder(bad_copy):
    out = one(bad_copy, "Outputs")
    (out / "QZX-S01-01-Orchestration.md").write_text("# stray\n", encoding="utf-8")
    code, lines = check(bad_copy)
    assert (code, lines) == (0, ["deviations: A=0 B=0 C=0"])


def drop_lines(path, prefix):
    text = path.read_bytes().decode("utf-8")
    kept = [ln for ln in text.split("\n") if not ln.startswith(prefix)]
    assert len(kept) < len(text.split("\n")), (path, prefix)
    path.write_bytes("\n".join(kept).encode("utf-8"))


def test_deleted_mode_is_class_b(bad_copy):
    drop_lines(one(bad_copy, "*-Orchestration.md"), "**Mode:**")
    code, lines = check(bad_copy)
    assert code == 1
    _a, b, c = totals(lines)
    assert b >= 1 and c == 0
    assert any(ln.startswith("CLASS_B ") and ln.endswith('missing "**Mode:**"') for ln in lines)


def test_deleted_total_sessions_is_class_b(bad_copy):
    drop_lines(one(bad_copy, "*-Master-Plan.md"), "**Total Sessions:**")
    code, lines = check(bad_copy)
    assert code == 1
    _a, b, c = totals(lines)
    assert b >= 1 and c == 0
    assert any(ln.startswith("CLASS_B ") and ln.endswith('missing "**Total Sessions:**"') for ln in lines)


def test_conditional_marker_headings_are_not_graded(bad_copy):
    # The rendered fixture is DELEGATED. Derive a DIRECT Orchestration: switch the mode and
    # drop every H2 the template marks `REQUIRED for DELEGATED mode`, so the exclusion is exercised.
    path = one(bad_copy, "*-Orchestration.md")
    edit(path, "**Mode:** DELEGATED", "**Mode:** DIRECT")
    text = path.read_bytes().decode("utf-8")
    dropped = ("## Dispatch Layers", "## Spawn-Prompt Skeleton", "## Orchestrator Post-Dispatch Checklist")
    kept = [ln for ln in text.split("\n") if not ln.startswith(dropped)]
    assert len(kept) < len(text.split("\n")) and "## Dispatch Layers" not in "\n".join(kept)
    path.write_bytes("\n".join(kept).encode("utf-8"))
    code, lines = check(bad_copy)
    assert (code, lines) == (0, ["deviations: A=0 B=0 C=0"])


@pytest.mark.parametrize("heading", ["## Dispatch Layers", "## Spawn-Prompt Skeleton",
                                     "## Orchestrator Post-Dispatch Checklist"])
def test_delegated_orchestration_missing_delegated_heading_is_class_a(bad_copy, heading):
    # The rendered fixture is DELEGATED. Drop one `REQUIRED for DELEGATED mode` H2 and keep the Mode line.
    path = one(bad_copy, "*-Orchestration.md")
    assert "**Mode:** DELEGATED" in path.read_bytes().decode("utf-8")
    drop_lines(path, heading)
    code, lines = check(bad_copy)
    assert code == 1
    assert totals(lines) == (1, 0, 0)
    assert lines[0].startswith("CLASS_A ") and lines[0].endswith(f'missing "{heading}"')


def test_delegated_heading_inside_a_fence_is_missing(bad_copy):
    # A heading that appears only inside a code fence does not count as present.
    path = one(bad_copy, "*-Orchestration.md")
    drop_lines(path, "## Spawn-Prompt Skeleton")
    path.write_bytes(path.read_bytes() + b"\n```text\n## Spawn-Prompt Skeleton\n```\n")
    code, lines = check(bad_copy)
    assert code == 1
    assert any(ln.startswith("CLASS_A ") and ln.endswith('missing "## Spawn-Prompt Skeleton"') for ln in lines)


SKELETON_LINES = ["## HARD CONSTRAINTS (non-negotiable)", "## SCOPE BOUNDARY",
                  "## Operational Ceiling Notice", "## Status Block delivery (REQUIRED)"]


@pytest.mark.parametrize("line", SKELETON_LINES)
def test_delegated_skeleton_missing_body_line_is_class_b(bad_copy, line):
    # The line sits inside the skeleton fence of a DELEGATED Orchestration. The gate ignores task estimates.
    path = one(bad_copy, "*-Orchestration.md")
    assert "**Mode:** DELEGATED" in path.read_bytes().decode("utf-8")
    drop_lines(path, line)
    code, lines = check(bad_copy)
    assert code == 1
    assert totals(lines) == (0, 1, 0)
    assert lines[0].startswith("CLASS_B ") and lines[0].endswith(f'missing "{line}"')


def test_direct_skeleton_body_lines_are_not_graded(bad_copy):
    path = one(bad_copy, "*-Orchestration.md")
    edit(path, "**Mode:** DELEGATED", "**Mode:** DIRECT")
    drop_lines(path, "## Operational Ceiling Notice")
    code, lines = check(bad_copy)
    assert (code, lines) == (0, ["deviations: A=0 B=0 C=0"])


def test_skeleton_line_outside_the_fence_is_class_b(bad_copy):
    # A block moved out of the skeleton fence is no longer part of the prompt.
    path = one(bad_copy, "*-Orchestration.md")
    drop_lines(path, "## Operational Ceiling Notice")
    path.write_bytes(path.read_bytes() + b"\n## Operational Ceiling Notice\n")
    code, lines = check(bad_copy)
    assert code == 1
    assert any(ln.startswith("CLASS_B ") and ln.endswith('missing "## Operational Ceiling Notice"') for ln in lines)


def test_skeleton_heading_with_a_task_note_is_present(bad_copy):
    # A scaffolder may name the tasks a block applies to after the template's heading.
    path = one(bad_copy, "*-Orchestration.md")
    edit(path, "## Operational Ceiling Notice", "## Operational Ceiling Notice (tasks 01 and 02)")
    code, lines = check(bad_copy)
    assert (code, lines) == (0, ["deviations: A=0 B=0 C=0"])


def test_four_backtick_skeleton_with_an_inner_block_is_read(bad_copy):
    # A skeleton that holds a ``` block is fenced with four backticks.
    path = one(bad_copy, "*-Orchestration.md")
    lines_in = path.read_bytes().decode("utf-8").split("\n")
    heading = next(i for i, ln in enumerate(lines_in) if ln.startswith("## Spawn-Prompt Skeleton"))
    opener = next(i for i in range(heading, len(lines_in)) if lines_in[i].startswith("```markdown"))
    closer = next(i for i in range(opener + 1, len(lines_in)) if lines_in[i].strip() == "```")
    lines_in[opener] = "````markdown"
    lines_in[closer] = "````"
    lines_in[opener + 1:opener + 1] = ["```bash", "git status", "```"]
    path.write_bytes("\n".join(lines_in).encode("utf-8"))
    code, lines = check(bad_copy)
    assert (code, lines) == (0, ["deviations: A=0 B=0 C=0"])


def test_quoted_copy_of_the_section_does_not_hide_a_missing_line(bad_copy):
    path = one(bad_copy, "*-Orchestration.md")
    drop_lines(path, "## Operational Ceiling Notice")
    quoted = b"\n````text\n## Spawn-Prompt Skeleton\n```markdown\n## Operational Ceiling Notice\n```\n````\n"
    path.write_bytes(path.read_bytes() + quoted)
    code, lines = check(bad_copy)
    assert code == 1
    assert any(ln.startswith("CLASS_B ") and ln.endswith('missing "## Operational Ceiling Notice"') for ln in lines)


@pytest.mark.parametrize("old,new", [
    # a ``` block inside a three-backtick skeleton
    ("## SCOPE BOUNDARY", "```bash\ngit status\n```\n## SCOPE BOUNDARY"),
    # an example block in the section, ahead of the skeleton fence
    ("```markdown\nYou are dispatched", "```bash\n## not the skeleton\n```\n\n```markdown\nYou are dispatched"),
    # a trailing HTML comment on a skeleton line
    ("## SCOPE BOUNDARY", "## SCOPE BOUNDARY <!-- checked -->"),
])
def test_present_skeleton_lines_are_not_reported(bad_copy, old, new):
    path = one(bad_copy, "*-Orchestration.md")
    path.write_bytes(path.read_bytes().replace(b"\r\n", b"\n"))
    edit(path, old, new)
    code, lines = check(bad_copy)
    assert (code, lines) == (0, ["deviations: A=0 B=0 C=0"])


def test_quoted_skeleton_heading_adds_no_class_b(bad_copy):
    # With the real section gone, a copy quoted inside a fence is not graded: Class A alone reports it.
    path = one(bad_copy, "*-Orchestration.md")
    drop_lines(path, "## Spawn-Prompt Skeleton")
    path.write_bytes(path.read_bytes() + b"\n```text\n## Spawn-Prompt Skeleton\n```\n")
    code, lines = check(bad_copy)
    assert code == 1
    assert totals(lines)[1] == 0, lines


def test_mode_line_only_inside_a_fence_does_not_grade_delegated_headings(bad_copy):
    # A DIRECT Orchestration that quotes a DELEGATED Mode line inside a fence stays ungraded for the DELEGATED H2s.
    path = one(bad_copy, "*-Orchestration.md")
    edit(path, "**Mode:** DELEGATED", "**Mode:** DIRECT")
    drop_lines(path, "## Spawn-Prompt Skeleton")
    path.write_bytes(path.read_bytes() + b"\n```text\n**Mode:** DELEGATED\n```\n")
    code, lines = check(bad_copy)
    assert (code, lines) == (0, ["deviations: A=0 B=0 C=0"])


def test_unclosed_fence_does_not_hide_later_headings(bad_copy):
    path = one(bad_copy, "*-Orchestration.md")
    edit(path, "## Session Objective", "```text\n## Session Objective")
    code, lines = check(bad_copy)
    assert (code, lines) == (0, ["deviations: A=0 B=0 C=0"])


def test_class_b_line_only_inside_a_fence_is_missing(bad_copy):
    path = one(bad_copy, "*-Orchestration.md")
    drop_lines(path, "**Total Estimated:**")
    path.write_bytes(path.read_bytes() + b"\n```text\n**Total Estimated:** ~1K tokens\n```\n")
    code, lines = check(bad_copy)
    assert code == 1
    assert totals(lines)[1] >= 1
    assert any(ln.startswith("CLASS_B ") and ln.endswith('missing "**Total Estimated:**"') for ln in lines)


def test_reworded_checklist_item_is_class_b(bad_copy):
    # The Step 8b wording a handler once wrote in place of the template's lessons item.
    path = one(bad_copy, "*-Orchestration.md")
    text = path.read_bytes().decode("utf-8")
    old = next(ln for ln in text.split("\n") if ln.startswith("- [ ] **Capture lessons**"))
    edit(path, old, "- [ ] **Document lessons learned** — record any lessons from this session")
    code, lines = check(bad_copy)
    assert code == 1
    assert totals(lines) == (0, 1, 0)
    assert lines[0].startswith("CLASS_B ") and lines[0].endswith('missing "- [ ] **Capture lessons**"')


def test_checked_checklist_item_is_present(bad_copy):
    path = one(bad_copy, "*-Orchestration.md")
    edit(path, "- [ ] **Capture lessons**", "- [x] **Capture lessons**")
    code, lines = check(bad_copy)
    assert (code, lines) == (0, ["deviations: A=0 B=0 C=0"])


def test_undecodable_plan_file_names_the_file_not_the_template(bad_copy):
    path = one(bad_copy, "*-Orchestration.md")
    path.write_bytes(path.read_bytes() + b"\n\xff\xfe\n")
    code, lines = check(bad_copy)
    assert code == 2
    assert lines and lines[0].startswith("ERROR: cannot read plan file ")
    assert path.name in lines[0] and "template" not in lines[0]


# The last words of a Recovery file that was reported cut inside the Change Log note.
RECOVERY_CUT = "records its answer in the `"


def test_recovery_missing_last_heading_is_class_a(bad_copy):
    edit(one(bad_copy, "*-Recovery.md"), "## Task List Map", "Task List Map")
    code, lines = check(bad_copy)
    assert code == 1
    assert totals(lines) == (1, 0, 0)
    assert lines[0].startswith("CLASS_A ") and lines[0].endswith('missing "## Task List Map"')


def test_truncated_recovery_is_class_a(bad_copy):
    path = one(bad_copy, "*-Recovery.md")
    text = path.read_bytes().decode("utf-8")
    assert RECOVERY_CUT in text
    path.write_bytes(text[:text.index(RECOVERY_CUT) + len(RECOVERY_CUT)].encode("utf-8"))
    code, lines = check(bad_copy)
    assert code == 1
    assert totals(lines) == (1, 0, 0)
    assert lines[0].endswith('missing "## Task List Map"')


def test_optional_recovery_section_is_not_required(bad_copy):
    path = one(bad_copy, "*-Recovery.md")
    path.write_bytes(path.read_bytes() + b"\n## User-Action Gate\n\n| Gate | Status | Date Asked | Answer |\n")
    code, lines = check(bad_copy)
    assert (code, lines) == (0, ["deviations: A=0 B=0 C=0"])


# A script picks each block of a template by the first mark on its heading or callout line.
MARKED_TEMPLATES = ("plan-notes.md", "execution-input.md", "master-plan.md", "orchestration.md",
                    "task-file.md", "sprint-plan.md", "recovery.md", "sprint-signoff.md", "summary-template.md",
                    "scaffolding-master-plan.md")
BLOCK_RE = re.compile(r"#{2,3} |> \[!")
FIRST_MARK_RE = re.compile(r"[^<]*<!-- (?:REQUIRED|REQUIRED when: [^<>]+|OPTIONAL|OPTIONAL — [^<>]+) -->")
LAST_MARK_RE = re.compile(r"-->$")
# The places a script writes, per template and in file order.
FROM_PAIRS = {
    "execution-input.md": ("links", "sprint.sources", "items", "cross_references"),
    "master-plan.md": ("input_lines", "part_lines", "sprints", "strategy", "effects", "deferral", "ordering",
                       "write_sets", "pairs", "dependencies", "decisions", "tracking", "criteria", "items",
                       "facts", "change_log"),
    "orchestration.md": ("prerequisite", "objective", "reads", "strategy", "boundary", "overhead", "tasks",
                         "window", "surface", "layers", "collisions", "criteria", "census", "prompt",
                         "acceptance", "coverage", "task_files", "flags", "direct_acceptance",
                         "exit_criteria", "close_status", "owed", "commits", "gates"),
    "task-file.md": ("links", "stops", "depends_on", "outputs", "effects", "reads", "subtotal", "claims", "rules",
                     "steps", "helpers", "parts", "checks", "criteria"),
    "sprint-plan.md": ("links", "sessions", "prerequisites", "write_set", "criteria", "deliverables", "guardrails",
                       "objective", "tasks", "key_requirements", "shared", "consumes", "facts", "change_log"),
    "recovery.md": ("links", "steps", "received", "base", "census", "consumes", "commit_pin", "gates"),
    "sprint-signoff.md": ("links", "objective", "sessions", "criteria", "anchors"),
    "scaffolding-master-plan.md": ("part_lines", "input_lines", "sprints", "tracking", "ordering", "write_sets",
                                   "pairs", "dependencies", "decisions", "items", "criteria", "facts", "change_log"),
}


def plain_lines(body):
    """The lines of a template body outside every fence and every HTML comment that spans lines."""
    out, depth, inside = [], (), False
    for line in body.split("\n"):
        if inside:
            inside = sr.comment_open_after(line, True)
            continue
        fenced = bool(depth)
        depth = sr.fence_step(line, depth)
        if not fenced and not depth:
            inside = sr.comment_open_after(line, False)
            out.append(line)
    return out


def unmarked_blocks(body):
    """The H2, H3 and callout lines whose first comment is no mark, or that do not end with a mark."""
    return [line for line in plain_lines(body)
            if BLOCK_RE.match(line) and not (FIRST_MARK_RE.match(line) and LAST_MARK_RE.search(line))]


def pair_comments(body):
    """Each `from` comment that stands alone on a plain line, as `name` for an opener and `/name` for a closer."""
    found = (re.fullmatch(r"<!-- (/?)from: (\S+) -->", line) for line in plain_lines(body))
    return [m.group(1) + m.group(2) for m in found if m]


class TestTemplateMarks(unittest.TestCase):
    def test_each_block_carries_a_mark(self):
        for name in MARKED_TEMPLATES:
            with self.subTest(template=name):
                body = sp.extract_body(TEMPLATES / name)
                self.assertTrue([line for line in plain_lines(body) if BLOCK_RE.match(line)])
                self.assertEqual(unmarked_blocks(body), [])

    def test_a_block_without_a_mark_is_named(self):
        body = """## Good <!-- REQUIRED when: items has any --> <!-- OPTIONAL — chosen by name -->
## Bare
### Old <!-- CONDITIONAL — read by hand -->
> [!gate] No Mark
<!-- hidden
## Inside
-->
```text
## Fenced
```
> [!gate] Marked <!-- REQUIRED -->
> plain quote
## Moved <!-- REQUIRED --> (note)"""
        self.assertEqual(unmarked_blocks(body), [
            "## Bare", "### Old <!-- CONDITIONAL — read by hand -->", "> [!gate] No Mark",
            "## Moved <!-- REQUIRED --> (note)"])


class TestTemplatePairs(unittest.TestCase):
    def test_each_pair_stands_once_closed_and_not_nested(self):
        for name, pairs in FROM_PAIRS.items():
            with self.subTest(template=name):
                body = sp.extract_body(TEMPLATES / name)
                self.assertEqual(pair_comments(body), [mark for pair in pairs for mark in (pair, "/" + pair)])
                # A comment in a fence, in a callout or beside text is no pair a script can fill.
                self.assertEqual(len(re.findall(r"<!-- /?from: ", body)), 2 * len(pairs))


# ---------------------------------------------------------------- the blocks of a plan of version 2

SPRINT = "Sprint-01-LedgerCore"
FIRST, SECOND = f"{SPRINT}/Session-01-ReadPath", f"{SPRINT}/Session-02-WriteReport"
PARSE, ORCH = f"{FIRST}/QZX-S01-01-01-Sonnet-ParseRows.md", f"{FIRST}/QZX-S01-01-Orchestration.md"
MASTER = "QZX-Master-Plan.md"
EI = f"{SPRINT}/QZX-S01-Execution-Input.md"
SUMMARY = f"{FIRST}/Outputs/QZX-S01-01-Summary.md"
# The build refuses a Meta plan with a DIRECT session.
FORMS = [(meta, mode, repo) for meta, mode in ((False, "DIRECT"), (False, "DELEGATED"), (True, "DELEGATED")) for repo in (True, False)]


class Printed(io.StringIO):
    """What `Plan` reads the printed lines from, outside of a test function."""

    def readouterr(self):
        out = self.getvalue()
        self.seek(0)
        self.truncate()
        return SimpleNamespace(out=out, err="")


def build_typed(folder, meta, mode, repo):
    """(the plan folder, the bodies folder) of the sample of version 2, built by the command of the build."""
    from test_render_rows import make_meta  # these modules import this one
    from test_typed_build import Plan
    printed = Printed()
    with contextlib.redirect_stdout(printed), contextlib.redirect_stderr(io.StringIO()):
        plan = Plan(folder, printed)
        if meta:
            make_meta(plan)
        for session in plan.spec["sprints"][0]["sessions"]:
            session.update({} if (mode == "DELEGATED") == meta else {"mode": mode, "mode_reason": "The owner of the ledger chose it"})
        if not repo:
            shutil.rmtree(plan.root / ".git", onerror=lambda call, path, _error: (os.chmod(path, stat.S_IWRITE), call(path)))
        plan.fill()
        _code, lines = plan.run("build")
    assert any(line.startswith("built ") for line in lines), lines
    return next(plan.out.rglob("*-Master-Plan.md")).parent, plan.bodies


@pytest.fixture(scope="module")
def forms(tmp_path_factory):
    """A function that gives the two folders of a form. It builds each form once."""
    built = {}

    def give(*form):
        if form not in built:
            built[form] = build_typed(tmp_path_factory.mktemp("typed"), *form)
        return built[form]

    return give


@pytest.fixture
def typed(forms, tmp_path):
    """A copy of the project with the built DIRECT sample, and its plan folder."""
    source = forms(False, "DIRECT", True)[0].parents[2]
    shutil.copytree(source, tmp_path / "orchard", ignore=shutil.ignore_patterns(".git"))
    return tmp_path / "orchard" / "planwise" / "Plans" / "OrchardLedger"


def owed_of(root, **more):
    """[(file, text, field)] that the scan hands over, and the lines of A and B."""
    owed = []
    found = sd.scan(root, sd.load_templates(TEMPLATES), owed=owed, **more)
    return [(row["file"], row["command"], row["field"]) for row in owed], [line for _class, line in found]


def change_copy(root, change, session=FIRST):
    path = next((root / session).glob("*-Fields.json"))
    data = json.loads(path.read_text(encoding="utf-8"))
    change(data)
    path.write_text(json.dumps(data), encoding="utf-8")


def filled(kind):
    """The body of a template with a word in each slot and without a mark, as a person fills it."""
    body = sd._owed_body(TEMPLATES, kind)
    return re.sub(r"\{[^{}]*\}", "Rows", rb.COMMENT_RE.sub("", body)) + "\n"


def without(text, kind, name):
    """A text without each block of this name."""
    lines = text.split("\n")
    for block in reversed([b for b in rb.blocks(lines) if b.kind == kind and re.fullmatch(sd._name_pattern(name), sd._name(kind, b.line))]):
        del lines[block.start:block.end]
    return "\n".join(lines)


@pytest.mark.parametrize("form", FORMS)
def test_a_built_plan_of_version_2_owes_nothing(forms, form):
    root, bodies = forms(*form)
    code, lines = check(root)
    assert (code, lines) == (0, ["deviations: A=0 B=0 C=0"])
    assert owed_of(root, bodies_dir=bodies) == ([], [])


@pytest.mark.parametrize("kind", [*sp.TEMPLATE_FILES, *sd.OWED_TEMPLATES])
def test_each_mark_of_a_template_is_read(kind):
    name = sd.OWED_TEMPLATES.get(kind) or sp.TEMPLATE_FILES[kind]
    lines = [line for line in sp.read_lf(TEMPLATES / name).split("\n") if "<!-- REQUIRED when: " in rb.CODE_RE.sub("", line)]
    whole = [block.line for block in rb.blocks(sd._owed_body(TEMPLATES, kind).split("\n")) if rb.WHEN_RE.search(block.line)]
    assert len(whole) == len(lines) > 0


@pytest.mark.parametrize("form", FORMS)
def test_each_kept_block_that_goes_is_named_once(forms, form):
    root, _bodies = forms(*form)
    places, typed_files = sd._typed_files(root, sp.collect_plan_files([root]), TEMPLATES, None, True)
    seen = set()
    for path, (kept, _marked) in typed_files.items():
        text = sp.read_lf(path)
        own = [(kind, level, name) for kind, level, name, when, _around in kept if when and sd._present(without(text, kind, name), ())[0] != sd._present(text, ())[0]]
        # The marks that the file still carries come from the render: the loop takes each of these blocks away.
        for block in rb.blocks(text.split("\n")):
            if (mark := rb.mark_of(block.line)) and mark["when"]:
                assert any(block.kind == kind and re.fullmatch(sd._name_pattern(name), sd._name(kind, block.line)) for kind, _level, name in own), block.line
        for kind, level, name in own:
            owed = []
            path.write_text(without(text, kind, name), encoding="utf-8", newline="\n")
            sd._grade_owed(path, path.name, places[path], kept, owed)
            path.write_text(text, encoding="utf-8", newline="\n")
            assert [row["command"] for row in owed] == [f"{'#' * level} {name}" if kind == "heading" else name], (path.name, name)
            seen.add((path.name, kind, name))
    assert len(seen) > 40
    assert {kind for _file, kind, _name in seen} == {"heading", "item"}


@pytest.mark.parametrize(("rel", "kind", "name", "shown", "field"), [
    (PARSE, "heading", "Notes for Agent", "## Notes for Agent", "spec_version"),
    (ORCH, "item", "Release review", "Release review", "spec_version"),
    (MASTER, "heading", "Dependencies", "## Dependencies", "spec_version"),
    (f"{SPRINT}/QZX-S01-Sprint-Signoff.md", "heading", "Verdict", "## Verdict", "spec_version"),
    (f"{FIRST}/QZX-S01-01-Recovery.md", "heading", "Files Modified", "## Files Modified", "spec_version"),
])
def test_the_command_names_the_missing_block(typed, rel, kind, name, shown, field):
    path = typed / rel
    path.write_bytes(without(sp.read_lf(path), kind, name).replace("\n", "\r\n").encode("utf-8"))
    code, lines = check(typed)
    assert (code, lines) == (1, [f'OWED {rel} missing "{shown}" ({field})', "deviations: A=0 B=0 C=0"])


@pytest.mark.parametrize(("name", "given", "same"), [
    ("Session 01: {SessionName} ({ABBREV}-S{XX}-01)", "Session 02: WriteReport (QZX-S01-02)", True),
    ("Sprint-01 Complete When:", "Sprint-03 Complete When:", True),
    ("Section 1: {Topic} (Tasks {numbers})", "Section 2: Keys (Task 3)", True),
    ("Git commit and push, {run:repo}", "Git commit and push, `../press`", True),
    ("Git commit and push, {run:repo}", "Git commit and push", False),
    ("Step 1 \u2014 Classify the return", "Step 2 \u2014 Classify the return", False),
    ("Decisions (Locked)", "Decisions", False),
])
def test_a_slot_of_a_name_stands_for_any_text(name, given, same):
    assert bool(re.fullmatch(sd._name_pattern(name), given)) == same


@pytest.mark.parametrize("number", [1, 2])
def test_each_session_of_a_sprint_owes_its_own_heading(typed, number):
    path = typed / SPRINT / "QZX-S01-Sprint-Plan.md"
    text = sp.read_lf(path)
    heading = next(line for line in text.split("\n") if line.startswith(f"### Session {number:02d}: "))
    path.write_text(text.replace(f"{heading}\n", ""), encoding="utf-8")
    found, other = owed_of(typed)
    assert (found, other) == ([(f"{SPRINT}/QZX-S01-Sprint-Plan.md", f"### Session {number:02d}: {{SessionName}} (QZX-S01-{number:02d})", "spec_version")], [])
    path.write_text(text.replace(heading, f"### Session {number:02d}: Another name (QZX-S01-{number:02d})"), encoding="utf-8")
    assert owed_of(typed) == ([], [])


def test_a_finding_has_the_eight_keys(typed):
    path = typed / PARSE
    path.write_text(without(sp.read_lf(path), "heading", "Notes for Agent"), encoding="utf-8")
    owed = []
    assert sd.scan(typed, sd.load_templates(TEMPLATES), owed=owed) == []
    assert [sorted(row) for row in owed] == [["check", "command", "field", "file", "line", "message", "session", "severity"]]
    assert (owed[0]["check"], owed[0]["severity"], owed[0]["session"]) == ("required-element", "ERROR", "QZX-S01-01")
    assert sd.scan(typed, sd.load_templates(TEMPLATES)) == []


def test_a_paid_step_owes_its_approval_blocks(typed):
    def pay(data):
        data["session"]["gates"] = [{"id": "G1", "question": "Pay for the run?"}]
        data["session"]["tasks"][0]["effects"] = [{"kind": "paid", "target": "the ledger service"}]

    change_copy(typed, pay)
    found, other = owed_of(typed)
    callout = "Connectivity Precheck Placement"
    assert sorted(found) == sorted([(MASTER, "### Paid Effects", "gates"), (ORCH, "## User-Action Gate", "gates"),
                                    (f"{FIRST}/QZX-S01-01-Recovery.md", "## User-Action Gate", "gates"), (PARSE, callout, "effects")])
    assert other == []
    path, text = typed / PARSE, sp.read_lf(typed / PARSE)
    for more, owes in ((f"<!-- OMITTED: {callout}: the service has no cheap call -->", False), (f"<!-- omitted: {callout.upper()}: no cheap call -->", True),
                       (f"<!-- OMITTED: {callout.upper()}: no cheap call -->", False), (f"<!-- OMITTED: {callout}: -->", True),
                       (f"<!-- OMITTED: {callout} of another kind: no cheap call -->", True), (f"```\n<!-- OMITTED: {callout}: a sample -->\n```", True),
                       (f"> [!practice] {callout}\n> Run a cheap call first.", False), (f"> [!practice] {callout} <!-- REQUIRED when: effects has any -->", False),
                       (f"```\n> [!practice] {callout}\n```", True), (f"> ```\n> [!practice] {callout}\n> ```", True), (f"The {callout} says it.", True)):
        path.write_text(f"{text}\n{more}\n", encoding="utf-8")
        assert ((PARSE, callout, "effects") in owed_of(typed)[0]) == owes, more


def test_a_heading_counts_at_its_level_and_outside_of_a_fence(typed):
    path, text = typed / PARSE, sp.read_lf(typed / PARSE)
    gone, owes = without(text, "heading", "Notes for Agent"), [(PARSE, "## Notes for Agent", "spec_version")]
    for more, found in (("## Notes for Agent\n\nMine.", []), ("## Notes for Agent\n\n## Notes for Agent", []), ("### Notes for Agent", owes),
                        ("```\n## Notes for Agent\n```", owes), ("```\nan open fence\n\n## Notes for Agent", []), ("## Notes for Agents", owes)):
        path.write_text(f"{gone}\n{more}\n", encoding="utf-8")
        assert owed_of(typed)[0] == found, more


def test_only_the_files_with_typed_fields_are_graded(typed):
    """The second session loses its copy, so it is of version 1. The files of the plan and the sprint stay of version 2."""
    next((typed / SECOND).glob("*-Fields.json")).unlink()
    for rel in (f"{SECOND}/QZX-S01-02-01-Sonnet-CountRows.md", PARSE, MASTER):
        path = typed / rel if (typed / rel).is_file() else next((typed / SECOND).glob("QZX-S01-02-01-*.md"))
        name = "Dependencies" if rel == MASTER else "Notes for Agent"
        path.write_text(without(sp.read_lf(path), "heading", name), encoding="utf-8")
    found, other = owed_of(typed)
    assert sorted(found) == sorted([(PARSE, "## Notes for Agent", "spec_version"), (MASTER, "## Dependencies", "spec_version")])
    assert [line.split()[0] for line in other] == ["CLASS_A", "CLASS_B"]
    assert all(SECOND in line for line in other)


def test_a_session_of_version_2_in_an_old_plan_binds_its_own_files_only(typed):
    def old(data):
        data["plan"]["spec_version"] = 1
        data["session"]["spec_version"] = 2

    change_copy(typed, old)
    change_copy(typed, old, SECOND)
    for rel, name in ((MASTER, "Dependencies"), (PARSE, "Notes for Agent")):
        (typed / rel).write_text(without(sp.read_lf(typed / rel), "heading", name), encoding="utf-8")
    assert owed_of(typed) == ([(PARSE, "## Notes for Agent", "spec_version")], [])


@pytest.mark.parametrize("text", ["{", "[]", '{"plan": {}}', '{"plan": 3, "sprint": 4, "session": {"number": 1, "tasks": 5}}'])
def test_a_broken_copy_never_reads_as_clean(typed, text):
    next((typed / FIRST).glob("*-Fields.json")).write_text(text, encoding="utf-8")
    code, lines = check(typed)
    assert code == 2 and lines[0].startswith("ERROR: cannot read the fields copies: "), lines
    assert len(lines) == 1


def test_a_direct_session_owes_no_block_of_a_delegated_one(typed):
    change_copy(typed, lambda data: data["session"].update(mode="DELEGATED"))
    found = {text for file, text, _field in owed_of(typed)[0] if file == ORCH}
    assert {"## Status Block Return Contract", "## Dispatch Layers", "### Context Boundary"} <= found
    # A block inside of a missing one is not named.
    assert not [text for text in found if text.startswith("### Step")]


def test_the_master_plan_follows_its_type(typed):
    path = typed / MASTER
    text = filled("scaffolding-master")
    path.write_text(text, encoding="utf-8")
    assert owed_of(typed)[0] == []
    path.write_text(without(text, "heading", "Global Source Map"), encoding="utf-8")
    assert owed_of(typed)[0] == [(MASTER, "## Global Source Map", "spec_version")]
    for line in ("**Type:** Execution Plan", "", "```\n**Type:** Execution Plan (scaffolded from Discovery)\n```"):
        path.write_text(re.sub(r"\*\*Type:\*\*[^\n]*", line, without(text, "heading", "Global Source Map")), encoding="utf-8")
        assert "## Global Source Map" not in [text for _file, text, _field in owed_of(typed)[0]], line
    path.write_text(re.sub(r"\*\*Type:\*\*[^\n]*\n", "", without(text, "heading", "Risk Mitigation")), encoding="utf-8")
    assert (MASTER, "## Risk Mitigation", "spec_version") in owed_of(typed)[0]


@pytest.mark.parametrize(("rel", "kind", "name"), [(EI, "ei", "Cross-References"), (SUMMARY, "summary", "Lessons Learned")])
def test_a_file_that_a_person_writes_is_graded_when_it_stands(typed, rel, kind, name):
    path, text = typed / rel, filled(kind)
    path.parent.mkdir(exist_ok=True)
    path.write_text(text, encoding="utf-8")
    assert owed_of(typed) == ([], [])
    path.write_text(without(text, "heading", name), encoding="utf-8")
    assert owed_of(typed) == ([(rel, f"## {name}", "spec_version")], [])
    path.write_bytes(b"\xff")
    code, lines = check(typed)
    assert (code, lines[0].startswith(f"ERROR: cannot read plan file {rel}: ")) == (2, True)


def test_the_parts_of_a_file_are_one_text(typed):
    text = filled("ei")
    cut = text.index("## Cross-References")
    stem = (typed / EI).with_suffix("")
    first, second = Path(f"{stem}-Part-1-Rows.md"), Path(f"{stem}-Part-2-Rest.md")
    first.write_text(text[:cut], encoding="utf-8")
    assert owed_of(typed)[0] == [(f"{SPRINT}/{first.name}", "## Cross-References", "spec_version")]
    second.write_text(text[cut:], encoding="utf-8")
    assert owed_of(typed)[0] == []
    master = sp.read_lf(typed / MASTER)
    (typed / MASTER).write_text(without(master, "heading", "Dependencies"), encoding="utf-8")
    (typed / "QZX-Master-Plan-Part-2-Order.md").write_text("# Part 2\n\n## Dependencies\n\nnone\n", encoding="utf-8")
    assert owed_of(typed)[0] == []


def test_the_plan_notes_are_graded_with_their_folder_only(typed, tmp_path):
    bodies = typed.parent.parent / "bodies"
    notes = bodies / "QZX-PlanNotes.md"
    notes.write_text(without(filled("notes"), "heading", "Open Questions"), encoding="utf-8")
    assert owed_of(typed)[0] == []
    assert owed_of(typed, bodies_dir=bodies)[0] == [("QZX-PlanNotes.md", "## Open Questions", "spec_version")]
    done = run("check", str(typed), "--bodies-dir", str(bodies))
    assert (done.returncode, done.stdout.splitlines()[0]) == (1, 'OWED QZX-PlanNotes.md missing "## Open Questions" (spec_version)')
    assert run("check", str(typed), "--bodies-dir", str(tmp_path / "none")).returncode == 2


def test_a_folder_above_the_two_halves_grades_each_one(forms, tmp_path):
    source = forms(True, "DELEGATED", True)[0].parents[3]
    shutil.copytree(source, tmp_path / "orchard", ignore=shutil.ignore_patterns(".git"))
    whole = tmp_path / "orchard" / "planwise" / "Plans" / "OrchardLedger"
    shutil.copytree(forms(False, "DIRECT", True)[0], whole / "Exec-QZX")
    assert owed_of(whole) == ([], [])
    (whole / "Exec-QZX" / PARSE).write_text(without(sp.read_lf(whole / "Exec-QZX" / PARSE), "heading", "Notes for Agent"), encoding="utf-8")
    assert owed_of(whole) == ([(f"Exec-QZX/{PARSE}", "## Notes for Agent", "spec_version")], [])


def test_an_old_plan_gets_no_line_of_version_2(bad_copy):
    path = next(bad_copy.glob("*-Master-Plan.md"))
    path.write_text(without(sp.read_lf(path), "heading", "Vision"), encoding="utf-8")
    task = next(bad_copy.rglob("*-ParseRows.md"))
    task.write_text(without(sp.read_lf(task), "heading", "Notes for Agent"), encoding="utf-8")
    (bad_copy / SUMMARY).parent.mkdir(parents=True, exist_ok=True)
    (bad_copy / SUMMARY).write_text("# Summary\n", encoding="utf-8")
    assert owed_of(bad_copy) == ([], [])
