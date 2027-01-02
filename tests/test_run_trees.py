"""The tree that the fields order: what `planned_copy` writes, where it refuses to write, and what the state `after` refuses there."""

import os

import check_runs
import plan_fields as pf
import pytest
import run_jobs
import run_trees
from run_copies import CopyError, _inside, open_copies, restore_copies
from run_records import read_runs
from run_samples import (
    check,
    git,
    guard,  # noqa: F401  -- the fixture runs for every test here
    link_folder,
    only,
    plan,
    reading,
    repository,
    runs,
    task,
    write,
)
from run_trees import planned_copy, received_copy

FILES = {"docs/a.md": "# A\n\n## Rows\n\nold_name one\n\n## Next\n\nlast\n", "docs/b.md": "old_name two\nold_name three\nfour\n", "docs/c.md": "old_name four\n",
         "docs/crlf.md": "# C\r\n\r\nold_name\r\n", "tools/count.py": "def count(rows):\n    return len(rows)\n", "backlog/IT-07-Rows.md": "---\nstatus: READY\n---\n# Rows\n",
         ".gitignore": "*.log\n"}


@pytest.fixture(autouse=True)
def without_the_bad_input(monkeypatch):
    """The samples here give any word as `fails_on`. The state `proof` has its cases in `test_run_proofs.py`."""
    monkeypatch.setattr(check_runs, "STATES", {name: state for name, state in check_runs.STATES.items() if name not in ("proof", "variants", "rows", "weak")})


@pytest.fixture(scope="module")
def shared(tmp_path_factory):
    return repository(tmp_path_factory.mktemp("trees") / "project", FILES)


@pytest.fixture
def repo(tmp_path):
    return repository(tmp_path / "project", FILES)


@pytest.fixture
def ran(monkeypatch):
    """The commands that start in a copy. They run."""
    seen, real = [], run_jobs.run_one

    def run_one(command, *args, **more):
        seen.append(command)
        return real(command, *args, **more)
    for module in (run_jobs, run_trees):
        monkeypatch.setattr(module, "run_one", run_one)
    return seen


def edits(*paths, action="edit"):
    return [{"path": path, "action": action} for path in paths]


def laid(repo, own, *before):
    """({path: the text in the copy, or None}, the changed paths) behind `planned_copy`, and the copy comes back whole."""
    spec = plan(*before, own)
    with open_copies([repo], root=repo) as copies:
        for one in before:
            planned_copy(one, spec=spec, copies=copies)
        paths = planned_copy(own, spec=spec, copies=copies)
        files = {name: copies.place(repo / name) for name in paths}
        found = {name: path.read_bytes().decode() if path.is_file() else None for name, path in files.items()}
        restore_copies(copies)
        assert copies.place(repo / "docs/b.md").read_bytes() == (repo / "docs/b.md").read_bytes()
    return found, paths


# ---- what the fields order

@pytest.mark.parametrize(("outputs", "changes", "wanted"), [
    (edits("docs/a.md", "docs/b.md"), [{"kind": "rename", "old": "old_name", "new": "new_name", "home": ["docs/a.md", "docs/b.md"]}],
     {"docs/a.md": FILES["docs/a.md"].replace("old_name", "new_name"), "docs/b.md": "new_name two\nnew_name three\nfour\n"}),
    (edits("docs/crlf.md"), [{"kind": "rename", "old": "old_name", "new": "x"}], {"docs/crlf.md": "# C\r\n\r\nx\r\n"}),
    (edits("./docs\\b.md"), [{"kind": "change text", "old": "old_name two\n old_name three", "new": "one line"}], {"docs/b.md": "one line\nfour\n"}),
    (edits("docs/a.md"), [{"kind": "remove", "old": "## Rows"}], {"docs/a.md": "# A\n\n## Next\n\nlast\n"}),
    (edits("docs/a.md"), [{"kind": "add", "new": "## Sums", "after": "## Next"}], {"docs/a.md": FILES["docs/a.md"].replace("## Next\n", "## Next\n\n## Sums\n")}),
    (edits("docs/c.md", action="delete"), [{"kind": "remove", "old": "docs/c.md"}], {"docs/c.md": None}),
    ([{"path": "docs/new/d.md", "action": "move", "moved_from": "docs/c.md"}], [{"kind": "move", "old": "docs/c.md", "new": "docs/new/d.md"}],
     {"docs/c.md": None, "docs/new/d.md": "old_name four\n"}),
    (edits("docs/a.md", "docs/b.md"), [{"kind": "move", "old": "## Rows", "new": "docs/b.md", "home": ["docs/a.md", "docs/b.md"]}],
     {"docs/a.md": "# A\n\n## Next\n\nlast\n", "docs/b.md": FILES["docs/b.md"] + "\n## Rows\n\nold_name one\n"}),
    (edits("docs/a.md"), [{"kind": "shorten", "old": "## Rows", "new": "Two rows.", "keeps": ["old_name one", "last"]}],
     {"docs/a.md": "# A\n\n## Rows\n\nTwo rows.\n\n## Next\n\nlast\n\nold_name one\n"}),
    ([{"path": "docs/r.md", "action": "create", "holds": [{"name": "# R"}, {"name": "## Rows"}]}], [], {"docs/r.md": "# R\n\n## Rows\n"}),
])
def test_the_fields_order_the_text(shared, outputs, changes, wanted):
    found, paths = laid(shared, task(outputs=outputs, changes=changes))
    assert found == wanted
    assert paths == sorted(wanted)


