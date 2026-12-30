"""Tests for scripts/plan_questions.py: which question a design owes, and which answer settles it."""

import dataclasses
import re
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import plan_questions as pq

NO_GROUP = "\n".join(f"{group}: does not apply, because the part only adds numbers" for group in pq.CASE_GROUPS)

CASES = f"""| Input | From | Result |
|---|---|---|
| accepted: two rows | `data/rows.csv` | 2 |
| rejected: a row of letters | made up because no file holds one | exit 2 |
| absent | made up because the file is gone | exit 2 |
| empty | made up because no file is empty | 0 |
| double | data/rows.csv:2 | counted once |
| wrongly shaped | made up because no row is short | exit 2 |
| left-over | made up because no run left one | cannot happen because the run writes no file |

{NO_GROUP}
"""

RULE_CASES = f"""| Input | From | Result |
|---|---|---|
| accepted: two rows | data/rows.csv | passes |
| rejected: a row of letters | made up because no file holds one | a finding |

{NO_GROUP}
"""

CALL_FAILS = """- **error:** the part stops with exit 2
- **empty answer:** it prints 0
- **no effect:** it cannot tell
- **reads like success:** the empty answer
"""

VALUE_PATH = """| Value | Comes from | Written by | Read by | Exact form | Joined by |
|---|---|---|---|---|---|
| the row total | the ledger | `sum_rows.py` | `print_total.py` | a whole number | none |

counts twice: when a row stands in two files
changed by: the step that corrects a row
"""

WALK_ORDER = """| Branch | Input | Skips | Recorded in |
|---|---|---|---|
| no rows | an empty ledger | the print step | the log |
| rows | two rows | none | the log |

after a stop: the next run starts at the first row
after a second try: the same result
after a split: the second task reads the log
who acts: the clerk
when: at the end of the day
"""

CHECK_ERRORS = """rejects: a row with a comment
command: `grep -c 7 data/rows.csv`
hits: 1
right: 1
passes: a row with a swapped digit
never reads: the archive
found by: the yearly audit
"""

RUNS_WHERE = """folder: the project root
systems: Windows and Linux
encoding: UTF-8
tools: git
offered: at once
shown by: `git --version`
differs: none
"""

OUTSIDE_TARGET = """test: `test_foreign_folder_is_refused`
refuses: `C:/other/rows.csv`
returns: exit 2
"""

OFF_SWITCH = """touches: the log folder
turned off by: the setting `watch: off`
blocks correct work: when the clock is wrong
released by: the same setting
"""

SEPARATES = """| Outcome | Shows | Record |
|---|---|---|
| the count is 2 | the hook fired | `runs/one.json` |
| the count is 0 | the hook did not load | `runs/one.json` |

version: 4.2
differs: the hook file
other cause: a stale cache
needed in: the interactive session
measured in: a headless run
carries over: `runs/interactive.json` shows the same count
"""

ALREADY_THERE = """search: `grep -rl total data`
hits: none
"""

WHAT_IS_LOST = """command: `ls data`

| Member | Mark |
|---|---|
| `data/rows.csv` | kept |
| the monthly sheet | dropped because nobody opens it |
"""

BINDING_RULES = """| Path | Heading | Limits |
|---|---|---|
| `CLAUDE.md` | Amounts | the form of a total |

wins: none, because one rule applies
"""

OPEN_CHOICE = """| Choice | Decided by | Default | When | Written in |
|---|---|---|---|---|
| the currency | the owner | euro | before the first task | `docs/choices.md` |
"""

ANSWERS = {"cases": CASES, "call-fails": CALL_FAILS, "value-path": VALUE_PATH, "walk-order": WALK_ORDER,
           "check-errors": CHECK_ERRORS, "runs-where": RUNS_WHERE, "outside-target": OUTSIDE_TARGET,
           "off-switch": OFF_SWITCH, "separates": SEPARATES, "already-there": ALREADY_THERE,
           "what-is-lost": WHAT_IS_LOST, "binding-rules": BINDING_RULES, "open-choice": OPEN_CHOICE}

# The answers of a design with one part, in a project without rules.
WHOLE = {"runs-where": RUNS_WHERE, "open-choice": "none"}

# The answers that a part of each kind with a plain text gives.
FULL = {
    "code": {"cases": CASES, "already-there": ALREADY_THERE},
    "format": {"cases": CASES, "value-path": VALUE_PATH, "already-there": ALREADY_THERE},
    "check": {"cases": RULE_CASES, "check-errors": CHECK_ERRORS, "already-there": ALREADY_THERE},
    "rule": {"cases": RULE_CASES, "check-errors": CHECK_ERRORS, "already-there": ALREADY_THERE},
    "order": {"walk-order": WALK_ORDER, "already-there": ALREADY_THERE},
    "automatic action": {"off-switch": OFF_SWITCH, "already-there": ALREADY_THERE},
    "experiment": {"separates": SEPARATES},
    "removal": {"what-is-lost": WHAT_IS_LOST},
}


def design(kind="code", text="It adds two numbers.", answers=None, whole=None, name="add_rows"):
    """One design with one part. `answers` stand below the part and `whole` below the design."""
    lines = ["# Ledger Design", "", "## Design Parts", "", f"### {name}", ""]
    lines += [f"**Kind:** {kind}", ""] if kind is not None else []
    lines += [text, ""]
    for qid, body in (answers or {}).items():
        lines += [f"#### {qid}", "", body, ""]
    lines += ["## Design Questions", ""]
    for qid, body in (whole or {}).items():
        lines += [f"### {qid}", "", body, ""]
    return "\n".join(lines)


@pytest.fixture
def project(tmp_path, monkeypatch):
    """An invented project with one data file, and the working folder at its root."""
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "rows.csv").write_text("row,3\nrow,7\n", encoding="utf-8")
    (tmp_path / ".git").mkdir()  # The search for a config stops here.
    monkeypatch.chdir(tmp_path)

    def write(text, name="design.md"):
        (tmp_path / name).write_text(text, encoding="utf-8")
        return name
    return write


def missing(path, qid):
    """The missing lines of one question as one text, or None when the question is settled."""
    asks = [ask for ask in pq.missing_answers([path]) if ask.id == qid]
    assert len(asks) <= 1
    return "; ".join(asks[0].missing) if asks else None


def open_after(project, qid, old, new, kind, text="It adds two numbers."):
    """What stays open after one edit of a full answer. The unedited answer must settle the question."""
    right = dict(FULL[kind], **{qid: FULL[kind].get(qid, ANSWERS[qid])})
    whole = dict(WHOLE)
    assert missing(project(design(kind, text, right, whole)), qid) is None
    target = whole if qid in whole else right
    assert target[qid].count(old) == 1, f"{old!r} does not stand once in the answer"
    target[qid] = target[qid].replace(old, new)
    return missing(project(design(kind, text, right, whole)), qid)


# --- The reader of a design file ---

def test_a_part_without_a_kind_is_an_error(project):
    with pytest.raises(pq.DesignError, match="add_rows.*no kind"):
        pq.read_design(project(design(kind=None)))


def test_a_part_with_an_unknown_kind_is_an_error_that_lists_the_kinds(project):
    with pytest.raises(pq.DesignError) as caught:
        pq.read_design(project(design(kind="code, widget")))
    assert "`widget`" in str(caught.value)
    assert all(kind in str(caught.value) for kind in pq.KINDS)


