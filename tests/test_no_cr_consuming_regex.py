"""No regex in this repo may let a value match swallow the carriage return.

Three forms consume the `\\r` of a CRLF line into the match. Each ends a value
token (`.*`, `.+`, `[^\\n]*` or `[^\\n]+`), then any closing groups, at the
end of the pattern text:

- greedy or lazy, before `\\r?$`, in any call. A lazy value leaves the `\\r`
  out of its group, but `\\r?` still takes it into the match, so a `sub`
  turns the CRLF line into an LF line;
- greedy or lazy, before a bare `$`, in a call that sets `re.M` or
  `re.MULTILINE`, or whose pattern opens with an inline flag group holding
  `m`, such as `(?m)`. In multiline mode `$` matches before each `\\n`, so the
  value token takes the `\\r` in front of it;
- greedy, before the lookahead `(?=\\r?$)`, in any call. The token takes the
  `\\r`, and the lookahead then matches the empty string before the `\\n`.

The safe forms are `[^\\r\\n]*`, and the lazy `[^\\n]*?` before the lookahead
`(?=\\r?$)` at the end, which also reads past a lone `\\r` inside a line. The
scan lists every `.py` file that `git ls-files --cached --others
--exclude-standard` names in this repo: scripts, tests, tools and evals. It
parses each with `ast`, collects the pattern of each `re.*` call (a string
literal, or a module-level constant the first argument names) and applies the
three predicates to the pattern text.

KNOWN_HITS is a ratchet, not an exemption. It lists one (repo-relative path,
pattern text) entry per hit, and the two sides are compared by count. The test
fails on a hit beyond the entries listed for it, a second copy of a recorded
pattern included, and on an entry that no longer hits. Each entry is routed to
the owner for a fix and is removed when fixed.

The outer authoring project loads this module by path and runs `scan_all`
and `ratchet_findings` over its own tree, so both repos share one predicate.
"""
import ast
import os
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent

RE_FUNCS = {
    "compile", "match", "search", "fullmatch", "sub", "findall", "finditer",
    "subn", "split",
}

# A value token: `.*`, `.+`, `[^\n]*` or `[^\n]+`. Each can take a \r.
VALUE = r"(?:\.[*+]|\[\^\\n\][*+])"
# A value token, greedy or lazy, any closing groups, then \r?$ at the end of
# the pattern text.
BAD = re.compile(VALUE + r"\??\)*\\r\?\$$")
# A value token, greedy or lazy, any closing groups, then a bare $ at the end
# of the pattern text. A hit only in a multiline call.
BARE = re.compile(VALUE + r"\??\)*\$$")
# A greedy value token, any closing groups, then the lookahead (?=\r?$) at the
# end of the pattern text. The greedy token takes the \r, and the lookahead
# then matches the empty string before the \n. The lazy form is the fix.
LOOKAHEAD = re.compile(VALUE + r"\)*\(\?=\\r\?\$\)$")
# A global inline flag group at the start of the pattern that sets m.
INLINE_M = re.compile(r"^\(\?[aiLsux]*m[aiLmsux]*\)")
MULTILINE_NAMES = {"M", "MULTILINE"}

# One (repo-relative posix path, pattern text) entry per hit, so a pattern that
# hits twice in one file is listed twice. Taken from the scan's own output and
# routed to the owning sessions as production findings.
KNOWN_HITS = []


