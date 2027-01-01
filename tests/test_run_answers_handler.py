"""Text-pin tests for `handlers/run-answers.md`, the answer step of `/planwise run --answer`.

The handler is prose that an agent follows, so these tests pin the parts that a later edit
could break without an error: the commands against the `--help` of the real scripts, the
order of the steps and of the acts, the rules on a skip and a rejection, the checkout that
holds the work, the conditions of the resume, and the treatment of an overturned decision.

The plugin root comes from one module-level constant. The environment variable
PLANWISE_RUN_ANSWERS_ROOT overrides it, which lets a proof run point the tests at a
scratch copy. A missing root fails the tests and never skips them.

Cannot see: whether an agent follows the text, and whether a command other than `list` works
on a real ledger.

Run with:  python -m pytest tests/test_run_answers_handler.py -q
"""

import functools
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

PLUGIN = Path(
    os.environ.get("PLANWISE_RUN_ANSWERS_ROOT")
    or Path(__file__).resolve().parent.parent / "plugins" / "planwise"
)
HANDLER = PLUGIN / "handlers" / "run-answers.md"
POLICY = PLUGIN / "references" / "auto-mode-policy.md"
AUTO_RUN_REFERENCE = PLUGIN / "references" / "auto-run.md"

SCRIPTS = {"plan_decisions.py", "auto_run.py", "plan_chain.py", "release_review.py"}
STEPS = [
    "List the Records",
    "Ask Each Open Gate",
    "Review the Assumed Decisions",
    "Apply or Hand Over the Answers",
    "Ask the Stale Decisions",
    "Report and Resume",
]
FLAG = re.compile(r"(?<![\w-])--[a-z][a-z-]*")


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _handler() -> str:
    return _read(HANDLER)


def _step(number: int) -> str:
    """The body of one step, without its heading line."""
    found = re.search(rf"(?ms)^### Step {number}: [^\n]*\n(.*?)(?=^### Step |\Z)", _handler())
    assert found, f"the handler has no Step {number}"
    return found.group(1).strip()


def _between(text: str, start: str, end: str) -> str:
    """The text from `start` up to `end`. Both must stand there, in this order."""
    begin = text.index(start)
    return text[begin : text.index(end, begin + len(start))]


def _in_order(text: str, *parts: str) -> None:
    """Assert that each part stands in the text after the end of the part before it."""
    position = 0
    for part in parts:
        found = text.find(part, position)
        assert found >= 0, f"missing, or out of order: {part!r}"
        position = found + len(part)


def _sentence(text: str, fragment: str) -> str:
    """The first sentence that holds the fragment."""
    for line in text.splitlines():
        for sentence in re.split(r"(?<=[.!?])\s+", line.strip()):
            if fragment in sentence:
                return sentence
    raise AssertionError(f"no sentence holds {fragment!r}")


def _rows(text: str) -> list[str]:
    """The body rows of the first table in the text."""
    table = re.search(r"(?m)^\|[^\n]*\n\|[-| ]+\|\n((?:\|[^\n]*(?:\n|\Z))+)", text)
    assert table, "no table"
    return table.group(1).splitlines()


def _items(text: str) -> list[str]:
    """The items of the numbered lists in the text, with their indented lines."""
    return re.findall(r"(?ms)^\d+\. (.*?)(?=^\S|\Z)", text)


def _bullet(text: str, start: str) -> str:
    """The bullet that starts with `- ` and the given text, with its indented lines."""
    found = re.search(rf"(?ms)^- {re.escape(start)}.*?(?=^\S|\Z)", text)
    assert found, f"no bullet starts with {start!r}"
    return found.group(0)


def _commands(text: str) -> list[str]:
    """Each command line of the fenced bash blocks, an indented block included."""
    blocks = re.findall(r"(?ms)^ *```bash\n(.*?)^ *```$", text)
    return [line.strip() for block in blocks for line in block.splitlines() if line.strip()]


@functools.cache
def _help_flags(script: str, subcommand: str) -> frozenset:
    argv = [sys.executable, "-B", str(PLUGIN / "scripts" / script)]
    argv += [subcommand] if subcommand else []
    done = subprocess.run(
        [*argv, "--help"], capture_output=True, text=True, encoding="utf-8", timeout=60, check=False
    )
    assert done.returncode == 0, f"{script} {subcommand} --help: {done.stderr}"
    return frozenset(FLAG.findall(done.stdout))


def test_answers_commands_are_real():
    lines = [line for line in _commands(_handler()) if line.startswith("python ")]
    seen = set()
    for line in lines:
        found = re.search(r"/scripts/(\w+\.py)(?: --config \S+)?(?: ([a-z][a-z-]*))?", line)
        assert found, f"no script in: {line}"
        script, subcommand = found.group(1), found.group(2) or ""
        seen.add(script)
        known = _help_flags(script, "") | _help_flags(script, subcommand)
        unknown = set(FLAG.findall(line)) - known
        assert not unknown, f"{script} {subcommand} has no {sorted(unknown)}"
    assert seen == SCRIPTS
    # Two flags stand in the prose only, as a change to a fenced command.
    assert "--open" in _step(1) and "--open" in _help_flags("plan_decisions.py", "list")
    assert "--reject" in _step(2) and "--reject" in _help_flags("plan_decisions.py", "answer")