def test_a_folder_gets_its_replaced_texts_and_no_added_one(shared):
    changes = [{"kind": "rename", "old": "old_name", "new": "n"}, {"kind": "add", "new": "## Sums"}]
    found, _paths = laid(shared, task(outputs=edits("docs/"), changes=changes))
    assert sorted(found) == ["docs/a.md", "docs/b.md", "docs/c.md", "docs/crlf.md"]
    assert not any("Sums" in text or "old_name" in text for text in found.values())


def test_a_sample_of_a_check_takes_the_place_of_the_name_in_it(shared):
    own = task(outputs=edits("tools/count.py"), changes=[{"kind": "add", "new": "total", "after": "\"return len(rows)\""}],
               criteria=[check("grep -c 'def total' tools/count.py", "= 1", passes_on="def total(rows):")])
    text = laid(shared, own)[0]["tools/count.py"]
    assert text.count("total") == 1
    assert "def total(rows):" in text


def test_the_state_of_an_earlier_task_stays_under_that_of_the_next(shared):
    first = task(1, outputs=edits("docs/b.md"), changes=[{"kind": "rename", "old": "old_name", "new": "mid_name"}])
    second = task(2, outputs=edits("docs/b.md"), changes=[{"kind": "rename", "old": "mid_name", "new": "new_name"}])
    assert laid(shared, second, first)[0] == {"docs/b.md": "new_name two\nnew_name three\nfour\n"}


@pytest.mark.parametrize("path", ["../outside.md", "docs/../../outside.md", "ABSOLUTE", ".git/config", "docs/../.GIT/hooks/pre-commit"])
def test_a_path_that_leads_out_of_the_copies_is_refused_and_nothing_is_written(shared, tmp_path, path):
    target = tmp_path / "outside.md"
    target.write_text("mine\n", encoding="utf-8")
    own = task(outputs=[*edits("docs/b.md"), {"path": target.as_posix() if path == "ABSOLUTE" else path, "action": "create", "holds": [{"name": "x"}]}],
               changes=[{"kind": "rename", "old": "old_name", "new": "n", "home": ["docs/b.md"]}])
    with open_copies([shared], root=shared) as copies:
        with pytest.raises(CopyError, match=r"outputs\[1\]\.path"):
            planned_copy(own, spec=plan(own), copies=copies)
        assert copies.place(shared / "docs/b.md").read_bytes() == (shared / "docs/b.md").read_bytes()
        assert not list(copies.scratch.rglob("outside.md"))
    assert target.read_text(encoding="utf-8") == "mine\n"
    assert not (shared.parent / "outside.md").exists()


@pytest.mark.parametrize("action", ["edit", "create", "delete"])
def test_a_link_above_a_path_stops_the_writer_and_its_target_stays(shared, tmp_path, action):
    real = tmp_path / "real"
    write(real, {"b.md": "old_name mine\n"})
    own = task(outputs=edits("docs/b.md", action=action), changes=[{"kind": "rename", "old": "old_name", "new": "n"}])
    with open_copies([shared], root=shared) as copies:
        folder = copies.place(shared / "docs")
        folder.rename(folder.with_name("moved"))
        link_folder(folder, real)
        with pytest.raises(CopyError, match="is a link"):
            planned_copy(own, spec=plan(own), copies=copies)
        restore_copies(copies)
    assert (real / "b.md").read_bytes() == b"old_name mine\n"


