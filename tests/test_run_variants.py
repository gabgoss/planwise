"""The small variants of a correct sample: each one refuses the check that it fools, and passes the correct one."""

import os

import pytest
import run_proofs
from check_runs import read_runs
from run_copies import open_copies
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
from run_variants import variants, weaken

WRAPPED = "# W\n\nThis paragraph is long enough that somebody broke it over two\nlines, as in most of the documents here.\n"
FILES = {"docs/a.md": "# A\n\n## Rows\n\none\n", "docs/p.md": "# P\n\n## Rows\n\nthree\n\n## Cells\n\nfour\n", "docs/names.txt": "alpha\nbeta\n", "docs/peers.txt": "alpha\nbeta\n",
         "docs/todo.md": "TODO one\n", "wrapped/w.md": WRAPPED, "flat/f.md": "# F\n\nshort\n", "src/a.py": "x = 1\n", ".gitignore": "*.log\n",
         "proof/r.md": "# P\n\n## Results\n\nTotal: 12\nVerdict: PASS\n\n- alpha\n- beta\n\n## Notes\n\nnothing\n"}


@pytest.fixture(scope="module")
def shared(tmp_path_factory):
    """A repository that no case changes."""
    return repository(tmp_path_factory.mktemp("variants") / "project", FILES)


@pytest.fixture
def bodies(tmp_path):
    (tmp_path / "bodies").mkdir()
    return tmp_path / "bodies"


def tried(repo, command, *expect, fails_on="FAIL", own=None, **more):
    """([(the id, the message, the command)], the notes) of the variants of one check. `BASE` in a command stands for the commit of today."""
    row, notes = check(command.replace("BASE", git(repo, "rev-parse", "HEAD").strip()), *expect, fails_on=fails_on, **more), []
    spec, before = plan(task(criteria=[row], **(own or {}))), reading(repo)
    with open_copies([repo], root=repo) as copies:
        found = variants(row["checks"][0], spec=spec, copies=copies, notes=notes)
    assert reading(repo) == before
    return [(one["check"], one["message"], one["command"]) for one in found], notes


ROWS = {"proves": ["docs/p.md ## Rows"]}
REMOVED = "git diff BASE -- docs | grep"

WRONG = {
    "line ends": ("Grep pattern='one$' path='docs/a.md' output_mode='content'", 'has "one"', {"fails_on": "two"}, ["CRLF line ends", "`one$`"]),
    "line ends of an absence": ("Grep pattern='^FAIL$' path='flat' output_mode='content'", "empty", {}, ["CRLF line ends", "bad input"]),
    "place": ("grep -c three docs/p.md", "= 1", {"fails_on": "two", **ROWS}, ["another part", "## Rows"]),
    "git state": ("git diff --stat -- docs/", "empty", {"fails_on": "`echo x >> docs/a.md`"}, ["does not track", "is committed"]),
    "a commit": ("git status --porcelain -- docs", "empty", {"fails_on": "`echo x >> docs/a.md`"}, ["is committed"]),
    "same bytes": ("git show HEAD:docs/a.md | cmp - docs/a.md", "exit 0", {"fails_on": "`echo x >> docs/a.md`"}, ["unchanged copy", "differ"]),
    "empty list": ("grep -vF -f docs/peers.txt docs/names.txt", "empty", {"fails_on": "zulu"}, ["empty list", "docs/peers.txt"]),
    "empty list of words": ("grep -F -f docs/peers.txt src/a.py", "empty", {"fails_on": "alpha"}, ["empty list"]),
    "line break": ("grep -rn 'old wording' wrapped", "empty", {"fails_on": "the old wording stays"}, ["a line break inside `old wording`"]),
    "removed lines": (f"{REMOVED} '^-[^-]'", "empty", {"fails_on": "a copy without `one`"}, ["a removed", "bullet", "rule", "blank line"]),
}
RIGHT = [
    ("Grep pattern='one\\r?$' path='docs/a.md' output_mode='content'", 'has "one"', {"fails_on": "two"}),
    ("Grep pattern='^FAIL\\r?$' path='flat' output_mode='content'", "empty", {}),
    ("grep -cE '^one[[:space:]]*$' docs/a.md", "= 1", {"fails_on": "two"}),
    ("sed -n '/^## Rows/,/^## /p' docs/p.md | grep -c three", "= 1", {"fails_on": "two", **ROWS}),
    ("grep -c '^## Rows' docs/p.md", "= 1", {"fails_on": "two", **ROWS}),  # the part itself
    ("git status --porcelain --untracked-files=all -- docs; git diff --name-only BASE -- docs", "empty", {"fails_on": "`echo x >> docs/a.md`"}),
    ("git show HEAD:docs/a.md | diff --strip-trailing-cr - docs/a.md", "exit 0", {"fails_on": "`echo x >> docs/a.md`"}),
    ("grep -q . docs/peers.txt && ! grep -qvF -f docs/peers.txt docs/names.txt", "exit 0", {"fails_on": "zulu"}),
    ("grep -rzlE 'old[[:space:]]+wording' wrapped", "empty", {"fails_on": "the old wording stays"}),
    ("grep -rn 'old wording' flat", "empty", {"fails_on": "the old wording stays"}),  # nobody breaks a line there
    (f"{REMOVED} '^-' | grep -v '^--- a/'", "empty", {"fails_on": "a copy without `one`"}),
    (f"{REMOVED} '^-## '", "empty", {"fails_on": "a copy without `## Rows`"}),  # it asks for headings alone
]