def test_answers_six_steps_stand_in_order():
    headings = re.findall(r"(?m)^### Step (\d+): ([^\r\n]+)$", _handler())
    assert headings == [(str(number), name) for number, name in enumerate(STEPS, 1)]


def test_answers_a_skip_records_nothing():
    sentence = _sentence(_step(2), "For a skipped gate")
    assert sentence.startswith("For a skipped gate") and "run no command" in sentence
    skip = [row for row in _rows(_step(3)) if row.startswith("| `Skip` |")]
    assert len(skip) == 1 and "Record nothing" in skip[0]
    assert not [x for x in _handler().splitlines() if "skipped" in x and "plan_decisions.py" in x]


def test_answers_confirm_before_a_dialog_can_overturn():
    step = _step(3)
    _in_order(
        step,
        "Confirm every other decision of the table first",
        "Then ask one dialog for each named one",
    )
    _in_order(step, " --keep ", "The dialog of a named decision")


def test_answers_a_rejection_and_what_waits():
    step = _step(2)
    refusal = _sentence(step, "`--reject` in place of `--letter`")
    assert "a choice that refuses a declared gate" in refusal and "`Allowed Answers`" in refusal
    session_end = _sentence(step, "`{session id}-END`")
    assert "the close of session {session id}" in session_end
    assert "never the raw form" in session_end
    assert "`blocks`" in _sentence(step, "When the list is empty")
    report = _step(6)
    rejected = _between(report, "**A rejected gate.**", "**The resume.**")
    assert any(" withdraw --plan " in line for line in _commands(rejected))
    assert "`record.gates`" in _sentence(rejected, "has its id, its question and its blocks")
    assert "under another id" in _sentence(rejected, "With no such entry")
    _in_order(rejected, "has no `at`, or one that is not earlier than the `at` of this gate", "`gate-not-in-ledger`", "A live run records the gate")
    assert "/planwise run --auto-resume" in _sentence(rejected, "For a stopped run")
    assert "wait" in _sentence(rejected, "A live run records the gate")
    _in_order(rejected, "`record.gates`", "/planwise run --auto-resume", " withdraw --plan ")
    assert "say that its work can go on" in _sentence(report, "For an answered gate")


def test_answers_a_reply_that_postpones():
    sentence = _sentence(_step(2), "A reply that only postpones")
    assert "is a skip" in sentence
    assert '"later"' in sentence and "`--letter`" in sentence
    decision = _sentence(_step(3), "Words that only postpone")
    assert '"later"' in decision and "record nothing" in decision


def test_answers_a_refusal_with_no_declared_row():
    step = _step(2)
    sentence = _sentence(step, "So does each other choice")
    assert sentence.startswith("So does each other choice")
    assert "also when no Orchestration declares the gate" in sentence
    following = _sentence(step[step.index(sentence) + len(sentence) :], "A choice")
    assert "how the work goes on" in following and "keeps its `--letter`" in following


def test_answers_resume_has_three_conditions():
    step = _step(6)
    listed = _between(step, "only when all three conditions hold:", "Then do three acts")
    conditions = [line for line in listed.splitlines() if line.startswith("- ")]
    wanted = [
        ("exactly one run or chain", "`parked-gates`", "could read every state file"),
        ("not gone", "confirmed the merge", "the plan came with it"),
        ("interactive",),
    ]
    assert len(conditions) == len(wanted)
    for condition, parts in zip(conditions, wanted, strict=True):
        assert all(part in condition for part in parts), condition
        assert "this checkout" not in condition
    after = step[step.rindex("--resume --run <state path>") :]
    assert "print the resume command and run nothing" in after
    assert not [line for line in _commands(_handler()) if "--here" in line]
    lost = _sentence(after, "`gate-not-in-ledger`")
    assert '`references/auto-run.md` heading "A Lost Ledger"' in lost
    assert re.search(r"(?m)^#+ A Lost Ledger$", _read(AUTO_RUN_REFERENCE))


def test_answers_one_rule_names_the_checkout():
    step = _step(4)
    rule = _between(step, "**The checkout that holds the work.**", "Three states of a worktree")
    rows = _rows(rule)
    assert len(rows) == 2
    assert rows[0].startswith("| a run or a chain") and "`Checkout:`" in rows[0]
    assert rows[1].startswith("| neither |") and "`ledger`" in rows[1]
    assert not [row for row in rows if "state file" in row]
    third = _between(step, "A confirmed decision needs no further act.", "1. Write the answer")
    assert "In the third state" in third and "the checkout that holds the work" in third
    assert "the checkout that holds the work" in _step(6)
    assert "the checkout that holds the ledger" not in _handler()


def test_answers_finds_the_runs_of_another_checkout():
    found = _between(_step(4), "**Find the runs and the chains**", "A chain at stage `done`")
    items = _items(found)
    assert len(items) == 2
    for part in ("`--status --run <id>`", "each chain", "`record.checkout`", "Take its phase or stage"):
        assert part in items[0], part
    for part in ("`Checkout:` line", "`ledger`", "names another checkout", "run both list commands again"):
        assert part in items[1], part


