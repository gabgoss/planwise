"""Tests for scripts/plan_spend_checks.py: hidden spending, outside writes, withheld tools and denied commands.

No test runs a command of a sample. The samples are files with text.
"""

import json
import re
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import plan_checks as pc
import plan_spend_checks as psc
import test_plan_checks
from test_plan_checks import command, gate, one, run, tree, write

root = test_plan_checks.root  # the fixture
PATTERNS = [
    r"\bclaude(\.exe)?\s[^|;&]*(-p|--print|--bg)(\s|$)",
    r"""["']claude(\.exe)?["']\s*,.*["'](-p|--print|--bg)["']""",
    r"--max-budget-usd\b",
    r"\b(Async)?(Anthropic|OpenAI)\(",
    r"\bapi\.(anthropic|openai)\.com\b",
    r"\bbedrock-runtime\b",
]
CALLS = "import subprocess\n\n\ndef ask():\n    subprocess.run(['claude', '-p', 'hi'])\n"


def step(*commands, text="Run the page.", **more):
    return {"text": text, "runs": [{"command": text} for text in commands], **more}


def spends(root, text, kind="run", **more):
    """The findings of `hidden-spend` for a plan in which one step, or one check, holds the command."""
    return run(tree([{"steps": [step(text)]} if kind == "run" else {"criteria": [gate(text)]}]), root, "hidden-spend", **more)


# --- hidden-spend ---

def test_the_six_patterns_are_those_of_the_design():
    assert list(psc.PAID_COMMANDS) == PATTERNS == list(pc.PAID_COMMANDS)
    assert pc.reachable is psc.reachable


def test_a_check_whose_fixture_calls_a_paid_program_is_reported(root):
    write(root, {"tests/live/test_page.py": "def test_page(answer):\n    assert answer\n", "tests/live/conftest.py": CALLS, "tests/fast/test_row.py": "def test_row():\n    pass\n"})
    row = one(spends(root, "python -m pytest tests/live -q", "check"), "WARNING", "tests/live/conftest.py:5", "effects")
    assert row["field"] == "task[0].criteria[0].checks[0].command" and row["session"] == "S01-01"
    assert spends(root, "python -m pytest tests/fast -q", "check") == []


@pytest.mark.parametrize(("text", "line"), [
    ("# check it with `claude -p --model X`\nprint(1)\n", None), ('"""Ask with `claude -p hi`."""\nprint(1)\n', None),
    ('def ask():\n    """It reads what\n    claude -p hi\n    printed."""\n', None), ("print(1)  # client = OpenAI()\n", None),
    ("x = 'é'  # claude -p hi\nclient = OpenAI()\n", 2), ("import os\nos.system('claude -p hi')  # one call\n", 2), ("NOTE = '# '; client = OpenAI()\n", 1),
    ('"""Text é."""; client = OpenAI()\n', 1), ("run('''\n# claude -p hi\nclaude -p hi\n''')\n", 2), ("def broken(:\n# claude -p hi\n", 2)])
def test_a_comment_or_a_docstring_of_python_code_spends_nothing(root, text, line):
    write(root, {"tools/size.py": text})
    found = spends(root, "python tools/size.py docs/page.md")
    if line:
        one(found, "WARNING", f"tools/size.py:{line}")
    else:
        assert found == []


@pytest.mark.parametrize(("text", "paid"), [
    ("curl https://api.anthropic.com/v1/messages", True), ("curl https://api.anthropic.community/v1", False), ("curl https://myapi.anthropic.com.example/", False),
    ("grep -c api.anthropic.com docs/page.md", False), ("git log -S api.anthropic.com", False), ("Grep pattern='api.anthropic.com' path='docs'", False),
    ("grep -l api.anthropic.com docs/page.md && curl https://api.openai.com/v1", True), ("bash -c 'grep api.anthropic.com docs/page.md'", False),
    ("echo \"$(grep -c api.anthropic.com docs/page.md)\"", False), ("find docs -name '*.md' -exec grep -l api.anthropic.com {} \\;", False),
    ("claude -p 'Say hi'", True), ("claude.exe --print hi", True), ("claude --model opus --bg hi", True), ("\"C:/Program Files/claude.exe\" -p hi", True),
    ("cmd /c claude -p hi", True), ("FOO=1 timeout 60 claude -p hi | tee out.txt", True), ("claude 'a; b' -p", True), ("bash -c \"claude -p hi\"", True),
    ("echo claude -p hi", False), ("grep -c 'claude -p ' docs/page.md", False), ("claude --version", False), ("claude 'explain a print flag'", False),
    ("claudette -p hi", False), ("wrapper --max-budget-usd 1", True), ("python -c \"import subprocess; subprocess.run(['claude', '-p', 'hi'])\"", True),
    ("python -c \"print('hi')\"", False), ("aws bedrock-runtime invoke-model", True)])
