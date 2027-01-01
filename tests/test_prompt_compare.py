"""Tests for scripts/prompt_compare.py: a finished prompt against the fields of its task, and the lines of the script in the blind check."""

import io
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent / "plugins" / "planwise"
sys.path.insert(0, str(ROOT / "scripts"))

import dispatch_preflight
import spawn_clauses
from test_render_rows import INDEX, ORCHESTRATION, make_meta
from test_spawn_clauses import (  # noqa: F401  -- pytest takes the fixtures `blind` and `found` from here
    LINTER,
    SECRET,
    approve,
    blind_fixture,
    found_fixture,
    program,
    runs,
)
from test_spawn_prompt import (  # noqa: F401  -- pytest takes the fixtures `built` and `run` from here
    FIRST,
    SECOND,
    SHA,
    Run,
    build,
    built_fixture,
    line_of,
    run_fixture,
)

FINDINGS = ("MISSING ", "CHANGED ", "PLACEHOLDER ", "EMPTY ")
THIRD_RULE = "3. Do NOT spawn sub-agents or create teams\n"


def check(run, text, *extra, task=None):
    """(the exit code, the findings, the whole output) of a prompt against the fields of its task."""
    path = run.root / "finished prompt.md"
    path.write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))
    run.capsys.readouterr()
    code = dispatch_preflight.main(["prompt", "--prompt", str(path), *(["--task", str(task or run.task)] if task is not False else []), *map(str, extra)])
    out, err = run.capsys.readouterr()
    assert err == ""
    return code, [line for line in out.splitlines() if line.startswith(FINDINGS)], out


def swap(text, old, new):
    assert text.count(old) == 1, (text.count(old), old)
    return text.replace(old, new)


def clean(run, text, added=0, **more):
    code, findings, out = check(run, text, **more)
    assert (code, findings) == (0, []), out
    assert f"added lines={added}\n" in out


def one(run, text, *extra, **more):
    """The only finding."""
    code, findings, out = check(run, text, *extra, **more)
    assert code == 1 and len(findings) == 1, out
    return findings[0]


def two_stops(run):
    run.edit(lambda data: data["session"]["tasks"][0]["steps"].append({"number": 3, "text": "Report."}))
    run.set(stops=[{"after_step": 1, "leaves": "The parser"}, {"after_step": 2, "leaves": "The report draft"}])


# ---------------------------------------------------------------- a prompt that stands

def test_the_prompt_of_the_script_passes_with_and_without_the_task(run):
    text = run.prompt()
    clean(run, text)
    assert check(run, text, task=False)[0] == 0


def test_the_prompt_of_two_tasks_that_start_together_passes(run):
    clean(run, run.prompt(with_ids=SECOND))


def test_the_prompt_of_each_planned_dispatch_passes(run):
    two_stops(run)
    for words in ((), ("--dispatch", 1), ("--dispatch", 2), ("--dispatch", 3)):
        clean(run, run.prompt(*words))
    text = run.prompt("--dispatch", 2)
    assert check(run, swap(text, "Dispatch:         2", "Dispatch:         3"))[0] == 1
    assert check(run, swap(text, "Dispatch:         2\n", ""))[0] == 1


def test_the_prompt_of_a_meta_plan_passes(tmp_path, capsys, monkeypatch):
    run = Run(build(tmp_path, make_meta).root, capsys, monkeypatch, "Meta-QZX")
    run.base(SHA)
    clean(run, run.prompt())
    clean(run, run.prompt(with_ids=SECOND))


def test_line_ends_blanks_and_a_byte_order_mark_are_no_change(run):
    text = run.prompt()
    clean(run, text.replace("\n", "\r\n"))
    clean(run, "\n\n" + text.replace("\n", "  \n") + "\n  \n\n")
    clean(run, b"\xef\xbb\xbf" + text.encode("utf-8"))