def test_the_kinds_are_the_closed_list_of_eight():
    assert set(pq.KINDS) == {"code", "format", "check", "rule", "order", "automatic action", "experiment", "removal"}
    assert len(pq.KINDS) == 8


def test_a_part_may_have_several_kinds(project):
    part = pq.read_design(project(design(kind="`Code`, automatic action"))).parts[0]
    assert part.kinds == ("code", "automatic action")


def test_the_reader_reports_every_error_of_a_file_at_once(project):
    text = design(kind=None) + "\n### later\n\nno question\n"
    text = text.replace("## Design Questions", "### second\n\nKind: widget\n\n### second\n\nKind: code\n\n## Design Questions")
    with pytest.raises(pq.DesignError) as caught:
        pq.read_design(project(text))
    assert [word for word in ("no kind", "`widget`", "two parts", "`later`") if word not in str(caught.value)] == []


def test_a_heading_that_names_no_question_is_an_error(project):
    with pytest.raises(pq.DesignError, match="`case` names no question"):
        pq.read_design(project(design(answers={"case": CASES})))


def test_a_design_parts_heading_with_no_part_is_an_error(project):
    with pytest.raises(pq.DesignError, match="holds no part"):
        pq.read_design(project("# Ledger Design\n\n## Design Parts\n\nNothing yet.\n"))


def test_a_heading_in_a_fence_or_a_comment_is_no_heading(project):
    text = design(text="Text.\n\n```\n### fenced\n```\n\n<!--\n### hidden\n-->\n\nMore text.")
    assert [part.name for part in pq.read_design(project(text)).parts] == ["add_rows"]


def test_a_fence_or_a_comment_that_never_closes_is_an_error(project):
    second = "### second\n\nKind: removal\n\n## Design Questions"
    for mark in ("```", "~~~~", "<!-- a note"):
        text = design("removal", f"It goes.\n\n{mark}\nopen").replace("## Design Questions", second)
        with pytest.raises(pq.DesignError, match="never closes"):
            pq.read_design(project(text))


def test_a_title_between_two_parts_hides_no_part(project):
    text = design().replace("## Design Questions", "# Later Work\n\n### second\n\nKind: rule\n\n## Design Questions")
    assert [part.name for part in pq.read_design(project(text)).parts] == ["add_rows", "second"]


def test_a_comment_mark_inside_a_sentence_hides_nothing(project):
    parsed = pq.read_design(project(design(text="It finds the mark `<!--` in a text.", answers={"cases": CASES})))
    assert "Result" in parsed.parts[0].answers["cases"]


def test_a_design_with_windows_line_ends_reads_the_same(project, tmp_path):
    text = design("format", answers=FULL["format"], whole=WHOLE)
    (tmp_path / "crlf.md").write_bytes(text.replace("\n", "\r\n").encode("utf-8"))
    assert pq.missing_answers(["crlf.md"]) == pq.missing_answers([project(text)]) == []


def test_a_design_without_parts_needs_its_answers_file(project):
    given = project("# A design that somebody gave\n\nIt adds numbers.\n", "given.md")
    with pytest.raises(pq.DesignError, match="Design: given.md"):
        pq.missing_answers([given])
    answers = project("Design: given.md\n\n" + design(answers=FULL["code"], whole=WHOLE), "answers.md")
    assert pq.read_design(answers).answers_for == "given.md"
    assert pq.missing_answers([given, answers]) == []


def test_an_answers_file_for_another_design_does_not_cover_a_given_one(project):
    given = project("# A design that somebody gave\n", "given.md")
    other = project("Design: other.md\n\n" + design(answers=FULL["code"], whole=WHOLE), "answers.md")
    with pytest.raises(pq.DesignError, match="Design: given.md"):
        pq.missing_answers([given, other])


# --- The list of owed questions ---

def test_an_empty_answer_counts_as_missing(project):
    for body in ("", "<!-- give the table -->", "...", "TBD"):
        assert missing(project(design(answers={"cases": body})), "cases"), body


def test_owed_leaves_out_an_answered_question_and_returns_it_on_request(project):
    spec = {"design": [project(design("order", answers=FULL["order"], whole=WHOLE))]}
    assert pq.owed(spec, "design") == []
    assert [(ask.id, ask.missing) for ask in pq.owed(spec, "design", answered=True)] == [
        ("walk-order", ()), ("already-there", ()), ("open-choice", ())]


def test_owed_asks_nothing_about_a_plan_with_no_design():
    assert pq.owed({}, "design") == pq.owed({"design": "none because the request is one line"}, "design") == []


def test_owed_refuses_an_unknown_moment():
    with pytest.raises(ValueError, match="design, spec, tasks"):
        pq.owed({}, "review")


def test_the_evidence_of_a_condition_fills_the_braces_of_the_words(project, monkeypatch):
    question = pq.Question(id="cases", moment="design", who="planner", words="Who reads {unit}?", goes_to="below the part",
                           condition=lambda subject: [pq.Hit(about="here", evidence={"unit": "the total"})],
                           owes=None, owes_not=None)
    monkeypatch.setattr(pq, "QUESTIONS", (question,))
    assert [ask.words for ask in pq.owed({}, "design")] == ["Who reads the total?"]


def test_each_question_holds_a_sample_that_owes_it_and_one_that_does_not(subtests):
    assert {question.id for question in pq.QUESTIONS} >= set(ANSWERS)
    for question in pq.QUESTIONS:
        with subtests.test(question.id):
            assert question.condition(question.owes)
            assert not question.condition(question.owes_not)


# --- The command ---

def test_design_option_prints_one_line_per_missing_answer_and_exits_1(project, capsys):
    path = project(design("code", "It adds two numbers.", dict(FULL["code"], cases=CASES.replace("| empty |", "| blank |")),
                          {"open-choice": "none"}))
    assert pq.main(["--design", path]) == 1
    lines = [line for line in capsys.readouterr().out.splitlines() if line.startswith("ASK: ")]
    assert [line.split(" | ")[0] for line in lines] == ["ASK: cases", "ASK: runs-where"]
    assert "add_rows" in lines[0]
    assert "row `empty`" in lines[0]
    assert "row `absent`" not in lines[0]


def test_design_option_exits_0_when_every_question_has_its_answer(project, capsys):
    path = project(design(answers=FULL["code"], whole=WHOLE))
    assert pq.main(["--design", path]) == 0
    assert "ASK:" not in capsys.readouterr().out


def test_design_option_reports_a_broken_design_and_exits_1(project, capsys):
    assert pq.main(["--design", project(design(kind="widget"))]) == 1
    assert "ERROR: " in capsys.readouterr().out


def test_design_option_exits_2_on_a_file_that_it_cannot_read(project, capsys):
    assert pq.main(["--design", "no-such-file.md"]) == 2
    assert "no-such-file.md" in capsys.readouterr().err


# --- The questions about odd input ---

def test_a_format_value_with_no_named_reader_leaves_value_path_open(project):
    for reader in ("", "-", "nobody"):
        assert "Read by" in open_after(project, "value-path", "`print_total.py`", reader, "format")


def test_value_path_needs_its_columns_and_its_two_lines(project):
    assert "Joined by" in open_after(project, "value-path", "| Joined by |", "| Key |", "format")
    assert "counts twice" in open_after(project, "value-path", "counts twice: when a row stands in two files", "", "format")