def test_a_command_counts_when_it_starts_a_paid_program_or_makes_a_paid_call(root, text, paid):
    found = spends(root, text)
    if paid:
        assert one(found, "WARNING", "`effects`")["command"] == text
    else:
        assert found == []


def paid(rehearsal, before="rehearsal: step 1", kind="paid", **more):
    """A task whose second step is the paid run, and whose first one rehearses it."""
    return {"steps": [step(rehearsal), step("claude -p 'Rate the page'")], "effects": [{"step": 2, "kind": kind, "target": "the model", "before": [before]}], **more}


def test_the_run_of_an_effect_and_its_rehearsal_pass(root):
    assert run(tree([paid("claude -p 'Say hi' --max-turns 1")]), root, "hidden-spend") == []
    assert run(tree([paid("python tools/rate.py", kind="live")]), root, "hidden-spend") == []
    row = one(run(tree([paid("claude -p 'Say hi'", "rehearsal: none, no free mode")]), root, "hidden-spend"), "WARNING")
    assert row["field"] == "task[0].steps[0].runs[0].command"
    assert len(run(tree([paid("python tools/rate.py", kind="outside write")]), root, "hidden-spend")) == 1, "only a paid or live effect covers its run"


def test_a_rehearsal_with_a_hit_that_is_the_paid_run_itself_is_an_error(root):
    row = one(run(tree([paid("claude  -p  \"Rate the page\"")]), root, "hidden-spend"), "ERROR", "rehearsal", "--dry-run")
    assert row["field"] == "task[0].steps[0].runs[0].command"


def test_a_fact_and_a_gate_of_the_config_are_read_too(root):
    fact = {"id": "answer", "kind": "measured", "command": "curl https://api.openai.com/v1"}
    row = one(run(tree([{}], facts=[fact]), root, "hidden-spend"), "WARNING")
    assert (row["field"], row["session"]) == ("facts[answer].command", "")


# --- hidden-write ---

FLOW = """const dryRun = args.dryRun

phase('Collect')
{first}

phase('Write')
if (!dryRun) {{
  await agent('Write the file out.md')
}}
"""


@pytest.mark.parametrize(("first", "text", "reported"), [
    ("await agent('Write the rows to rows.json')", "Workflow(name: 'page-flow', args: '--dry-run')", True), ("log('Read the rows')", "Workflow(name: 'page-flow', args: '--dry-run')", False),
    ("if (!dryRun) await agent('Write the rows to rows.json')", "Workflow(name: 'page-flow', args: '--dry-run')", False), ("log('Read the rows')", "Workflow(name: 'page-flow')", True)])
def test_a_dry_run_of_an_installed_workflow_that_writes_a_file_is_reported(root, first, text, reported):
    write(root, {".claude/workflows/page-flow.js": FLOW.format(first=first)})
    found = run(tree([{"steps": [step(text)]}]), root, "hidden-write")
    if reported:
        assert ".claude/workflows/page-flow.js:" + ("4" if "rows.json" in first else "8") in one(found, "WARNING", "`effects`")["message"]
    else:
        assert found == []


def test_a_paragraph_of_a_skill_excuses_its_write_only_when_it_names_the_flag(root):
    text = "# Notes\n\nWrite the file notes.md.{}\n\nDo not write any other file.\n"
    for more, reported in ((" With `--dry-run`, print it.", False), ("\n\nWith `--dry-run`, print it.", True)):
        write(root, {".claude/skills/note-maker/SKILL.md": text.format(more)})
        assert bool(run(tree([{"steps": [step("claude -p '/note-maker --dry-run'")]}]), root, "hidden-write")) == reported
    covered = {"steps": [step("claude -p '/note-maker'")], "effects": [{"step": 1, "kind": "outside write", "target": "notes.md"}]}
    assert run(tree([covered]), root, "hidden-write") == []


