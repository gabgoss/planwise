"""Tests for scripts/render_checks.py: the verification commands that the renderer writes from the typed checks and the config."""

import re
import subprocess
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
SCRIPTS = Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import lint_verification_gates as lvg
import plan_fields as pf
import render_checks as rc
import scaffold_plan as sp
from check_identifier_leaks import git_env
from lint_gate_checks_commands import _parse_expectation
from test_plan_fields import Sample, _git, _write
from test_render_rows import (
    INDEX,
    PARSE,
    PLAN,
    REPORT,
    line_of,
    make_meta,
    pairs_of,
    render_2,
)
from test_scaffold_plan import TEMPLATES, make_spec

CODE, NOTES = "src/orchard/parse.py", "docs/parse-notes.md"
LINT = {"kind": "lint", "paths": ["**/*.py"], "command": "ruff check -q --statistics {path}", "expect": ["exit 0"],
        "fails_on": "import os,sys", "fails_with": "E401", "version": "ruff --version"}
MEASURED = "before: the runner measures it"


@pytest.fixture
def sample(tmp_path):
    return Sample(tmp_path)


def render(sample, config=None):
    """The files of a sample whose texts need no writer. `derive` reports a search without one, and no handler reads its errors."""
    spec, _errors = sample.derived()
    files, _rec = sp.render_all(pf.to_core(spec, sample.root), TEMPLATES, project_root=sample.root, plan_dir=sample.root / PLAN, fields=spec, config=config)
    return files


def repos(*gates, path=".", **more):
    return {"repos": [{"path": path, "gates": list(gates), **more}]}


def section(files, rel=PARSE):
    """The lines of the pair `checks` without the marks of the callout."""
    return [re.sub(r"^> ?", "", line) for line in dict(pairs_of(files[rel]))["checks"]]


def blocks(files, rel=PARSE):
    """{"Before": [(command, comment)], "After": [...]} from the two fences of a task file."""
    found, name, inside, command = {"Before": [], "After": []}, None, False, []
    for line in section(files, rel):
        if label := re.fullmatch(r"\*\*(Before|After):\*\*", line):
            name = label[1]
        elif line.startswith("```"):
            inside = not inside
        elif inside and re.match(r"# .* · ", line):
            found[name].append(("\n".join(command), line))
            command = []
        elif inside:
            command.append(line)
    assert command == []
    return found


def after(files, rel=PARSE):
    """{id: (command, comment)} of the After block."""
    return {comment[2:].split(" · ")[0]: (command, comment) for command, comment in blocks(files, rel)["After"]}


def bash():
    """The bash that belongs to git, because another one may stand first on Windows."""
    if sys.platform != "win32":
        return "bash"
    done = subprocess.run(["git", "--exec-path"], capture_output=True, text=True, check=True)
    return next(str(above / "usr/bin/bash.exe") for above in Path(done.stdout.strip()).parents if (above / "usr/bin/bash.exe").is_file())


def ran(sample, command, **names):
    """The exit code and the output of a command as printed, from the project root, with the values that the runner puts in."""
    for name, value in {"run:plan_root": PLAN.as_posix(), "plugin_root": SCRIPTS.parent.as_posix(), **names}.items():
        command = command.replace(f"{{{name}}}", value)
    done = subprocess.run([bash(), "-c", command], cwd=sample.root, capture_output=True, text=True, encoding="utf-8", env=git_env(), check=False)
    return done.returncode, done.stdout + done.stderr


def planned(sample, task=0):
    """The outputs of a task of the first session as the planner typed them."""
    return sample.spec["sprints"][0]["sessions"][0]["tasks"][task]["outputs"]


def check_of(sample, k=0):
    """The one check of a criterion of the first task."""
    return sample.task["criteria"][k]["checks"][0]


# ---- a typed check

def test_a_check_stands_in_both_blocks_with_all_that_its_fields_say(sample):
    check_of(sample, 1)["base"] = "1a2b3c4"
    _spec, files = render_2(sample)
    found, command = blocks(files), f"grep -c '^## Row Format' {NOTES}"
    assert (command, f"# C2.1 · runner · work → expect == 1; fails on today; base: 1a2b3c4; {MEASURED}") in found["After"]
    # The tree that the task receives fails a check of the kind `work`, and a reader of the Before block sees that.
    assert (command, f"# C2.1 · runner · work → expect a failure before the work, and 1 after it; fails on today; base: 1a2b3c4; {MEASURED}") in found["Before"]
    assert after(files)["C1.1"][0] == "python -m pytest tests/test_parse.py"
    assert "{cmd_" not in "\n".join(section(files)) and "FILL" not in "\n".join(section(files))


def test_an_invariant_has_one_comment_in_both_blocks(sample):
    check_of(sample, 1).update(fails_on="## Row Formats\n\ntwo", owner="orchestrator")
    _spec, files = render_2(sample)
    told = f"# C2.1 · orchestrator · invariant: → expect == 1; fails on ## Row Formats\\n\\ntwo; {MEASURED}"
    assert after(files)["C2.1"][1] == told
    assert told in [comment for _command, comment in blocks(files)["Before"]]


@pytest.mark.parametrize(("change", "part"), [
    ({"base": "copy in step 1"}, "; base: copy in step 1; "),
    ({"exempt": "{claim:K1}"}, "; exempt: No module reads the ledger file today.; "),
    ({"repeats": 3}, "; repeats: 3; "),
    ({"record_rule": "A missing record\nfails"}, "; record_rule: A missing record fails; "),
    ({"tool": "grep 3.11"}, "; tool: grep 3.11; "),
    ({"reads": ["docs/a.md", "docs/b.md"]}, "; reads: docs/a.md, docs/b.md; "),
    ({"folder": "docs"}, "; folder: docs; "),
    ({"shell": "pwsh"}, "; shell: pwsh; "),
    ({"command": "git diff {base} -- docs"}, "; base: the base commit of the session; "),
])
def test_each_optional_part_stands_only_when_it_exists(sample, change, part):
    name = part.split(":")[0]
    sample.task["claims"][0]["value"] = "No module reads the ledger file today."
    _spec, files = render_2(sample)
    assert name not in after(files)["C2.1"][1]
    check_of(sample, 1).update(change)
    _spec, files = render_2(sample)
    comment = after(files)["C2.1"][1]
    assert part in comment and comment.endswith(MEASURED)