def test_a_glob_with_no_file_at_the_root_leaves_cases_open(project):
    rows = "\n| file in a deep folder | data/rows.csv | found |\n\nreader of text: does not apply, because"
    waiver = "pattern: does not apply, because the part only adds numbers\nreader of text: does not apply, because"
    answer = CASES.replace("| left-over |", "| file in a deep folder | data/rows.csv | found |\n| left-over |")
    answer = answer.replace(waiver, rows.rsplit("\n", 1)[1])
    open_lines = missing(project(design(text="It finds `**/*.csv`.", answers={"cases": answer})), "cases")
    assert "file at the root" in open_lines
    assert "file in a deep folder" not in open_lines


def test_cases_asks_for_each_group_until_it_has_rows_or_a_reason(project):
    for group in pq.CASE_GROUPS:
        waiver = f"{group}: does not apply, because the part only adds numbers"
        assert f"{group}:" in open_after(project, "cases", waiver, "", "code")
        assert f"{group}:" in open_after(project, "cases", waiver, f"{group}: does not apply, because ...", "code")


def test_a_limit_row_gives_the_result_before_and_after_the_change(project):
    waiver = "limit: does not apply, because the part only adds numbers"
    rows = "| just below | data/rows.csv | before: 1; after: 1 |\n| at the limit | data/rows.csv | before: 1; after: 2 |\n"
    head = "| Input | From | Result |\n|---|---|---|\n"
    assert "before" in open_after(project, "cases", waiver, head + rows + "| just above | data/rows.csv | 3 |\n", "code")
    assert open_after(project, "cases", waiver, head + rows + "| just above | data/rows.csv | before: 2; after: 3 |\n", "code") is None


def test_a_derived_path_needs_a_real_file(project):
    waiver = "derived path: does not apply, because the part only adds numbers"
    head = "| Input | From | Result |\n|---|---|---|\n"
    made_up = open_after(project, "cases", waiver, head + "| real path | made up because it is new | data/rows.csv |\n", "code")
    assert "real path" in made_up
    assert open_after(project, "cases", waiver, head + "| real path | data/rows.csv | data/rows.txt |\n", "code") is None


def test_the_from_cell_names_a_file_that_exists_or_says_why_it_is_made_up(project):
    assert "data/gone.csv" in open_after(project, "cases", "`data/rows.csv`", "`data/gone.csv`", "code")
    assert "made up" in open_after(project, "cases", "made up because no file is empty", "made up", "code")


def test_a_row_with_an_unescaped_pipe_is_reported(project):
    assert "4 cells" in open_after(project, "cases", "| 2 |", "| `a|b` |", "code")
    assert open_after(project, "cases", "| 2 |", r"| `a\|b` |", "code") is None


def test_cases_asks_a_check_for_two_rows_and_code_for_seven(project):
    for kind, count in (("check", 2), ("rule", 2), ("code", 7), ("format", 7)):
        assert missing(project(design(kind)), "cases").count("row `") == count, kind


def test_call_fails_is_owed_only_when_the_text_names_a_call(project):
    owed = {text: missing(project(design("code", text)), "call-fails") for text in (
        "It adds two numbers.", "It runs `git log`.", "It opens `rows.csv`.", "It asks the billing service.")}
    assert [bool(value) for value in owed.values()] == [False, True, True, True]


def test_call_fails_needs_each_of_its_lines(project):
    for label in ("error", "empty answer", "no effect", "reads like success"):
        line = next(line for line in CALL_FAILS.splitlines() if f"**{label}:**" in line)
        assert f"`{label}:`" in open_after(project, "call-fails", line, "", "code", "It runs `git log`.")


def test_a_table_in_an_answer_never_makes_its_part_owe_call_fails(project):
    path = project(design(answers=FULL["code"], whole=WHOLE))
    assert pq.missing_answers([path]) == []


def test_walk_order_needs_a_branch_with_its_input_and_the_actor(project):
    assert "Input" in open_after(project, "walk-order", "an empty ledger", "", "order")
    assert "`who acts:`" in open_after(project, "walk-order", "who acts: the clerk", "", "order")


def test_walk_order_is_owed_by_each_part_that_tells_somebody_what_to_do(project):
    owed = {text: missing(project(design("rule", text)), "walk-order") for text in (
        "The reviewer must sign each row.", "It tells the runner to stop.", "Users should close the day.",
        "Each row must be signed\nby a person.", "The agent, after a stop, never writes a row.",
        "It counts the rows that a user typed.", "The agent file must hold a name.", "A row must hold a number.",
        "The author left. A row must hold a number.")}
    assert [bool(value) for value in owed.values()] == [True] * 5 + [False] * 4


# --- The questions about checks and actions ---

def test_a_check_pattern_without_its_count_of_hits_leaves_check_errors_open(project):
    assert "`hits:`" in open_after(project, "check-errors", "hits: 1\n", "", "check")
    assert "`hits:`" in open_after(project, "check-errors", "hits: 1\n", "hits: some\n", "check")


def test_the_task_that_measures_later_replaces_the_command_and_its_counts(project):
    counts = "command: `grep -c 7 data/rows.csv`\nhits: 1\nright: 1\n"
    assert open_after(project, "check-errors", counts, "measured by: the first task\n", "check") is None
    assert "`measured by:`" in open_after(project, "check-errors", counts, "", "check")


def test_the_output_of_the_command_stands_beside_the_typed_number(project, capsys):
    path = project(design("check", answers=dict(FULL["check"], **{"check-errors": CHECK_ERRORS.replace("hits: 1", "hits: 5")}),
                          whole=WHOLE))
    assert pq.main(["--design", path]) == 0
    note = re.search(r"^NOTE: check-errors [^\r\n]*", capsys.readouterr().out, re.MULTILINE).group()
    assert "typed hits: 5" in note
    assert note.endswith("printed: 1")


def test_a_command_that_may_not_run_gives_its_reason_and_the_typed_number_stands(project, tmp_path, capsys):
    refused = CHECK_ERRORS.replace("`grep -c 7 data/rows.csv`", "`python -c \"open('made.txt', 'w')\"`")
    path = project(design("check", answers=dict(FULL["check"], **{"check-errors": refused}), whole=WHOLE))
    assert pq.main(["--design", path]) == 0
    note = re.search(r"^NOTE: check-errors [^\r\n]*", capsys.readouterr().out, re.MULTILINE).group()
    assert "typed hits: 1" in note
    assert "not run: 'python' is not on the read-only allowlist" in note
    assert not (tmp_path / "made.txt").exists()


def test_a_headless_experiment_for_an_interactive_user_leaves_separates_open(project):
    line = "carries over: `runs/interactive.json` shows the same count\n"
    assert "carries over" in open_after(project, "separates", line, "", "experiment")
    assert "carries over" in open_after(project, "separates", line, "carries over: none\n", "experiment")


def test_an_outcome_names_a_record_that_a_program_wrote(project):
    old = "the hook did not load | `runs/one.json`"
    assert "Record" in open_after(project, "separates", old, "the hook did not load | the user says so", "experiment")