@pytest.mark.parametrize(("text", "reported"), [
    ("cp docs/page.md ~/.claude/settings.json", True), ("echo hi > \"$HOME/notes.txt\"", True), ("cp ~/.claude/settings.json docs/copy.json", False),
    ("rm -rf ~/.claude/plugins/cache/shop", True), ("cp a.md .claude/settings.json", False), ("git config --global user.name me", True), ("git config user.name me", False),
    ("claude plugin install press@shop", True), ("claude plugin list", False), ("cat ~/.claude/settings.json", False)])
def test_a_write_to_the_home_folder_needs_an_entry(root, text, reported):
    assert bool(run(tree([{"steps": [step(text)]}]), root, "hidden-write")) == reported


def test_the_user_folder_that_the_environment_names_is_a_home_folder_too(root, monkeypatch):
    for name in ("HOME", "USERPROFILE"):  # the temporary folder can lie below the real home folder
        monkeypatch.setenv(name, str(root.parent / "home"))
    for folder, reported in (("user", True), ("home", True), ("users", False), ("orchard/docs", False)):
        path = (root.parent / folder / "notes.json").as_posix()
        assert bool(run(tree([{"steps": [step(f"cp a.md {path}")]}]), root, "hidden-write")) == reported, folder


def test_a_script_of_a_skill_counts_by_its_calls_and_not_by_its_words(root):
    skill = "# Notes\n\nRead rules/edit-notes.md. Run `python scripts/make.py`.\n"
    for body, reported in (('"""Write the file."""\nprint("Create the file a.md")\n', False), ("open('a.md', 'w')\n", True)):
        write(root, {".claude/skills/note-maker/SKILL.md": skill, ".claude/skills/note-maker/scripts/make.py": body})
        assert bool(run(tree([{"steps": [step("claude -p '/note-maker'")]}]), root, "hidden-write")) == reported


def test_an_entry_of_effects_or_scratch_covers_a_write_to_the_home_folder(root):
    task = {"steps": [step("cp a.md ~/bench/a.md")]}
    assert len(run(tree([task]), root, "hidden-write")) == 1
    assert run(tree([{**task, "takes": [{"kind": "scratch", "name": "~/bench", "freed_in": 1}]}]), root, "hidden-write") == []
    assert run(tree([{**task, "effects": [{"step": 1, "kind": "outside write", "target": "~/bench/"}]}]), root, "hidden-write") == []
    assert len(run(tree([{**task, "takes": [{"kind": "scratch", "name": "~/benches", "freed_in": 1}]}]), root, "hidden-write")) == 1


@pytest.mark.parametrize(("body", "reported"), [
    ("p = Path.home() / '.pagerc'\np.write_text('x')\n", True), ("p = Path.home() / '.pagerc'\nq = p\nwith open(q, 'w') as f:\n    f.write('x')\n", True),
    ("p = Path.home() / '.pagerc'\nprint(p.read_text())\nPath('out.md').write_text('x')\n", False), ("open('out.md', 'w')\n", False),
    ("# Path.home().write_text(x)\n", False), ("def a():\n    p = Path.home()\n    return p\n\n\ndef b(p):\n    p.write_text('x')\n", False),
    ("p = Path.home()\np = Path('out.md')\np.write_text('x')\n", False), ("P = Path.home()\n\n\ndef b():\n    P.write_text('x')\n", True), ("p = Path.home() / 'x'\nif not args.dry_run:\n    p.write_text('x')\n", True)])
def test_a_script_that_a_command_starts_is_searched_for_such_a_write(root, body, reported):
    write(root, {"tools/save.py": body})
    assert bool(run(tree([{"steps": [step("python tools/save.py")]}]), root, "hidden-write")) == reported
    if "dry_run" in body:
        assert run(tree([{"steps": [step("python tools/save.py --dry-run")]}]), root, "hidden-write") == []


# --- withheld-tool ---