def test_a_prompt_from_stdin(run, monkeypatch):
    for text, code in ((run.prompt(), 0), (swap(run.prompt(), THIRD_RULE, ""), 1)):
        monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(text.replace("\n", "\r\n").encode("utf-8")), encoding="utf-8"))
        run.capsys.readouterr()
        assert dispatch_preflight.main(["prompt", "--prompt", "-", "--task", str(run.task)]) == code


def test_a_prompt_whose_paths_have_another_spelling_of_the_same_place(run, monkeypatch):
    monkeypatch.chdir(run.root)
    clean(run, run.prompt(), task=run.task.relative_to(run.root))


def test_the_recipe_of_a_blind_task_leaves_out_the_check_of_the_orchestrator(blind):
    blind.step(runs=[{"command": "ls src", "minutes": 8}])
    blind.run.edit(lambda data: data["session"]["tasks"][1]["criteria"][0].update(checks=[{"command": "ls docs", "expect": ["exit 0"], "minutes": 20, "owner": "orchestrator"}]))
    blind.add("- **Runs:** `ls src`")
    prompt = blind.prompt()
    line = line_of(prompt, "Commands above five minutes")
    assert "about 8 minutes" in line and "20 minutes" not in line and refused(blind, prompt) == []


# ---------------------------------------------------------------- a clause

def test_a_missing_constraint_is_named(run):
    text = run.prompt()
    assert one(run, swap(text, THIRD_RULE, "")).startswith("MISSING 3. Do NOT spawn sub-agents")
    start, end = text.index("8. Run every test suite"), text.index("9. Install nothing")
    assert one(run, text[:start] + text[end:]).startswith("MISSING 8. Run every test suite")


def test_a_clause_that_lost_one_of_its_lines_is_changed(run):
    line = "   runners read the same live maximum, so a self-assigned number collides\n"
    assert one(run, swap(run.prompt(), line, "")).startswith("CHANGED 7. Deferral")


@pytest.mark.parametrize(("old", "new", "name"), [
    ("3. Do NOT spawn sub-agents", "3. You may spawn sub-agents", "3. Do NOT spawn"),
    ("belong to the orchestrator", "belong to you", "5. Never run a git verb"),
    ("Plugin root:      ", "Plugin root:      /srv", "Plugin root:"),
    ("## SCOPE BOUNDARY", "## SCOPE", "## SCOPE BOUNDARY"),
])
def test_a_changed_clause_shows_both_texts(run, old, new, name):
    text = run.prompt()
    finding = one(run, swap(text, old, new))
    assert finding.startswith(f"CHANGED {name}") and new.split()[-1] in finding


def test_a_change_far_inside_a_long_line_stands_in_the_finding(run):
    finding = one(run, swap(run.prompt(), "In parallel mode never touch Recovery.", "In parallel mode also write Recovery."))
    assert finding.startswith("CHANGED 1. Modify ONLY") and "also write Recovery" in finding and len(finding) < 500


def test_a_line_between_two_clauses_is_a_changed_clause(run):
    finding = one(run, swap(run.prompt(), THIRD_RULE, f"{THIRD_RULE}You may also edit the README.\n"))
    assert finding.startswith("CHANGED 3. Do NOT spawn") and "You may also edit the README." in finding


def test_a_line_in_front_of_the_first_clause_is_a_change(run):
    assert "Work fast." in one(run, f"Work fast.\n{run.prompt()}")


def test_a_clause_that_stands_twice_or_in_another_place(run):
    text = run.prompt()
    assert one(run, swap(text, THIRD_RULE, THIRD_RULE * 2)).startswith("CHANGED ")
    code, findings, _out = check(run, swap(swap(text, THIRD_RULE, ""), "## SCOPE BOUNDARY\n", f"{THIRD_RULE}\n## SCOPE BOUNDARY\n"))
    assert code == 1 and any(line.startswith("MISSING 3.") for line in findings)