def _str(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _is_re_call(node):
    f = node.func
    return (
        isinstance(f, ast.Attribute)
        and f.attr in RE_FUNCS
        and isinstance(f.value, ast.Name)
        and f.value.id == "re"
    )


def _sets_multiline(call):
    """True when a flags argument of the call names re.M or re.MULTILINE."""
    exprs = list(call.args[1:]) + [kw.value for kw in call.keywords if kw.arg == "flags"]
    return any(
        isinstance(node, ast.Attribute)
        and node.attr in MULTILINE_NAMES
        and isinstance(node.value, ast.Name)
        and node.value.id == "re"
        for expr in exprs
        for node in ast.walk(expr)
    )


def takes_the_cr(pattern, multiline):
    """True when the pattern text ends a value match in a way that takes the \\r."""
    if BAD.search(pattern) or LOOKAHEAD.search(pattern):
        return True
    return bool(BARE.search(pattern)) and (multiline or bool(INLINE_M.match(pattern)))


def python_files(root, exclude=()):
    """List the repo-relative posix path of every .py file git names under root.

    Tracked and untracked files both count, ignored files do not, and a
    tracked file deleted on disk is left out. A path under a prefix in
    `exclude` is left out.

    The deleted-file check lists each covered folder once. That listing also
    gives the dependency map of tools/suite.py a folder dependency, so adding
    a file to a covered folder selects this test: the git subprocess records
    none.
    """
    run = subprocess.run(
        ["git", "-C", str(root), "ls-files", "-z", "--cached", "--others",
         "--exclude-standard", "--", "*.py"],
        capture_output=True, check=True,
    )
    rels = {
        rel for rel in run.stdout.decode("utf-8").split("\0")
        if rel and not rel.startswith(tuple(exclude))
    }
    on_disk = {}
    for folder in sorted({rel.rpartition("/")[0] for rel in rels}):
        try:
            with os.scandir(Path(root) / folder) as entries:
                on_disk[folder] = {e.name for e in entries if e.is_file()}
        except FileNotFoundError:
            on_disk[folder] = set()
    return sorted(rel for rel in rels if rel.rpartition("/")[2] in on_disk[rel.rpartition("/")[0]])


def scan_file(path):
    """Return (patterns_scanned, via_constant, hits) for one file.

    hits is a list of (line, pattern).
    """
    # utf-8-sig: a file saved with a byte order mark is valid Python source.
    tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))
    consts = {}
    for stmt in tree.body:
        if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1:
            target = stmt.targets[0]
            if not isinstance(target, ast.Name):
                continue
            val = _str(stmt.value)
            call = stmt.value
            if val is None and isinstance(call, ast.Call) and _is_re_call(call) and call.args:
                val = _str(call.args[0])
            if val is not None:
                consts[target.id] = val
    scanned = 0
    via_const = 0
    hits = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and _is_re_call(node) and node.args):
            continue
        first = node.args[0]
        pattern = _str(first)
        if pattern is None and isinstance(first, ast.Name) and first.id in consts:
            pattern = consts[first.id]
            via_const += 1
        if pattern is None:
            continue
        scanned += 1
        if takes_the_cr(pattern, _sets_multiline(node)):
            hits.append((node.lineno, pattern))
    return scanned, via_const, hits


def scan_all(root=REPO, exclude=()):
    """Scan every .py file `python_files` lists.

    Return (files, scanned, via_const, hits, unreadable). hits is a list of
    (repo-relative path, line, pattern). unreadable names each file the scan
    could not decode or parse, as "path: error", so one such file never stops
    the scan of the others.
    """
    files = python_files(root, exclude)
    scanned = 0
    via_const = 0
    hits = []
    unreadable = []
    for rel in files:
        try:
            s, c, h = scan_file(Path(root) / rel)
        except (SyntaxError, UnicodeDecodeError, ValueError) as exc:
            unreadable.append(f"{rel}: {type(exc).__name__}: {exc}")
            continue
        scanned += s
        via_const += c
        hits += [(rel, line, pat) for line, pat in h]
    return files, scanned, via_const, hits, unreadable


def ratchet_findings(hits, known):
    """Return (new, stale), comparing (path, pattern) entries by count.

    new lists every line of an entry that hits more often than `known` lists
    it. stale lists each entry of `known` once for every listing beyond the
    hits found.
    """
    found = Counter((rel, pat) for rel, _, pat in hits)
    recorded = Counter(known)
    new = sorted(
        f"{rel}:{line}: {pat}" for rel, line, pat in hits
        if found[(rel, pat)] > recorded[(rel, pat)]
    )
    stale = sorted((recorded - found).elements())
    return new, stale