@pytest.mark.parametrize(("text", "reported"), [
    ("Start the reviewer with the Agent tool.", "Agent"), ("Call `Agent` for each page.", "Agent"), ("Use TaskCreate for each row.", "TaskCreate"), ("Run `Skill(name)`.", "Skill"),
    ("Name the agent that reads the page.", None), ("The Agent column names the model.", None), ("Do not use the Agent tool.", None), ("Never call TaskCreate.", None),
    ("Read `agents/Agent.md`.", None), ("Edit the class TaskCreator.", None), ("Use the Grep tool.", None), ("Monitor the rows.", None),
    ("Do not stop early. Use the Agent tool.", "Agent"), ("Do not write code, use the Agent tool.", "Agent"), ("Never call TaskCreate, TaskList or `Agent`.", None),
    ("Use the Agent column.", None), ("Use a Monitor for the log.", "Monitor"), ("Use Skill names in the table.", None)])
def test_a_step_that_needs_a_tool_which_the_runner_lacks_is_reported(root, text, reported):
    task = {"steps": [step(text=text)]}
    found = run(tree([task]), root, "withheld-tool")
    if not reported:
        assert found == []
        return
    assert one(found, "WARNING", f"the tool {reported}", "`runs_in`")["field"] == "task[0].steps[0].text"
    assert run(tree([{**task, "runs_in": "main session, because step 1 starts agents"}]), root, "withheld-tool") == []
    assert run(tree([task], mode="DIRECT"), root, "withheld-tool") == [], "the main session runs the task itself"


def test_a_tool_in_a_step_is_reported_with_its_sentence(root):
    found = run(tree([{"steps": [step(text="Read the page. Start the reviewer with the Agent tool. Write the row.")]}]), root, "withheld-tool")
    assert one(found, "WARNING", "the tool Agent")["command"] == "Start the reviewer with the Agent tool."


def test_a_rule_of_the_task_and_a_typed_call_are_read_too(root):
    files = tree([{}, {"steps": [step("Agent(prompt: 'x')")]}])
    name = next(name for name in files if name.endswith("Fields.json"))
    data = json.loads(files[name])
    data["plan"]["items"] = [{"id": "D1", "kind": "rule", "statement": "Review each page with the Agent tool.", "tasks": ["QZX-S01-01-01"]},
                             {"id": "D2", "kind": "decision", "statement": "Use the Agent tool.", "tasks": ["QZX-S01-01-01"]}]
    files[name] = json.dumps(data)
    assert [row["field"] for row in run(files, root, "withheld-tool")] == ["items[D1].statement", "task[1].steps[0].runs[0].command"]


# --- denied-command ---

def denies(root, text, *allow, deny=(), mode="DELEGATED", kind="run", settings="settings.json", **more):
    write(root, {f".claude/{settings}": json.dumps({"permissions": {"allow": list(allow), "deny": list(deny), **more}})})
    return run(tree([{"steps": [step(text)]} if kind == "run" else {"criteria": [gate(text)]}], mode=mode), root, "denied-command")


@pytest.mark.parametrize(("text", "rule", "allowed"), [
    ("python tools/a.py --x", "Bash(python tools/a.py *)", True), ("python tools/a.py", "Bash(python tools/a.py *)", True), ("python tools/a.py --x", "Bash(python tools/a.py:*)", True),
    ("python tools/ab.py", "Bash(python tools/a *)", False), ("python tools/a.py --x", "Bash(python tools/a.py)", False), ("python tools/a.py", "Bash", True), ("python tools/a.py", "Bash(*)", True),
    ("python tools/a.py", "PowerShell(python *)", False), ("FOO=1 python tools/a.py", "Bash(python *)", False), ("FOO=1 python tools/a.py", "Bash(FOO=1 python *)", True),
    ("python tools/a.py && node b.js", "Bash(python *)", False), ("python tools/a.py | tail -2", "Bash(python *)", True), ("python 'tools/a.py'", "Bash(python 'tools/a.py')", True),
    ("wc -l docs/page.md", "Bash(python *)", True)])
def test_a_command_of_a_runner_needs_an_allow_entry(root, text, rule, allowed):
    found = denies(root, text, rule)
    if allowed:
        assert found == []
    else:
        one(found, "WARNING", "permissions.allow", "Bash(")