def _worktree(start: str) -> str:
    """One bullet of the three states of a worktree in Step 4."""
    return _bullet(_between(_step(4), "Three states of a worktree", "| State of the plan |"), start)


def test_answers_a_worktree_that_is_gone():
    gone = _worktree("**The worktree is gone.**")
    for part in (
        "`record.checkout` holds a path",
        "names another folder",
        "Ask the user",
        "change no file for this plan and resume nothing",
    ):
        assert part in gone, part
    held = gone[gone.index("**Held paths.**") : gone.index("**After the yes, test it.**")]
    for part in ("never commits", "`held_paths`", "`ledger` file", "not withdrawn", "were copied", "a yes to both"):
        assert part in held, part
    tested = gone[gone.index("**After the yes, test it.**") :]
    for part in ("`outcome` under `record.sessions` reads `COMPLETE`", "the Master Plan of that checkout",
                 "`record.plan` is not `null`", "did not come with the merge", "resume nothing"):
        assert part in tested, part
    step = _step(6)
    other = step[step.index("In every other case of a stopped run or chain") :]
    assert "each held path must stand there" in _bullet(other, "**The worktree is gone, and Step 4 did not go on")
    here = _bullet(other, "**The user says that the branch is merged")
    assert "`--here`" in here and "never run that call yourself" in here
    assert '`references/auto-run.md` heading "The Checkout of a Run"' in here


def test_answers_an_open_run_asks_nothing_about_a_merge():
    live = _worktree("**The worktree stands, and a run or a chain of the plan is open.**")
    for part in ("`Checkout:` holds the work", "Ask nothing about a merge", "Step 6 may resume there"):
        assert part in live, part


def test_answers_asks_about_the_merge_when_no_run_is_open():
    ended = _worktree("**The worktree stands, and no run and no chain of the plan is open.**")
    asks = _sentence(ended, "Ask only when")
    assert "file to change" in asks and "neither the project root of this session nor the main checkout" in asks
    assert "before any write" in _sentence(ended, "Ask the user once")
    row = _sentence(ended, "`record.history`")
    assert "`land`" in row and "`landed:`" in row
    script = _read(PLUGIN / "scripts" / "auto_run.py")
    assert 'LAND_LANDED = "landed"' in script and 'add_history(state, "land", f"{outcome}: {detail}")' in script
    answers = [line.strip() for line in ended.splitlines() if line.startswith("  - ")]
    assert len(answers) == 3
    no, here, behind = answers
    assert no.startswith("- **It is not merged.**") and "The worktree holds the work" in no
    # An ignored planwise folder never comes with a merge, so the files decide and not the answer alone.
    _in_order(here, "the main checkout has it", "First compare the Master Plan and each Recovery file")
    less = here[here.index("When one shows less or is missing") :]
    assert "git ignores" in less and "the worktree holds the work" in less
    assert "Change no file for this plan" in behind
    assert "type `/planwise run --answer {plan}` again" in _sentence(behind, "update the main checkout")


def test_answers_a_state_file_that_cannot_be_read(tmp_path):
    step = _step(4)
    rule = _between(step, "**A state file that cannot be read.**", "**The checkout that holds the work.**")
    for part in ("in any checkout", "no plan of this command takes the third state", "Change no file", "file no item",
                 "run no `apply`", "resume nothing", "stay stored", "Name the file and the message"):
        assert part in rule, part
    assert "with a state file that can be read" in _sentence(_step(6), "In every other case of a stopped run")

    # Both lists show the file and still exit 0, so only the line itself tells of it.
    config = tmp_path / "planwise" / "config.yaml"
    for script, folder in (("auto_run.py", "Plan-Runs"), ("plan_chain.py", "Plan-Chains")):
        broken = tmp_path / "planwise" / "Plans" / folder / "20300115-101010.json"
        broken.parent.mkdir(parents=True)
        broken.write_text("{", encoding="utf-8")
        config.write_text(CONFIG, encoding="utf-8")
        argv = [str(PLUGIN / "scripts" / script), "--config", str(config), "--status"]
        assert "20300115-101010: unreadable: " in _python(*argv)
        done = subprocess.run(
            [sys.executable, "-B", *argv, "--run", "20300115-101010"],
            capture_output=True, text=True, encoding="utf-8", timeout=60, check=False,
        )
        assert done.returncode == 2, done.stdout
    assert "`<id>: unreadable: <message>`" in rule and "still exits 0" in rule and "exits 2" in rule