def test_lines_behind_the_last_clause_are_counted_and_allowed(run):
    text = run.prompt()
    clean(run, f"{text}\nFindings to fix: F1 at `src/orchard/parse.py:3`\n\nGates to re-run: `ls src` -> 1 file\n", added=2)
    clean(run, f"{text}\n{text[text.index('Return after writing every file'):]}", added=2)
    clean(run, f"{text}\n{THIRD_RULE}", added=1)


def test_a_missing_constraint_that_stands_behind_the_last_clause_is_missing(run):
    assert one(run, f"{swap(run.prompt(), THIRD_RULE, '')}\n{THIRD_RULE}").startswith("MISSING 3.")


def test_a_changed_last_clause(run):
    findings = check(run, swap(run.prompt(), "Do NOT proceed to task\n", "Go on with task\n"))[1]
    assert findings and all(line.startswith("CHANGED Return after writing") for line in findings)


def test_an_empty_prompt_is_no_clean_one(run):
    for text in ("", "\n", "Do the task.\n"):
        assert check(run, text)[0] == 1


def older(text):
    """An Orchestration or a prompt as an older template wrote it, without its last constraint."""
    start = text.index("9. Install nothing")
    return text[:start] + text[text.index("## SCOPE BOUNDARY", start):]


def test_an_older_orchestration_does_not_excuse_a_missing_constraint(run):
    whole = run.prompt()
    path, text = run.plan / ORCHESTRATION, older(whole)
    path.write_text(older(path.read_text(encoding="utf-8")), encoding="utf-8")
    assert check(run, text, task=False)[1] == ["MISSING 9. Install nothing: never install, update or uninstall a package, a plugin or a tool unless an Execution Step of this task names that exact install"]
    assert one(run, text).startswith("MISSING 9. Install nothing")
    clean(run, whole)


def test_an_orchestration_without_any_constraint_gets_all_of_them(run):
    def cut(text):
        return text[:text.index("## HARD CONSTRAINTS")] + text[text.index("## SCOPE BOUNDARY"):]
    path, prompt = run.plan / ORCHESTRATION, cut(run.prompt())
    path.write_text(cut(path.read_text(encoding="utf-8")), encoding="utf-8")
    findings = check(run, prompt)[1]
    assert [line.split()[1] for line in findings if line.startswith("MISSING ")] == ["##", *(f"{number}." for number in range(1, 10))]


# ---------------------------------------------------------------- an open slot

def test_an_open_slot_is_named(run):
    text = run.prompt()
    findings = check(run, text.replace(line_of(text, "- **Decision branches:**"), "- **Decision branches:** {prompt:branches}"))[1]
    assert "PLACEHOLDER {prompt:branches}" in findings
    code, findings, _out = check(run, f"{text}\nFindings to fix: {{finding id}} at line 3\n{{prompt:recovery}}\n")
    assert code == 1 and set(findings) == {"PLACEHOLDER {finding id}", "PLACEHOLDER {prompt:recovery}"}


def test_a_slot_that_a_rule_of_the_plan_quotes_is_no_open_one(run):
    run.set(untouched=[{"path": "docs/orchard-guide.md", "why": "It stays"}])
    run.edit(lambda data: data["session"]["tasks"][0]["steps"][0].update(if_fails="Keep the token {prompt:base} in the notes"))
    text = run.prompt()
    assert "Keep the token {prompt:base}" in text
    clean(run, text)


# ---------------------------------------------------------------- the header

def test_a_prompt_without_the_ids_lacks_that_clause(run):
    text = run.prompt()
    assert one(run, swap(text, "Dispatched with:  none\n", "")).startswith("MISSING Dispatched with:")


def test_the_line_with_the_ids_stands_twice(run):
    finding = one(run, swap(run.prompt(), "Dispatched with:  none\n", f"Dispatched with:  none\nDispatched with:  {SECOND}\n"))
    assert finding.startswith("CHANGED Dispatched with:") and SECOND in finding