def test_the_scan_sees_files_and_patterns():
    # An empty file list or an empty pattern set would pass vacuously.
    files, scanned, via_const, _, unreadable = scan_all()
    assert files, REPO
    assert scanned > 0, "no regex pattern collected"
    assert via_const <= scanned, (via_const, scanned)
    assert not unreadable, "the scan could not read: " + "; ".join(unreadable)


def test_a_constant_pattern_is_resolved_and_reported_as_a_hit(tmp_path):
    # Control for the constant-resolution path: the call names the pattern.
    (tmp_path / "const_mod.py").write_text(
        'import re\n_PAT = r"^key: (.*)\\r?$"\nre.compile(_PAT)\n',
        encoding="utf-8", newline="\n",
    )
    scanned, via_const, hits = scan_file(tmp_path / "const_mod.py")
    assert (scanned, via_const) == (1, 1)
    assert [h[0] for h in hits] == [3]


def test_no_regex_ends_a_value_match_before_cr_dollar():
    _, _, _, hits, _ = scan_all()
    new, stale = ratchet_findings(hits, KNOWN_HITS)
    assert not new, "CR-consuming regex (use [^\\r\\n]*): " + "; ".join(new)
    assert not stale, f"KNOWN_HITS member no longer hits, remove it: {stale}"


def test_ratchet_reports_a_new_hit_and_a_stale_member():
    # Known-bad arms of the ratchet: an unrecorded hit and a member that no longer hits.
    hits = [("a.py", 3, "(.*)$"), ("b.py", 7, "(.+)$")]
    known = [("a.py", "(.*)$"), ("c.py", "(.*)$")]
    assert ratchet_findings(hits, known) == (["b.py:7: (.+)$"], [("c.py", "(.*)$")])
    assert ratchet_findings(hits, [("a.py", "(.*)$"), ("b.py", "(.+)$")]) == ([], [])


def test_ratchet_counts_a_second_copy_of_a_recorded_pattern():
    # A second copy of a recorded pattern in the same file is new, and a member
    # listed more often than it hits is stale.
    twice = [("a.py", 3, "(.*)$"), ("a.py", 9, "(.*)$")]
    assert ratchet_findings(twice, [("a.py", "(.*)$")]) == (
        ["a.py:3: (.*)$", "a.py:9: (.*)$"], [])
    assert ratchet_findings(twice, [("a.py", "(.*)$")] * 2) == ([], [])
    assert ratchet_findings(twice[:1], [("a.py", "(.*)$")] * 2) == ([], [("a.py", "(.*)$")])


def test_safe_form_keeps_the_cr():
    # The fix recipe: the value token becomes the lazy [^\n]*? and the end
    # becomes the lookahead (?=\r?$). The match stops before the \r of a CRLF
    # line and still runs past a lone \r inside a line. The known-bad arm takes
    # the \r, a plain [^\r\n]*$ matches nothing on a CRLF line under re.M, and
    # [^\r\n]*(?=\r?$) matches nothing on a line with a lone \r inside it.
    text = "a\r\nk: v\r\nb\r\n"
    safe = re.compile(r"^k: ([^\n]*?)(?=\r?$)", re.MULTILINE)
    found = safe.search(text)
    assert found is not None and found.group(1) == "v"
    assert safe.sub("k: w", text) == "a\r\nk: w\r\nb\r\n"
    lone = "a\r\nk: v\rw\r\nb\r\n"
    found = safe.search(lone)
    assert found is not None and found.group(1) == "v\rw"
    assert re.search(r"^k: ([^\r\n]*)(?=\r?$)", lone, re.MULTILINE) is None
    # A local name, which the scan does not resolve: this arm is the bad form on purpose.
    bad_text = r"^k: (.*)$"
    bad = re.compile(bad_text, re.MULTILINE)
    taken = bad.search(text)
    assert taken is not None and taken.group(1) == "v\r"
    assert bad.sub("k: w", text) == "a\r\nk: w\nb\r\n"
    assert re.search(r"^k: ([^\r\n]*)$", text, re.MULTILINE) is None
    # A greedy value before the lookahead still takes the \r: the lookahead then
    # matches the empty string before the \n. Local names again, on purpose.
    for greedy_text in (r"^k: (.*)(?=\r?$)", r"^k: ([^\n]*)(?=\r?$)"):
        taken = re.compile(greedy_text, re.MULTILINE).search(text)
        assert taken is not None and taken.group(1) == "v\r", greedy_text
    # A lazy value before \r? keeps the \r out of its group, and \r? still
    # takes it into the match: a sub drops it. So the scan reports this form.
    for lazy_text in (r"^k: (.+?)\r?$", r"^k: ([^\n]*?)\r?$"):
        lazy = re.compile(lazy_text, re.MULTILINE)
        found = lazy.search(text)
        assert found is not None and found.group(1) == "v", lazy_text
        assert lazy.sub("k: w", text) == "a\r\nk: w\nb\r\n", lazy_text