def test_the_optional_parts_have_one_order(sample):
    check_of(sample, 1).update(shell="sh", folder="docs", reads=["a.md"], tool="t 1", record_rule="r", repeats=2, exempt="e", base="b")
    files = render(sample)
    assert after(files)["C2.1"][1].endswith(f"base: b; exempt: e; repeats: 2; record_rule: r; tool: t 1; reads: a.md; folder: docs; shell: sh; {MEASURED}")


def test_a_check_with_a_method_is_an_item_below_the_fence(sample):
    _spec, files = render_2(sample)
    item = f"- C1.1 · runner · work: Read the new part. Reads {'docs/index-notes.md'}. Expect an order; fails on today; {MEASURED}"
    lines = section(files, INDEX)
    assert lines.count(item) == 2
    assert not any("C1.1" in note for rows in blocks(files, INDEX).values() for _command, note in rows)
    sample.index["criteria"][0]["checks"][0].update(reads=["none"], method="Ask\nthe owner.")
    _spec, files = render_2(sample)
    assert "- C1.1 · runner · work: Ask the owner. Reads no file. Expect an order;" in "\n".join(section(files, INDEX))


def test_the_command_of_a_cited_claim_serves_a_check_without_one(sample):
    sample.task["claims"][0]["value"] = 12
    sample.task["criteria"][1]["checks"] = [{"expect": ["= {claim:K1}", "exit 0"], "fails_on": "13"}]
    files = render(sample)
    command, comment = after(files)["C2.1"]
    assert command == "grep -rlc ledger src" and "→ expect == 12, exit 0; fails on 13;" in comment


@pytest.mark.parametrize(("given", "printed", "number"), [
    (["= 4"], "== 4", 4), ([">= 2"], ">= 2", 2), (["<= 9"], "<= 9", 9), (["exit 0", "= 0"], "== 0, exit 0", 0), (["={fact:row_limit}"], "== 40", 40),
    (["exit 1"], "exit 1", None), (["empty"], "empty", None), (['has "a = 1"'], 'has "a = 1"', None), (["same as items"], "same as items", None)])
def test_the_gate_linter_reads_each_expected_value(sample, given, printed, number):
    sample.spec["facts"].append({"id": "row_limit", "kind": "value", "value": 40, "from": "assumption"})
    sample.files["S01-02"]["facts"] = []
    check_of(sample, 1).update(expect=given, fails_on="x")
    files = render(sample)
    _command, comment = after(files)["C2.1"]
    assert f"→ expect {printed}; fails on x" in comment
    read = _parse_expectation(comment)
    assert (read.value if read else None) == number
    assert lvg._INVARIANT_MARKER_RE.search(comment)


@pytest.mark.parametrize(("given", "printed"), [([">= 2"], "at least 2"), (["<= 2"], "at most 2"), (["empty"], "empty")])
def test_the_before_block_of_a_work_check_states_no_value_that_holds_today(sample, given, printed):
    check_of(sample, 1)["expect"] = given
    _spec, files = render_2(sample)
    comment = next(comment for _command, comment in blocks(files)["Before"] if "C2.1" in comment)
    assert f"expect a failure before the work, and {printed} after it" in comment
    assert _parse_expectation(comment) is None and not lvg._EMPTY_EXPECT_RE.search(comment)


def test_the_gate_linter_finds_each_command_of_a_rendered_file(sample):
    (sample.root / NOTES).write_text("# Notes\n", encoding="utf-8")
    _spec, files = render_2(sample, config=repos(LINT))
    plan = sample.root / PLAN
    for rel, text in files.items():
        (plan / rel).parent.mkdir(parents=True, exist_ok=True)
        (plan / rel).write_text(text, encoding="utf-8", newline="\n")
    commands = lvg.extract_file_commands(plan / PARSE, plan)
    for block, rows in blocks(files).items():
        assert [(row.command, row.annotation) for row in commands if row.block.lower() == block.lower()] == [
            (command.replace("{plugin_root}", SCRIPTS.parent.as_posix()), note) for command, note in rows] != []

    def findings():
        done = subprocess.run([sys.executable, "-B", str(SCRIPTS / "lint_verification_gates.py"), str(plan), "--checks", "1,7,66"],
                              capture_output=True, text=True, encoding="utf-8", cwd=sample.root, check=False)
        return done.stdout + done.stderr

    assert "No findings" in findings()
    # A value of the Before block that does not hold today is an error of the linter, so the linter did run the command.
    (plan / PARSE).write_text(files[PARSE].replace("expect a failure before the work, and 1 after it", "expect == 1"), encoding="utf-8", newline="\n")
    assert "Check 66 ERROR" in findings()


def test_a_command_of_several_lines_stays_whole(sample):
    command = "python - <<'END'\nprint(1)\n\n```\nEND"
    check_of(sample)["command"] = command
    _spec, files = render_2(sample)
    lines = section(files)
    at = lines.index("python - <<'END'")
    assert "\n".join(lines[at:at + 5]) == command
    assert "````" in lines  # the fence is longer than the one in the command


