"""Tests for scripts/plan_take_rules.py: the shared things in the commands of a task."""

import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import plan_take_rules as rules
import test_plan_fields as base
from plan_derive_rules import _commands_of
from test_plan_fields import _commit, _lints, _press, _recovery, _write

# pytest finds a fixture by its name in the module of the test.
sample, vendored = base.sample, base.vendored


def _takes(sample, *commands, config=None, **task):
    sample.index.update(task)
    sample.index["outputs"][0]["holds"][0]["from"] = "step 1: docs/index-notes.md"
    sample.index["steps"][0].update(runs=[command if isinstance(command, dict) else {"command": command} for command in commands], if_fails="Report it")
    return [(take["kind"], take["name"], take["cause"]) for take in sample.tasks(config=config)[1].get("takes", [])]


def test_each_task_that_adds_to_the_index_takes_it(sample):
    commands = [f"git add -N {path} && git diff {{base}} -- {path}" for path in ("docs/index-notes.md", "Outputs/report.md")]
    for task, command in zip((sample.index, sample.report), commands, strict=True):
        task["criteria"][0]["checks"].append({"command": command, "expect": ["exit 0"], "fails_on": "a copy without the file", "fails_with": "exit 128"})
    assert [task["takes"] for task in sample.tasks()[1:]] == [[{"kind": "git index", "name": "the git index", "cause": command}] for command in commands]
    assert _lints(sample) == []


@pytest.mark.parametrize(("command", "kinds"), [
    ("git -C vendor/press add docs/a.md", [("git index", "the git index of vendor/press")]),
    ("cd vendor/press && git add docs/a.md", [("git index", "the git index of vendor/press")]),
    ("git commit -n -m rows", [("git index", "the git index")]), ("git commit --dry-run -m rows", []), ("git add -N docs/a.md", [("git index", "the git index")]),
    ("git rm -n docs/a.md", []), ("git rm -rn docs", []), ("git mv -n docs/a.md docs/b.md", []), ("git rm -r docs", [("git index", "the git index")]),
    ("git add -n docs/a.md", []), ("git status --porcelain", []), ("echo git add", []), ("git log {base} --grep add", []),
    ("python -m pytest -q", [("whole tree run", "the whole tree")]), ("pytest", [("whole tree run", "the whole tree")]),
    ("python -m pytest -q -c pytest.ini -k rows", [("whole tree run", "the whole tree")]), ("python -m pytest .", [("whole tree run", "the whole tree")]),
    ("python -m pytest -q tests/test_parse.py", []), ("python -m pytest tests", []), ("cd tests && pytest -q", []), ("pytest --version", []),
    ("uv run pytest -n 6", [("whole tree run", "the whole tree")]), ("ruff check", [("whole tree run", "the whole tree")]), ("ruff check src/orchard/index.py", []),
    ("ruff --help", []), ("cd vendor/press && pytest", [("whole tree run", "the whole tree of vendor/press")]), ("go test ./...", [("whole tree run", "the whole tree")]),
    ("npm run build", []), ("npm run lint", [("whole tree run", "the whole tree")]), ("grep -c pytest docs/index-notes.md", [])])
def test_a_command_takes_the_shared_things_that_it_shows(vendored, command, kinds):
    assert _takes(vendored, command) == [(*kind, command) for kind in kinds]


def test_the_index_of_a_repository_on_another_drive_has_its_full_path(sample, monkeypatch):
    press = _press(sample, monkeypatch, apart=True)
    command = f"git -C {press.as_posix()} add a.md"
    assert _takes(sample, command) == [("git index", f"the git index of {press.as_posix()}", command)]


@pytest.mark.parametrize("statuses", [("COMPLETE", "IN_PROGRESS"), ("COMPLETE", "PENDING"), ("COMPLETE", "COMPLETE")])
def test_a_scratch_folder_that_a_run_made_is_still_taken(sample, statuses):
    _write(sample.root, "src/temp/rows.py")
    _commit(sample)
    _write(sample.root, "scratch/rows/a.md")
    _recovery(sample, *statuses)
    assert [take[:2] for take in _takes(sample, "cp docs/index-notes.md scratch/rows/a.md", "cat src/temp/rows.py")] == [("scratch", "scratch/rows")]