@pytest.mark.skipif(os.name == "nt", reason="a link to a file needs a right on Windows")
def test_a_linked_file_stops_the_writer_too(shared, tmp_path):
    real = tmp_path / "b.md"
    real.write_text("old_name mine\n", encoding="utf-8")
    own = task(outputs=edits("docs/b.md"), changes=[{"kind": "rename", "old": "old_name", "new": "n"}])
    with open_copies([shared], root=shared) as copies:
        place = copies.place(shared / "docs/b.md")
        place.unlink()
        place.symlink_to(real)
        with pytest.raises(CopyError, match="is a link"):
            planned_copy(own, spec=plan(own), copies=copies)
    assert real.read_bytes() == b"old_name mine\n"


def test_a_second_name_of_a_real_file_keeps_its_bytes(shared, tmp_path):
    real = tmp_path / "b.md"
    real.write_bytes(b"old_name mine\n")
    own = task(outputs=edits("docs/b.md"), changes=[{"kind": "rename", "old": "old_name", "new": "n"}])
    with open_copies([shared], root=shared) as copies:
        place = _inside(copies.place(shared / "docs/b.md"), copies.scratch)
        place.unlink()
        os.link(real, place)
        planned_copy(own, spec=plan(own), copies=copies)
        assert place.read_bytes() == b"n mine\n"
    assert real.read_bytes() == b"old_name mine\n"


@pytest.mark.parametrize("wrong", [None, 3, [], {}, "", "x\0y", ["a"], "{n}"])
def test_no_value_of_a_wrong_form_ends_in_a_traceback(shared, wrong):
    outputs = [{"path": "docs/b.md", "action": wrong, "holds": wrong}, {"path": wrong, "action": "create"}, {"path": "docs/n.md", "action": "create", "holds": [wrong, {"name": wrong}]}, wrong]
    keys = ("kind", "old", "new", "after", "home", "keeps", "search", "dismiss", "cases")
    changes = [{"kind": "rename", "old": "old_name", "new": "n", "home": ["docs/b.md"], key: wrong} for key in keys]
    spec = plan(task(outputs=outputs, changes=[*changes, wrong], criteria=[check("grep -c x docs/b.md", "= 0", fails_on="y", passes_on=wrong)]), resolves=wrong)
    found, _notes = runs(shared, spec)
    assert all(isinstance(row[1], str) for row in found)


# ---- what is refused there

def test_hits_that_the_changes_leave_are_refused_with_both_numbers(shared):
    def spec(*home):
        change = {"kind": "rename", "old": "old_name", "new": "new_name", "home": list(home)}
        return plan(task(outputs=edits("docs/a.md", "docs/b.md", "docs/c.md"), changes=[change], criteria=[check("cat docs/a.md docs/b.md docs/c.md | grep -c old_name", "= 0")]))
    rows = [row for row in runs(shared, spec("docs/c.md"))[0] if row[2].endswith("command")]
    only(rows, "wrong-after", "= 0", "`3`", "old_name one", "criteria[0].checks[0].command")
    assert runs(shared, spec("docs/a.md", "docs/b.md", "docs/c.md")) == ([], [])


def test_a_stale_row_that_no_change_replaces_is_refused_unless_dismiss_names_it(shared):
    def spec(**more):
        changes = [{"kind": "change text", "old": f"old_name {word}", "new": f"new {word}", "search": "old_name t", "home": ["docs/b.md"], **more} for word in ("two",)]
        return plan(task(outputs=edits("docs/b.md", "docs/c.md"), changes=changes))
    only(runs(shared, spec())[0], "wrong-after", "docs/b.md:2", "old_name three", "task[0].changes[0].search")
    assert runs(shared, spec(dismiss=[{"path": "docs/b.md", "why": "A record"}]))[0] == []
    assert runs(shared, spec(search="old_name two"))[0] == []