@pytest.mark.parametrize("ids", ["QZX-S01-01-09", FIRST, "", "next week"])
def test_an_id_that_is_no_other_task_of_the_session(run, ids):
    code, findings, _out = check(run, swap(run.prompt(), "Dispatched with:  none", f"Dispatched with:  {ids}"))
    assert code == 1 and findings and all(line.startswith("CHANGED Dispatched with:") for line in findings)


def test_one_wrong_id_beside_a_right_one_changes_one_clause(run):
    text = run.prompt(with_ids=SECOND)
    findings = check(run, swap(text, f"Dispatched with:  {SECOND}", f"Dispatched with:  {SECOND}, QZX-S01-01-09"))[1]
    assert findings and all(line.startswith("CHANGED Dispatched with:") for line in findings)


def test_the_wrong_ids_show_in_the_clauses_that_depend_on_them(run):
    findings = check(run, swap(run.prompt(), "Dispatched with:  none", f"Dispatched with:  {SECOND}"))[1]
    assert any("SEQUENTIAL DISPATCH" in line or "PARALLEL DISPATCH" in line for line in findings)


@pytest.mark.parametrize("number", ["two", "0", "9", "-1", "", "2.5", "\u00b2"])
def test_a_number_that_is_no_planned_dispatch(run, number):
    two_stops(run)
    code, findings, _out = check(run, swap(run.prompt("--dispatch", 2), "Dispatch:         2", f"Dispatch:         {number}"))
    assert code == 1 and any(line.startswith("CHANGED Dispatch:") for line in findings)


def test_a_prompt_of_another_task_gives_one_finding(run):
    finding = one(run, run.prompt(task=run.plan / INDEX))
    assert "Task file:" in finding and Path(INDEX).name in finding


def test_a_header_line_in_the_words_that_somebody_added_is_not_read(run):
    clean(run, f"{run.prompt()}\nDispatch: 7\nDispatched with: {SECOND}\n", added=2)


# ---------------------------------------------------------------- the files behind the prompt

def test_a_task_without_a_copy_gets_the_comparison_of_today(run):
    text = swap(run.prompt(), "belong to the orchestrator", "belong to you")
    broken = swap(text, THIRD_RULE, "")
    run.copy.unlink()
    for each in (text, broken):
        assert check(run, each) == check(run, each, task=False)
    assert check(run, text)[0] == 0 and check(run, broken)[1] == ["MISSING 3. Do NOT spawn sub-agents or create teams"]
    run.recovery.unlink()
    assert check(run, text)[0] == 0


@pytest.mark.parametrize("which", ["copy", "recovery", "task", "orchestration", "other"])
def test_an_unreadable_file_exits_2_with_its_name(run, which):
    text, task = run.prompt(), run.task
    path = run.plan / ORCHESTRATION if which == "orchestration" else run.task.with_name("notes.md") if which == "other" else getattr(run, which)
    if which == "copy":
        path.write_text("{", encoding="utf-8")
    elif which == "other":
        path.write_text("# Notes\n", encoding="utf-8")
        task = path
    else:
        path.unlink()
    code, findings, out = check(run, text, task=task)
    assert code == 2 and findings == [] and out.startswith("error: ") and path.name in out


def test_a_copy_with_a_value_of_a_wrong_type_ends_in_no_traceback(run):
    text = run.prompt()
    for fields in ({"steps": 5}, {"outputs": [5]}, {"effects": ["x"], "stops": 3, "takes": {}}):
        run.set(**fields)
        assert check(run, text)[0] in (1, 2)


def test_a_value_that_the_recovery_file_gets_behind_the_prompt(run):
    run.fact(id="crates", kind="value", command="wc -l docs/orchard-guide.md")
    pending = "- CENSUS `crates` = (scaffold 40; pending)"
    run.record(pending)
    filled = run.recovery.read_text(encoding="utf-8").replace(pending, "- CENSUS `crates` = 44 (scaffold 40; the guide at abc; 2030-01-15)")
    kept = run.recovery.read_text(encoding="utf-8")
    run.recovery.write_text(filled, encoding="utf-8")
    text = run.prompt()
    waits = swap(text, "crates=44", "crates=pending")
    assert "44" in one(run, waits)
    run.recovery.write_text(kept, encoding="utf-8")
    code, findings, _out = check(run, text)
    assert code == 1 and any(line.startswith("EMPTY census: ") and "crates" in line for line in findings)