def test_two_outcomes_that_show_the_same_thing_separate_nothing(project):
    assert "same" in open_after(project, "separates", "the hook did not load", "the hook fired", "experiment")
    row = "| the count is 0 | the hook did not load | `runs/one.json` |\n"
    assert "two outcomes" in open_after(project, "separates", row, "", "experiment")


def test_runs_where_stands_once_per_design(project):
    text = design("code").replace("## Design Questions", "### second\n\nKind: check\n\nIt counts.\n\n## Design Questions")
    asks = [ask.about for ask in pq.missing_answers([project(text)]) if ask.id == "runs-where"]
    assert asks == ["design.md"]
    assert missing(project(design("rule")), "runs-where") is None
    assert "`offered:`" in open_after(project, "runs-where", "offered: at once\n", "", "code")


def test_outside_target_is_owed_only_when_the_text_says_that_the_part_acts(project):
    owed = {text: missing(project(design("code", text)), "outside-target") for text in (
        "It writes the total.", "It deletes old rows.", "It starts a worker.",
        "It adds two numbers.", "It never writes a row.", "It writes nothing.", "It reads from the start of the row.")}
    assert [bool(value) for value in owed.values()] == [True, True, True, False, False, False, False]


def test_outside_target_and_off_switch_need_each_of_their_lines(project):
    for qid, labels, kind in (("outside-target", ("test", "refuses", "returns"), "code"),
                              ("off-switch", ("touches", "turned off by", "blocks correct work", "released by"), "automatic action")):
        for label in labels:
            line = next(line for line in ANSWERS[qid].splitlines() if line.startswith(label))
            assert f"`{label}:`" in open_after(project, qid, line, "", kind, "It writes the total.")


# --- The questions about what exists and what is open ---

def add_file(name, text):
    Path(name).parent.mkdir(parents=True, exist_ok=True)
    Path(name).write_text(text, encoding="utf-8")


def test_a_second_measuring_script_that_does_not_name_the_first_leaves_already_there_open(project):
    add_file("scripts/measure_files.py", "# measure each file\n")
    text = "It measures the size of each file."
    search = "search: `grep -rl measure scripts`\n"
    answers = dict(FULL["code"], **{"call-fails": CALL_FAILS})

    def lacking(answer):
        return missing(project(design("code", text, dict(answers, **{"already-there": answer}), WHOLE)), "already-there")

    head = "\n| Hit | Decision |\n|---|---|\n"
    assert lacking("")
    assert "scripts/measure_files.py" in lacking(search + "hits: none\n")
    assert "scripts/measure_files.py" in lacking(search + head + "| data/rows.csv | extend it |\n")
    assert lacking(search + head + "| `measure_files.py` | extend it |\n") is None
    assert lacking(search + head + "| scripts/ | replace it |\n") is None


def test_each_form_of_a_search_names_its_hits(project):
    Path(".git").rmdir()  # The native search asks git for ignored files, and git refuses an empty folder.
    add_file("scripts/measure_files.py", "# measure each file\n")
    for search in ("grep -rn measure scripts", "Grep pattern='measure' path='scripts'", "Glob pattern='**/*.py' path='scripts'"):
        found = open_after(project, "already-there", "search: `grep -rl total data`", f"search: `{search}`", "code")
        assert "`scripts/measure_files.py`" in found, search


def test_the_design_file_is_no_hit_of_its_own_search(project):
    assert open_after(project, "already-there", "grep -rl total data", "grep -rl add_rows .", "code") is None


def test_two_places_for_one_job_need_a_reason_and_what_keeps_them_equal(project):
    head = "| Hit | Decision |\n|---|---|\n"
    for decision, settled in (("both stay", False), ("both stay because one prints", False), ("fine", False),
                              ("both stay because one prints; equal: both call `read_rows`", True)):
        found = open_after(project, "already-there", "hits: none\n", f"\n{head}| data/rows.csv | {decision} |\n", "code")
        assert (found is None) == settled, decision


def test_already_there_is_owed_by_each_kind_that_adds_something(project):
    owed = [kind for kind in pq.KINDS if missing(project(design(kind)), "already-there")]
    assert owed == [kind for kind in pq.KINDS if kind not in ("experiment", "removal")]
    assert missing(project(design("removal, code")), "already-there")


def test_what_is_lost_is_owed_by_a_removal_and_by_a_part_that_replaces_something(project):
    owed = [bool(missing(project(design(kind, text)), "what-is-lost")) for kind, text in (
        ("removal", "The sheet goes."), ("code", "It replaces the old sheet."), ("format", "The sheet is replaced by a table."),
        ("code", "It adds two numbers."), ("code", "It never replaces a row."), ("code", "It replaces nothing."))]
    assert owed == [True, True, True, False, False, False]


def test_what_is_lost_marks_each_member_as_kept_moved_or_dropped(project):
    assert "the monthly sheet" in open_after(project, "what-is-lost", "dropped because nobody opens it", "gone", "removal")
    assert "`command:`" in open_after(project, "what-is-lost", "command: `ls data`", "", "removal")


def test_binding_rules_is_owed_only_in_a_project_with_rules(project, tmp_path):
    path = project(design())
    assert missing(path, "binding-rules") is None
    for name in ("CLAUDE.md", ".claude/rules/deep/amounts.md"):
        add_file(name, "# Amounts\n")
        assert missing(path, "binding-rules"), name
        (tmp_path / name).unlink()
    assert missing(path, "binding-rules") is None


def test_binding_rules_reads_the_rules_of_the_config(project):
    path = project(design())

    def asked(config=None):
        return [ask.seen for ask in pq.owed({"design": [path]}, "design", config=config) if ask.id == "binding-rules"]

    assert asked({"repos": [{"path": "."}]}) == asked({"repos": []}) == asked({}) == asked() == []
    assert asked({"repos": [{"path": ".", "rules": ["docs/rules.md#Amounts"]}]}) == ["docs/rules.md#Amounts"]
    add_file("planwise/config.yaml", "project:\n  name: Ledger\nplanwise_root: planwise\nrepos:\n  - path: .\n    rules: ['docs/x.md']\n")
    assert asked() == ["docs/x.md"]


def test_missing_answers_reads_the_config_that_its_caller_gives(project):
    path = project(design(answers=FULL["code"], whole=WHOLE))
    assert pq.missing_answers([path]) == []
    config = {"repos": [{"path": ".", "rules": ["docs/rules.md"]}]}
    assert [(ask.id, ask.seen) for ask in pq.missing_answers([path], config=config)] == [("binding-rules", "docs/rules.md")]


def test_a_config_that_cannot_be_read_ends_the_command_with_exit_2(project, monkeypatch, capsys):
    path = project(design())
    add_file("planwise/config.yaml", "project:\n  name: Ledger\nplanwise_root: planwise\n")
    import config_loader
    assert config_loader.find_config_upward(Path.cwd())
    monkeypatch.setattr(config_loader, "find_config_upward", lambda start: Path("planwise/config.yaml"))
    add_file("planwise/config.yaml", "repos: [\n")
    assert pq.main(["--design", path]) == 2
    assert "config.yaml" in capsys.readouterr().err