def test_an_absence_check_names_the_field_that_orders_the_hit(shared):
    own = task(outputs=[{"path": "docs/r.md", "action": "create", "holds": [{"name": "## Rows of old_name"}]}],
               criteria=[check("grep -rn old_name docs/r.md", "empty", fails_on="old_name")])
    only(runs(shared, plan(own))[0], "wrong-after", "## Rows of old_name", "task[0].outputs[0].holds[0].name")


def test_a_count_of_text_that_nobody_orders_is_refused(shared):
    def spec(*names):
        return plan(task(outputs=[{"path": "docs/r.md", "action": "create", "holds": [{"name": name} for name in names]}], criteria=[check("grep -c '^## ' docs/r.md", "= 2")]))
    only(runs(shared, spec("## Rows"))[0], "wrong-after", "= 2", "`1`")
    assert runs(shared, spec("## Rows", "## Sums"))[0] == []


def test_a_runner_check_that_needs_a_commit_or_a_stage_is_refused(shared):
    def spec(command, owner):
        return plan(task(outputs=edits("docs/b.md"), changes=[{"kind": "rename", "old": "old_name", "new": "n"}], criteria=[check(command, "= 1", **({"owner": owner} if owner else {}))]))
    for command, word in (("git diff --cached --name-only | wc -l", "staged"), ("git log --oneline {base}..HEAD | wc -l", "commit")):
        only(runs(shared, spec(command, None))[0], "wrong-after", word)
        assert runs(shared, spec(command, "orchestrator"))[0] == []


def test_a_check_of_code_that_nobody_has_written_waits_for_this_task(shared, tmp_path):
    from check_runs import read_runs

    def spec(expect, result="4"):
        change = {"kind": "add", "new": "total", "cases": [{"kind": "works", "given": "docs/b.md", "result": result, "test": "C1.1"}]}
        return plan(task(outputs=edits("tools/count.py"), changes=[change], criteria=[check("python tools/count.py docs/b.md", expect)]))
    assert runs(shared, spec("= 4"), bodies_dir=tmp_path)[0] == []
    assert read_runs(tmp_path, "ABC", "S01-01")["records"][0]["states"]["after"] == "waits for this task"
    only(runs(shared, spec("= 5"))[0], "wrong-after", "`docs/b.md`", "`4`", "= 5")
    assert runs(shared, spec("= 5", result="the rows of the file"))[0] == []


def test_a_command_of_the_block_that_changes_a_later_result_is_refused(shared):
    def spec(*commands):
        return plan(task(outputs=edits("docs/b.md", "docs/c.md"), changes=[{"kind": "rename", "old": "old_name", "new": "n"}],
                         criteria=[check(command, expect, fails_on="x") for command, expect in commands]))
    make, look = ("echo x > docs/c.md", "exit 0"), ("grep -c four docs/c.md", "= 1")
    only(runs(shared, spec(make, look))[0], "wrong-after", "echo x > docs/c.md", "checks[0].command", "criteria[1]")
    assert runs(shared, spec(look, make))[0] == []


def test_a_gate_of_the_config_that_the_ordered_text_breaks_is_refused(shared):
    gate = {"kind": "lint", "paths": ["docs/**"], "command": "grep -n FIXME {path}", "expect": ["empty"]}
    config = {"repos": [{"path": ".", "gates": [gate]}]}

    def spec(new, path="docs/b.md"):
        return plan(task(outputs=edits(path, action="edit" if path == "docs/b.md" else "create"), changes=[{"kind": "change text", "old": "four", "new": new}]))
    only(runs(shared, spec("FIXME four"), config=config)[0], "wrong-after", "FIXME four", "config.repos[0].gates[0].command")
    only(runs(shared, spec("FIXME five", "docs/new.md"), config=config)[0], "wrong-after", "docs/new.md")
    assert runs(shared, spec("five"), config=config)[0] == []


def test_a_check_on_an_item_that_the_plan_closes_runs_on_the_closed_state_too(shared):
    def spec(command, expect="= 1"):
        own = task(outputs=edits("backlog/IT-07-Rows.md"), changes=[{"kind": "add", "new": "## Done"}], criteria=[check(command, expect, fails_on="x")])
        return plan(own, resolves=["IT-07"])
    config = {"_backlog_dir": shared / "backlog"}
    only(runs(shared, spec("grep -c '^# Rows' backlog/IT-07-Rows.md"), config=config)[0], "wrong-after", "IT-07", "closes")
    assert runs(shared, spec("cat backlog/IT-07-Rows.md backlog/Archive/IT-07-Rows.md 2>/dev/null | grep -c '^# Rows'"), config=config)[0] == []