def test_the_section_tells_the_folder_and_the_shell_of_the_task(sample):
    _spec, files = render_2(sample)
    assert line_of(files[PARSE], "**Working directory:**") == "**Working directory:** `.` (the project root). **Shell:** `bash`"
    sample.task.update(folder="docs", shell="pwsh")
    sample.task["takes"] = [{"kind": "scratch", "name": "build/tmp"}]
    _spec, files = render_2(sample, config=repos(LINT))
    assert line_of(files[PARSE], "**Working directory:**") == "**Working directory:** `docs`. **Shell:** `pwsh`"
    # What the build adds runs from the project root in bash, and a check of the task runs where the task does.
    for name in ("lint 1", "scratch 1"):
        assert "; folder: .; shell: bash" in after(files)[name][1]
    assert "folder:" not in after(files)["C2.1"][1]


def test_the_rule_on_the_verdict_of_a_gate_stays_with_the_runner(sample):
    _spec, files = render_2(sample)
    text = "\n".join(section(files))
    assert text.count("Every After gate reports its Actual") == 1 and "NEEDS-COMMAND" not in text and "Paste-ready" not in text


@pytest.mark.parametrize("command", ["{fact:gone}", "echo {name}"])
def test_a_command_with_an_unknown_name_is_refused_with_its_place(sample, command):
    check_of(sample, 1)["command"] = command
    with pytest.raises(ValueError, match=r"QZX-S01-01-01, check C2\.1, `command`: "):
        render_2(sample)


def test_a_check_with_no_command_and_no_method_is_refused(sample):
    del check_of(sample, 1)["command"]
    with pytest.raises(ValueError, match=r"QZX-S01-01-01, check C2\.1: .*`command` or `method`"):
        render_2(sample)


# ---- scratch folders and runs

@pytest.mark.parametrize(("name", "printed"), [("build/tmp", 'test -e "build/tmp"'), ("build\\tmp\\", 'test -e "build/tmp/"'), ("~\\rows", 'test -e "$HOME/rows"'),
                                              ("build/tmp-*", 'compgen -G "build/tmp-*"'), ("~/rows-?", 'compgen -G "$HOME/rows-?"'),
                                              ("a[1]", 'test -e "a[1]" || compgen -G "a[1]"'),
                                              ("Outputs/tmp", 'test -e "{run:plan_root}/Sprint-01-LedgerCore/Session-01-ReadPath/Outputs/tmp"'), ("~/scratch/rows", 'test -e "$HOME/scratch/rows"'), ("my rows/x", 'test -e "my rows/x"')])
def test_a_scratch_folder_must_be_gone_after_the_work(sample, name, printed):
    sample.task["takes"] = [{"kind": "temp name", "name": "other", "freed_in": 1}, {"kind": "scratch", "name": name}]
    _spec, files = render_2(sample)
    command, comment = after(files)["scratch 1"]
    assert command == printed and "→ expect exit 1; " in comment
    assert "scratch 1" not in str(blocks(files)["Before"]) and "scratch 2" not in after(files)


def test_a_run_with_a_typed_expect_stands_in_the_after_block_only(sample):
    sample.task["steps"][0]["runs"] = [{"command": "python tools/load.py"}, {"command": "wc -l < docs/orchard-guide.md", "expect": [">= 3"], "folder": "docs"}]
    _spec, files = render_2(sample)
    command, comment = after(files)["step 1 run 2"]
    assert command == "wc -l < docs/orchard-guide.md"
    assert comment == "# step 1 run 2 · runner · run → expect >= 3; folder: docs"
    assert "step 1" not in str(blocks(files)["Before"]) and "tools/load.py" not in "\n".join(section(files))


def test_a_run_with_an_effect_is_read_from_its_record(sample):
    sample.task["steps"][0]["runs"] = [{"command": "python tools/press.py", "expect": ["exit 0"]}]
    sample.task["effects"] = [{"step": 1, "kind": "live", "target": "the press", "approval": "G1", "cost_expected": "1 USD", "cost_per_launch": "1 USD", "cost_total": "1 USD"}]
    _spec, files = render_2(sample)
    lines = section(files)
    assert "- step 1 · runner · run: Read the record of `python tools/press.py`, and do not run it again, because the step has an effect. Expect exit 0" in lines
    assert "python tools/press.py" not in lines


# ---- a Meta plan and version 1

def test_a_command_of_a_meta_plan_searches_the_id_that_the_plan_files_hold(sample):
    check_of(sample, 1)["command"] = "grep -c 'QZX-S01-01-02' planwise/Plans/QZX-S01-02-Recovery.md"
    make_meta(sample)
    sample.task = sample.files["S01-01"]["tasks"][0]
    files = render(sample)
    rel = next(name for name in files if name.endswith("ParseRows.md"))
    assert after(files, rel)["C2.1"][0] == "grep -c 'QZX-S01-01-02' planwise/Plans/QZX-META-S01-02-Recovery.md"


def test_a_plan_of_version_1_and_a_task_without_criteria_keep_the_markers(sample, tmp_path):
    files, _rec = sp.render_all(make_spec(), TEMPLATES, project_root=tmp_path, config=repos(LINT))
    task = next(text for name, text in files.items() if name.endswith("-01-01-Sonnet-LoadRows.md") or re.search(r"-S01-01-01-", name))
    assert "{cmd_before_1}" in task or "cmd_before_1" in task
    del sample.task["criteria"]
    _spec, files = render_2(sample, config=repos(LINT))
    assert "cmd_before_1" in files[PARSE]


# ---- the gates of the config

def test_a_test_check_with_an_exemption_leaves_the_lint_gate_alone(sample):
    check_of(sample)["exempt"] = "one old failure"
    test_gate = {"kind": "test", "paths": ["src/**"], "command": "python -m pytest -q"}
    _spec, files = render_2(sample, config=repos(LINT, test_gate))
    found = after(files)
    assert found["lint 1"] == (f"ruff check -q --statistics {CODE}", "# lint 1 · runner · invariant: → expect exit 0; fails on import os,sys; tool: ruff --version")
    assert "test 1" not in found  # the check runs the same program over the file
    assert "lint 1" not in str(blocks(files)["Before"])  # the task creates the file
    check_of(sample).pop("exempt")
    _spec, files = render_2(sample, config=repos(LINT, test_gate))
    assert after(files)["test 1"][0] == "python -m pytest -q"