def test_each_named_rule_heading_exists(project):
    add_file("CLAUDE.md", "# Rules\n\n## `Amounts`\n\n```\n## Fenced\n```\n")

    def lacking(old, new):
        whole = dict(WHOLE, **{"binding-rules": BINDING_RULES.replace(old, new)})
        return missing(project(design(answers=FULL["code"], whole=whole)), "binding-rules")

    assert lacking("", "") is None
    assert lacking("Amounts", "## amounts") is None
    assert lacking("Amounts", "whole file") is None
    assert "`Totals`" in lacking("Amounts", "Totals")
    assert "`Fenced`" in lacking("Amounts", "Fenced")
    assert "`GONE.md`" in lacking("CLAUDE.md", "GONE.md")
    assert "`wins:`" in lacking("wins: none, because one rule applies", "")
    assert "because" in lacking(BINDING_RULES, "none")
    assert lacking(BINDING_RULES, "none because no rule speaks of numbers") is None


def test_open_choice_stands_once_per_design_and_takes_none(project):
    text = design().replace("## Design Questions", "### second\n\nKind: removal\n\nIt goes.\n\n## Design Questions")
    assert [ask.about for ask in pq.missing_answers([project(text)]) if ask.id == "open-choice"] == ["design.md"]
    for answer, settled in (("none", True), ("`none`.", True), (OPEN_CHOICE, True), ("the currency", False),
                            (OPEN_CHOICE.replace("the owner", "nobody"), False), (OPEN_CHOICE.replace("euro", ""), False)):
        found = missing(project(design(whole={"open-choice": answer})), "open-choice")
        assert (found is None) == settled, answer


# --- The form of each part ---

TEMPLATE = Path(pq.__file__).resolve().parent.parent / "templates" / "design-document.md"


def template_gaps():
    """Where the kinds and the question ids of the template differ from the registry."""
    shown = pq.read_design(TEMPLATE)
    kinds = [kind for part in shown.parts for kind in part.kinds]
    gaps = [] if sorted(kinds) == sorted(pq.KINDS) else [f"kinds: {sorted(kinds)}"]
    asked = [question for question in pq.QUESTIONS if question.moment == "design"]
    pairs = [(part.kinds[0], part.answers, {q.id for q in asked if part.kinds[0] in q.kinds and not q.per_design}) for part in shown.parts]
    pairs.append(("the design", shown.answers, {q.id for q in asked if q.per_design}))
    return gaps + [f"{place}: {qid}" for place, answers, ids in pairs for qid in sorted(set(answers) ^ ids)]


def test_the_template_shows_each_kind_and_each_question_of_the_registry():
    assert template_gaps() == []


def test_the_comparison_reports_a_question_that_the_template_does_not_show(monkeypatch):
    value_path = next(question for question in pq.QUESTIONS if question.id == "value-path")
    monkeypatch.setattr(pq, "QUESTIONS", (*pq.QUESTIONS, dataclasses.replace(value_path, id="new-question")))
    assert template_gaps() == ["format: new-question"]


def test_the_comparison_reads_no_question_of_another_moment(monkeypatch):
    later = dataclasses.replace(pq.QUESTIONS[0], id="later", moment="tasks")
    monkeypatch.setattr(pq, "QUESTIONS", (*pq.QUESTIONS, later))
    assert template_gaps() == []


def test_the_form_option_prints_the_block_of_the_template(capsys, subtests):
    text = TEMPLATE.read_text(encoding="utf-8")
    for kind in pq.KINDS:
        with subtests.test(kind):
            assert pq.main(["--form", kind]) == 0
            assert capsys.readouterr().out.replace("\r\n", "\n") in text
    assert text.endswith(pq.form_of_design())


def test_the_form_option_refuses_an_unknown_kind_and_a_design_beside_it(capsys):
    for arguments in (["--form", "widget"], ["--form", "code", "--design", "x.md"], []):
        with pytest.raises(SystemExit) as caught:
            pq.main(arguments)
        assert caught.value.code == 2


def test_the_example_answers_of_the_template_settle_every_question(project, tmp_path):
    (tmp_path / ".git").rmdir()  # So that the native searches of the examples run.
    add_file("CLAUDE.md", "# Rules\n\n## Amounts\n")
    add_file("data/invoices.csv", "4711;Ada;1250\n")
    add_file("tools/print_invoice.py", "# print one row of invoices.csv\n")
    path = project(TEMPLATE.read_text(encoding="utf-8"))
    assert [ask.line() for ask in pq.missing_answers([path])] == []
    asked = {(ask.about.partition("#")[2], ask.id) for ask in pq.owed({"design": [path]}, "design", answered=True)}
    shown = pq.read_design(path)
    assert asked == {(part.name, qid) for part in shown.parts for qid in part.answers} | {("", qid) for qid in shown.answers}


# --- The questions about the sources of a plan ---

WISHES = "# Wishes\n\n1. Print each row.\n2. Sort the rows.\n3. Count the rows.\n4. Name the clerk.\n5. Close the day.\n"


def item(qid="D1", statement="The ledger is flat.", **more):
    return {"id": qid, "kind": "requirement", "statement": statement, **more}


def quoting(qid, words, path="wishes.md", **more):
    return item(qid, **{"statement": words, **more}, source={"path": path, "part": words})


def plan(*items, tasks=(), **more):
    """A plan of version 2 with these items, and with its tasks in one session."""
    return {"spec_version": 2, "abbrev": "LDG", "items": list(items),
            "sprints": [{"number": 1, "sessions": [{"number": 1, "tasks": [dict(task, number=n) for n, task in enumerate(tasks, 1)]}]}], **more}


def answer(ask, about, text):
    return {"ask": ask, "about": about, "answer": text}


def asked(spec, qid, runs=None, answered=False, config=None):
    """The questions with this id, by the thing that each one is about."""
    return {ask.about: ask for ask in pq.owed(spec, "spec", runs=runs, answered=answered, config={} if config is None else config) if ask.id == qid}


def test_a_wish_that_no_item_quotes_is_printed(project):
    project(WISHES, "wishes.md")
    items = [quoting(f"D{n}", words) for n, words in enumerate(("Print each row.", "Sort the rows", "3. Count the rows.", "Name the clerk"), 1)]
    assert list(asked(plan(*items, requirements="wishes.md"), "uncovered-source")) == ['wishes.md "Close the day."']
    assert "Close the day." in asked(plan(*items, requirements="wishes.md"), "uncovered-source")['wishes.md "Close the day."'].words
    assert asked(plan(*items, requirements="none"), "uncovered-source") == {}


def test_the_design_and_each_sprint_source_are_read_for_uncovered_text(project):
    project("Sum the rows.\n", "design.md")
    project("Draw a line.\n", "source.md")
    spec = plan(design=["design.md"])
    spec["sprints"][0]["sources"] = [{"path": "source.md", "use": "primary"}]
    assert list(asked(spec, "uncovered-source")) == ['design.md "Sum the rows."', 'source.md "Draw a line."']
    assert asked(plan(design="none because the request is one line"), "uncovered-source") == {}


def test_a_quote_covers_only_the_text_that_it_names(project):
    project("- total\n- the total per day\n\n| Id | Wish |\n|---|---|\n| W1 | sort |\n| W2 | count |\n", "wishes.md")
    items = [quoting("D1", "the total per day"), quoting("D2", "| W1 | sort |"), quoting("D3", "count", path="other.md")]
    assert list(asked(plan(*items, requirements="wishes.md"), "uncovered-source")) == ['wishes.md "total"', 'wishes.md "W2 / count"']