def test_a_changed_word_runs_nothing_again_on_the_planned_tree_either(repo, tmp_path, ran):
    bodies = tmp_path / "bodies"
    bodies.mkdir()

    def spec(text="Rename it.", new="n"):
        return plan(task(outputs=edits("docs/b.md"), steps=[{"number": 1, "text": text}], changes=[{"kind": "rename", "old": "old_name", "new": new}],
                         criteria=[check("grep -c old_name docs/b.md", "= 0")]))
    assert runs(repo, spec(), bodies_dir=bodies)[0] == []
    assert len(ran) == 2
    assert runs(repo, spec("Rename each one."), bodies_dir=bodies)[0] == []
    assert len(ran) == 2
    assert runs(repo, spec(new="m"), bodies_dir=bodies)[0] == []
    assert len(ran) == 3


def test_a_correct_plan_with_an_output_outside_gets_a_note(shared):
    own = task(outputs=edits("../other/x.md"), criteria=[check("grep -c x ../other/x.md", "= 1")])
    found, notes = runs(shared, plan(own))
    assert not [row for row in found if row[0] == "wrong-after"]
    assert any("outputs[0].path" in note for note in notes)


# ---- the tree that the earlier tasks leave

FIRST = "ABC-S01-01-01"


def drop(path="docs/c.md", old="old_name four"):
    """An earlier task that takes a line away."""
    return task(outputs=edits(path), changes=[{"kind": "remove", "old": old}])


def sound(command, *expect, **more):
    return check(command, *expect, **{"fails_on": "a copy without `old_name`", "fails_with": "", **more})


def behind(repo, first, second, **more):
    """The findings of the second session, whose one task gets the tree of the first one."""
    return runs(repo, plan(sessions=[[first], [second]]), number=1, **more)


def test_a_check_for_a_label_that_an_earlier_task_deletes_is_refused(shared):
    only(behind(shared, drop(), task(criteria=[sound("grep -c old_name docs/c.md", ">= 1")]))[0], "wrong-received", FIRST, "criteria[0].checks[0].command")
    edit = {"outputs": edits("docs/c.md"), "changes": [{"kind": "add", "new": "five"}]}
    only(behind(shared, drop(), task(criteria=[check("grep -c old_name docs/c.md", "= 1")], **edit))[0], "wrong-received", "behind the work", FIRST)


def test_a_check_of_work_that_an_earlier_task_does_already_is_refused(shared):
    only(behind(shared, drop(), task(criteria=[check("grep -c old_name docs/c.md", "= 0")]))[0], "wrong-received", "already", FIRST)


@pytest.mark.parametrize(("own", "parts"), [
    ({"outputs": edits("docs/b.md"), "changes": [{"kind": "change text", "old": "old_name two", "new": "two"}]}, ["changes[0].old", "`old`"]),
    ({"outputs": edits("docs/b.md"), "changes": [{"kind": "add", "new": "five", "after": "old_name two"}]}, ["changes[0].after", "`after`"]),
    ({"steps": [{"number": 1, "text": "Read it.", "reads": [{"path": "docs/b.md", "part": '"old_name two"'}]}]}, ["steps[0].reads[0].part", "`part`"])])
def test_a_text_that_an_earlier_task_takes_away_is_refused(shared, own, parts):
    only(behind(shared, drop("docs/b.md", "old_name two"), task(**own))[0], "wrong-received", FIRST, *parts)
    assert behind(shared, drop("docs/b.md", "four"), task(**own))[0] == []  # it takes another line away


def test_a_text_that_an_earlier_task_adds_already_is_refused(shared):
    def adds(new, after):
        return task(outputs=edits("docs/a.md"), changes=[{"kind": "add", "new": new, "after": after}])
    only(behind(shared, adds("- five", "## Rows"), adds("- five", "## Rows"))[0], "wrong-received", FIRST, "already", "changes[0].new")
    assert behind(shared, adds("- five", "## Rows"), adds("- five", "## Next"))[0] == []  # another list
    assert behind(shared, adds("- five", "## Rows"), adds("- six", "## Rows"))[0] == []