def test_answers_two_copies_of_a_state_file_that_contradict(pantry):
    rule = _between(_step(4), "**A state file that cannot be read.**", "**The checkout that holds the work.**")
    assert "exits 1" in _sentence(rule, "contradict each other, the lists")
    assert "every exit code of that call other than 0" in rule
    assert "names both files" in _sentence(rule, "remove the wrong one")
    assert "`ledger_error`" in rule and '"ledger_error"' in _read(PLUGIN / "scripts" / "plan_chain.py")

    # Two worktrees hold copies that went on from the state of the main checkout in two ways.
    root, state = pantry["root"], pantry["state"]

    def git(*argv: str) -> None:
        identity = ("-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false")
        subprocess.run(["git", "-C", str(root), *identity, *argv], check=True, capture_output=True, timeout=60)

    git("init", "-q")
    git("add", ".")
    git("commit", "-q", "-m", "plan")
    data = json.loads(_read(state))
    for name in ("one", "two"):
        git("worktree", "add", "-q", str(root / "trees" / name))
        row = {"at": "2030-01-15T10:10:10", "event": "enter", "detail": name}
        copy = root / "trees" / name / state.relative_to(root)
        copy.write_text(json.dumps({**data, "history": [*data["history"], row]}), encoding="utf-8")
    assert [entry["run"] for entry in pantry["run"]("--status")["runs"]] == [pantry["id"]]
    refusal = json.dumps(pantry["run"]("--status", "--run", pantry["id"], code=1))
    assert "trees/one" in refusal and "trees/two" in refusal


def test_answers_a_stored_answer_that_allows_nothing():
    step = _step(4)
    part = _between(step, "**A stored answer that allows nothing.**", "A confirmed decision needs no further act.")
    for text in ('"Not applied"', "`answered`", '"later"', "no `RATIFIED`", "refuses the act"):
        assert text in part, text
    parks = [line for line in _commands(part) if " park --plan " in line]
    assert len(parks) == 1
    # `list` prints neither key, and `park` refuses a gate on a session end without its session.
    copied = _sentence(part, "Copy these keys")
    assert "`ledger` file" in copied
    for key in ("question", "choices", "gate_class", "blocks", "held_paths", "source"):
        assert f"`{key}`" in copied, key
    assert "the old text first" in _sentence(part, "`context`")
    _in_order(part, "**Park it again.**", "**Apply the old record.**", "**Ask the new gate.**")
    assert "with the new id as the place" in part
    refusal = _sentence(part, "`context.auto_run_decisions` reads `stop`")
    assert "how the plan changes" in refusal
    assert "The old record stays unapplied" in part
    gone = _sentence(part, "the plan no longer holds a block")
    assert "the block `plan` in place of its `blocks`" in gone and "leave `held_paths` out" in gone


def test_answers_a_condition_beside_the_recommendation():
    step = _step(3)
    part = _between(step, "**A condition beside the recommendation.**", "After an overturn")
    stored = _sentence(part, "change or limit the recommendation")
    assert "without `--letter`" in stored and "overturns" in stored
    assert "Notes that change nothing keep the letter." in part
    keep = _sentence(part, "`Keep all`")
    _in_order(keep, "first confirm the decisions that the notes do not touch", "then record each touched one")
    row = [line for line in _rows(step) if line.startswith("| `Keep all` |")]
    assert len(row) == 1 and "except" in row[0]


def test_answers_a_folder_that_cannot_be_read():
    step = _step(1)
    rows = _rows(step[step.index("| Result | Do |") :])
    folder = [i for i, row in enumerate(rows) if row.startswith("| exit 2, and a path")]
    assert len(folder) == 1 and folder[0] < next(i for i, x in enumerate(rows) if x.startswith("| exit 2 |"))
    row = rows[folder[0]]
    assert "`.json`" in row.split(" | ")[0]
    for part in ("every plan", "Ask nothing", "with its reason", "end here"):
        assert part in row, part
    late = _step(2)
    late = late[late.index("On exit 2 of `answer`") :]
    for part in ("Print the message", "was not stored", "leave the plan out"):
        assert part in late, part


def test_answers_a_ledger_of_another_project(tmp_path):
    part = _between(_step(1), "**A ledger of another project.**", "| Result | Do |")
    assert not _commands(part)
    rule = _sentence(part, "Compare the values of `ledger`")
    assert "`unreadable`" in rule and "never with the path that the user typed" in rule
    assert "once more with the plan name in place of the path" in part and "without `.json`" in part
    assert "Go on with the plan name" in _bullet(part, "**They are the same.**")
    differ = _bullet(part, "**They differ.**")
    for text in ("another project", "Ask nothing", "`checkout`", "type the command in that project"):
        assert text in differ, text

    configs = []
    for name in ("here", "there"):
        root = tmp_path / name
        (root / "planwise" / "Plans").mkdir(parents=True)
        configs.append(root / "planwise" / "config.yaml")
        configs[-1].write_text(CONFIG, encoding="utf-8")
        record = tmp_path / "record.json"
        record.write_text(json.dumps({**RECORD, "used_by": ["PNT-S01-01-01"]}), encoding="utf-8")
        script = str(PLUGIN / "scripts" / "plan_decisions.py")
        _python(script, "--config", str(configs[-1]), "assume", "--plan", "Pantry", "--record-file", str(record))

    def ledgers(value: object) -> list:
        printed = json.loads(_python(script, "--config", str(configs[0]), "list", "--json", "--plan", str(value)))
        return [entry["ledger"] for entry in printed["questions"]]

    own, other = (config.parent / "Plans" / "Plan-Decisions" / "Pantry.json" for config in configs)
    assert ledgers(own) == ledgers("Pantry") != []
    assert ledgers(other) != ledgers("Pantry") and ledgers(other) != []