def test_each_id_of_a_table_that_no_unit_shows_is_a_unit_too(project):
    project("```\n| Id | Wish |\n|---|---|\n| W1 | sort |\n```\n", "wishes.md")
    assert 'wishes.md "W1"' in asked(plan(requirements="wishes.md"), "uncovered-source")
    assert 'wishes.md "W1"' not in asked(plan(quoting("D1", "| W1 | sort |"), requirements="wishes.md"), "uncovered-source")


def test_an_item_that_names_only_a_heading_covers_the_text_of_its_statement(project):
    project("## Rows\n\nSort the rows.\n\nCount the rows.\n", "wishes.md")
    one = item("D1", "Sort the rows.", source={"path": "wishes.md", "part": "## Rows"})
    assert list(asked(plan(one, requirements="wishes.md"), "uncovered-source")) == ['wishes.md "Count the rows."']


def test_one_answer_leaves_out_a_whole_section(project):
    project("Print each row.\n\n## Later\n\nSort the rows.\n\nCount the rows.\n", "wishes.md")
    spec = plan(quoting("D1", "Print each row."), requirements="wishes.md", answers=[answer("uncovered-source", "wishes.md ## Later", "The owner wants it next year")])
    assert asked(spec, "uncovered-source") == {}
    assert list(asked(spec, "uncovered-source", answered=True)) == ["wishes.md ## Later"]
    spec["answers"][0]["answer"] = "none"
    assert "reason" in asked(spec, "uncovered-source")["wishes.md ## Later"].missing[0]
    spec["answers"][0]["about"] = "wishes.md ## Sooner"
    assert len(asked(spec, "uncovered-source")) == 2


def test_each_of_two_answers_about_one_text_counts_as_asked(project):
    project("## Later\n\n### Rows\n\nSort the rows.\n", "wishes.md")
    abouts = ["wishes.md ## Later", "wishes.md ### Rows", 'wishes.md "Sort the rows."']
    spec = plan(requirements="wishes.md", answers=[answer("uncovered-source", about, "The owner wants it next year") for about in abouts])
    assert list(asked(spec, "uncovered-source", answered=True)) == abouts
    assert asked(spec, "uncovered-source") == {}


def test_a_part_that_a_sprint_leaves_to_another_one_is_answered_by_the_field(project):
    project("## Later\n\nSort the rows.\n", "source.md")
    spec = plan()
    spec["sprints"][0]["sources"] = [{"path": "source.md", "part": "## Later", "left_to": "S02"}]
    assert asked(spec, "uncovered-source") == {}
    assert len(asked(spec, "uncovered-source", answered=True)) == 1
    del spec["sprints"][0]["sources"][0]["left_to"]
    assert len(asked(spec, "uncovered-source")) == 1


def test_a_source_file_that_does_not_exist_is_reported_unless_a_task_writes_it(project):
    assert "no such file" in asked(plan(requirements="gone.md"), "uncovered-source")["gone.md"].seen
    writer = {"agent": "Opus", "outputs": [{"path": "gone.md", "action": "create"}]}
    assert asked(plan(requirements="gone.md", tasks=[writer]), "uncovered-source") == {}


def test_source_says_names_each_number_and_limiting_word_that_the_statement_lacks(project):
    quote = "A clerk must close the day within 5 hours"
    lacks = {text: [ask.seen for ask in asked(plan(quoting("D1", quote, statement=text)), "source-says").values()] for text in (
        "A clerk closes the day.", "A clerk must close the day.", "A clerk must close the day within five hours.")}
    assert ["must" in seen[0] and "5" in seen[0] for seen in list(lacks.values())[:1]] == [True]
    assert "must" not in lacks["A clerk must close the day."][0].split(quote)[1]
    assert lacks["A clerk must close the day within five hours."] == []


def test_source_says_reads_no_number_out_of_a_list_mark_or_a_name(project):
    assert asked(plan(quoting("D1", "3. Sort the W1 rows", statement="Sort the rows")), "source-says") == {}


def test_source_says_asks_for_a_reason_that_the_source_does_not_hold(project):
    project("Keep it flat, because one clerk writes.\n", "wishes.md")

    def owed(**more):
        return bool(asked(plan(quoting("D1", "Keep it flat", **more)), "source-says"))

    assert owed(reason="A tree is slow")
    assert not owed(reason="one clerk writes")
    assert not owed(reason="There is one writer", reason_from='wishes.md "one clerk writes"')
    assert owed(reason="There is one writer", reason_from='wishes.md "two clerks write"')
    assert not owed(reason="There is one writer", reason_from="own judgment")


def test_source_says_takes_an_own_conclusion_with_its_reason(project):
    spec = plan(quoting("D1", "Rows may repeat", statement="Rows repeat"), answers=[answer("source-says", "items[0]", "It is fine")])
    assert "own conclusion because" in asked(spec, "source-says")["items[0]"].missing[0]
    spec["answers"][0]["answer"] = "own conclusion because the ledger repeats rows today"
    assert asked(spec, "source-says") == {}


FOLDER = {"id": "folder", "kind": "measured", "command": "ls archive"}
BRANCH = "Move old rows only when the archive exists"


def result(statement=BRANCH, runs=None, text="", facts=(FOLDER,), **more):
    """What `other-branch` prints for one item, answered or not."""
    given = [answer("other-branch", "items[0]", text)] if text else []
    return asked(plan(item("D1", statement, **more), facts=list(facts), answers=given, tasks=[{"agent": "Opus"}]), "other-branch", runs, True).get("items[0]")


def test_an_item_that_depends_on_a_folder_that_does_not_exist_is_printed_with_the_stored_result(project):
    runs = [{"id": "folder", "output": "No such file or directory", "exit": 2}]
    ask = result(f"{BRANCH} ({{fact:folder}})", runs)
    assert "No such file or directory" in ask.words
    assert "exit 2" in ask.words
    assert "ls archive" in ask.words


def test_other_branch_says_that_the_fact_did_not_run_yet(project):
    for runs in (None, [], [{"id": "other", "output": "1", "exit": 0}]):
        ask = result(f"{BRANCH} ({{fact:folder}})", runs)
        assert "not run yet" in ask.words
        assert "ls archive" in ask.words


def test_other_branch_says_that_no_fact_tests_the_condition(project):
    assert "no fact tests this condition" in result().words
    assert "no fact tests this condition" in result(f"{BRANCH} ({{fact:folder}})", facts=[dict(FOLDER, kind="value")]).words


def test_the_answer_may_cite_the_fact(project):
    ask = result(text="stop; {fact:folder} holds when exit 0")
    assert "not run yet" in ask.words
    assert ask.missing == ()


def test_other_branch_needs_a_task_or_stop_and_the_result_that_holds(project):
    for text, lacks in (("{fact:folder} holds when exit 0", "stop"), ("stop; {fact:folder}", "holds when"), ("stop", "fact"),
                        ("LDG-S01-01-07; {fact:folder} holds when exit 0", "stop"), ("stop; {fact:folder} holds when it is there", "holds when"),
                        ("LDG-S01-01-01; {fact:folder} holds when exit 0", None), ("stop, no fact because a user decides it", None)):
        ask = result(text=text)
        assert (lacks in " ".join(ask.missing)) if lacks else ask.missing == (), text