def test_a_file_that_no_task_writes_is_refused_there(shared):
    own = {"outputs": edits("docs/new.md", action="create"), "changes": [{"kind": "add", "new": "old_name five"}]}
    only(behind(shared, drop(), task(criteria=[check("grep old_name docs/c.md docs/nowhere.md", 'has "old_name"')]))[0], "wrong-received", "docs/nowhere.md", "no task")
    found, _notes = behind(shared, drop(), task(criteria=[check("grep old_name docs/c.md docs/new.md", 'has "old_name five"')], **own))
    assert found == []  # its own task writes the file


def test_a_module_that_no_task_writes_is_refused_there(shared):
    def found(**own):
        row = check("python -c 'import tools.ledger_rows'", "exit 0", reads=["docs/c.md"])
        return [one for one in behind(shared, drop(), task(criteria=[row], **own))[0] if one[0] == "wrong-received"]
    only(found(), "wrong-received", "tools.ledger_rows", "no task")
    assert found(outputs=edits("tools/ledger_rows.py", action="create"), changes=[{"kind": "add", "new": "def rows():"}]) == []


def test_a_program_of_an_earlier_task_that_nobody_has_written_proves_nothing(shared, tmp_path):
    first = task(outputs=edits("tools/count.py"), changes=[{"kind": "add", "new": "def total(rows):"}])
    assert behind(shared, first, task(criteria=[check("python tools/count.py", 'has "12"')]), bodies_dir=tmp_path)[0] == []
    assert read_runs(tmp_path, "ABC", "S01-02")["records"][0]["states"]["received"] == f"waits for {FIRST}"


def test_a_call_whose_time_is_over_says_so_and_the_next_one_goes_on(shared, tmp_path, monkeypatch):
    def call():
        first = task(outputs=edits("docs/c.md"), changes=[{"kind": "rename", "old": "old_name", "new": "new_name"}])
        return behind(shared, first, task(criteria=[sound("grep -c new_name docs/c.md", "= 1")]), bodies_dir=tmp_path)[0]
    with monkeypatch.context() as short:
        short.setattr(run_jobs, "CALL_SECONDS", 0)
        only(call(), "not-finished", "earlier tasks leave")
    assert read_runs(tmp_path, "ABC", "S01-02")["records"][0]["states"]["received"] == "not finished"
    assert call() == []


def test_a_check_that_waited_runs_there_and_starts_nothing_twice(repo, tmp_path, ran):
    bodies = tmp_path / "bodies"
    bodies.mkdir()

    def call(new):
        first = task(outputs=edits("docs/c.md"), changes=[{"kind": "rename", "old": "old_name", "new": new}])
        found = behind(repo, first, task(criteria=[sound("grep -c 'name four' docs/c.md", "= 1")]), bodies_dir=bodies)
        row, started = read_runs(bodies, "ABC", "S01-02")["records"][0], list(ran)
        ran.clear()
        return found[0], row["states"], started
    found, states, started = call("new name")
    assert (found, states["today"], states["received"], bool(started)) == ([], f"waits for {FIRST}", "passed", True)
    assert call("new name")[2] == []
    assert call("next name")[2] != []  # a changed `new` of the earlier task


def test_a_check_on_a_file_that_only_a_run_decides_still_waits(shared, tmp_path):
    first = task(outputs=[{"path": "docs/made.md", "action": "create", "made_by": "python tools/count.py", "holds": [{"name": "Rows", "kind": "column"}]}])
    found, notes = behind(shared, first, task(criteria=[check("grep -c zulu docs/made.md", "= 0"), check("grep -c Rows docs/made.md", "= 9")]), bodies_dir=tmp_path)
    assert found == []
    record = read_runs(tmp_path, "ABC", "S01-02")
    assert [row["states"]["received"] for row in record["records"]] == [f"waits for {FIRST}"] * 2
    assert record["counts"]["not_run"] == 2
    assert sum(f"waits for {FIRST}" in note for note in notes) == 2


def test_a_line_that_the_writer_of_a_new_file_may_add_is_no_fault(shared):
    first = task(outputs=[{"path": "docs/new.md", "action": "create", "holds": [{"name": "## Rows"}]}])
    assert behind(shared, first, task(criteria=[check("grep -c zulu docs/new.md", "= 3"), check("grep -c zulu docs/new.md", "= 0")]))[0] == []
    only(behind(shared, first, task(criteria=[check("grep -c '^## Rows' docs/new.md", ">= 1")]))[0], "wrong-received", "already")