def test_the_sweep_of_the_config_is_a_run_over_the_whole_tree(sample):
    config = {"repos": [{"path": ".", "sweep": "python tools/sweep.py --all", "gates": [{"kind": "test", "command": "python tools/suite.py"}]}]}
    for command, found in (("python tools/sweep.py --all", 1), ("python tools/sweep.py", 1), ("python tools/other.py", 0), ("python tools/suite.py", 1), ("python tools/suite.py docs/a.md", 0)):
        assert len(_takes(sample, command, config=config)) == found, command


@pytest.mark.parametrize(("typed", "command", "found"), [
    ("python -m tools.sweep", "python -m tools.sweep", 1), ("python -m tools.sweep", "python3 -m tools.sweep .", 1), ("python -m tools.sweep", "python -m tools.sweep docs", 0),
    ("python -m tools.sweep", "python -m tools.other", 0), ("uv run python -m tools.sweep", "python -m tools.sweep", 1),
    ("ruff check docs/a.md", "ruff check docs/a.md", 0), ("ruff check docs/a.md", "ruff check", 1), ("vale check docs", "vale check docs", 0), ("vale check", "vale check", 1)])
def test_both_spellings_of_a_sweep_are_read_alike(sample, typed, command, found):
    config = {"repos": [{"path": ".", "sweep": typed}]}
    assert len([take for take in _takes(sample, command, config=config) if take[0] == "whole tree run"]) == found


@pytest.mark.parametrize(("command", "name"), [
    ("cp docs/index-notes.md /tmp/rows/a.md", ("temp name", "/tmp/rows")), ("sort docs/index-notes.md > $TMPDIR/rows.txt", ("temp name", "$TMPDIR/rows.txt")),
    ("mkdir -p scratch/rows/deep", ("scratch", "scratch/rows")), ("python gen.py --out=work/tmp/rows", ("temp name", "work/tmp/rows")),
    ("ls /tmp", None), ("cat docs/temperature.md", None), ("grep -c '/tmp/rows' docs/index-notes.md", None), ("cat src/temp/rows.py", None),
    ("curl https://orchard.example/tmp/rows", None)])
def test_a_temp_or_scratch_name_is_taken(sample, command, name):
    _write(sample.root, "src/temp/rows.py")
    assert _takes(sample, command) == ([(*name, command)] if name else [])


def test_a_temp_name_gets_the_step_that_removes_it(sample):
    _takes(sample, "cp docs/index-notes.md scratch/rows/a.md", "cp docs/index-notes.md /tmp/rows", "rm -rf scratch/rows /tmp/rows")
    assert [take["freed_in"] for take in sample.tasks()[1]["takes"]] == [1, 1]
    assert _lints(sample) == []


def test_a_typed_entry_gets_the_cause_and_no_twin(sample):
    takes = [{"kind": "scratch", "name": "scratch/rows", "freed_in": 1}, {"kind": "git index", "name": "the index of the plan"}, {"kind": "number", "name": "rule ids"}]
    commands = ["git add docs/index-notes.md", "git add -u", "cp docs/index-notes.md scratch/rows/deep/a.md", "rm -rf scratch/rows"]
    _takes(sample, *commands[:1])
    sample.index["steps"][0]["runs"] = [{"command": command} for command in commands]
    sample.index["takes"] = takes
    found = sample.tasks()[1]["takes"]
    assert [take.get("cause") for take in found] == [commands[2], commands[0], None]


def test_a_typed_folder_deep_below_the_temp_folder_takes_its_paths_and_no_folder_above_it(sample):
    deep, takes = "$LOCALAPPDATA/Temp/press/rows", [{"kind": "scratch", "name": "$LOCALAPPDATA/Temp/press/rows/"}]
    commands = [f'cp docs/index-notes.md "{deep}/a.md"', f'rm -rf "{deep}"']
    assert _takes(sample, *commands, takes=takes) == [("scratch", f"{deep}/", commands[0])]
    # A path beside the typed folder is still a thing of its own.
    commands.append("cp docs/index-notes.md $LOCALAPPDATA/Temp/other/a.md")
    assert [name for _kind, name, _cause in _takes(sample, *commands, takes=[{"kind": "scratch", "name": f"{deep}/"}])] == [f"{deep}/", "$LOCALAPPDATA/Temp/other"]


def test_a_typed_folder_takes_a_path_only_from_the_folder_of_the_command(sample):
    run = {"command": "cp a.md tmp/rows/deep/b.md", "folder": "vendor/press"}
    assert [name for _kind, name, _cause in _takes(sample, run)] == ["vendor/press/tmp/rows"]
    for typed, names in (("tmp/rows", ["tmp/rows", "vendor/press/tmp/rows"]), ("vendor/press/tmp/rows/deep", ["vendor/press/tmp/rows/deep"])):
        sample.index["takes"] = [{"kind": "temp name", "name": typed, "freed_in": 1}]
        assert [take["name"] for take in sample.tasks()[1]["takes"]] == names