# ---------------------------------------------------------------- the programs

def test_the_path_of_a_program_can_differ_between_two_shells(run, found):
    programs, calls = found
    runs(run, {"command": "ruff check src", "tool": "ruff 0.15.0"})
    text = run.prompt()
    calls.clear()
    for path in ("C:/Tools/ruff.exe", "/c/Tools/ruff", r"C:\Tools\ruff.EXE", None):
        programs.pop(("ruff", "bash"), None)
        if path:
            programs["ruff", "bash"] = path
        clean(run, text)
        clean(run, text.replace(LINTER, path or LINTER))
    assert calls == []
    for wrong in ("pending", "ruff", "/opt/orchard/bin/black"):
        assert one(run, text.replace(LINTER, wrong)).startswith("CHANGED Programs:")
    assert one(run, swap(text, "`ruff 0.15.0` at", "`ruff 0.16.0` at")).startswith("CHANGED Programs:")


def test_the_comparison_replaces_no_function_of_another_script(run, found, monkeypatch):
    runs(run, {"command": "ruff check src", "tool": "ruff 0.15.0"})
    text, seen, kept = run.prompt(), [], spawn_clauses._programs
    before = spawn_clauses.ask_shell

    def programs(call, task):
        seen.append(spawn_clauses.ask_shell is before)
        return kept(call, task)

    monkeypatch.setattr(spawn_clauses, "_programs", programs)
    clean(run, text)
    assert seen == [True]


def test_a_program_of_the_project_keeps_its_exact_path(run):
    path = program(run, "tools/press")
    runs(run, {"command": "tools/press docs", "tool": "press 2.1"})
    text = run.prompt()
    clean(run, text)
    assert check(run, text.replace(path, "/elsewhere/tools/press"))[0] == 1


# ---------------------------------------------------------------- the lines of the script in a blind prompt

STEP = "step 1, paid, the press service"  # as the table of the costs shows the effect
FINDING = "The parser drops the last row of a file without a line break, and nobody sees it."


def refused(blind, text):
    """The findings of the blind check over a text."""
    path = blind.task.parent / "Outputs" / f"{SECOND}-blind-prompt.md"
    path.parent.mkdir(exist_ok=True)
    path.write_text(text, encoding="utf-8")
    blind.run.capsys.readouterr()
    code = dispatch_preflight.main(["blind", "--candidate", str(blind.task), "--recovery", str(blind.run.recovery), "--prompt", str(path)])
    lines = blind.run.capsys.readouterr().out.splitlines()
    assert code != 2, lines
    return [line for line in lines if line.startswith(dispatch_preflight._BLIND_FAILURES)]


def blind_gate(blind, question=""):
    """The user has answered a gate in front of a paid step, also by a row for this question."""
    outcomes = [{"value": "yes", "allows": "yes", "then": "The press run starts"}, {"value": "no", "allows": "no", "then": "The task stays closed"}]
    effect = {"step": 1, "kind": "paid", "target": "the press service", "approval": "G1", "cost_expected": "2 USD", "cost_per_launch": "3 USD", "cost_total": "5 USD"}
    blind.run.edit(lambda data: data["session"].update(gates=[{"id": "G1", "before": SECOND, "hands": "The plan", "outcomes": outcomes}]))
    blind.set(effects=[effect])
    blind.add("the press service (paid)")
    text = blind.run.recovery.read_text(encoding="utf-8")
    asked = f"\n| Gate | Question | Answer | Answered By | Date | Rationale |\n|---|---|---|---|---|---|\n| G1 | {question} | yes | the user | 2030-01-15 | - |\n" if question else ""
    blind.run.recovery.write_text(f"{text}\n## User-Action Gate\n\n| Gate | Status | Date Asked | Answer | Approved Caps |\n|---|---|---|---|---|\n"
                                  f"| G1 | RATIFIED | 2030-01-15 | yes | - |\n{asked}", encoding="utf-8")
    approve(blind.run, blind.task)