def test_an_exemption_for_another_file_keeps_the_gate(sample):
    check_of(sample).update(command="ruff check docs/tool.py", exempt="old", proves=["docs/tool.py"])
    _spec, files = render_2(sample, config=repos(LINT))
    assert after(files)["lint 1"][0].endswith(CODE)


def test_no_repos_entry_takes_the_two_build_commands(sample):
    _spec, files = render_2(sample, config={"repos": [], "build_commands": {"lint": "npm run lint", "test": "npm test"}})
    found = after(files)
    assert (found["lint 1"][0], found["test 1"][0]) == ("npm run lint", "npm test")
    assert "not applicable" not in "\n".join(section(files))
    # Lint and test are settled apart.
    _spec, files = render_2(sample, config={**repos(LINT), "build_commands": {"lint": "npm run lint", "test": "npm test"}})
    found = after(files)
    assert found["lint 1"][0].startswith("ruff") and found["test 1"][0] == "npm test" and "lint 2" not in found


@pytest.mark.parametrize("config", [None, {}, {"repos": None, "build_commands": None}, {"repos": ["x", {"path": 3}], "build_commands": {"lint": " ", "test": 4}},
                                    repos({**LINT, "paths": ["**/*.ts"]}), repos(LINT, path="vendor")])
def test_a_code_file_without_a_gate_says_why(sample, config):
    _spec, files = render_2(sample, config=config)
    lines = section(files)
    assert lines.count(f"Lint gate: not applicable, because no lint gate of repos and no build_commands.lint matches {CODE}") == 1
    assert lines.count(f"Test gate: not applicable, because no test gate of repos and no build_commands.test matches {CODE}") == 1
    assert NOTES not in "\n".join(line for line in lines if "gate:" in line)
    assert "not applicable" not in "\n".join(section(files, INDEX))


def test_a_folder_is_matched_by_its_endings(sample):
    task = sample.spec["sprints"][0]["sessions"][0]["tasks"][0]
    task["outputs"][0].update(path="src/rows/", endings=[".py", ".sh", ".md"])
    sample.task["outputs"][0]["path"] = "src/rows/"
    sample.task["changes"][0]["home"] = ["src/rows/"]
    _spec, files = render_2(sample, config=repos(LINT))
    assert after(files)["lint 1"][0] == "ruff check -q --statistics src/rows/"
    text = "\n".join(line for line in section(files) if "matches" in line)
    assert "build_commands.lint matches src/rows/*.sh" in text and "src/rows/*.py" not in text.replace("test matches src/rows/*.py", "") and "*.md" not in text


def test_a_conditional_output_and_each_split_part_have_their_gate_and_a_deleted_file_has_none(sample):
    task = sample.spec["sprints"][0]["sessions"][0]["tasks"][0]
    task["outputs"][0].update(when="the guide names a second form")
    task["outputs"].append({"path": "src/old.py", "action": "delete"})
    sample.task["outputs"].append({"path": "src/old.py"})
    _write(sample.root, "src/old.py")
    _spec, files = render_2(sample, config=repos(LINT))
    assert "; when: the guide names a second form" in after(files)["lint 1"][1]
    assert "src/old.py" not in "\n".join(section(files))


def test_a_command_that_a_check_holds_stands_once(sample):
    check_of(sample)["command"] = f"ruff check  -q --statistics {CODE}"
    _spec, files = render_2(sample, config=repos(LINT, {**LINT, "command": "ruff format --check {path}"}))
    commands = [" ".join(command.split()) for command, _comment in blocks(files)["After"]]
    assert commands.count(f"ruff check -q --statistics {CODE}") == 1
    assert after(files)["lint 1"][0] == f"ruff format --check {CODE}"
    check_of(sample)["folder"] = "docs"  # the same words in another folder are another command
    _spec, files = render_2(sample, config=repos(LINT))
    assert "lint 1" in after(files)


def test_the_longest_path_of_repos_gives_the_gates_and_its_globs_start_there(sample):
    near = {"path": "src", "gates": [{"kind": "lint", "paths": ["orchard/*.py"], "command": "near {path}"}]}
    _spec, files = render_2(sample, config={"repos": [{"path": ".", "gates": [LINT]}, near]})
    assert after(files)["lint 1"][0] == f"near {CODE}" and "lint 2" not in after(files)


def test_a_gate_with_an_unknown_name_is_refused_with_its_place(sample):
    with pytest.raises(ValueError, match=r"config\.repos\[0\]\.gates\[1\]\.command: .*fact:gone"):
        render_2(sample, config=repos({"kind": "other"}, {**LINT, "command": "x {fact:gone} {path}"}))


# ---- an older form of a gate

OWN = {"kind": "other", "command": "python tools/names.py --strict --most 3 '{fact:own_ids}' {path}"}


@pytest.mark.parametrize("command", ["python tools/names.py src/orchard", "python -B tools/names.py --strict --most 5 src/orchard",
                                     "python tools/names.py --strict --most 3 --old src/orchard", "python tools/names.py --strict --most=5 src/orchard"])
def test_an_older_form_of_the_script_of_a_gate_is_refused_with_the_gate(sample, command):
    _write(sample.root, "tools/names.py")
    gate = {"kind": "lint", "command": "python tools/names.py --strict --most 3 {path}"}
    check_of(sample)["command"] = command
    with pytest.raises(ValueError, match=r"QZX-S01-01-01, check C1\.1, `command`: .*tools/names\.py --strict --most 3 \{path\}"):
        render_2(sample, config=repos(gate))
    _spec, files = render_2(sample, config=repos({**gate, "kind": "test"}))  # a test gate is not compared
    assert after(files)["C1.1"][0] == command