def test_a_scratch_folder_that_stands_in_a_list_is_taken_with_the_command_as_typed(sample):
    sample.spec["facts"].append({"id": "listed", "kind": "set", "value": ["docs/index-notes.md", "work/scratch/rows"], "from": "assumption"})
    assert _takes(sample, "cp {fact:listed}") == [("scratch", "work/scratch/rows", "cp {fact:listed}")]
    assert _takes(sample, "cp docs/index-notes.md work/scratch/rows")[0][:2] == ("scratch", "work/scratch/rows")


@pytest.mark.parametrize(("command", "found"), [
    ("npm test -- tests/test_parse.py", 0), ("npm run lint -- src/orchard/parse.py", 0), ("yarn test tests/test_parse.py", 0), ("bun test tests/a.test.ts", 0), ("cargo test parse_rows", 0), ("cargo test -- parse_rows", 0),
    ("cargo test --test parse", 0), ("cargo clippy -p orchard", 0), ("mvn test -Dtest=ParseTest", 0), ("gradle test --tests ParseTest", 0), ("gradle test --tests=ParseTest", 0), ("make test FILES=tests/test_parse.py", 0),
    ("go test -run TestRow ./...", 0), ("dotnet test --filter Rows", 0), ("python -m unittest discover -s tests -t .", 0), ("python -m unittest discover tests 'test_*.py' .", 0), ("python -m unittest discover --start-directory=tests", 0),
    ("mypy -p orchard", 0), ("mypy -m orchard.parse", 0), ("mypy --package=orchard", 0),
    ("npm test", 1), ("npm test -- --watch=false", 1), ("npm test -- .", 1), ("npm run lint -w web", 1), ("cargo test", 1), ("cargo test -- --test-threads 1", 1), ("cargo test --features rows", 1), ("cargo clippy -- -D warnings", 1),
    ("mvn test", 1), ("mvn test -DskipITs=true", 1), ("gradle test --info", 1), ("make test", 1), ("make test JOBS=4", 1), ("go test -count 1 ./...", 1), ("python -m unittest", 1), ("python -m unittest discover -t .", 1),
    ("python -m unittest discover -s .", 1), ("mypy", 1), ("mypy --config-file mypy.ini", 1)])
def test_a_run_over_one_part_is_no_run_over_the_whole_tree(sample, command, found):
    assert len([take for take in _takes(sample, command) if take[0] == "whole tree run"]) == found


@pytest.mark.parametrize(("typed", "command", "paths"), [
    ("python tools/sweep.py src", "python tools/sweep.py docs/a.md", ["docs/a.md"]), ("python tools/sweep.py src", "python tools/sweep.py", []), ("python tools/sweep.py --quiet", "python tools/sweep.py", []),
    ("python tools/sweep.py", "python ./tools/sweep.py", []), ("python ./tools/sweep.py src", "python -B tools/sweep.py docs", ["docs"]), ("python tools/sweep.py --level high", "python tools/sweep.py", []),
    ("python tools/sweep.py --level high", "python tools/sweep.py --level high", []), ("./tools/sweep.sh docs", "tools/sweep.sh", []), ("vale --config vale.ini check docs", "vale check", []), ("vale check docs", "vale check --quiet src", ["src"]),
    ("python tools/suite.py lint src", "python tools/suite.py build", None), ("python tools/sweep.py src", "python tools/other.py", None), ("vale check docs", "vale sync", None), ("grep -rn TODO src", "grep -c Key docs/a.md", None),
    ("cd src && python tools/sweep.py", "cd docs", None), ("bash -c 'exit 0'", "bash tools/other.sh", None), ("python -c 'print(1)'", "python tools/other.py", None), ("cat docs/a.md", "cat src/b.md", None)])
def test_a_command_of_the_config_is_known_by_its_program(sample, typed, command, paths):
    (sample.root / "src").mkdir(exist_ok=True)
    assert rules._tree_words(_commands_of(command)[0], [typed], sample.root) == paths


@pytest.mark.parametrize("typed", [
    "rg -n TODO .", "rg -n TODO", "rg TODO .", "grep -r -n TODO .", "grep -rn TODO .", "grep -r -e TODO -e FIXME .", "python -c 'import tools.sweep'", "test -z \"$(rg -n TODO)\""])