def test_the_number_of_a_planned_dispatch_is_a_line_of_the_script(blind):
    blind.set(steps=[{"number": 1, "text": "Describe the key order."}, {"number": 2, "text": "Report."}], changes=[], stops=[{"after_step": 1, "leaves": "The notes"}])
    blind.add("**Stop after step 1:** dispatch 1 ends here and leaves: The notes. Dispatch 2 starts with step 2: the same runner gets a message, or past its size ceiling a fresh "
              "runner reads these files\n\nKeep Describe Report")
    text = blind.task.read_text(encoding="utf-8")
    blind.task.write_text(text.replace("1. Describe the key order.", "1. Describe the key order.\n\n2. Report."), encoding="utf-8")
    prompt = blind.prompt("--dispatch", "2")
    assert refused(blind, prompt) == []
    for number in ("3", "0", "two", "2 of 3"):
        assert refused(blind, swap(prompt, "Dispatch:         2", f"Dispatch:         {number}")) == [f"relay: Dispatch:         {number}"]


def test_the_lines_on_the_programs_pass_the_blind_check(blind, found):
    blind.step(runs=[{"command": "ruff check src", "tool": "ruff 0.15.0"}])
    blind.add("- **Runs:** `ruff check src`")
    prompt = blind.prompt()
    assert "Programs:" in prompt and refused(blind, prompt) == []
    assert refused(blind, swap(prompt, "HALT and report when one", "Report when one")) == [
        "relay: It prints the path and the version of each program again. Report when one of them differs from its line `Programs:`."]
    assert len(refused(blind, prompt.replace("ruff 0.15.0", "ruff 0.16.0"))) >= 1


def test_the_lines_on_the_approval_pass_the_blind_check(blind):
    blind_gate(blind)
    prompt = blind.prompt()
    assert "at most 3 USD per launch and 5 USD in total" in prompt and refused(blind, prompt) == []
    assert len(refused(blind, swap(prompt, "5 USD in total", "9 USD in total"))) == 1
    assert len(refused(blind, swap(prompt, 'answered "yes"', 'answered "yes, go on"'))) == 1


def test_a_withheld_value_inside_a_line_of_the_script_stays_a_finding(blind):
    assert refused(blind, asked(blind, "Start the press run?")) == []
    prompt = asked(blind, f"Start it for {SECRET} rows?")
    findings = refused(blind, prompt)
    assert f"relay: {line_of(prompt, '- question')}" in findings and all("G1" in line or "question" in line or "USD" in line or "paid" in line for line in findings)


def asked(blind, question):
    """The prompt that the script writes behind another question of the gate. Its own guard sees a value there, so the line comes in by hand."""
    path = blind.run.recovery
    if "User-Action Gate\n\n| Gate | Status | Date Asked | Answer" not in path.read_text(encoding="utf-8"):
        blind_gate(blind, "Start the page?")
    prompt = blind.prompt()
    before = line_of(prompt, "- question")
    text = path.read_text(encoding="utf-8")
    old = before.split('"')[1]
    path.write_text(swap(text, f"| {old} |", f"| {question} |"), encoding="utf-8")
    return swap(prompt, before, before.replace(old, question))


@pytest.mark.parametrize("quote", [FINDING, "Because the parser drops the last row of a file without a break, start it?", "THE PARSER **drops the last row** of a file: start?"])
def test_an_approval_that_quotes_a_finding_is_refused(blind, quote):
    blind.run.record(f"- {FINDING}")
    assert refused(blind, asked(blind, "Start the press run for the last row?")) == []
    prompt = asked(blind, quote)
    assert refused(blind, prompt) == [f"relay: {line_of(prompt, '- question')}"]


