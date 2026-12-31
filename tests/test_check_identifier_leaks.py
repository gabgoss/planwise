"""Controls for scripts/check_identifier_leaks.py.

Every identifier below is invented. The plans-index lookup reads a fixture
index the test writes under its own temp directory, so the test passes in a
plugin-only checkout that has no plans index of its own.
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts" / "check_identifier_leaks.py"

# Two rows, one invented abbreviation (XYZ). QRS is absent on purpose.
INDEX = """# Plans

| Abbrev | Name | Status | Created | Last Updated | Path |
|--------|------|--------|---------|--------------|------|
| XYZ | Fixture Plan (Exec) | ACTIVE | 2026-01-01 | 2026-01-02 | Fixture/Exec-XYZ/ |
| XYZ | Fixture Plan (Meta / Discovery) | COMPLETE | 2026-01-01 | 2026-01-02 | Fixture/Meta-XYZ/ |
"""

# Positive input. The inline-defined label carries its own definition, so no family flags it.
CLEAN = "A plain sentence about leaks.\nKeep it conservative (R1: the tuples stay on the residual).\n"


def run(*args, cwd=None, env=None):
    return subprocess.run(
        [sys.executable, "-B", str(SCRIPT), *map(str, args)],
        capture_output=True, text=True, encoding="utf-8", check=False, cwd=cwd, env=env,
    )


@pytest.fixture
def index(tmp_path):
    path = tmp_path / "00-Index-Plans.md"
    path.write_text(INDEX, encoding="utf-8")
    return path


def write(tmp_path, name, text):
    path = tmp_path / "subject" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_positive_clean_file_exits_0_and_the_inline_label_stays_unflagged(tmp_path, index):
    subject = write(tmp_path, "clean.md", CLEAN)
    result = run(subject, "--plans-index", index)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "R1" not in result.stdout
    assert "leak=0 sample=0 candidate=0" in result.stdout


MUTATIONS = [
    # Bucket "anything else": a lesson id in citation spelling.
    ("see LL-123", "external-id", "candidate", 1),
    # Bucket "anything else": an identifier glued into a file name.
    ("see notes-PLGInventory.md", "external-id", "candidate", 1),
    # Bucket "anything else": a resolved sprint reference.
    ("customization until Sprint-04", "structure-name", "candidate", 1),
    # Bucket "anything else": an abbreviation the plans index lists.
    ("see XYZ-S01-01-Notes.md", "plan-abbrev", "leak", 1),
    # Bucket "plugin's own scaffold vocabulary": an abbreviation the index does not list.
    ("see QRS-S01-01-Notes.md", "plan-abbrev", "sample", 0),
    # Bucket "anything else": a review-finding citation.
    ("fixed per (Finding F5)", "review-finding", "candidate", 1),
    # Bucket "anything else": a backlog id in citation spelling.
    ("see BB-123", "external-id", "candidate", 1),
    # Bucket "anything else": a decision id.
    ("see D-12 for why", "external-id", "candidate", 1),
    # Bucket "anything else": a session name outside any exempt zone.
    ("handled in Session-02", "structure-name", "candidate", 1),
    # Bucket "anything else": a closeout-review citation.
    ("see the closeout review", "review-finding", "candidate", 1),
]


@pytest.mark.parametrize(("defect", "family", "verdict", "code"), MUTATIONS)
def test_mutation_one_defect_is_named_with_family_and_class(tmp_path, index, defect, family, verdict, code):
    subject = write(tmp_path, "mutated.md", CLEAN + defect + "\n")
    result = run(subject, "--plans-index", index)
    assert result.returncode == code, result.stdout + result.stderr
    assert f"mutated.md:3: [{family}] {verdict}:" in result.stdout
    assert "R1" not in result.stdout


def test_review_finding_matches_across_a_line_break(tmp_path, index):
    # Bucket "anything else": a finding citation wrapped at the column limit.
    subject = write(tmp_path, "wrapped.md", CLEAN + "see closeout Finding\nF1 for why\n")
    result = run(subject, "--plans-index", index)
    assert result.returncode == 1
    assert "wrapped.md:3: [review-finding] candidate: Finding F1" in result.stdout


def test_without_plans_index_a_plan_abbrev_hit_is_an_unclassified_candidate(tmp_path):
    subject = write(tmp_path, "mutated.md", CLEAN + "see XYZ-S01-01-Notes.md\n")
    result = run(subject)
    assert result.returncode == 1
    assert "[plan-abbrev] candidate: XYZ-S01-01-" in result.stdout


def test_generic_placeholders_never_match(tmp_path, index):
    text = CLEAN + "{Abbrev}-S01-01-{Topic}.md under {Sprint-N} and BLI-{NNN}\n"
    subject = write(tmp_path, "placeholders.md", text)
    result = run(subject, "--plans-index", index)
    assert result.returncode == 0, result.stdout


def test_exempt_zone_prints_its_count_and_a_mistyped_zone_prints_zero(tmp_path, index):
    zone = tmp_path / "subject" / "templates"
    zone.mkdir(parents=True)
    (zone / "sample.md").write_text("Sprint-01-{Name}\nSession-01-{Name}\n", encoding="utf-8")
    write(tmp_path, "clean.md", CLEAN)
    root = tmp_path / "subject"
    good = run(root, "--plans-index", index, "--exempt", zone)
    assert good.returncode == 0, good.stdout
    assert f"zone {zone}: external-id=0 structure-name=2" in good.stdout
    mistyped = tmp_path / "subject" / "template"
    bad = run(root, "--plans-index", index, "--exempt", mistyped)
    assert bad.returncode == 1
    assert f"zone {mistyped}: external-id=0 structure-name=0" in bad.stdout
    assert "[structure-name] candidate: Sprint-0" in bad.stdout


@pytest.mark.parametrize("case", ["missing-path", "no-args", "missing-index", "empty-index"])
def test_usage_and_unreadable_input_exit_2(tmp_path, case):
    subject = write(tmp_path, "clean.md", CLEAN)
    if case == "missing-path":
        result = run(tmp_path / "absent.md")
    elif case == "no-args":
        result = run()
    elif case == "missing-index":
        result = run(subject, "--plans-index", tmp_path / "absent-index.md")
    else:
        empty = tmp_path / "empty-index.md"
        empty.write_text("# Plans\n\nNo table here.\n", encoding="utf-8")
        result = run(subject, "--plans-index", empty)
    assert result.returncode == 2, result.stdout + result.stderr


@pytest.mark.parametrize("name", ["tool.py", "page.template"])
def test_directory_walk_reads_files_that_are_not_markdown(tmp_path, index, name):
    write(tmp_path, name, "# see LL-123\n")
    result = run(tmp_path / "subject", "--plans-index", index)
    assert result.returncode == 1, result.stdout + result.stderr
    assert f"{name}:1: [external-id] candidate: LL-1" in result.stdout


def test_clean_word_closeout_reviewer_is_not_flagged(tmp_path, index):
    # The clean twin of the closeout-review row: the pattern ends on a word boundary.
    subject = write(tmp_path, "reviewer.md", CLEAN + "ask the closeout reviewer\n")
    result = run(subject, "--plans-index", index)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize(
    "case",
    [
        "right-count",
        "wrong-count",
        "wrong-count-with-other-hits",
        "mistyped-zone",
        "other-family-in-limited-zone",
        "unknown-family",
    ],
)
def test_zone_expectation(tmp_path, index, case):
    zone = tmp_path / "subject" / "templates"
    zone.mkdir(parents=True)
    sample = "Sprint-01-{Name}\nSession-01-{Name}\n"
    (zone / "sample.md").write_text(sample + ("see LL-123\n" if case == "other-family-in-limited-zone" else ""), encoding="utf-8")
    write(tmp_path, "clean.md", CLEAN)
    if case == "wrong-count-with-other-hits":
        write(tmp_path, "leaky.md", CLEAN + "see LL-123\n")
    root = tmp_path / "subject"
    typed = {
        "right-count": f"{zone}=structure-name:2",
        "wrong-count": f"{zone}=structure-name:3",
        "wrong-count-with-other-hits": f"{zone}=structure-name:3",
        "mistyped-zone": f"{root / 'template'}=structure-name:2",
        "other-family-in-limited-zone": f"{zone}=structure-name:2",
        "unknown-family": f"{zone}=no-such-family:2",
    }[case]
    result = run(root, "--plans-index", index, "--exempt", typed)
    out = result.stdout + result.stderr
    if case == "right-count":
        assert result.returncode == 0, out
        assert "expected" not in result.stdout
        assert f"zone {zone}: structure-name=2 total=2" in result.stdout
    elif case == "wrong-count":
        assert result.returncode == 3, out
        assert f"zone {zone}: expected 3, found 2" in result.stdout
    elif case == "wrong-count-with-other-hits":
        assert result.returncode == 3, out
        assert "leaky.md:3: [external-id] candidate: LL-1" in result.stdout
        assert f"zone {zone}: expected 3, found 2" in result.stdout
    elif case == "mistyped-zone":
        assert result.returncode == 3, out
        assert f"zone {root / 'template'}: expected 2, found 0" in result.stdout
    elif case == "other-family-in-limited-zone":
        assert result.returncode == 1, out
        assert "sample.md:3: [external-id] candidate: LL-1" in result.stdout
        assert "expected" not in result.stdout
    else:
        assert result.returncode == 2, out


# Diff mode. Every repo is built under tmp_path, with line-ending conversion off and the identity passed by -c.
SUB = "plugins/planwise"
A = f"{SUB}/references/a.md"
B = f"{SUB}/references/b.md"
OLD = f"{SUB}/references/old.md"
NEW = f"{SUB}/references/new.md"
BAD = "see LL-123\n"
GIT = ["git", "-c", "core.autocrlf=false", "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
EXTRA = r"(^|[^A-Za-z0-9])R[1-8]([ :.)]|$)"
BODY = "".join(f"line {n} of a longer paragraph\n" for n in range(1, 9))


def git(repo, *args):
    done = subprocess.run([*GIT, "-C", str(repo), *args], capture_output=True, text=True, encoding="utf-8", check=False)
    assert done.returncode == 0, done.stderr
    return done.stdout


def put(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def make_repo(root, files):
    """Commit ``files`` as the base of a new repo and name that commit ``base``."""
    root.mkdir(parents=True, exist_ok=True)
    git(root, "init", "-q")
    for name, text in files.items():
        put(root / name, text)
    git(root, "add", "-A")
    git(root, "commit", "-qm", "base")
    git(root, "branch", "base")
    return root


def diff_args(root, *more):
    return [root / SUB, "--diff", "base", *more]


def case_committed(tmp_path, bad):
    root = make_repo(tmp_path / "r", {A: "one\n"})
    put(root / A, "one\n" + (BAD if bad else "clean\n"))
    git(root, "commit", "-qam", "edit")
    return diff_args(root), None, "[external-id]"


def case_staged(tmp_path, bad):
    root = make_repo(tmp_path / "r", {A: "one\n"})
    put(root / A, "one\n" + (BAD if bad else "clean\n"))
    git(root, "add", "-A")
    return diff_args(root), None, "[external-id]"


def case_unstaged(tmp_path, bad):
    root = make_repo(tmp_path / "r", {A: "one\n"})
    put(root / A, "one\n" + (BAD if bad else "clean\n"))
    return diff_args(root), None, "[external-id]"


def case_untracked(tmp_path, bad):
    root = make_repo(tmp_path / "r", {A: "one\n"})
    put(root / B, BAD if bad else "clean\n")
    return diff_args(root), None, "[external-id]"


def case_deletion(tmp_path, bad):
    # The deleted file holds an old bad line. Only an added line may fail the run.
    root = make_repo(tmp_path / "r", {A: "one\n", OLD: BAD})
    git(root, "rm", "-q", OLD)
    if bad:
        put(root / A, "one\n" + BAD)
    return diff_args(root), None, "[external-id]"


def case_rename(tmp_path, bad):
    # The renamed file holds an old bad line and is run on the folder.
    root = make_repo(tmp_path / "r", {OLD: BAD + BODY})
    git(root, "mv", OLD, NEW)
    if bad:
        put(root / NEW, BAD + BODY + BAD.replace("123", "456"))
    return diff_args(root), None, "[external-id]"


def case_two_families(tmp_path, bad):
    root = make_repo(tmp_path / "r", {A: "one\n"})
    added = "see LL-123\nuntil Sprint-04\n" if bad else "fixed per (Finding F5)\n"
    put(root / A, "one\n" + added)
    more = ("--family", "external-id", "--family", "structure-name")
    return diff_args(root, *more), None, ("[external-id]", "[structure-name]")


def case_wrapped_match(tmp_path, bad):
    # The match spans lines 1 and 2. The bad twin changes only the second half.
    root = make_repo(tmp_path / "r", {A: "see closeout Finding\nF1 for why\nthree\n"})
    put(root / A, "see closeout Finding\nF1 for why again\nthree\n" if bad else "see closeout Finding\nF1 for why\nfour\n")
    return diff_args(root), None, "[review-finding]"


def case_outer_repo_ignores_nested(tmp_path, bad):
    outer = make_repo(tmp_path / "outer", {".gitignore": "cloned/\n", "x.txt": "x\n"})
    nested = make_repo(outer / "cloned", {A: "one\n"})
    put(nested / A, "one\n" + (BAD if bad else "clean\n"))
    return ["cloned/" + SUB, "--diff", "base"], outer, "[external-id]"


def case_path_with_a_space(tmp_path, bad):
    root = make_repo(tmp_path / "r", {A: "one\n"})
    put(root / SUB / "new folder" / "b c.md", BAD if bad else "clean\n")
    return diff_args(root), None, "[external-id]"


def peer_commit_repo(tmp_path, added):
    # A peer lands a bad line on the base after this branch left it. The merge base excludes it.
    root = make_repo(tmp_path / "r", {A: "one\n"})
    git(root, "checkout", "-q", "base")
    put(root / A, "one\n" + BAD)
    git(root, "commit", "-qam", "peer")
    git(root, "checkout", "-q", "-b", "work", "base~1")
    put(root / B, "two\n" + added)
    git(root, "add", "-A")
    return root


def case_peer_commit_on_the_base(tmp_path, bad):
    root = peer_commit_repo(tmp_path, BAD if bad else "clean\n")
    return diff_args(root), None, "[external-id]"


def case_peer_commit_with_expect_files(tmp_path, bad):
    # Only the session's file counts. A diff against the base tip would also count the peer's file.
    root = peer_commit_repo(tmp_path, "clean\n")
    return diff_args(root, "--expect-files", "2" if bad else "1"), None, "files: expected 2, found 1"


def case_file_named_with_an_id_prefix(tmp_path, bad):
    # The name matches the glued-prefix pattern. Only file text is scanned, so the name never counts.
    root = make_repo(tmp_path / "r", {A: "one\n"})
    put(root / SUB / "references" / "LLNotes.md", "clean text\n")
    if bad:
        put(root / A, "one\n" + BAD)
    return diff_args(root), None, "[external-id]"


def case_py_file(tmp_path, bad):
    root = make_repo(tmp_path / "r", {A: "one\n"})
    put(root / SUB / "scripts" / "x.py", "# see LL-123\n" if bad else "# fine\n")
    return diff_args(root), None, "[external-id]"


def case_template_file(tmp_path, bad):
    root = make_repo(tmp_path / "r", {A: "one\n"})
    put(root / SUB / "templates" / "x.template", "see LL-123\n" if bad else "fine\n")
    return diff_args(root), None, "[external-id]"


def case_extra_regex(tmp_path, bad):
    root = make_repo(tmp_path / "r", {A: "one\n"})
    put(root / A, "one\n" + ("as R3 requires\n" if bad else "as R9 requires\n"))
    return diff_args(root, "--extra", EXTRA), None, "[extra]"


def case_expect_files(tmp_path, bad):
    root = make_repo(tmp_path / "r", {A: "one\n", B: "two\n"})
    put(root / A, "one\nclean\n")
    put(root / B, "two\nclean\n")
    return diff_args(root, "--expect-files", "1" if bad else "2"), None, "files: expected 1, found 2"


def case_gitlink_path(tmp_path, bad):
    # A changed path with no text to read (a gitlink over an empty folder) must not stop the run.
    # Its sibling file is still scanned, and the gitlink still counts as a changed file.
    root = make_repo(tmp_path / "r", {A: "one\n"})
    head = git(root, "rev-parse", "HEAD").strip()
    (root / SUB / "vendored").mkdir(parents=True)
    git(root, "update-index", "--add", "--cacheinfo", f"160000,{head},{SUB}/vendored")
    if bad:
        put(root / A, "one\n" + BAD)
    return diff_args(root, "--expect-files", "2" if bad else "1"), None, "[external-id]"


DIFF_CASES = {
    "gitlink-path": case_gitlink_path,
    "committed": case_committed,
    "staged": case_staged,
    "unstaged": case_unstaged,
    "untracked": case_untracked,
    "deletion": case_deletion,
    "rename": case_rename,
    "two-families": case_two_families,
    "wrapped-match": case_wrapped_match,
    "outer-repo-ignores-nested": case_outer_repo_ignores_nested,
    "path-with-a-space": case_path_with_a_space,
    "peer-commit-on-the-base": case_peer_commit_on_the_base,
    "peer-commit-with-expect-files": case_peer_commit_with_expect_files,
    "file-named-with-an-id-prefix": case_file_named_with_an_id_prefix,
    "py-file": case_py_file,
    "template-file": case_template_file,
    "extra-regex": case_extra_regex,
    "expect-files": case_expect_files,
}


@pytest.mark.parametrize("bad", [True, False], ids=["bad", "clean"])
@pytest.mark.parametrize("case", list(DIFF_CASES))
def test_diff_change(tmp_path, case, bad):
    args, cwd, needles = DIFF_CASES[case](tmp_path, bad)
    result = run(*args, cwd=cwd)
    out = result.stdout + result.stderr
    assert result.returncode == (1 if bad else 0), out
    assert "diff base (merge base " in result.stdout, out
    if bad:
        for needle in [needles] if isinstance(needles, str) else needles:
            assert needle in result.stdout, out
    else:
        assert "] candidate:" not in result.stdout, out
        assert "expected" not in result.stdout, out


def build_usage_case(tmp_path, case):
    root = make_repo(tmp_path / "r", {A: "one\n"})
    if case == "bad-base":
        return diff_args(root)[:2] + ["no-such-ref"]
    if case == "bad-path":
        return [root / SUB / "nowhere.md", "--diff", "base"]
    if case == "bad-regex":
        return diff_args(root, "--extra", "(unclosed")
    if case == "bad-family":
        return diff_args(root, "--family", "no-such-family")
    if case == "paths-of-two-repos":
        other = make_repo(tmp_path / "r2", {A: "one\n"})
        return [root / SUB, other / SUB, "--diff", "base"]
    if case == "regex-matching-the-empty-string":
        return diff_args(root, "--extra", "x*")
    if case == "regex-matching-whitespace-alone":
        return diff_args(root, "--extra", r"\s{3,}")
    if case == "expected-zone-count-with-diff":
        return diff_args(root, "--exempt", f"{root / SUB / 'references'}=structure-name:1")
    return [root / SUB, "--expect-files", "1"]


@pytest.mark.parametrize(
    "case",
    [
        "bad-base",
        "bad-path",
        "bad-regex",
        "bad-family",
        "paths-of-two-repos",
        "regex-matching-the-empty-string",
        "regex-matching-whitespace-alone",
        "expected-zone-count-with-diff",
        "expect-files-without-diff",
    ],
)
def test_diff_usage_exits_2(tmp_path, case):
    result = run(*build_usage_case(tmp_path, case))
    assert result.returncode == 2, result.stdout + result.stderr


def test_exempt_zone_can_name_the_extra_family(tmp_path):
    # The zone hides the caller's own pattern and nothing else: the built-in hit beside it is still reported.
    root = make_repo(tmp_path / "r", {A: "one\n"})
    zone = root / SUB / "templates"
    put(zone / "t.md", "as R3 requires\nsee LL-123\n")
    result = run(root / SUB, "--extra", EXTRA, "--exempt", f"{zone}=extra")
    out = result.stdout + result.stderr
    assert result.returncode == 1, out
    assert "t.md:2: [external-id]" in result.stdout, out
    assert "[extra]" not in result.stdout, out
    assert "extra=1" in result.stdout, out


def test_diff_extra_ignores_an_unchanged_line_below_an_added_one(tmp_path):
    # The example pattern may take the line break before its name, so a match can start on the added line above.
    root = make_repo(tmp_path / "r", {A: "R3 stays\n"})
    put(root / A, "clean added\nR3 stays\n")
    result = run(*diff_args(root, "--extra", EXTRA))
    assert result.returncode == 0, result.stdout + result.stderr


def test_diff_ignores_the_callers_git_environment(tmp_path):
    root = make_repo(tmp_path / "r", {A: "one\n"})
    other = make_repo(tmp_path / "other", {A: "one\n"})
    put(root / A, "one\n" + BAD)
    env = {**os.environ, "GIT_DIR": str(other / ".git"), "GIT_WORK_TREE": str(other)}
    result = run(*diff_args(root), env=env)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "[external-id]" in result.stdout


# The two private families. Every user, git name and mail address is invented, and the child reads the names from its
# own environment and its own git config, never from the machine that runs the test.
QUIET = (
    "lines outside zones: external-id=0 structure-name=0 plan-abbrev=0 review-finding=0\n"
    "summary: 1 files scanned, 0 binary skipped; leak=0 sample=0 candidate=0\n"
)


def machine(tmp_path, name="Jane Invented", email="jinvented@example.invalid", user="sysinvented"):
    """Return the environment of a machine with this git name, mail address and system user."""
    config = tmp_path / "machine.gitconfig"
    config.write_text("", encoding="utf-8")
    for key, value in (("user.name", name), ("user.email", email)):
        if value is not None:
            subprocess.run(["git", "config", "--file", str(config), key, value], check=True)
    return {
        **os.environ, "GIT_CONFIG_GLOBAL": str(config), "GIT_CONFIG_NOSYSTEM": "1",
        "USERNAME": user, "USER": user, "LOGNAME": user,
    }


def private(tmp_path, text, *families, env=None):
    subject = write(tmp_path, "subject.md", text)
    more = [part for family in families for part in ("--family", family)]
    return run(subject, *more, env=env or machine(tmp_path))


def test_home_path_reports_a_real_user_folder(tmp_path):
    result = private(tmp_path, CLEAN + "write /home/jdoe/plan.md\n", "home-path")
    assert result.returncode == 1, result.stdout + result.stderr
    assert "subject.md:3: [home-path] candidate: /home/\n" in result.stdout
    assert "jdoe" not in result.stdout + result.stderr


@pytest.mark.parametrize(
    "text",
    [
        "C:/Users/jdoe/x", r"C:\Users\jdoe\x", r"C:\\Users\\jdoe\\x", r"c:\users\jdoe", r"D:\Users/jdoe",
        "/c/Users/jdoe", "/mnt/c/Users/jdoe", "file:///C:/Users/jdoe", r"\\?\C:\Users\jdoe",
        "/Users/jdoe/x", r"\Users\jdoe\x", r"\\Users\\jdoe\\x",
        "/home/jdoe", r"\home\jdoe", r"\\home\\jdoe", r"\/home\/jdoe", "file:///home/jdoe",
        "`/home/jdoe`", "(/home/jdoe)", "<code>/home/jdoe", "host:/home/jdoe", "+/home/jdoe", "HOME=/home/jdoe",
        "/home/j", "/home/j.doe", "/home/j+doe", "/home/jos\u00e9", "/home/\u00e9mile", "/home/_svc",
        "C:/Users/Jane Doe/x", "/home/user2", "/home/user-data", "/home/username.old", "/home/meg", "/home/user/a /home/jdoe",
        r"\\wsl$\Debian\home\jdoe\x", r"\\\\wsl$\\Debian\\home\\jdoe", r"\\wsl.localhost\Ubuntu-22.04\home\jdoe", "//wsl.localhost/Debian/home/jdoe", r"\\WSL$\Debian\home\jdoe",
    ],
)
def test_home_path_forms_that_count(tmp_path, text):
    result = private(tmp_path, text + "\n", "home-path")
    assert result.returncode == 1, result.stdout + result.stderr
    assert "home-path=1\n" in result.stdout
    assert "doe" not in result.stdout.lower()


@pytest.mark.parametrize(
    "text",
    [
        "/homework/x", "/Users", "/Users/", "/home", "/home/", "/home/ x", "C:/Users", "C:\\Users\\", "/Usersx/jdoe",
        "docs/home/page.md", "./home/page", "../Users/list.ts", "~/home/x", "{root}/home/x", "**/home/x",
        "https://example.com/home/page", "http://home/page", "GET /users/list", "/home/*/x", "/home/.../x", "/home/[a-z]+",
        r"'/home/\n'", r"'/Users\n'", "/home/$(whoami)/x", "/home/${USER}/x", "~jdoe/x", "/etc/home.d/jdoe",
        r"\\wsl$\Debian\home\user", r"\\wsl$\Debian\etc\jdoe", r"\\server\home\jdoe",
    ],
)
def test_home_path_forms_that_do_not_count(tmp_path, text):
    result = private(tmp_path, text + "\n", "home-path")
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("email", ["123456+handle7@users.noreply.github.com", "handle7@users.noreply.github.com", "handle7+planner@example.invalid"])
def test_user_name_knows_the_handle_of_an_address_with_a_plus(tmp_path, email):
    env = machine(tmp_path, email=email)
    result = private(tmp_path, "by handle7 in handle7/planner\n", "user-name", env=env)
    assert result.returncode == 1 and "handle7" not in result.stdout + result.stderr
    assert "user-name=1\n" in result.stdout


PLACEHOLDERS = [
    "<user>", "{user}", "$USER", "%USERNAME%", "user", "username", "you", "me", "name", "runner", "root", "admin",
    "administrator", "ubuntu", "public", "default", "shared",
]


@pytest.mark.parametrize("name", PLACEHOLDERS)
def test_a_placeholder_never_counts_in_any_letter_case(tmp_path, name):
    lines = [
        root + spelled + end
        for spelled in (name, name.upper(), name.lower(), name.title())
        for root in ("/home/", "/Users/", "C:/Users/", "C:\\Users\\", "C:\\\\Users\\\\")
        for end in ("/x", "", ".", ", then")
    ]
    folder = private(tmp_path, "\n".join(lines) + "\n", "home-path")
    assert folder.returncode == 0, folder.stdout + folder.stderr
    env = machine(tmp_path, name=name.upper(), email=f"{name}@example.invalid", user=name.title())
    person = private(tmp_path, f"{name} {name.upper()} {name.title()}\n", "user-name", env=env)
    assert person.returncode == 0, person.stdout + person.stderr
    assert person.stdout.startswith("NOTE: "), person.stdout


@pytest.mark.parametrize(
    ("text", "hits"),
    [
        ("by Jane Invented", 1),
        ("by JANE   INVENTED.", 1),
        ("by Jane\nInvented", 1),
        ("ask jinvented", 1),
        ("mail Jinvented@example.invalid", 1),
        ("in /srv/sysinvented/x", 1),
        ("SYSINVENTED", 1),
        ("Jane Invented and jinvented and sysinvented", 1),
        ("jinvented\nsysinvented", 2),
        ("Jane\nand Invented", 0),
        ("jinvented2 xjinvented sysinventedly", 0),
        ("Jane Inventedson", 0),
    ],
)
def test_user_name_finds_the_git_user_and_the_system_user(tmp_path, text, hits):
    result = private(tmp_path, text + "\n", "user-name")
    assert result.returncode == (1 if hits else 0), result.stdout + result.stderr
    assert f"lines outside zones: user-name={hits}\n" in result.stdout
    assert result.stdout.count("[user-name] candidate: <user>\n") == hits
    assert "invented" not in result.stdout.lower() + result.stderr.lower()
    assert "NOTE" not in result.stdout


@pytest.mark.parametrize(
    ("name", "text", "counts"),
    [
        ("j.doe", "ask j.doe.", True),
        ("j.doe", "ask jxdoe", False),
        ("jane+plans", "ask jane+plans now", True),
        ("jane+plans", "ask janeeplans", False),
        ("Zo\u00eb Zed", "by zo\u00cb zed", True),
        ("Zo\u00eb Zed", "by Zoe\u0308 Zed", True),
        ("Zo\u00eb", "by Zo\u00eb", False),
        ("Jane (dev)", "by Jane (dev), today", True),
        ("....", "wait .... what", False),
    ],
)
def test_user_name_reads_a_git_name_as_plain_text(tmp_path, name, text, counts):
    env = machine(tmp_path, name=name, email=None)
    result = private(tmp_path, text + "\n", "user-name", env=env)
    assert result.returncode == (1 if counts else 0), result.stdout + result.stderr


@pytest.mark.parametrize(
    ("email", "text", "code"),
    [("jlocal", "ask jlocal", 1), ("@example.invalid", "at example.invalid", 0), ("", "x", 0), (None, "None", 0)],
)
def test_user_name_reads_an_odd_mail_address(tmp_path, email, text, code):
    result = private(tmp_path, text + "\n", "user-name", env=machine(tmp_path, email=email))
    assert result.returncode == code, result.stdout + result.stderr


def test_a_short_name_is_skipped_with_one_note_that_does_not_hold_it(tmp_path):
    env = machine(tmp_path, name="Qzx", email="qz@example.invalid")
    result = private(tmp_path, "Qzx and qz and sysinvented\n", "user-name", env=env)
    assert result.returncode == 1, result.stdout + result.stderr
    assert result.stdout.count("NOTE: ") == 1
    assert "under 4 characters" in result.stdout
    assert "qz" not in result.stdout.lower() + result.stderr.lower()
    assert "user-name=1\n" in result.stdout


@pytest.mark.parametrize("case", ["no-git", "no-git-user"])
def test_user_name_works_without_a_git_identity(tmp_path, case):
    env = machine(tmp_path, name=None, email=None)
    if case == "no-git":
        empty = tmp_path / "empty"
        empty.mkdir()
        env["PATH"] = str(empty)
    result = private(tmp_path, "sysinvented\nJane Invented\n", "user-name", env=env)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "user-name=1\n" in result.stdout
    assert "Traceback" not in result.stderr


def test_user_name_reads_the_identity_of_the_scanned_repository(tmp_path):
    root = make_repo(tmp_path / "r", {A: "one\n"})
    git(root, "config", "user.name", "Local Invented")
    put(root / A, "one\nby Local Invented\n")
    result = run(root / SUB, "--family", "user-name", env=machine(tmp_path))
    assert result.returncode == 1, result.stdout + result.stderr
    assert "a.md:2: [user-name] candidate: <user>\n" in result.stdout


def test_a_call_that_names_no_private_family_reports_as_before(tmp_path):
    text = "/home/jdoe/plan.md and C:/Users/jdoe by Jane Invented, sysinvented\n"
    result = private(tmp_path, text)
    assert (result.returncode, result.stdout, result.stderr) == (0, QUIET, "")
    named = private(tmp_path, text, "external-id", "structure-name")
    assert named.stdout == QUIET.replace(" plan-abbrev=0 review-finding=0", "")


def test_all_six_families_run_together(tmp_path):
    text = "LL-123\nSprint-04\nXYZ-S01-01-a\nFinding F5\n/home/jdoe\njinvented\n"
    names = ("external-id", "structure-name", "plan-abbrev", "review-finding", "home-path", "user-name")
    result = private(tmp_path, text, *names)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "lines outside zones: " + " ".join(f"{name}=1" for name in names) + "\n" in result.stdout


def test_an_exempt_zone_can_name_a_private_family(tmp_path):
    subject = write(tmp_path, "zone.md", "/home/jdoe\n/Users/jdoe\njinvented\n")
    args = ("--family", "home-path", "--family", "user-name", "--exempt")
    good = run(subject, *args, f"{subject}=home-path:2", env=machine(tmp_path))
    assert good.returncode == 1, good.stdout + good.stderr
    assert "home-path=2 total=2" in good.stdout
    assert "[home-path]" not in good.stdout
    assert "zone.md:3: [user-name]" in good.stdout
    wrong = run(subject, *args, f"{subject}=user-name:2", env=machine(tmp_path))
    assert wrong.returncode == 3, wrong.stdout + wrong.stderr


def test_diff_reports_a_private_name_on_an_added_line_only(tmp_path):
    root = make_repo(tmp_path / "r", {A: "/home/jdoe\njinvented\n"})
    git(root, "branch", "jinvented/topic")
    put(root / A, "/home/jdoe\njinvented\n/home/other\n")
    result = run(
        root / SUB, "--diff", "jinvented/topic", "--family", "home-path", "--family", "user-name", env=machine(tmp_path)
    )
    assert result.returncode == 1, result.stdout + result.stderr
    assert "home-path=1 user-name=0\n" in result.stdout
    assert "a.md:3: [home-path]" in result.stdout
    assert "jinvented" not in result.stdout


def test_no_printed_path_token_or_error_holds_a_name(tmp_path):
    args = ("--family", "home-path", "--family", "user-name")
    env = machine(tmp_path)
    absent = run("/home/Jane Doe/absent.md", "/srv/jinvented/absent.md", *args, env=env)
    assert absent.returncode == 2, absent.stdout + absent.stderr
    assert "/<user>/absent.md" in absent.stderr.replace("\\", "/")
    assert "doe" not in absent.stderr.lower()
    assert "jinvented" not in absent.stderr
    subject = write(tmp_path, "sysinvented/note.md", "see jinvented/plan\n")
    result = run(subject, *args, "--extra", r"see \S+", "--exempt", f"{tmp_path / 'sysinvented'}", env=env)
    assert "<user>/note.md:1: [extra] candidate: see <user>/plan\n" in result.stdout, result.stdout
    assert "invented" not in result.stdout


def test_the_private_constant_works_in_scan_text(tmp_path, monkeypatch):
    for key, value in machine(tmp_path).items():
        monkeypatch.setenv(key, value)
    code = (
        "import sys; sys.path.insert(0, sys.argv[1]); import check_identifier_leaks as leaks; "
        "text = '/home/jdoe jinvented'; "
        "print(leaks.scan_text(text), leaks.scan_text(text, leaks.PRIVATE_FAMILIES))"
    )
    done = subprocess.run(
        [sys.executable, "-B", "-c", code, str(SCRIPT.parent)], capture_output=True, text=True, encoding="utf-8", check=True
    )
    assert done.stdout.strip() == "[] [(1, 'home-path', '/home/', 1), (1, 'user-name', '<user>', 1)]"