def test_a_general_command_of_the_config_is_known_word_for_word(sample, typed):
    config = {"repos": [{"path": ".", "sweep": typed}]}
    for command, found in ((typed, 1), (typed.replace("TODO", "NOTE").replace("sweep", "other"), 0)):
        assert len([take for take in _takes(sample, command, config=config) if take[0] == "whole tree run"]) == found, command


@pytest.mark.parametrize(("typed", "command", "paths"), [
    ("node --test tests/", "node --test tests/", ["tests/"]), ("php -l src/a.php", "php -l src/a.php", ["src/a.php"]), ("rg -n TODO src", "rg -n TODO src", ["src"]), ("rg TODO .", "rg -n TODO docs", ["docs"]),
    ("node tools/sweep.js", "node tools/sweep.js", []), ("node --test", "node --test", []), ("bash tools/sweep.sh", "bash tools/sweep.sh docs", ["docs"]), ("python -c 'import tools.sweep'", "python -c 'import tools.sweep'", [])])
def test_a_path_behind_an_option_of_an_interpreter_is_what_it_reads(sample, typed, command, paths):
    (sample.root / "src").mkdir(exist_ok=True)
    assert rules._tree_words(_commands_of(command)[0], [typed], sample.root) == paths


@pytest.mark.parametrize(("command", "paths"), [
    ("npm test -- --testPathPattern=tests/test_parse.py", ["tests/test_parse.py"]), ("yarn test --testPathPatterns=tests/test_parse.py", ["tests/test_parse.py"]), ("jest --testPathPattern tests/test_parse.py", ["tests/test_parse.py"]),
    ("npm test -- --testPathPattern=parse", None), ("jest --testNamePattern=rows", None), ("npm test -- --testPathPattern=.", []), ("npm test -- --testPathIgnorePatterns=tests/test_parse.py", []),
    ("jest --config=tools/jest.json", []), ("npm test -- --outputFile=work/rows.json", [])])
def test_an_option_that_holds_a_path_is_the_scope_of_a_test_run(sample, command, paths):
    assert rules._tree_words(_commands_of(command)[0], [], sample.root) == paths


@pytest.mark.parametrize(("typed", "command", "paths"), [
    ("pwsh -NoProfile -File tools/sweep.ps1", "pwsh -NoProfile -File tools/sweep.ps1", []), ("pwsh -File tools/sweep.ps1", "pwsh tools/sweep.ps1", []), ("powershell -NoProfile -ExecutionPolicy Bypass -File tools/sweep.ps1", "powershell -File tools/sweep.ps1 docs/a.md", ["docs/a.md"]),
    ("node --experimental-strip-types tools/sweep.ts", "node --experimental-strip-types tools/sweep.ts", []), ("node -r tools/hook.js tools/sweep.js", "node tools/sweep.js", []), ("perl -w tools/s.pl", "perl -w tools/s.pl", []), ("ruby -I lib tools/s.rb", "ruby tools/s.rb src", ["src"]),
    ("php -d memory_limit=1G tools/s.php", "php tools/s.php", []), ("bash -euo pipefail tools/sweep.sh", "bash tools/sweep.sh", []), ("pwsh -File tools/sweep.ps1", "pwsh -File tools/other.ps1", None), ("perl -w tools/s.pl", "perl -w tools/other.pl", None),
    ("bash -n tools/sweep.sh", "bash -n tools/sweep.sh", ["tools/sweep.sh"]), ("perl -ne print docs/a.md", "perl -ne print docs/a.md", ["docs/a.md"]), ("pwsh -NoProfile -Command Invoke-Pester", "pwsh -NoProfile -Command Invoke-Pester", []),
    ("node --test-reporter spec --test tests/", "node --test-reporter spec --test tests/", ["tests/"])])
def test_the_options_in_front_of_a_script_are_no_part_of_what_it_reads(sample, typed, command, paths):
    (sample.root / "src").mkdir(exist_ok=True)
    assert rules._tree_words(_commands_of(command)[0], [typed], sample.root) == paths


def test_a_sweep_behind_an_option_of_its_interpreter_is_a_whole_tree_run(sample):
    typed = "pwsh -NoProfile -File tools/sweep.ps1"
    assert [take[0] for take in _takes(sample, typed, config={"repos": [{"path": ".", "sweep": typed}]})] == ["whole tree run"]