def test_only_what_a_runner_runs_needs_an_allow_entry(root):
    text = "python tools/a.py"
    assert len(denies(root, text, kind="check")) == 1 == len(denies(root, text, settings="settings.local.json"))
    assert denies(root, text, mode="DIRECT") == [], "a person answers in the main session"
    assert denies(root, text, defaultMode="bypassPermissions") == [], "this mode asks for nothing"
    task = {"steps": [step(text)], "runs_in": "main session, because step 1 asks the user"}
    assert run(tree([task]), root, "denied-command") == []
    assert run(tree([{"criteria": [gate(text, owner="orchestrator")]}]), root, "denied-command") == []


@pytest.mark.parametrize(("text", "denied"), [
    ("rm -rf build", True), ("ls && rm -rf build", True), ("FOO=1 rm -rf build", True), ("bash -c 'rm -rf build'", True), ("rmdir build", False), ("grep -c 'rm -rf' docs/page.md", False)])
def test_a_command_that_a_deny_entry_matches_is_reported_in_each_session(root, text, denied):
    for mode in ("DIRECT", "DELEGATED"):
        found = denies(root, text, "Bash", deny=["Bash(rm *)"], mode=mode)
        if denied:
            one(found, "WARNING", "`Bash(rm *)`", ".claude/settings.json", "permissions.deny")
        else:
            assert found == []


# --- --paid-patterns ---

def test_the_command_prints_the_six_patterns(root):
    code, out, _err = command("--paid-patterns", cwd=root)
    assert code == 0 and out.splitlines() == [f"pattern: {text}" for text in PATTERNS]


def test_the_command_prints_the_paid_runs_and_the_rehearsals_of_a_task(root):
    other = {"steps": [step("python tools/early.py"), step("claude -p 'Other'")], "effects": [{"step": 2, "kind": "live", "before": ["rehearsal: step 1"]}]}
    task = paid("claude -p 'Say hi'\necho done", "rehearsal: step 1, one page")
    task["effects"][0]["before"].append("rehearsal: QZX-S01-01-03")
    folder = write(root / "plans" / "Ledger", tree([task, other, {"steps": [step("python tools/dry.py")]}]))
    code, out, _err = command("--paid-patterns", "--plan", folder, "--task", "QZX-S01-01-01", cwd=root)
    assert code == 0 and out.splitlines()[6:] == ["run: claude -p 'Rate the page'", "rehearsal: claude -p 'Say hi'", "  echo done", "rehearsal: python tools/dry.py"]
    assert all(f"pattern: {text}" in out for text in PATTERNS)
    code, out, _err = command("--paid-patterns", "--plan", folder, "--task", "QZX-S01-01-03", cwd=root)
    assert code == 0 and len(out.splitlines()) == 6
    code, _out, err = command("--paid-patterns", "--plan", folder, "--task", "QZX-S01-01-09", cwd=root)
    assert code == 2 and "QZX-S01-01-09" in err and "QZX-S01-01-01" in err


# --- code on the command line, packages and other writers ---

@pytest.mark.parametrize(("text", "place"), [
    ("python -c 'import rate; rate.main()'", "rate.py:5"), ("python - <<'E'\nimport rate\nrate.main()\nE", "rate.py:5"), ("python -m pkg.a", "pkg/__init__.py:1"),
    ("python -c 'import row'", None), ("python pkg/a.py", None)])
def test_a_paid_module_behind_code_or_a_package_is_reported(root, text, place):
    write(root, {"rate.py": CALLS, "row.py": "", "pkg/__init__.py": "C = anthropic.Anthropic()\n", "pkg/a.py": "print(1)\n"})
    found = spends(root, text)
    if place:
        one(found, "WARNING", place, "`effects`")
    else:
        assert found == []