def test_a_sprint_that_stands_on_disk_only_is_compared_too(repo, tmp_path):
    def sprint(number, own):
        return plan(sprints=[{"number": number, "name": "Rows", "purpose": "Count rows", "sessions": [{"number": 1, "name": "Part1", "objective": "Count", "tasks": [own]}]}])
    old, folder = sprint(1, drop()), tmp_path / "plan"
    pf.derive(old, repo, config={})
    write(folder / "Sprint-01-Rows/Session-01-Part1", {"ABC-S01-01-Fields.json": pf.session_copy(old, old["sprints"][0]["sessions"][0], root=repo)})
    (folder / "Sprint-01-Rows/Session-02-Old").mkdir()

    def later():
        return sprint(2, task(criteria=[sound("grep -c old_name docs/c.md", ">= 1")]))
    assert runs(repo, later())[0] == []
    found, notes = runs(repo, later(), plan_dir=folder)
    only(found, "wrong-received", FIRST)
    assert any("version 1" in note and note.startswith("1 session") for note in notes), notes
    write(folder / "Sprint-01-Rows/Session-01-Part1", {"ABC-S01-01-Fields.json": "{"})
    found, notes = runs(repo, later(), plan_dir=folder)
    assert found == []
    assert any("older sprints" in note for note in notes), notes


def test_the_copy_holds_the_work_of_each_earlier_task(shared, tmp_path):
    first = task(1, outputs=[*edits("docs/c.md"), {"path": "docs/made.md", "action": "create", "made_by": "python tools/count.py", "holds": [{"name": "Rows", "kind": "column"}]}],
                 changes=[{"kind": "remove", "old": "old_name four", "home": ["docs/c.md"]}])
    second = task(2, outputs=edits("docs/c.md"), changes=[{"kind": "add", "new": "five"}])
    third = task(3, outputs=edits("docs/b.md"), criteria=[sound("grep -c five docs/c.md", "= 1"), sound("grep -c Rows docs/made.md", ">= 1")])
    spec, before = plan(first, second, third, task(4, outputs=edits("docs/other.md", action="create"))), reading(shared)
    with open_copies([shared], root=shared) as copies:
        assert received_copy(first, spec=spec, copies=copies) == []
        assert received_copy(third, spec=spec, copies=copies) == ["docs/c.md", "docs/made.md"]
        assert copies.place(shared / "docs/c.md").read_bytes().decode().split() == ["five"]
        assert "| Rows |" in copies.place(shared / "docs/made.md").read_bytes().decode()
        restore_copies(copies)
        assert copies.place(shared / "docs/c.md").read_bytes() == (shared / "docs/c.md").read_bytes()
        with pytest.raises(CopyError):
            received_copy(task(9), spec=spec, copies=copies)
        outside = tmp_path / "behind"
        write(outside, {"c.md": "old_name four\n"})
        os.rename(copies[shared] / "docs", copies[shared] / "moved")
        link_folder(copies[shared] / "docs", outside)
        with pytest.raises(CopyError, match="is a link"):
            received_copy(third, spec=spec, copies=copies)
        assert {path.name: path.read_bytes() for path in outside.iterdir()} == {"c.md": b"old_name four\n"}
    assert reading(shared) == before


@pytest.mark.parametrize("wrong", [None, 3, [], {}, "", "x\0y", ["a"], "{n}"])
def test_no_value_of_a_wrong_form_ends_the_comparison(shared, wrong):
    change = {"kind": "change text", "old": "old_name two", "new": "two", "after": "four", "home": ["docs/b.md"]}
    reads = {"path": "docs/b.md", "part": "## Rows"}
    for key in ("kind", "old", "new", "after", "path", "part"):
        own = task(outputs=edits("docs/b.md"), changes=[{**change, **({key: wrong} if key in change else {})}],
                   steps=[{"number": 1, "text": "Read it.", "reads": [{**reads, **({key: wrong} if key in reads else {})}]}])
        assert isinstance(behind(shared, drop("docs/b.md", "four"), own)[0], list)


def test_the_tests_read_the_repository_that_they_made(shared):
    assert pf.repository_of(shared) == shared
    assert git(shared, "status", "--porcelain") == ""