FIXED_PATTERNS = [
    ("closeout_session", "_SESSION_STATUS_RE",
     "x\r\n**Session Status:** NOT_STARTED\r\ny\r\n", 1, "NOT_STARTED"),
    ("lessons_index_companion", "_COMPANION_GENERATED_RE",
     "# T\r\nGenerated: 2026-12-21\r\n---\r\n", 0, "Generated: 2026-12-21"),
    ("lint_verification_gates", "_OUTPUT_FIELD_RE",
     "x\r\n**Output:** new file\r\ny\r\n", 1, "new file"),
    ("migrate_backlog_index", "_COMMENT_RE",
     "blocks: [1, 2]  # note\r\nid: 3\r\n", 0, "  # note"),
    ("migrate_lessons_repairs", "_H1_TITLE_RE",
     "---\r\n# LL-007-PROC: A title\r\nbody\r\n", 1, "A title"),
    ("migrate_lessons_repairs", "_H1_TITLE_RE",
     "---\r\n# LL-007 \u2014 A title\r\nbody\r\n", 1, "A title"),
    ("migrate_plans_ledger", "_SUMMARY_RE",
     "- Appended: 3\r\n- Unaccounted: 0\r\n", 2, "3"),
    ("parse_plans", "_STATUS_LINE_RE",
     "# P\r\n**Status:** ACTIVE\r\nx\r\n", 1, "ACTIVE"),
    ("parse_plans", "_FOOTER_LINE_RE",
     "x\r\n*Last Updated: 2026-12-21*\r\n", 0, "*Last Updated: 2026-12-21*"),
    ("parse_plans", "_HEADER_UPDATED_LINE_RE",
     "**Last Updated:** 2026-12-21\r\nx\r\n", 0, "**Last Updated:** 2026-12-21"),
    ("parse_plans", "_GENERATED_LINE_RE",
     "# Plans\r\nGenerated: 2026-12-21\r\n", 0, "Generated: 2026-12-21"),
    ("resolve_next_session", "_STATUS_LINE_RE",
     "# O\r\n**Status:** IN_PROGRESS\r\nx\r\n", 1, "IN_PROGRESS"),
    ("rule_divergence", "_PATHS_LINE_RE",
     "name: r\r\npaths: a/**\r\nx: y\r\n", 1, " a/**"),
    ("rule_registry", "_PATHS_LINE_RE",
     "name: r\r\npaths: a/**\r\nx: y\r\n", 0, "paths: a/**"),
    ("token_saver_scan", "_TOKEN_BUDGET_LINE_RE",
     "x\r\n**Token Budget:** 30K\r\ny\r\n", 1, " 30K"),
    # Built per label from an f-string, which the scan cannot read.
    ("token_saver_scan", "_AGENT_LINE_RE",
     "x\r\n**Agent:** Sonnet\r\ny\r\n", 1, " Sonnet"),
]


@pytest.mark.parametrize("module,name,text,group,value", FIXED_PATTERNS)
def test_fixed_scripts_leave_the_cr_on_a_crlf_line(module, name, text, group, value):
    # The shipped patterns this ratchet used to list, read on a CRLF text: the
    # match stops before the \r, and a sub keeps every CRLF line ending.
    pattern = getattr(__import__(module), name)
    match = pattern.search(text)
    assert match is not None, name
    got = match.group(group)
    assert got == value, (name, got)
    assert pattern.sub("X", text, count=1).count("\r\n") == text.count("\r\n"), name