@pytest.mark.parametrize("name", WRONG)
def test_a_variant_refuses_the_check_that_it_fools(shared, name):
    command, expect, more, parts = WRONG[name]
    only(tried(shared, command, expect, **more)[0], "fooled", *parts)


@pytest.mark.parametrize(("command", "expect", "more"), RIGHT)
def test_a_correct_check_passes_each_variant(shared, command, expect, more):
    assert tried(shared, command, expect, **more) == ([], [])


def test_a_scope_that_the_work_changes_gets_no_trial_edit(shared, tmp_path):
    """An edit of a file that is changed already prints the same line, so only a clean file of the scope shows something."""
    own = {"outputs": [{"path": "docs/todo.md", "action": "edit"}], "changes": [{"kind": "rename", "old": "TODO", "new": "DONE"}]}
    assert tried(shared, "git status --porcelain -- docs/todo.md", 'has "docs/todo.md"', fails_on="today", own=own) == ([], [])
    only(tried(shared, "git status --porcelain -- docs", 'has "docs/todo.md"', fails_on="today", own=own)[0], "fooled", "is committed")
    dirty = repository(tmp_path / "dirty", {"docs/a.md": "one\n", "docs/b.md": "two\n"})
    write(dirty, {"docs/a.md": "three\n"})
    assert tried(dirty, "git status --porcelain -- docs/a.md", 'has "docs/a.md"') == ([], [])
    only(tried(dirty, "git status --porcelain -- docs/a.md docs/b.md", 'has "docs/a.md"')[0], "fooled", "an edit of docs/b.md that is committed")


def test_the_part_can_stand_in_holds_or_in_section(shared):
    def found(**output):
        own = {"outputs": [{"path": "docs/p.md", "action": "edit", **output}]}
        return tried(shared, "grep -c three docs/p.md", "= 1", fails_on="two", own=own)[0]
    only(found(section="## Rows"), "fooled", "another part")
    only(found(holds=[{"name": "## Rows", "criterion": "C1"}]), "fooled", "another part")
    assert found(holds=[{"name": "## Rows", "criterion": "C2"}]) == []
    assert found(holds=[{"name": "## Rows", "criterion": "C1"}, {"name": "## Cells", "criterion": "C1"}]) == []