def test_a_condition_that_does_not_hold_leaves_the_tasks_of_its_item_without_work(project):
    runs = [{"id": "folder", "output": "", "exit": 2}]
    right = "stop; {fact:folder} holds when exit 0"
    tasks = {"tasks": ["LDG-S01-01-01"]}
    assert "owed_to" in result(runs=runs, text=right, **tasks).missing[0]
    assert result(runs=runs, text=f"{right}; its tasks still run because they make the folder", **tasks).missing == ()
    assert result(runs=runs, text=right, owed_to="S02", owed_when="exists archive").missing == ()
    assert result(runs=[{"id": "folder", "output": "", "exit": 0}], text=right, **tasks).missing == ()


def test_each_form_of_a_result_is_compared_with_the_record(project):
    for form, output, holds in (("= 3", "3", True), ("= 3", "4", False), (">= 3", "4", True), ("<= 3", "4", False), ("empty", "", True),
                                ("empty", "x", False), ('has "row"', "a row", True), ('not "row"', "a row", False), ("= 3", "none", False)):
        ask = result(runs=[{"id": "folder", "output": output, "exit": 0}], text=f"stop; {{fact:folder}} holds when {form}", tasks=["LDG-S01-01-01"])
        assert (ask.missing == ()) == holds, form


def test_a_state_that_lasts_needs_the_event_that_starts_it_and_the_one_that_ends_it(project):
    for word in ("until", "while", "after", "hold"):
        ask = result(f"Keep the rows {word} the day", text="fine")
        assert ["starts" in ask.missing[0], "ends" in ask.missing[1]] == [True, True]
    assert result("Keep the rows until noon", text="starts: the first row; ends: the noon bell").missing == ()


def test_each_condition_word_owes_other_branch_and_a_word_inside_another_one_does_not(project):
    for word in ("if", "unless", "when", "otherwise", "fallback"):
        assert result(f"Sort the rows {word} new"), word
    assert result("Shift the whenever rows of the household") is None


def test_an_outcome_or_another_item_that_names_the_item_settles_other_branch(project):
    spec = plan(item("D1", BRANCH), item("D12", "Sort the rows"))
    assert list(asked(spec, "other-branch")) == ["items[0]"]
    named = dict(spec, facts=[{"id": "state", "kind": "words", "outcomes": [{"value": "GONE", "then": "stop, D1 does not hold"}]}])
    assert asked(named, "other-branch") == {}
    assert asked(dict(spec, items=[*spec["items"], item("D3", "Without the archive of D1 the rows stay")]), "other-branch") == {}
    assert asked(dict(spec, items=[*spec["items"], item("D3", "The archive of D12 stays")]), "other-branch")


def test_other_branch_reads_the_paragraph_of_an_item_without_a_statement(project):
    project("Move the rows.\n\nMove old rows\nwhen the day ends.\n", "wishes.md")
    one = {"id": "D1", "kind": "requirement", "source": {"path": "wishes.md", "part": "Move old rows"}}
    assert list(asked(plan(one), "other-branch")) == ["items[0]"]


# --- The questions about risk ---

TASK = "sprint[0].session[0].task[0]"
PRUNE = {"agent": "Opus", "outputs": [{"path": "src/prune.py", "action": "create"}], "changes": [{"kind": "add", "new": "prune_rows", "design": "## old_rows"}]}
PRUNE_DESIGN = design(text="It deletes the rows of last year.", name="old_rows")
YES = "yes: rows of last year; review: LDG-S01-01-02; fix: LDG-S01-01-03; second review: LDG-S01-01-04"


def risky(text="", task=PRUNE):
    given = [answer("destructive", TASK, text)] if text else []
    return plan(design=["design.md"], tasks=[task, *[{"agent": "Opus"}] * 3], answers=given)


def test_a_yes_without_its_review_task_leaves_destructive_open(project):
    project(PRUNE_DESIGN)
    assert "design.md#old_rows" in asked(risky(), "destructive")[TASK].seen
    assert "`review:`" in " ".join(asked(risky("yes: rows of last year"), "destructive")[TASK].missing)
    assert asked(risky(YES), "destructive") == {}
    assert asked(risky(YES), "destructive", answered=True)[TASK].missing == ()


def test_a_yes_names_its_branch_and_three_tasks_that_the_plan_has(project):
    project(PRUNE_DESIGN)
    for old, new, lacks in (("review: LDG-S01-01-02; ", "", "`review:`"), ("; second review: LDG-S01-01-04", "", "`second review:`"),
                            ("fix: LDG-S01-01-03", "fix: LDG-S01-01-09", "`fix:`"), ("rows of last year", "", "branch"),
                            ("fix: LDG-S01-01-03", "fix: later", "`fix:`")):
        missing_parts = asked(risky(YES.replace(old, new, 1)), "destructive")[TASK].missing
        assert len(missing_parts) == 1 and lacks in missing_parts[0], new
    assert asked(risky(YES.replace("LDG-", "")), "destructive") == {}


def test_a_no_to_destructive_gives_its_reason(project):
    project(PRUNE_DESIGN)
    assert asked(risky("no"), "destructive")
    assert asked(risky("no because the rows are copies"), "destructive") == {}


def test_destructive_reads_the_present_text_of_a_code_output_and_of_no_text_file(project):
    project(design(text="It adds rows.", name="old_rows"))
    assert asked(risky(), "destructive") == {}
    add_file("src/prune.py", "os.unlink(path)\n")
    assert "unlink in src/prune.py" in asked(risky(), "destructive")[TASK].seen
    folder = dict(PRUNE, outputs=[{"path": "src/", "action": "edit", "endings": [".py"]}])
    assert "src/prune.py" in asked(risky(task=folder), "destructive")[TASK].seen
    add_file("docs/prune.md", "delete the row\n")
    assert asked(risky(task=dict(PRUNE, outputs=[{"path": "docs/prune.md", "action": "edit"}])), "destructive") == {}


def test_destructive_finds_the_design_part_through_the_items_of_the_task(project):
    project(PRUNE_DESIGN)
    task = {"agent": "Opus", "outputs": PRUNE["outputs"]}
    for part, tasks, owed in (("### old_rows", ["LDG-S01-01-01"], True), ("the rows of last year", ["LDG-S01-01-01"], True),
                              ("### old_rows", ["writes: src/"], True), ("### old_rows", ["LDG-S01-01-02"], False)):
        spec = dict(risky(task=task), items=[item("D1", source={"path": "design.md", "part": part}, tasks=tasks)])
        assert bool(asked(spec, "destructive")) == owed, (part, tasks)


def test_the_destructive_words_match_as_whole_words_in_each_form(project):
    from plan_questions_spec import DESTRUCTIVE_WORDS
    assert DESTRUCTIVE_WORDS == ("delete", "remove", "unlink", "overwrite", "truncate", "prune", "purge", "drop", "migrate", "rm", "mv")
    for text in (*DESTRUCTIVE_WORDS, "It deletes rows", "removing", "dropped", "migrated", "delete_rows()", "Truncates"):
        project(design(text=f"Now {text} here.", name="old_rows"))
        assert asked(risky(), "destructive"), text
    for text in ("form", "platform", "dropdown", "removal", "backdrop"):
        project(design(text=f"Now {text} here.", name="old_rows"))
        assert asked(risky(), "destructive") == {}, text