@pytest.mark.parametrize(("gate", "command"), [
    ("python tools/names.py --strict {path}", "python tools/names.py --strict docs/a.md docs/b.md"),
    ("python tools/names.py --strict src", "python tools/names.py --strict src/orchard/parse.py"),
    ("python tools/names.py --most 3 {path}", "python tools/names.py --most=3 src"), ("python tools/names.py --most=3 {path}", "python tools/names.py --most 3 src"),
    ("python tools/names.py lint --strict {path}", "python tools/names.py build --out x"),
    ("ruff check -q {path}", "ruff check src"),
    (".venv/bin/ruff check -q {path}", ".venv/bin/ruff check src"),
])
def test_another_program_another_path_and_another_job_are_not_compared(sample, gate, command):
    _write(sample.root, "tools/names.py", "src/x.py")
    check_of(sample)["command"] = command
    _spec, files = render_2(sample, config=repos({"kind": "lint", "command": gate}))
    assert after(files)["C1.1"][0] == command


@pytest.mark.parametrize("command", ["grep -rnE 'QZX-S[0-9]+' src", "git diff HEAD | grep -E 'TODO|QZX'", "grep -rnE '[A-Z]{3}-S[0-9]' ."])
def test_an_older_search_for_private_names_is_refused_with_the_gate(sample, command):
    check_of(sample).update(command=command, expect=["empty"])
    with pytest.raises(ValueError, match=r"check C1\.1, `command`: .*\{fact:own_ids\}.*tools/names\.py"):
        render(sample, repos(OWN))
    files = render(sample, repos(LINT))  # no gate cites the fact
    assert after(files)["C1.1"][0] == command


@pytest.mark.parametrize(("command", "expect"), [
    ("grep -c 'QZX-S01-01' docs/parse-notes.md", ["= 1"]), ("grep -rnE '[A-Z]' src", ["empty"]), ("grep -rn 'TODO' src", ["empty"]),
    ("grep -rnE '{fact:own_ids}' src", ["empty"]), ("grep -c 'QZX-S01' Outputs/report.md", ["= 0"])])
def test_a_search_for_another_thing_stays(sample, command, expect):
    check_of(sample).update(command=command, expect=expect)
    files = render(sample, repos(OWN))
    assert "C1.1" in after(files)


# ---- a later source of commands

def test_a_later_script_adds_its_commands_as_a_source(sample, monkeypatch):
    def callers(env, up):
        return [rc.check_row("callers 1", f"grep -rn parse_rows {up['task']['number']}", [">= 1"], kind="work", fails="today")]

    monkeypatch.setattr(rc, "CHECK_SOURCES", [*rc.CHECK_SOURCES, callers])
    _spec, files = render_2(sample)
    assert after(files)["callers 1"] == ("grep -rn parse_rows 1", f"# callers 1 · runner · work → expect >= 1; fails on today; {MEASURED}")
    assert after(files, REPORT)["callers 1"][0] == "grep -rn parse_rows 1"


# ---- the private names and the shipped files of a repository

LEAKS = 'python -B "{plugin_root}/scripts/check_identifier_leaks.py" --diff {base} '


def public(**more):
    return repos(public=True, **more)


def test_an_output_of_a_public_repository_is_searched_for_private_names(sample):
    command, comment = after(render(sample, public()))["private names 1"]
    assert command == f'{LEAKS}"{CODE}" "{NOTES}"'
    assert "→ expect exit 0;" in comment and "base: the base commit of the session" in comment
    assert "private names 1" not in {note[2:].split(" · ")[0] for _command, note in blocks(render(sample, public()))["Before"]}


@pytest.mark.parametrize("config", [None, repos(), repos(public=False), repos(public=True, path="../elsewhere")])
def test_no_other_repository_is_searched_for_private_names(sample, config):
    assert "check_identifier_leaks" not in "\n".join(section(render(sample, config)))


def test_a_conditional_output_and_the_parts_of_a_split_have_a_search_of_their_own(sample):
    code_file, notes = sample.spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"]
    code_file["when"], notes["split"] = "the reader is missing", ["parse-a.md", "parse-b.md"]
    rows = after(render(sample, public()))
    assert [rows[f"private names {n}"][0].removeprefix(LEAKS) for n in (1, 2, 3)] == [f'"{NOTES}"', f'"{CODE}"', '"docs/parse-a.md" "docs/parse-b.md"']
    assert "when: the reader is missing" in rows["private names 2"][1] and "when: the task splits the file" in rows["private names 3"][1]


def test_a_file_of_the_session_is_searched_below_the_plan(sample):
    command = after(render(sample, public()), REPORT)["private names 1"][0]
    assert command == f'{LEAKS}"{{run:plan_root}}/Sprint-01-LedgerCore/Session-02-WriteReport/Outputs/report.md"'


@pytest.mark.parametrize("value", ["true", "yes", 1, 0, None, [], {}])
def test_a_public_value_that_is_neither_true_nor_false_is_refused(sample, value):
    with pytest.raises(ValueError, match=r"config\.repos\[0\], `public`: .*true or false"):
        render(sample, repos(public=value))


@pytest.mark.parametrize("ships", [["src/orchard/*.toml"], ["src/**/*.md", "docs/*.txt"], ["src/**/x.py"]])
def test_a_created_file_in_the_shipped_folder_that_no_glob_holds_is_refused(sample, ships):
    with pytest.raises(ValueError, match=rf"QZX-S01-01-01, `outputs`: .*{re.escape(CODE)}.*`ships`"):
        render(sample, repos(ships=ships))