@pytest.mark.parametrize("module,name,text,group,value", FIXED_PATTERNS)
def test_fixed_scripts_read_past_a_lone_cr(module, name, text, group, value):
    # A lone \r inside the value line, as an index cell can carry: the old
    # patterns matched across it, and the fixed ones still do. Only the \r of
    # the CRLF line end stays out of the match.
    text = text.replace(value + "\r\n", value + "\r(x)\r\n", 1)
    assert value + "\r(x)\r\n" in text, name
    pattern = getattr(__import__(module), name)
    match = pattern.search(text)
    assert match is not None, name
    got = match.group(group)
    assert got == value + "\r(x)", (name, got)
    assert pattern.sub("X", text, count=1).count("\r\n") == text.count("\r\n"), name


@pytest.mark.parametrize("pattern,expect", [
    (r"(.*)\r?$", True),
    (r"^key: (.*)\r?$", True),
    (r"^key: (.+?)\r?$", True),
    (r"^key: ((.*))\r?$", True),
    (r"^key: ([^\r\n]*)\r?$", False),
    (r"^key: (.*)$", False),
    (r"^key: ([^\n]*)\r?$", True),
    (r"^key: ([^\n]+?)\r?$", True),
    (r"^key: ([^\n]*?)(?=\r?$)", False),
])
def test_predicate_discriminates(pattern, expect):
    assert bool(BAD.search(pattern)) is expect


@pytest.mark.parametrize("source,expect", [
    ('re.compile(r"^k: (.*)$", re.M)\n', 1),
    ('re.compile(r"^k: (.+?)$", flags=re.MULTILINE)\n', 1),
    ('re.search(r"^k: ((.*))$", text, re.I | re.M)\n', 1),
    ('re.compile(r"(?m)^k: (.*)$")\n', 1),
    ('re.compile(r"(?im)^k: (.*)$")\n', 1),
    ('re.compile(r"^k: (.*)$")\n', 0),
    ('re.compile(r"^k: (.*)$", re.I)\n', 0),
    ('re.compile(r"^k: ([^\\r\\n]*)$", re.M)\n', 0),
    ('re.compile(r"^k: (.*)(?=\\r?$)", re.M)\n', 1),
    ('re.compile(r"^k: (.+)(?=\\r?$)")\n', 1),
    ('re.compile(r"^k: ([^\\n]*)(?=\\r?$)", re.M)\n', 1),
    ('re.compile(r"^k: [^\\n]+(?=\\r?$)", re.M)\n', 1),
    ('re.compile(r"^k: (.*?)(?=\\r?$)", re.M)\n', 0),
    ('re.compile(r"^k: ([^\\n]*?)(?=\\r?$)", re.M)\n', 0),
    ('re.compile(r"^k: ([^\\r\\n][^\\n]*?)(?=\\r?$)", re.M)\n', 0),
    ('re.compile(r"^k: ([^\\r\\n]*)(?=\\r?$)", re.M)\n', 0),
    ('re.compile(r"^k: ([^\\n]*)$", re.M)\n', 1),
    ('re.compile(r"^k: ([^\\n]+?)\\r?$")\n', 1),
    ('re.compile(r"^k: (.*)\\$", re.M)\n', 0),
], ids=["re-M", "flags-MULTILINE", "or-flags", "inline-m", "inline-im", "no-flag",
        "other-flag", "safe-class", "greedy-dot-lookahead", "greedy-plus-lookahead-no-flag",
        "greedy-class-lookahead", "greedy-class-plus-lookahead", "lazy-dot-lookahead",
        "lazy-class-lookahead", "lazy-class-plus-lookahead", "safe-class-lookahead",
        "greedy-class-bare", "lazy-class-plus-cr", "escaped-dollar"])