def test_answers_a_gate_with_no_declared_row_gets_a_change_log_row():
    step = _step(4)
    acts = _items(step[step.index("A confirmed decision needs no further act.") :])
    gate = acts[0][acts[0].index("- **Any other gate.**") :]
    row = _sentence(gate, "Change Log row")
    assert "word for word" in row and "the gate id" in row
    place = _sentence(gate, "The row goes into")
    assert "Recovery file of the session that waits" in place
    _in_order(place, "`blocks`", "`dependents`", "`source`")
    assert "the row is then its only place" in _sentence(gate, "changes no task text")
    assert "a Recovery file included" in _sentence(acts[2], "`--where` names")


def test_answers_a_request_holds_the_question_before_the_answer():
    step = _step(4)
    second = _items(step[step.index("A confirmed decision needs no further act.") :])[1]
    for form in (_sentence(second, "The text file holds"), _sentence(_overturn(), "Its text file has the same form")):
        _in_order(form, "the `question` of the", "the words of the user")


def test_answers_takes_the_requirements_copy_from_the_master_plan():
    # The copy of `{PlanName}/Exec-{Abbrev}` lies under the name of the top folder, not under the name of its ledger.
    text = _handler()
    (command,) = [line for line in text.splitlines() if "release_review.py add-request" in line]
    assert '--copy "{copy}"' in command
    assert "Plan-Build/{plan}/" not in text
    source = _sentence(text, "`**Requirements:**` line of the Master Plan")
    assert "`{copy}`" in source and "the folder of that file" in source
    other = _sentence(text, "whose line reads `none`")
    assert "`{planwise_root}/{plans_dir}/Plan-Build/{PlanName}/{Abbrev}-Requirements.md`" in other
    assert "first folder below `{plans_dir}`" in other


def test_answers_a_refused_request_beside_a_finished_review():
    step = _step(4)
    second = _items(step[step.index("A confirmed decision needs no further act.") :])[1]
    literal = "holds a finished review of the plan, so nothing can be added"
    assert literal in second and literal in _read(PLUGIN / "scripts" / "release_review.py")
    assert '`references/release-review.md` heading "A Finished Review"' in second
    assert re.search(r"(?m)^#+ A Finished Review$", _read(PLUGIN / "references" / "release-review.md"))
    assert "go on" in _sentence(second, "how to run a review again")
    other = _sentence(second, "any other refusal")
    assert "print it" in other and "leave the record unapplied" in other
    assert "file no item" in _sentence(_overturn(), "refusal other than")


def test_answers_a_declared_gate_gets_its_row_before_apply():
    step = _step(4)
    acts = _items(step[step.index("A confirmed decision needs no further act.") :])
    for part in ("`RATIFIED`", "`REJECTED`", "`Allowed Answers`", "word for word"):
        assert part in acts[0], part
    always = _sentence(acts[0], "A record with the status `rejected`")
    assert "always gives `REJECTED`" in always
    handler = _handler()
    assert handler.index(" apply --plan ") > handler.index(always)


def test_answers_enters_the_checkout_before_the_resume():
    step = _step(6)
    assert step.startswith("Print one line per record")
    citation = '`references/auto-run.md` heading "The Checkout of a Run"'
    _in_order(step, "the work goes on in this session", citation, "--resume --run")
    acts = _items(step[step.index("Then do three acts") :])
    assert len(acts) == 3
    assert "run no resume" in acts[1]
    resumes = [line for line in _commands(_handler()) if "--resume" in line]
    assert len(resumes) == 2
    for line in resumes:
        assert "{checkout}/{planwise_root}/config.yaml" in line and "<state path>" in line
    assert re.search(r"(?m)^#+ The Checkout of a Run$", _read(AUTO_RUN_REFERENCE))


def test_answers_finds_an_unapplied_answer_again():
    step = _step(1)
    listing = [line for line in _commands(step) if " list " in line]
    assert len(listing) == 1 and "--json" in listing[0] and "--open" not in listing[0]
    group = _bullet(step, "**Not applied:**")
    for part in ("`answered`", "`overturned`", "`rejected`", "`applied`", "Step 4"):
        assert part in group, part
    assert '"Not applied"' in _step(4).split("\n\n")[0]
    assert "Print each line of `notes`" in step
    # The script names a rejected and applied gate in a note only when no entry shows it.
    assert "as an entry or names it in a note" in step
    assert "neither an entry nor a note shows a rejected gate" in step


def test_answers_a_copy_that_cannot_be_read():
    rows = _rows(_step(1)[_step(1).index("| Result | Do |") :])
    unreadable = [i for i, row in enumerate(rows) if row.startswith("| exit 2 |")]
    nothing = [i for i, row in enumerate(rows) if "nothing waits for an answer" in row]
    assert len(unreadable) == 1 and len(nothing) == 1
    assert unreadable[0] < nothing[0]
    assert "ask nothing about it" in rows[unreadable[0]]
    assert "only when no plan was left out" in rows[nothing[0]]
    # When only one of two diverged copies has work to show, the note alone tells of the other.
    diverged = [row for row in rows if row.startswith("| two values of `ledger`")]
    assert len(diverged) == 1 and "`have diverged`" in diverged[0].split(" | ")[0]