CODE = {"agent": "Opus", "outputs": [{"path": "src/rows.py", "action": "create"}]}


def test_no_gate_is_owed_once_while_a_lint_or_a_test_command_is_absent(project):
    add_file("pytest.ini", "[pytest]\n")
    for config, lacks in (({}, ["lint", "test"]), ({"build_commands": {"lint": "ruff check", "test": ""}}, ["test"]),
                          ({"build_commands": {"test": "pytest"}}, ["lint"]), ({"build_commands": {"lint": "ruff check", "test": "pytest"}}, []),
                          ({"build_commands": {"lint": "ruff check", "verify": ["pytest"]}}, []),
                          ({"repos": [{"path": ".", "gates": [{"kind": "test", "command": "pytest"}, {"kind": "lint", "command": "ruff check"}]}]}, []),
                          ({"repos": [{"path": ".", "gates": [{"kind": "test"}, {"kind": "lint", "command": "ruff check"}]}]}, ["test"]),
                          ({"repos": [{"path": "other", "gates": [{"kind": "test", "command": "pytest"}]}]}, ["lint", "test"])):
        asks = asked(plan(tasks=[CODE, CODE]), "no-gate", config=config)
        assert list(asks) == (["sprints"] if lacks else []), config
        assert [kind for kind in ("lint", "test") if f"no {kind} command" in "".join(ask.seen for ask in asks.values())] == lacks


def test_no_gate_prints_the_candidates_and_takes_a_reason(project):
    add_file("pytest.ini", "[pytest]\n")
    assert "`pytest`" in asked(plan(tasks=[CODE]), "no-gate")["sprints"].words
    for text, settled in (("pytest", True), ("none", False), ("none because no tool reads this language", True)):
        assert (asked(plan(tasks=[CODE], answers=[answer("no-gate", "sprints", text)]), "no-gate") == {}) == settled, text


def test_no_gate_is_not_owed_by_a_plan_that_writes_no_code(project):
    assert asked(plan(tasks=[{"agent": "Opus", "outputs": [{"path": "docs/rows.md", "action": "edit"}]}]), "no-gate") == {}


def tier(agent, changes=(), path="docs/rows.md", action="edit", **more):
    return bool(asked(plan(tasks=[{"agent": agent, "outputs": [{"path": path, "action": action}], "changes": list(changes), **more}]), "agent-tier"))


def test_a_smaller_model_that_edits_a_text_or_rule_file_owes_agent_tier(project):
    assert [tier(agent) for agent in ("Haiku", "Sonnet", "Opus")] == [True, True, False]
    assert tier("Haiku", path=".claude/rules/rows")
    assert not tier("Haiku", path="src/rows.py")
    assert not tier("Haiku", action="create")
    assert not tier("Haiku", agent_reason="One word changes, and a test reads it")


def test_an_opus_task_that_copies_code_which_the_plan_holds_owes_agent_tier(project):
    copy = {"kind": "copy", "old": "src/rows.py read_rows", "new": "def read_rows(path):\n    return open(path).readlines()"}
    assert tier("Opus", [copy], "src/other.py", "create")
    assert not tier("Opus", [copy, {"kind": "add", "new": "sort_rows"}], "src/other.py", "create")
    assert not tier("Opus", [], "src/other.py", "create")


def test_an_opus_task_with_a_test_for_each_case_owes_agent_tier(project):
    cases = [{"given": "a | b", "kind": "works", "result": "2", "test": "test_rows"}, {"given": "a", "kind": "fails", "result": "error"}]
    add = {"kind": "add", "new": "sort_rows", "cases": cases}
    assert not tier("Opus", [add], "src/rows.py", "create")
    assert tier("Opus", [dict(add, cases=[dict(case, test="test_rows") for case in cases])], "src/rows.py", "create")


def test_the_questions_about_the_spec_stay_silent_in_a_plan_of_version_1(project):
    project(PRUNE_DESIGN)
    project(WISHES, "wishes.md")
    spec = dict(risky(), items=[item("D1", BRANCH)], requirements="wishes.md")
    assert {ask.id for ask in pq.owed(spec, "spec", config={})} == {"uncovered-source", "other-branch", "destructive", "no-gate", "absent-fields"}
    assert pq.owed(dict(spec, spec_version=1), "spec", config={}) == []
    spec["sprints"][0]["sessions"][0]["spec_version"] = 2
    assert {ask.id for ask in pq.owed(dict(spec, spec_version=1), "spec", config={})} == {"destructive", "no-gate"}


def test_an_answer_may_spell_the_place_of_its_task_in_each_form(project):
    project(PRUNE_DESIGN)
    for about in ("plan.sprints[0].sessions[0].tasks[0]", "sprints[0].sessions[0].tasks[0]"):
        spec = dict(risky(), answers=[answer("destructive", about, YES)])
        assert asked(spec, "destructive") == {}, about
    task = dict(PRUNE, answers=[answer("destructive", "task", YES)])
    assert asked(risky(task=task), "destructive") == {}


SCRIPTS = Path(pq.__file__).parent
LOOKS_RE = re.compile(r"\b(?:isfile|isdir|is_file|is_dir|exists|iterdir|listdir|scandir|walk|rglob|glob|read_text|read_bytes|open|stat|detect|project_config)\s*\(")


def test_a_condition_looks_at_the_project_through_its_subject_only():
    """Each condition of the spec and of its tasks stands in one of these files, so none can look without a record."""
    questions = [question for question in pq.QUESTIONS if question.moment != "design"]
    names = {question.condition.__module__ for question in questions}
    assert names and all(name.startswith("plan_questions_") for name in names), names
    for name in (*names, "plan_question_commands"):
        text = (SCRIPTS / f"{name}.py").read_text(encoding="utf-8")
        assert not LOOKS_RE.findall(text), name
    assert LOOKS_RE.search((SCRIPTS / "plan_question_types.py").read_text(encoding="utf-8"))


def test_each_look_of_a_subject_is_recorded(project):
    subject = pq.Subject(config={})
    subject.settings()
    assert subject.looked == []
    for look in (lambda s: s.text("docs/gone.md"), lambda s: s.files_below("data"), lambda s: s.names_in("data"), lambda s: s.commands_in("."), lambda s: s.is_folder("data"),
                 lambda s: s.settings()):
        subject = pq.Subject()
        look(subject)
        assert len(subject.looked) == 1
    assert "data/rows.csv" in pq.Subject().files_below("data") and "rows.csv" in pq.Subject(files={"data/new.csv": ""}).names_in("data")


def test_owed_names_each_question_that_looked_at_the_project(project):
    """A question that looks only for some plans is named for these plans only."""
    def looked(**task):
        spec = {"spec_version": 2, "abbrev": "SHOP", "sprints": [{"number": 1, "sessions": [{"number": 1, "tasks": [{"number": 1, "agent": "Opus", **task}]}]}]}
        found = set()
        for moment in ("spec", "tasks"):
            pq.owed(spec, moment, looked=found)
        return found
    assert looked() == set()
    run = looked(steps=[{"text": "Load it.", "runs": [{"command": "make load"}]}])
    assert "unknown-command" in run and "agent-tier" not in run
    code = looked(outputs=[{"path": "tools/clean.py", "action": "edit"}])
    assert {"destructive", "no-gate", "shared-number"} <= code and "unknown-command" not in code