@pytest.mark.parametrize("ships", [["src/orchard/*.py"], ["src/**"], ["lib/**/*.toml"], ["src/orchard/parse.py"], ["src/orchard/*.toml", "src/**/*.py"], [], 7, [""], ["src/orchard/parse"],
                                   ["*.md", "LICENSE*"], ["./*.md"], ["**/*.toml"], ["src/*.toml"]])
def test_a_created_file_that_a_glob_holds_or_outside_the_folder_passes(sample, ships):
    assert section(render(sample, repos(ships=ships)))


def test_an_edited_file_in_the_shipped_folder_passes(sample):
    assert section(render(sample, repos(ships=["docs/*.txt", "docs/parse-*"])), INDEX)


def test_a_created_folder_is_tested_with_its_endings(sample):
    planned = sample.spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"][0]
    planned.update(path="src/orchard/tools/", endings=[".py", "none"])
    sample.task["outputs"][0]["path"] = planned["path"]
    with pytest.raises(ValueError, match=r"src/orchard/tools/\*.*`ships`"):
        render(sample, repos(ships=["src/**/*.py"]))
    planned["endings"] = [".py"]
    assert section(render(sample, repos(ships=["src/**/*.py"])))


def test_the_sweep_of_the_repository_is_the_last_command(sample):
    rows = after(render(sample, repos(sweep="python tools/sweep.py", public=True)))
    assert list(rows)[-1] == "sweep 1" and rows["sweep 1"][0] == "python tools/sweep.py"
    assert "the number of files that it saw" in rows["sweep 1"][1]


@pytest.mark.parametrize("sweep", ["", "  ", None, 7, ["x"]])
def test_an_empty_sweep_adds_no_command(sample, sweep):
    assert "sweep 1" not in after(render(sample, repos(sweep=sweep)))


def test_a_sweep_that_the_task_already_runs_stands_once(sample):
    check_of(sample)["command"] = "python tools/sweep.py"
    assert "sweep 1" not in after(render(sample, repos(sweep="python  tools/sweep.py")))


def test_the_gate_linter_accepts_the_search_and_the_sweep(sample, tmp_path):
    out = tmp_path / "built"
    sp.write_tree(render(sample, public(sweep="python tools/sweep.py", ships=["src/**/*.py", "docs/**"])), out)
    done = subprocess.run([sys.executable, "-B", str(SCRIPTS / "lint_verification_gates.py"), str(out)], capture_output=True, text=True, encoding="utf-8", check=False)
    found = [(head, line) for head, line in zip(done.stdout.splitlines(), done.stdout.splitlines()[1:]) if head.startswith(("[ERROR]", "[WARNING]"))]
    assert found, done.stderr
    # The spawn prompt gives the base commit, and the runner measures each value before the work, so the linter warns of both open values.
    assert {head.split(":")[0] for head, line in found if re.search(r"private names|sweep|identifier_leaks", line)} == {"[WARNING] Check 2", "[WARNING] Check 50"}


# ---- a command runs as printed

SESSION_2 = "{run:plan_root}/Sprint-01-LedgerCore/Session-02-WriteReport"


def report_here(sample, text="## Rows\n"):
    file = sample.root / PLAN / "Sprint-01-LedgerCore/Session-02-WriteReport/Outputs/report.md"
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(text, encoding="utf-8", newline="\n")


def test_a_command_names_a_file_of_the_session_from_the_project_root(sample):
    sample.report["steps"][0]["runs"] = [{"command": "wc -l < Outputs/report.md", "expect": ["= 1"]}]
    files = render(sample)
    rows = after(files, REPORT)
    assert rows["C1.1"][0] == f"grep -c '^## Rows' \"{SESSION_2}/Outputs/report.md\""
    assert rows["step 1"][0] == f'wc -l < "{SESSION_2}/Outputs/report.md"'
    report_here(sample)
    assert ran(sample, rows["C1.1"][0]) == (0, "1\n") and ran(sample, rows["step 1"][0])[1].strip() == "1"


@pytest.mark.parametrize(("typed", "printed"), [
    ("cat 'Outputs/a b.md'", "cat '{0}/Outputs/a b.md'"), ('cat "Outputs/a b.md"', 'cat "{0}/Outputs/a b.md"'), ("ls Outputs", 'ls "{0}/Outputs"'),
    ("ls Outputs/*.md", 'ls "{0}/"Outputs/*.md'), ("sort --output=Outputs/a.md docs/b.md", 'sort --output="{0}/Outputs/a.md" docs/b.md'),
    ("bash -c 'cat Outputs/a.md'", "bash -c 'cat {0}/Outputs/a.md'"), ("grep -c 'Outputs/a.md' docs/b.md", "grep -c 'Outputs/a.md' docs/b.md"),
    ("grep -c Outputs/ Outputs/a.md", 'grep -c Outputs/ "{0}/Outputs/a.md"'), ("cat src/Outputs/a.md", "cat src/Outputs/a.md"),
    ("cd docs && cat Outputs/a.md", "cd docs && cat Outputs/a.md"), ("cat MyOutputs/a.md Outputs.md", "cat MyOutputs/a.md Outputs.md"),
    ("grep -c '^## Rows' ./Outputs/a.md", "grep -c '^## Rows' \"{0}/Outputs/a.md\""), ("cat .\\Outputs/a.md", 'cat "{0}/Outputs/a.md"'), ("cat './Outputs/a b.md'", "cat '{0}/Outputs/a b.md'"),
    ("ls ./Outputs", 'ls "{0}/Outputs"'), ("sort --output=./Outputs/a.md docs/b.md", 'sort --output="{0}/Outputs/a.md" docs/b.md'), ("ls ./Outputs/*.md", 'ls "{0}/"Outputs/*.md'),
    ("cat ../Outputs/a.md x./Outputs/a.md", "cat ../Outputs/a.md x./Outputs/a.md"), ("grep -c './Outputs/a.md' docs/b.md", "grep -c './Outputs/a.md' docs/b.md"),
    ("cd docs && cat ./Outputs/a.md", "cd docs && cat ./Outputs/a.md")])