@pytest.mark.parametrize(("text", "reported"), [
    ("sed -i 's/a/b/' ~/.claude/settings.json", True), ("sed -i.bak -e 's/a/b/' ~/x", True), ("sed --in-place 's/a/b/' $HOME/x", True), ("sed -n 's/a/b/p' ~/x", False), ("sed -i 's/a/b/' docs/x", False),
    ("sed -i -f ~/rows.sed docs/x", False), ("perl -pi -e s/a/b/ ~/.x", True), ("perl -i.bak -pe s/a/b/ ~/.x", True), ("perl -ne print ~/.x", False), ("touch ~/x", True), ("touch -r ~/x docs/x", False),
    ("mkdir -p ~/a/b", True), ("mkdir -m 700 docs/a", False), ("ln -s a ~/x", True), ("ln -s ~/a docs/x", False), ("ln -s ~/a", False), ("ln -sf -t ~/bin a b", True), ("install -m 644 a ~/x", True),
    ("install ~/a docs/x", False), ("install -d ~/x", True), ("dd if=a of=~/x bs=1", True), ("dd if=~/a of=docs/x", False), ("sudo -u me touch ~/x", True), ("bash -c 'touch ~/x'", True),
    ("find ~/.claude -name '*.json' -exec sed -i s/a/b/ {} \\;", True), ("find docs -name '*.md' -exec sed -i s/a/b/ {} \\;", False), ("sort -o ~/x docs/a", True), ("sort ~/x", False),
    ("curl -o ~/x https://pages.example", True), ("curl -T ~/x https://pages.example", False), ("wget -P ~/x https://pages.example", True), ("unzip a.zip -d ~/x", True), ("tar -xf a.tar -C ~/x", True),
    ("tar -cf docs/a.tar -C ~/x .", False), ("echo touch ~/x", False), ("git clone --depth 1 https://pages.example/a ~/x", True), ("git clone ~/a docs/x", False)])
def test_each_program_that_writes_a_file_counts_for_the_home_folder(root, text, reported):
    task = {"steps": [step(text)]}
    assert bool(run(tree([task]), root, "hidden-write")) == reported
    if reported:
        assert run(tree([{**task, "effects": [{"step": 1, "kind": "settings", "target": "the user settings and ~/"}]}]), root, "hidden-write") == []


@pytest.mark.parametrize(("line", "reported"), [
    ("sed -i 's/a/b/' ~/.pagerc", True), ("perl -pi -e s/a/b/ ~/.pagerc", True), ("dd if=a of=~/x", True), ("install -m 644 a ~/x", True), ("sed -n 's/a/b/p' ~/.pagerc", False),
    ("sed -i 's/a/b/' docs/page.md", False), ("dd if=~/a of=docs/x", False), ("install -m 644 ~/a docs/x", False), ("npm install ~/x", False)])
def test_a_shell_script_that_edits_a_file_at_home_is_reported(root, line, reported):
    write(root, {"tools/save.sh": f"#!/bin/sh\n{line}\n"})
    assert bool(run(tree([{"steps": [step("bash tools/save.sh")]}]), root, "hidden-write")) == reported


def test_no_line_of_a_check_script_reads_as_a_paid_call():
    """`paid_call` takes a test that runs such a line for a paid one, and the search for tests then leaves it out."""
    names = {"plan_checks", *(check["run"].__module__ for check in pc.CHECKS)}
    folder = Path(pc.__file__).parent
    waiting, scripts = sorted(names), set()
    while waiting:
        name = waiting.pop()
        path = folder / f"{name}.py"
        if name in scripts or not path.is_file():
            continue
        scripts.add(name)
        waiting += re.findall(r"^\s*(?:import|from) (plan_\w+)", path.read_text(encoding="utf-8"), re.MULTILINE)
    assert {"plan_checks", "plan_spend_checks", "plan_reach", "plan_fields"} <= scripts
    hits = [(name, line.strip()) for name in sorted(scripts) for line in (folder / f"{name}.py").read_text(encoding="utf-8").splitlines()
            if any(re.search(pattern, line) for pattern in psc.PAID_COMMANDS)]
    definitions = [("plan_reach", f'r"{PATTERNS[2]}",'), ("plan_reach", f'r"{PATTERNS[5]}",')]
    assert [hit for hit in hits if hit not in definitions] == []


def test_the_sample_of_hidden_spend_still_holds_the_call():
    bad = next(check["bad"] for check in psc.CHECKS if check["id"] == "hidden-spend")
    assert bad["files"] == {"tools/rate.py": "client = " + "Anthropic()\n"}