def test_a_variant_below_a_real_link_writes_nothing(shared, tmp_path, monkeypatch):
    """A command of the plan left a link in the copy, and the copy is not put back in front of the variant."""
    behind, real = tmp_path / "behind", run_proofs.restore_copies
    write(behind, {"a.md": "mine\n", "p.md": "mine too\n", "peers.txt": "alpha\n", "names.txt": "alpha\n"})
    before, seen = reading(shared), []

    def restore(copies):
        real(copies)
        place = copies[shared] / "docs"
        os.rename(place, copies[shared] / "moved")
        link_folder(place, behind)
        seen.append(place)
    monkeypatch.setattr(run_proofs, "restore_copies", restore)
    for name in ("line ends", "place", "git state", "same bytes", "empty list", "removed lines"):
        command, expect, more, _parts = WRONG[name]
        row, notes = check(command.replace("BASE", "HEAD"), expect, **{"fails_on": "FAIL", **more}), []
        with open_copies([shared], root=shared) as copies:
            assert variants(row["checks"][0], spec=plan(task(criteria=[row])), copies=copies, notes=notes) == []
    assert seen
    assert {path.name: path.read_bytes() for path in behind.iterdir()} == {"a.md": b"mine\n", "p.md": b"mine too\n", "peers.txt": b"alpha\n", "names.txt": b"alpha\n"}
    assert reading(shared) == before


@pytest.mark.parametrize("wrong", [None, 3, [], {}, "", "x\0y", ["a"], "{n}"])
def test_no_value_of_a_wrong_form_ends_in_a_traceback(shared, wrong):
    for key in ("command", "expect", "fails_on", "proves", "reads", "folder"):
        row = {**check("grep -c 'one$' docs/a.md", "= 1", fails_on="two")["checks"][0], key: wrong}
        with open_copies([shared], root=shared) as copies:
            assert isinstance(variants(row, spec=plan(task(criteria=[{"checks": [row]}], outputs=[{"path": "docs/a.md", "action": "edit", "section": wrong, "holds": wrong}])), copies=copies), list)


def test_one_session_refuses_each_fooled_check_and_starts_nothing_twice(shared, bodies, monkeypatch):
    names = ["line ends", "place", "empty list", "line break"]
    criteria = []
    for name in names:
        command, expect, more, _parts = WRONG[name]
        criteria.append(check(command, expect, **{"fails_with": "", **more}))
    criteria.append(check("grep -c one docs/a.md", "= 1", fails_on="two", fails_with="0"))
    spec = plan(task(criteria=criteria))
    found, _notes = runs(shared, spec, bodies_dir=bodies)
    assert [(name, field) for name, _message, field in found] == [("fooled", f"task[0].criteria[{k}].checks[0].command") for k in range(4)]
    assert [row["states"]["variants"].partition(":")[0] for row in read_runs(bodies, "ABC", "S01-01")["records"]] == ["failed"] * 4 + ["passed"]
    started, real = [], run_proofs.run_one
    monkeypatch.setattr(run_proofs, "run_one", lambda *args, **more: started.append(args[0]) or real(*args, **more))
    assert runs(shared, plan(task(criteria=criteria)), bodies_dir=bodies)[0] == found
    assert started == []


# ---- the weak copies

ALL = ["empty-part", "other-number", "other-verdict", "missing-member"]


@pytest.mark.parametrize(("command", "expect", "copies", "part"), [
    ("grep -c '^## Results' proof/r.md", "= 1", ALL, "below `## Results`"),  # the case of a heading without its text
    ("grep -c 'Total: 1' proof/r.md", "= 1", ["other-number"], "`Total: 13`"),
    ("grep -cE '^Verdict: [A-Z]+' proof/r.md", "= 1", ["other-verdict"], "`Verdict: FAIL`"),
    ("grep -c '^- ' proof/r.md", ">= 1", ["missing-member"], "`- beta`"),
    ("Grep pattern='^- ' path='proof/r.md' output_mode='content'", 'has "- alpha"', ["missing-member"], "`- beta`"),
    ("grep -c 'Total: 12' proof/r.md", "= 1", [], ""),
    ("grep -cE 'Verdict: PASS|^- ' proof/r.md", "= 3", [], "")])