def test_answers_a_stale_decision():
    step = _step(5)
    assert "append no ` (Recommended)`" in step
    _in_order(step, "name the decision that changed", "each id under `based_on`")
    kept = _step(3)
    kept = kept[kept.index("After an overturn") :]
    assert "`keeps its status`" in kept and "name it in the report of Step 6" in kept


def test_answers_auto_mode_asks_nothing():
    assert '"Answer decisions and gates" row of `references/auto-mode-policy.md`' in _step(1)
    rows = [x for x in _read(POLICY).splitlines() if x.startswith("| Answer decisions and gates ")]
    assert len(rows) == 1
    assert "run-answers.md" in rows[0] and "asks nothing" in rows[0]


def test_answers_commits_nothing():
    # No git call proves whether a branch is merged, so the handler runs none.
    assert not [line for line in _commands(_handler()) if line.startswith("git ")]
    assert "The step commits nothing." in _handler()
    assert "init_project.py" not in _between(_handler(), "## Config Gate", "## Steps")


# Builds the plan Pantry, one session with two tasks, with the scaffold script of the plugin.
SCAFFOLD = """
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])
import scaffold_plan


def task(number, name, needs, out):
    reads = {"priority": 1, "path": "src/readme.py", "kib": 1.0, "tokens_k": 0.4, "purpose": "the module"}
    return {"number": number, "name": name, "title": name, "agent": "Sonnet", "estimate_k": 20,
            "depends_on": needs, "outputs": [out], "required_context": [reads]}


session = {"number": 1, "name": "Shelf", "objective": "Shelf", "mode": "DIRECT", "prerequisite": "None",
           "tasks": [task(1, "Count", [], "src/count.py"), task(2, "Sort", [1], "src/sort.py")]}
spec = {"plan_name": "Pantry", "abbrev": "PNT", "created": "2030-01-15", "ordering": "none",
        "resolves": "none", "dependencies": [], "decisions": [],
        "sprints": [{"number": 1, "name": "Core", "purpose": "Core", "sessions": [session]}]}
files, _ = scaffold_plan.render_all(spec, scaffold_plan.DEFAULT_TEMPLATES)
scaffold_plan.write_tree(files, Path(sys.argv[2]) / "Pantry")
"""
CONFIG = """project:
  name: "Pantry"
  planwise_root: planwise
  plans_dir: Plans
  backlog_dir: Backlog
context:
  auto_run_decisions: recommend
"""
RECORD = {
    "question": "Keep the list in one file?",
    "choices": [{"letter": "A", "text": "no"}, {"letter": "B", "text": "yes"}],
    "recommended": "B",
    "reason": "One file is enough.",
    "evidence": "the walk fixture",
    "context": "The count task needs a store.",
    "effect": "The plan uses one file.",
    "source": {"where": "PNT-S01-01"},
    "based_on": [],
}


def _python(*argv: str) -> str:
    done = subprocess.run(
        [sys.executable, "-B", *argv], capture_output=True, text=True, encoding="utf-8", timeout=60, check=False
    )
    assert done.returncode == 0, done.stdout + done.stderr
    return done.stdout


@pytest.fixture(scope="module")
def overturned(tmp_path_factory) -> dict:
    """What `list --json` prints for a real plan with three overturned decisions. D1 has finished
    work, D2 names work that the plan does not hold, and D3 is applied."""
    root = tmp_path_factory.mktemp("overturn")
    plans = root / "planwise" / "Plans"
    plans.mkdir(parents=True)
    config = root / "planwise" / "config.yaml"
    config.write_text(CONFIG, encoding="utf-8")
    _python("-c", SCAFFOLD, str(PLUGIN / "scripts"), str(plans))
    recovery = next(plans.rglob("PNT-S01-01-Recovery.md"))
    row = "| 1 | Count | Sonnet | PENDING |"
    text = _read(recovery)
    assert text.count(row) == 1
    recovery.write_text(text.replace(row, row.replace("PENDING", "COMPLETE")), encoding="utf-8")
    answer = root / "answer.txt"
    answer.write_text("Use two files.\n", encoding="utf-8")

    def ledger(subcommand: str, *flags: str) -> str:
        script = str(PLUGIN / "scripts" / "plan_decisions.py")
        return _python(script, "--config", str(config), subcommand, "--plan", "Pantry", *flags)

    for number, used_by in enumerate(["PNT-S01-01-01", "src/ghost.py", "PNT-S01-01-01"], 1):
        record = root / f"record-{number}.json"
        record.write_text(json.dumps({**RECORD, "used_by": [used_by]}), encoding="utf-8")
        ledger("assume", "--record-file", str(record))
        ledger("answer", "--id", f"D{number}", "--text-file", str(answer), "--letter", "A")
    ledger("apply", "--id", "D3", "--where", "PNT-S01-01-01")
    printed = json.loads(ledger("list", "--json"))
    return {"notes": printed["notes"], **{entry["id"]: entry for entry in printed["questions"]}}


def _overturn() -> str:
    """The section on an overturned decision, which closes Step 4."""
    _, heading, section = _step(4).partition("#### An Overturned Decision\n")
    assert heading and not re.search(r"(?m)^#+ ", section)
    return section.strip()