def test_only_a_path_of_the_session_is_spelled_from_the_plan(sample, typed, printed):
    sample.report["criteria"][0]["checks"][0]["command"] = typed
    assert after(render(sample), REPORT)["C1.1"][0] == printed.replace("{0}", SESSION_2)
    sample.report["criteria"][0]["checks"][0]["folder"] = "docs"
    assert after(render(sample), REPORT)["C1.1"][0] == typed


def test_a_command_with_a_dot_in_front_of_the_session_folder_runs_as_printed(sample):
    sample.report["criteria"][0]["checks"][0]["command"] = "grep -c '^## Rows' ./Outputs/report.md"
    command = after(render(sample), REPORT)["C1.1"][0]
    report_here(sample)
    assert ran(sample, command) == (0, "1\n")


def test_the_gates_and_the_sweep_of_the_config_name_the_session_from_the_project_root(sample):
    config = {"repos": [{"path": ".", "sweep": "test -d Outputs", "gates": [{"kind": "lint", "command": "check --log ./Outputs/lint.txt {path}"}]}]}
    commands = [command for command, _note in after(render(sample, config)).values()]
    front = "{run:plan_root}/Sprint-01-LedgerCore/Session-01-ReadPath/Outputs"
    assert f'test -d "{front}"' in commands and f'check --log "{front}/lint.txt" src/orchard/parse.py' in commands


def test_a_folder_of_the_session_starts_at_the_plan(sample):
    sample.report["criteria"][0]["checks"][0].update(folder="Outputs", command="cat report.md")
    assert f"; folder: {SESSION_2}/Outputs; " in after(render(sample), REPORT)["C1.1"][1]


def test_a_gate_names_a_code_file_of_the_session_from_the_project_root(sample):
    task = sample.spec["sprints"][0]["sessions"][1]["tasks"][0]
    task["outputs"][0]["path"] = sample.report["outputs"][0]["path"] = "Outputs/probe.py"
    path = f"{SESSION_2}/Outputs/probe.py"
    assert after(render(sample, repos(LINT)), REPORT)["lint 1"][0] == f'ruff check -q --statistics "{path}"'
    sample.report["criteria"][0]["checks"][0]["command"] = "ruff check -q --statistics Outputs/probe.py"
    assert "lint 1" not in after(render(sample, repos(LINT)), REPORT)  # the check runs the gate


@pytest.mark.parametrize(("path", "word"), [
    ("src/my dir/a.py", '"src/my dir/a.py"'), ("src/(shop)/[id]/my page.py", '"src/(shop)/[id]/my page.py"'), ("src/routes/$id.py", "'src/routes/$id.py'"),
    ("src\\orchard\\rows.py", "src/orchard/rows.py")])
def test_a_path_is_one_word_of_the_shell(sample, path, word):
    planned(sample)[0]["path"] = sample.task["outputs"][0]["path"] = path
    sample.task["changes"][0]["home"] = [path]
    gates = [{"kind": "lint", "command": "cat {path}"}, {"kind": "lint", "command": 'head "{path}"'}, {"kind": "lint", "command": "bash -c 'cat {path}'"}]
    rows = after(render(sample, repos(*gates, public=True)))
    assert (rows["lint 1"][0], rows["lint 2"][0]) == (f"cat {word}", f"head {word}")
    assert f" {word if word[0] in 'xy' or not word[0].isalpha() else chr(34) + word + chr(34)}" in rows["private names 1"][0]
    file = sample.root / path.replace("\\", "/")
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text("a crate\n", encoding="utf-8", newline="\n")
    assert [ran(sample, rows[f"lint {n}"][0]) for n in (1, 2, 3)] == [(0, "a crate\n")] * 3


def test_a_path_with_a_dollar_reaches_the_search_for_private_names(sample):
    planned(sample)[0]["path"] = sample.task["outputs"][0]["path"] = "src/routes/$id.py"
    sample.task["changes"][0]["home"] = ["src/routes/$id.py"]
    _write(sample.root, "src/routes/$id.py", NOTES)
    _git(sample.root, "add", "docs/index-notes.md")
    _git(sample.root, "-c", "user.name=a", "-c", "user.email=a@example.org", "commit", "-qm", "Start")
    code, told = ran(sample, after(render(sample, public()))["private names 1"][0], base="HEAD")
    assert code == 0, told


@pytest.mark.parametrize("name", ["build/tmp-*", "build/tmp-1", "build\\tmp-1\\"])
def test_the_scratch_test_sees_a_folder_that_still_stands(sample, name):
    sample.task["takes"] = [{"kind": "scratch", "name": name}]
    command = after(render(sample))["scratch 1"][0]
    assert ran(sample, command)[0] == 1
    (sample.root / "build/tmp-1").mkdir(parents=True)
    assert ran(sample, command)[0] == 0


# ---- the condition and the Before block of a gate

WHOLE = {"kind": "test", "command": "python -m pytest -q"}


def test_a_gate_that_serves_an_output_without_a_condition_has_none(sample):
    planned(sample)[0]["when"] = "the guide names a second form"
    planned(sample).append({"path": "src/rows.py", "action": "create"})
    sample.task["outputs"].append({"path": "src/rows.py"})
    assert "when:" not in after(render(sample, repos(WHOLE)))["test 1"][1]
    planned(sample)[2]["when"] = "the reader is missing"
    rows = after(render(sample, repos(WHOLE, LINT)))
    assert "; when: the guide names a second form or the reader is missing" in rows["test 1"][1]
    assert rows["lint 2"][1].endswith("; when: the reader is missing; tool: ruff --version")