def test_multiline_bare_dollar_is_reported(tmp_path, source, expect):
    # Under re.M a bare `$` matches before each `\n`, so the value token takes the `\r`.
    path = tmp_path / "m.py"
    path.write_text("import re\n" + source, encoding="utf-8", newline="\n")
    _, _, hits = scan_file(path)
    assert len(hits) == expect, hits


@pytest.mark.parametrize("prefix", [
    "plugins/planwise/scripts/", "tests/", "tools/", "evals/",
])
def test_the_scan_sees_every_tree(prefix):
    # Each tree the scan claims to cover lists at least one file.
    files = python_files(REPO)
    assert any(rel.startswith(prefix) for rel in files), prefix


def test_python_files_lists_what_git_names(tmp_path):
    # Tracked and untracked .py files in any folder are listed. An ignored file,
    # a tracked file deleted on disk, another suffix and an excluded prefix are not.
    def git(*args):
        subprocess.run(["git", "-C", str(tmp_path), *args], check=True, capture_output=True)

    git("init", "-q")
    for key, value in (("user.name", "t"), ("user.email", "t@example.com"), ("commit.gpgsign", "false")):
        git("config", key, value)
    for rel in ("gone.py", "kept.py", "sub/deep.py", "ignored.py", "x/skip.py", "notes.txt"):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text("x = 1\n", encoding="utf-8")
    (tmp_path / ".gitignore").write_text("ignored.py\n", encoding="utf-8")
    git("add", "gone.py", "kept.py")
    git("commit", "-q", "-m", "c")
    (tmp_path / "gone.py").unlink()
    assert python_files(tmp_path, exclude=("x/",)) == ["kept.py", "sub/deep.py"]


_LISTED = []


def _record_listing(event, args):
    if _LISTED and event in ("os.listdir", "os.scandir") and args and args[0] is not None:
        _LISTED.append(os.path.normcase(os.fspath(args[0])))


def test_python_files_lists_each_folder_it_covers(tmp_path):
    # The dependency map of tools/suite.py selects a test when a file is added
    # to a folder the test listed. The file list comes from a git subprocess,
    # so each covered folder is listed in process too. An audit hook cannot be
    # removed, and it records nothing while _LISTED is empty.
    sys.addaudithook(_record_listing)
    subprocess.run(["git", "-C", str(tmp_path), "init", "-q"], check=True)
    for rel in ("top.py", "sub/deep.py"):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text("x = 1\n", encoding="utf-8")
    _LISTED.append(None)
    try:
        assert python_files(tmp_path) == ["sub/deep.py", "top.py"]
        listed = set(_LISTED[1:])
    finally:
        _LISTED.clear()
    assert {os.path.normcase(str(tmp_path)), os.path.normcase(str(tmp_path / "sub"))} <= listed, listed


def test_a_bom_file_is_scanned(tmp_path):
    # A file saved with a UTF-8 byte order mark is valid Python source.
    path = tmp_path / "bom.py"
    path.write_bytes(b"\xef\xbb\xbfimport re\nre.compile(r'^k: (.*)$', re.M)\n")
    assert len(scan_file(path)[2]) == 1


def test_an_unreadable_file_is_named_and_the_scan_goes_on(tmp_path):
    # One file the scan cannot parse or decode is reported by name, and the
    # other files are still scanned.
    subprocess.run(["git", "-C", str(tmp_path), "init", "-q"], check=True)
    (tmp_path / "broken.py").write_text("def f(:\n", encoding="utf-8")
    (tmp_path / "cp1252.py").write_bytes(b"x = '\x93quoted\x94'\n")
    (tmp_path / "bad.py").write_text('import re\nre.compile(r"^k: (.*)$", re.M)\n', encoding="utf-8")
    files, _, _, hits, unreadable = scan_all(tmp_path)
    assert files == ["bad.py", "broken.py", "cp1252.py"]
    assert [(rel, line) for rel, line, _ in hits] == [("bad.py", 2)]
    assert [entry.split(":")[0] for entry in unreadable] == ["broken.py", "cp1252.py"]
    assert "SyntaxError" in unreadable[0] and "UnicodeDecodeError" in unreadable[1], unreadable