def test_overturn_table_holds_the_keys_of_the_script(overturned):
    section = _overturn()
    cells = [[cell.strip() for cell in row.strip("|").split("|")] for row in _rows(section)]
    assert all(len(row) == 2 and row[1] for row in cells)
    assert [row[0].strip("`") for row in cells] == list(overturned["D1"]["affected"])
    assert overturned["D1"]["affected"]["complete"] == ["PNT-S01-01-01"]
    # `null` stands on an applied record too, so the section tells the two cases apart.
    assert overturned["D3"]["affected"] is None and set(overturned["D3"]["applied"]) == {"where", "at"}
    assert "do nothing" in _sentence(section, "With a place and a time in `applied`")
    assert "leave the record unapplied" in _sentence(section, "With `applied` `null`, no checkout")


def test_overturn_reverts_no_finished_work():
    section = _overturn()
    complete = [row for row in _rows(section) if row.startswith("| `complete` |")]
    assert len(complete) == 1 and "Revert nothing" in complete[0] and "File one item" in complete[0]
    assert not re.search(r"git (?:-C \S+ )?(?:revert|restore|checkout|reset)", section)
    assert re.findall(r"(?i)\brevert\w*", section) == ["Revert"]


def test_overturn_files_nothing_beside_an_open_run():
    section = _overturn()
    paragraph = next(part for part in section.split("\n\n") if "File no item then" in part)
    assert "With a run or a chain that is not ended" in paragraph
    assert "change nothing" in paragraph
    _in_order(section, "File no item then", "| Key of `affected` | Treatment |")


@pytest.fixture
def pantry(tmp_path) -> dict:
    """A real run over the scaffolded plan Pantry. `run` calls auto_run.py, `record` reads the state and `is_open` asks
    the script itself."""
    plans = tmp_path / "planwise" / "Plans"
    (tmp_path / "planwise" / "Backlog").mkdir(parents=True)
    plans.mkdir()
    config = tmp_path / "planwise" / "config.yaml"
    config.write_text(CONFIG, encoding="utf-8")
    _python("-c", SCAFFOLD, str(PLUGIN / "scripts"), str(plans))

    def run(*flags: str, code: int = 0) -> dict:
        argv = [sys.executable, "-B", str(PLUGIN / "scripts" / "auto_run.py"), "--config", str(config), *flags]
        done = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", timeout=60, check=False)
        assert done.returncode == code, done.stdout + done.stderr
        return json.loads(done.stdout.splitlines()[-1])

    run_id = run("--init", "--plan", "planwise/Plans/Pantry/PNT-Master-Plan.md")["run"]
    state = plans / "Plan-Runs" / f"{run_id}.json"

    def is_open() -> bool:
        code = ("import json, sys; sys.path.insert(0, sys.argv[1]); import auto_run; "
                "state = json.load(open(sys.argv[2], encoding='utf-8')); "
                "print(auto_run.attempt_is_open(state, state['current']['session']))")
        return _python("-c", code, str(PLUGIN / "scripts"), str(state)).strip() == "True"

    return {"root": tmp_path, "id": run_id, "state": state, "run": run, "is_open": is_open,
            "record": lambda: run("--status", "--run", run_id)["record"]}


def _open_session_rule() -> str:
    """The paragraphs of the section that decide on an open session of any run."""
    return _between(_overturn(), "**An open session of any run.**", "Change the files of the checkout that holds the work")


def test_overturn_treats_the_open_tasks_beside_an_open_session():
    rule = _open_session_rule()
    assert "whatever plan it belongs to" in rule and "`--status --run <id>`" in rule
    now = _sentence(rule, "Treat the groups")
    assert "`not_started` and `in_progress` now" in now
    later = _sentence(rule, "Leave the group `complete`")
    for part in ("requirements copy", "the item", "`apply`", "the record stays unapplied"):
        assert part in later, part
    assert "name the run" in rule
    # The run writes the id of a decision into a task too, so the id alone tells nothing about the answer.
    skip = _sentence(rule, "skip a task")
    assert "the decision id with the words of the user" in skip and "set no row back" in skip
    assert "The id alone proves nothing" in rule and "was built on the answer" in rule and "file no item" in rule
    row = [line for line in _rows(_overturn()) if line.startswith("| `not_started` |")]
    assert len(row) == 1 and "the words of the user" in row[0]


def test_overturn_counts_only_a_run_of_the_same_checkout():
    rule = _open_session_rule()
    assert "`Checkout:` line names that checkout" in _sentence(rule, "Count only a run")
    ask = _sentence(rule, "ask the user in plain text whether it will be resumed")
    assert "name the run" in ask and "`stopped`" in rule[: rule.index(ask)]
    assert "it does not count" in _sentence(rule, "it will not")
    assert "`candidate-count-mismatch`" in _sentence(rule, "a later resume of it")