def test_a_weak_copy_that_still_passes_is_named(shared, command, expect, copies, part):
    row, notes, before = check(command, expect, fails_on="zulu"), [], reading(shared)
    with open_copies([shared], root=shared) as made:
        found = weaken(row["checks"][0], spec=plan(task(criteria=[row])), copies=made, notes=notes)
    assert ([one["copy"] for one in found.get("weak", ())], notes) == (copies, [])
    assert "no_copy" not in found
    assert all(one["change"].startswith("proof/r.md") for one in found.get("weak", ()))
    assert part in " ".join(one["change"] for one in found.get("weak", ()))
    assert reading(shared) == before


@pytest.mark.parametrize(("row", "part"), [
    ({"method": "Read each row", "expect": "seen", "fails_on": "a wrong row"}, "method"),
    (check("grep -rn FAIL proof", "empty", fails_on="FAIL")["checks"][0], "absence"),
    (check("grep -c short flat/f.md", "= 1", fails_on="zulu")["checks"][0], "")])
def test_a_check_without_a_weak_copy_says_why(shared, row, part):
    with open_copies([shared], root=shared) as made:
        found = weaken(row, spec=plan(task(criteria=[{"text": "Right.", "checks": [row]}])), copies=made)
    assert part in found["no_copy"] if part else found == {}


def test_a_weak_copy_below_a_real_link_writes_nothing(shared, tmp_path, monkeypatch):
    behind, real = tmp_path / "behind", run_proofs.restore_copies
    write(behind, {"r.md": FILES["proof/r.md"]})
    before, seen = reading(shared), []

    def restore(copies):
        real(copies)
        place = copies[shared] / "proof"
        os.rename(place, copies[shared] / "moved")
        link_folder(place, behind)
        seen.append(place)
    monkeypatch.setattr(run_proofs, "restore_copies", restore)
    row, notes = check("grep -c '^## Results' proof/r.md", "= 1", fails_on="zulu"), []
    with open_copies([shared], root=shared) as copies:
        assert weaken(row["checks"][0], spec=plan(task(criteria=[row])), copies=copies, notes=notes) == {}
    assert len(seen) > 1
    assert any("is a link" in note for note in notes), notes
    assert {path.name: path.read_bytes().decode() for path in behind.iterdir()} == {"r.md": FILES["proof/r.md"]}
    assert reading(shared) == before


@pytest.mark.parametrize("wrong", [None, 3, [], {}, "", "x\0y", ["a"], "{n}"])
def test_no_value_of_a_wrong_form_stops_a_weak_copy(shared, wrong):
    with open_copies([shared], root=shared) as copies:
        for key in ("command", "expect", "proves", "reads", "method"):
            row = {**check("grep -c '^## Results' proof/r.md", "= 1", fails_on="two")["checks"][0], key: wrong}
            assert isinstance(weaken(row, spec=plan(task(criteria=[{"checks": [row], "items": wrong}])), copies=copies), dict)


# ---- a number fact without a hit

def test_a_number_fact_has_to_print_0_without_a_hit(shared):
    def found(command, word="halt because 0 means that the work is done", **more):
        return runs(shared, plan(task(**more), facts=[{"id": "todos", "kind": "measured", "command": command, "on_drift": word}]))
    last = "grep -n TODO docs/todo.md | cut -d: -f1 | tail -n 1"  # it prints 1 today
    only(found(last)[0], "wrong-output", "without a hit", "facts[todos].command")
    assert found("grep -c TODO docs/todo.md") == ([], [])
    assert found(last, "halt")[0] == []  # nobody speaks of 0
    only(found(last, "halt", criteria=[check("grep -c TODO docs/todo.md", "= 0", "<= {fact:todos}", fails_on="today")])[0][-1:], "wrong-output", "without a hit")
    none, notes = found("ls docs | wc -l")
    assert none == []
    assert sum("nobody can make an input without a hit" in note for note in notes) == 1, notes