def test_the_gate_of_a_split_part_holds_only_when_the_task_splits(sample):
    planned(sample)[0]["split"] = ["parse_a.py", "parse_b.py"]
    rows = after(render(sample, repos(LINT, WHOLE)))
    assert "when:" not in rows["lint 1"][1] + rows["test 1"][1]
    assert [rows[f"lint {n}"][0].rpartition(" ")[2] for n in (2, 3)] == ["src/orchard/parse_a.py", "src/orchard/parse_b.py"]
    assert all("; when: the task splits the file" in rows[f"lint {n}"][1] for n in (2, 3))
    planned(sample)[0]["when"] = "the reader is missing"
    assert "; when: the reader is missing and the task splits the file" in after(render(sample, repos(LINT)))["lint 2"][1]


def test_the_before_block_leaves_out_a_gate_on_a_file_that_does_not_exist_yet(sample):
    index = "src/orchard/index.py"
    planned(sample).append({"path": index, "action": "edit", "split": ["index_a.py", "index_b.py"]})
    sample.task["outputs"].append({"path": index})
    files = render(sample, repos(LINT, WHOLE))
    early = [command for command, comment in blocks(files)["Before"] if "lint" in comment or "test 1" in comment]
    assert early == [f"ruff check -q --statistics {index}", "python -m pytest -q"]
    rows = after(files)
    assert "before:" not in rows["lint 1"][1] and MEASURED in rows["lint 2"][1] and len([name for name in rows if name.startswith("lint")]) == 4


def test_one_command_of_the_config_stands_once(sample):
    planned(sample)[0]["when"] = "the reader is missing"
    config = {"build_commands": {"lint": "npm run check", "test": "npm  run check"}, **repos(sweep="npm run check")}
    rows = after(render(sample, config))
    assert [name for name, (command, _comment) in rows.items() if command.split() == ["npm", "run", "check"]] == ["lint 1"]
    assert "when:" not in rows["lint 1"][1]  # the sweep runs whatever the task writes


# ---- the second repository

def test_the_search_names_the_repository_of_its_base(sample):
    for name in ("vendor/press", "vendor/loose"):
        _write(sample.root, f"{name}/docs/rows.md")
        _git(sample.root / name, "init", "-q")
        _git(sample.root / name, "add", ".")
        _git(sample.root / name, "-c", "user.name=a", "-c", "user.email=a@example.org", "commit", "-qm", "Start")
        planned(sample).append({"path": f"{name}/docs/rows.md", "action": "edit"})
        sample.task["outputs"].append({"path": f"{name}/docs/rows.md"})
    config = {"repos": [{"path": ".", "public": True}, {"path": "vendor/press", "public": True}]}
    rows = {name: row for name, row in after(render(sample, config)).items() if name.startswith("private")}
    found = {re.search(r"base: the base commit of (\S+?)(?: session)?;?$", comment.split("; folder")[0])[1]: command for command, comment in rows.values()}
    assert set(found) == {"the", "vendor/press", "vendor/loose"}
    for name in ("vendor/press", "vendor/loose"):
        head = subprocess.run(["git", "-C", str(sample.root / name), "rev-parse", "HEAD"], capture_output=True, text=True, env=git_env(), check=True).stdout.strip()
        assert ran(sample, found[name], base=head)[0] == 0
    check_of(sample).update(command="git -C vendor/press diff --exit-code {base} -- docs")
    assert "; base: the base commit of vendor/press; " in after(render(sample))["C1.1"][1]


# ---- what the gate linter reads

@pytest.mark.parametrize(("expect", "more"), [
    (["empty"], {"fails_on": "a module with >= 1 open mark"}), (["exit 1"], {"fails_on": "a table with >= 4 columns"}), (["empty"], {"fails_on": "x", "exempt": "expect 3 old ones"}),
    (["empty"], {"fails_on": "x", "record_rule": "The count MUST be 2"}), (["exit 0"], {"fails_on": "x", "tool": "grep >= 3"})])
def test_the_linter_reads_no_value_behind_the_expected_one(sample, expect, more):
    check_of(sample, 1).update(expect=expect, **more)
    comment = after(render(sample))["C2.1"][1]
    assert _parse_expectation(comment) is not None  # the trap is there
    assert lvg._parse_expectation(comment) is None
    assert lvg._is_absence_gate(comment) == (expect == ["empty"])


@pytest.mark.parametrize(("comment", "value"), [
    ("# expect 0; fails on >= 1 mark", 0), ("# pre-edit: 4 rows; when: the file stands; expect >= 5", 5), ("# the reader; MUST be 3", 3), ("# fails on today; expect: 2", 2),
    ("# >= 2; exempt: none", 2), ("# expect the rows; at least >= 2", 2), ("# expect no row, so that whatever fails on it shows; >= 7", 7)])
def test_a_comment_of_an_author_reads_as_before(comment, value):
    assert lvg._parse_expectation(comment).value == value


def test_a_right_gate_with_a_number_in_its_bad_input_draws_no_error(sample):
    index = sample.index
    index["criteria"][0]["checks"][0] = {"command": "grep -rn TODO src", "expect": ["empty"], "fails_on": "a module with >= 1 open mark"}
    for rel, text in render(sample).items():
        file = sample.root / PLAN / rel
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text, encoding="utf-8", newline="\n")
    assert "a module with >= 1 open mark" in (sample.root / PLAN / INDEX).read_text(encoding="utf-8")
    done = subprocess.run([sys.executable, "-B", str(SCRIPTS / "lint_verification_gates.py"), str(sample.root / PLAN), "--checks", "66"],
                          capture_output=True, text=True, encoding="utf-8", cwd=sample.root, check=False)
    assert "Check 66" not in done.stdout and "No findings" in done.stdout + done.stderr