def test_overturn_reads_an_open_session_from_the_history(pantry):
    rule = _open_session_rule()
    opens = ("<session id> attempt ", "<session id> resume attempt ")
    closes = ("<session id> COMPLETE ", "<session id> INCOMPLETE ", "<session id> PARKED ")
    assert all(f"`{prefix}`" in _sentence(rule, "opens it") for prefix in opens)
    assert all(f"`{prefix}`" in _sentence(rule, "closes it.") for prefix in closes)
    assert "Do not read its `outcome` or the stop reason" in rule

    def is_open(record: dict) -> bool:
        """The rule of the handler, on the rows alone."""
        session, found = record["current"]["session"], False
        for row in record["history"]:
            detail = row["detail"].replace(session, "<session id>", 1)
            if row["event"] == "enter" and detail.startswith(opens):
                found = True
            if row["event"] == "boundary" and detail.startswith(closes):
                found = False
        return found

    run, run_id = pantry["run"], pantry["id"]

    def check(expected: bool) -> dict:
        record = pantry["record"]()
        assert is_open(record) is pantry["is_open"]() is expected
        return record

    run("--enter", "--run", run_id)
    check(True)
    run("--boundary", "--outcome=CHECKPOINT", "--run", run_id)
    check(True)
    run("--enter", "--run", run_id)
    run("--boundary", "--outcome=INCOMPLETE", "--run", run_id)
    session = check(False)["current"]["session"]
    # With no backlog index the loop cannot start. The close is counted, and the attempt stays open.
    run("--enter", "--run", run_id)
    item = "---\nid: 001\nstatus: NOT STARTED\n---\n\n# One\n\nSource: "
    (pantry["root"] / "planwise" / "Backlog" / "BB-001-One.md").write_text(item + session + "\n", encoding="utf-8")
    candidates = pantry["root"] / "candidates.md"
    candidates.write_text("- label: one\n", encoding="utf-8")
    files = ("--candidates-file", str(candidates), "--blocking", "001")
    assert run("--boundary", "--outcome=COMPLETE", "--run", run_id, *files, code=1)["stop"] == "loop-start-failed"
    check(True)
    # The next stop replaces the reason, so neither the outcome nor the reason shows the open session.
    assert run("--enter", "--run", run_id, code=1)["stop"] == "blocking-item-open"
    record = check(True)
    assert record["sessions"][session]["outcome"] == "COMPLETE"
    assert record["stop"]["reason"] == "blocking-item-open"


def test_answers_an_answer_that_stays_unapplied():
    step = _step(6)
    part = next(part for part in step.split("\n\n") if part.startswith("**An answer that stays unapplied.**"))
    tell = _sentence(part, "start no session of that plan")
    assert "no turn of an open run or chain takes" in tell and "before the answer is applied" in tell
    names = _sentence(part, "Name its open tasks")
    for key in ("`dependents`", "`not_started`", "`in_progress`"):
        assert key in names, key
    # The line on an answered gate must not promise that its work can go on then.
    assert "that is applied, or that an open run or chain takes" in _sentence(step, "For an answered gate")


def test_overturn_candidate_opens_with_its_label():
    block = re.search(r"(?ms)^```\n(- label: .*?)^```$", _overturn())
    assert block, "no fenced block opens with a label line"
    lines = block.group(1).splitlines()
    assert lines[0].startswith("- label: decision-overturned-{id}")
    keys = [line.strip(" -").split(":")[0] for line in lines]
    assert keys == ["label", "class", "claim", "paths", "acceptance", "source"]
    assert "on one line" in lines[2]


def test_overturn_files_once_per_plan():
    rule = _sentence(_overturn(), "once per plan")
    assert "one plan after the other" in rule and "its own new hand-over folder" in rule


def test_overturn_reads_the_covering_item_before_apply():
    section = _overturn()
    paragraph = next(part for part in section.split("\n\n") if part.startswith("**A candidate that reads `DUPLICATE`.**"))
    assert "before `apply`" in _sentence(paragraph, "Read the covering item")
    note = _sentence(paragraph, "does not state the answer")
    for part in ("`## Notes`", "the date", "the decision id", "the words of the user"):
        assert part in note, part


def test_overturn_apply_runs_last():
    _in_order(
        _overturn(),
        "| Key of `affected` | Treatment |",
        "`add-request`",  # before the filing, so that a refusal never files an item twice
        "- label: decision-overturned-",
        "Run `apply` last",
    )


def test_overturn_work_that_the_groups_can_miss(overturned):
    section = _overturn()
    paragraph = next(part for part in section.split("\n\n") if part.startswith("**A folder that the script"))
    for part in ("finished work can read as not started", "file no item", "leave the record unapplied"):
        assert part in paragraph, part
    _in_order(section, paragraph, "| Key of `affected` | Treatment |")
    assert "`affected_unread`" in paragraph and overturned["D1"]["affected_unread"] == []
    assert "every checkout" in _sentence(section, "The script computes the three groups")
    assert "the checkout that holds the work" in _sentence(section, "Change the files of")
    # Unknown work leaves every group and `affected_unread` empty, so only a note tells of it.
    assert not any(overturned["D2"]["affected"].values()) and overturned["D2"]["affected_unread"] == []
    assert any(note.startswith("warning: used_by of D2 ") for note in overturned["notes"])
    _in_order(section, "`warning: used_by of {id}`", "leave the record unapplied", "| Key of `affected` |")