def test_an_approval_that_quotes_a_line_of_a_withheld_output_is_refused(blind):
    (blind.run.root / "docs" / "parse-notes.md").write_text(f"# Notes\n\n{FINDING}\n", encoding="utf-8")
    prompt = asked(blind, FINDING)
    assert refused(blind, prompt) == [f"relay: {line_of(prompt, '- question')}"]


def test_a_blind_task_with_a_command_in_another_folder_passes(blind):
    blind.step(runs=[{"command": "ls guide", "folder": "docs", "shell": "sh"}])
    (blind.run.root / "docs" / "guide").mkdir(parents=True)
    blind.add("- **Runs:** `ls guide`")
    prompt = blind.prompt()
    assert "Departs:" in prompt and refused(blind, prompt) == []
    assert len(refused(blind, prompt.replace("the folder `docs`", "the folder `src`"))) >= 1


def test_the_scratch_folder_and_the_log_of_a_blind_task_pass(blind):
    blind_gate(blind)
    blind.run.edit(lambda data: data["session"]["tasks"][1]["effects"][0].update(log="docs/press-log.md"))
    blind.set(takes=[{"kind": "scratch", "name": "scratch/press"}])
    approve(blind.run, blind.task)
    prompt = blind.prompt()
    lines = [line_of(prompt, start) for start in ("Recovery file lists it as PENDING.", "- **In scope:**")]
    assert all("scratch/press" in line and "docs/press-log.md" in line for line in lines) and refused(blind, prompt) == []
    for line in lines:
        assert refused(blind, swap(prompt, line, line.replace("docs/press-log.md", "docs/index.html"))) == [f"relay: {line.replace('docs/press-log.md', 'docs/index.html')}"]


def test_the_base_commits_of_two_repositories_pass_the_blind_check(blind):
    (blind.run.root / "press" / ".git").mkdir(parents=True)
    blind.step(runs=[{"command": "git diff {base} -- docs"}, {"command": "git diff {base} -- src", "folder": "press"}])
    blind.add("- **Runs:** `git diff {base} -- docs` and `git diff {base} -- src` in `press`")
    blind.run.base(SHA)
    other = "b" * 40
    blind.run.record(f"- QZX_S01_BASE = {other} (press; 2030-01-15)")
    prompt = blind.prompt()
    line = line_of(prompt, "Base commit:")
    assert line.endswith(f"={SHA}, {other} in `press`") and refused(blind, prompt) == []
    assert refused(blind, swap(prompt, line, line.replace(other, "c" * 40))) == [f"relay: {line.replace(other, 'c' * 40)}"]


def test_the_probe_of_a_blind_task_in_cmd_keeps_its_quotes(blind):
    program(blind.run, ".venv/Scripts/python.exe")
    blind.set(shell="cmd")
    prompt = blind.prompt()
    assert '  ".venv/Scripts/python.exe" -c "import sys; print(sys.executable)"' in prompt and refused(blind, prompt) == []
    assert len(refused(blind, prompt.replace("print(sys.executable)", "print(sys.path)"))) == 1


def test_the_blind_check_of_a_session_without_a_copy_goes_on(blind):
    prompt = blind.prompt()
    kept = refused(blind, prompt)
    blind.run.copy.unlink()
    assert refused(blind, prompt) == kept
    blind.run.copy.write_text("[]", encoding="utf-8")
    assert refused(blind, prompt) == kept


def test_a_blind_prompt_passes_the_comparison(blind):
    clean(blind.run, blind.prompt(), task=blind.task)
    code, findings, _out = check(blind.run, swap(blind.prompt(), "Dispatched with:  none", f"Dispatched with:  {FIRST}"), task=blind.task)
    assert code == 1 and findings and all(line.startswith("CHANGED Dispatched with:") for line in findings)