@pytest.mark.parametrize(("text", "reported"), [
    ("find ~/.claude -name '*.md' | xargs sed -i 's/a/b/'", True), ("find ~/.claude -name '*.md' -print0 | xargs -0 -n 1 sed -i 's/a/b/'", True), ("find ~/.claude | grep a | xargs perl -pi -e s/a/b/", True),
    ("find ~/.claude | xargs -I{} sed -i s/a/b/ {}", True), ("find ~/.claude | xargs -I % touch %", True), ("find ~/.claude | xargs -I% touch docs/%", False), ("find ~/.claude | xargs -I % touch docs/a", False),
    ("find ~/.claude | sudo xargs touch", True), ("find docs ~/.claude | xargs touch", True), ("cd ~ && find . -name a | xargs touch", True), ("cd ~ && find -name a | xargs touch", True), ("find ~/.claude | xargs rm", True),
    ("find ~/a | xargs mv -t docs", True), ("find ~/a | xargs cp -t docs", False), ("find ~/a | xargs ln -s -t docs", False), ("find ~/.claude | xargs mkdir -p", True), ("find ~/.claude | xargs tee -a", True),
    ("find ~/.claude | xargs sed -n 's/a/b/p'", False), ("find ~/.claude | xargs wc -l", False), ("find docs -name '*.md' | xargs sed -i 's/a/b/'", False), ("find ~/.claude | wc -l; ls docs | xargs sed -i 's/a/b/'", False),
    ("find ~/.claude | wc -l; find docs | xargs sed -i 's/a/b/'", False), ("find ~/.claude | sed -i 's/a/b/' docs/a.md", False), ("ls docs | xargs touch", False)])
def test_xargs_takes_the_roots_of_the_find_in_front_of_it(root, text, reported):
    assert bool(run(tree([{"steps": [step(text)]}]), root, "hidden-write")) == reported


# --- a list fact in a command ---

def _with_list(root, check, text, *members, **more):
    return run(tree([{"steps": [step(text)]}], facts=[{"id": "listed", "kind": "set", "value": list(members), "from": "assumption"}], **more), root, check)


def test_a_paid_program_of_a_list_is_found_and_the_message_shows_the_typed_command(root):
    write(root, {"tools/ask.py": CALLS, "tools/rows.py": "print(1)\n"})
    assert one(_with_list(root, "hidden-spend", "python {fact:listed}", "tools/ask.py", "--all"), "WARNING", "starts tools/ask.py:5")["command"] == "python {fact:listed}"
    assert _with_list(root, "hidden-spend", "python {fact:listed}", "tools/rows.py", "--all") == []
    one(_with_list(root, "hidden-spend", "claude {fact:listed}", "-p", "hi"), "WARNING", "holds `claude {fact:listed}`")


def test_a_write_to_a_home_file_of_a_list_is_found(root):
    one(_with_list(root, "hidden-write", "cp {fact:listed}", "docs/a.md", "~/a.md"), "WARNING", "writes to ~/a.md")
    assert _with_list(root, "hidden-write", "cp {fact:listed}", "docs/a.md", "docs/b.md") == []
    one(_with_list(root, "hidden-write", "git config --global {fact:listed}", "user.name", "Ann"), "WARNING", "by `git config --global {fact:listed}`")


def test_the_settings_judge_the_files_of_a_list_and_the_message_shows_the_typed_command(root):
    write(root, {".claude/settings.json": json.dumps({"permissions": {"allow": ["Bash(rm docs/*)"], "deny": ["Bash(rm docs/a.md docs/old.md)"]}})})
    one(_with_list(root, "denied-command", "rm {fact:listed}", "docs/a.md", "docs/old.md", mode="DELEGATED"), "WARNING", "the entry `Bash(rm docs/a.md docs/old.md)`")
    assert _with_list(root, "denied-command", "rm {fact:listed}", "docs/a.md", "docs/b.md", mode="DELEGATED") == []
    write(root, {".claude/settings.json": json.dumps({"permissions": {"allow": ["Bash(rm *)"], "deny": ["Bash(rm 'my rows.md' docs/old.md)"]}})})
    one(_with_list(root, "denied-command", "rm 'my rows.md' {fact:listed}", "docs/old.md", mode="DELEGATED"), "WARNING", "refuses the command")
    one(_with_list(root, "denied-command", "mv {fact:listed}", "docs/a.md", "docs/b.md", mode="DELEGATED"), "WARNING", "matches `mv {fact:listed}`")


@pytest.mark.parametrize("mark", ["```", "~~~"])
def test_a_command_of_a_skill_that_writes_to_the_home_folder_is_found_in_each_fence(mark):
    text = f"Text.\n{mark}bash\ncp page.md ~/notes/page.md\n{mark}\n"
    assert psc._writes_in("skill/SKILL.md", text, False, "", set()) == (3, "cp page.md ~/notes/page.md")
