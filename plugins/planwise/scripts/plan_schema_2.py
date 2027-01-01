"""The build spec of version 2: its schema and its rules. `scaffold_plan.py` lints a spec against it and offers these names again.

Version 2. `SCHEMA_2` lists each kind of object with its keys. Each key has a form and the
conditions under which it is owed, and the comment above the table explains both. The objects are
nested: a task holds `steps`, `criteria` with `checks`, `outputs` with `holds`, `claims`, `changes`
with `cases`, `effects`, `verdicts` and more. The plan holds `items` and `facts`. `design` lists the
design files, or reads `none because <reason>`. An entry of `answers`, in the plan or in a task, holds
`ask` (the id of a question), `about` (a field path or a part of a file), `answer` and `reason`. A cost of an
effect reads `<number> <unit>`. A check of a measured run holds `record_rule`, `tool` and `repeats`, and a criterion
says in `static_because` why nothing can run its output. With `--bodies-dir`, the folder of its fields files,
render writes a version 2 spec with its fields copies, and lint-spec tests the merged one.

The functions of these rules stand in modules of their own. `plan_life_rules.py` holds the write targets, the sizes and the parts. `plan_step_rules.py` holds the
life of a file over the tasks, the facts, the gates and the steps. `plan_command_rules.py` holds the commands, the effects and what a runner may not run.
`plan_criteria_rules.py` holds the criteria, the lists, the endings, the claims, the verdicts, the plan items and the dependencies. `plan_measured_rules.py` holds
the sources of a number, the executed outputs and the measured runs. `plan_answer_rules.py` holds the design and the answers.

Lint rules of version 2: a key that is missing while one of its conditions holds (the error names
the condition); a key of version 1 (the error names what replaces it); a value that has not the
form of its key; a word outside a closed list (the error prints the list); and a wrong entry of
the config's `repos` list. A condition that only the author or a later check can decide is stored
in the table and refuses nothing. The lint changes two things in the spec: each gate without the
outcome `no answer` receives it, and an entry of `depends_on` that the fields explain goes. The config is the one --config names, or the one below the
project root. With neither one, no rule on `repos`, on the plan folder or on the abbreviation runs.
  Write targets. A path of `outputs`, `untouched` or a `scratch` take that is a glob, prose or more
than one path; `endings` on a file; `line_ends` with an action other than edit or move; a `freed_in`
that is no step of the task; an `over_limit` entry whose file the task neither writes nor reads; a
`create` of a file that an earlier task wrote and that no task removed since; an edited, deleted, moved or
untouched path, or the source of a size, that an earlier task removed, where the last action on the path or
on a folder above it decides; one file in two entries of `outputs` of one task, unless each entry has a
`section` of its own or a move leaves the path of a new file; and an edit below a folder that the same task
removes. With a project root also: a `create` of a file that exists, and an edited, deleted, moved or
untouched path that neither the disk nor an earlier task holds. A path with `~` lies below the home folder.
Also refused are a `move` onto a file that is there and a part of a `split` with the name of such a file, in a pending
task only, where the old file may stay a part and two files may change places; and a path of `untouched` that an output
of the same task names, holds or takes away. A field may name a file by the end of its path, unless a file on the disk
or in the plan has this short name itself, so `README.md` and `docs/README.md` are two files.
A task whose Recovery row no longer reads PENDING is not tested against the disk. An output of version 1
counts without its backticks and its trailing qualifier.
  Facts. A `handoff` whose `counted` does not open with `number:`, `text:` or `list:`; a `number:`
without the set, the tree or build, and the unit, with a comma between them; a `list:` whose
`command` names no output of the task in `made_by`; a pattern sample of more than one line. A `words`
list that a verdict uses and that lacks FAIL, BLOCKED, UNCERTAIN or PARTIAL; an exit code that is not
typed `<word>: exit <n>`; and a list in which some words have a code and others have none, in which two
words share a code, or which has codes and lacks `crash` or `wrong call`.
  Gates. `_lint_gates` tests each user gate of a session: a `before` that is neither a task id of the
session nor `session end`; no typed answer that allows the work, or none that refuses it; a typed
`no answer` that allows it; and a gate before `session end` that hands over an output of the session
and has no refusal whose `then` names a task of the session or a command between backticks. After these
rules the lint adds `no answer`, with `allows: no` and `then: stop, and ask again`, to each gate that lacks
it. A second lint of the same spec changes nothing.
  Steps. `_lint_steps` tests a `number` that is not the place of the step; a path of `reads` or of a check's
`reads` that is a glob, prose, a line number or more than one path; a `part` that is a line number or two
parts; and an edited file that no step reads, where a command that names it is no read. A step that writes
below `.claude/`, a settings file or another repository owes `if_fails`, which says who writes the file when
the write is denied. A read owes `part` when the step gives a verdict or an earlier task writes the file,
unless the read has a `use` or names a folder. A read of the verdict of an earlier task owes `only_if`.
  Sizes. An `adds_bytes` that is neither `<n> lines`, `<factor> x <path>`, `<factor> x reads` nor a number of
bytes; anything but a share for a file that a change splits or merges; a `cap` without `bytes` or `lines`; a
`size_from` that names neither a file that can be measured nor a fact or a claim. With a project root also: a file of
today at 95 percent of `READ_TOKEN_WARN` or above, or of its `cap`, without an `over_limit` entry. No entry is owed when
the `cap` cites a fact or a claim, or when an earlier task removed, made or split the file. After an earlier task that
shortens the file, the size behind the typed changes counts, and none when their units do not fit. A `cap` is compared
with the size behind the change of the task itself, and the token limit with the size before it. An edited file owes the entry
also when its read has a `part` or a `use`. A file that the task only reads owes it when it is read whole.
  Parts. A `holds` entry whose `from` names no step, or a step that reads and runs nothing, or that names no
read or command of a step with several; a `rows` entry that names no column of `holds`, or whose count is
neither `= {fact:<id>}` of a measured fact, `items of <criterion>` nor `>= 1`.
  Commands. `_lint_command` tests the text of each typed `command`, and runs none. The rules on commands read the
result of one scanner, `_scan`, whose docstring says what it knows and what it leaves out. Tested are an open slot, a citation
that names no fact or claim, a word that is only `...`, a `$NAME` that neither the command, a fact, the
shell nor the host sets, where the host sets the names of the temp folder and of the profile, a first word that is no program or script, and a program that prints a count, such as `wc`, whose
`expect` is absent or names the exit code only. A filter such as `tr` and a fallback such as `|| echo 0` keep the count, and a
property such as `(...).Count` of PowerShell is one. With `shell: powershell` in the row or in its task, a backslash
separates folders. A name that PowerShell sets has no case, and behind `source <file>` no name counts as unset. A name between single quotes, in a comment or in a here-document with a
quoted end word is text.
  Effects. `_lint_effects` tests a `step` outside the task; a `paid` or `run once` step without exactly one
entry in `runs`, and a `live` step with two; a `paid` or `live` effect that costs `none`; an `approval` that is
no gate of the session before this task or an earlier one; a target with a shell variable or a glob, or a fact
as target without `; none: <what happens>`; and a write to a `scratch` folder, which is no effect. A target
outside the repository owes the approval and the cost, and a file there also `undo`, `log` and `control`. The
`before` of a paid, live or run-once step owes `review:`, `rehearsal:` and `condition:`, each in its form. An
outside write that pushes, publishes, releases or uploads owes one `condition:` for each check of a live step
on the same output. A cost that is not one number and one unit, such as `3 USD`, or that has another unit than the first
cost of the plan. `none` in `cost_expected` stands where the kind is neither paid nor live, and then for all three costs, so another
cost beside it is refused.
  Criteria. `_lint_criteria` tests each check: an entry of `expect` outside the closed forms; a `seen` without a
`method` or beside a `command`; a command that names no output, no folder above one and no `proves`; and a command
of shell words and literals only, such as `test 12 -eq 12`. A check with `same as {claim:<id>}` takes the command of
that claim. A check that expects `empty` or 0 may fail on `today` only when its files exist before the task.
A criterion whose checks all expect `empty`, `not`, 0 or an upper limit owes a check that something is present. A task with an
output owes a check of the kind `work` in a criterion that is no `report`. The second rule reads the kind that `derive` of `plan_fields.py` writes.
  Searched texts. `searched_texts` of `plan_lint_rules.py` tests a check that searches a text: one without `literal_from`, which names the writer of the
text, and one without `passes_on`, a line of correct output on which the pattern hits. `derive` of `plan_fields.py` fills both where it can.
  Earlier states. `earlier_state` tests `base`, which is a commit, a fact or `copy in step <n>`, and a `git status` without `--porcelain`,
`--untracked-files=all` or typed paths. `stored_values` tests a hash, a size or a count that a step stores before a later step writes the file.
  Order. An entry of `depends_on` without `why`. When `edges` finds the order from the fields, `explained_order` drops the entry, and a NOTE line gives the cause.
  Dependencies. An entry of `dependencies` that lacks `plan`, `artifact`, `needs`, `command` or `expect`, whose `expect` has another form than
that of a check, or whose `tasks` names no task of the plan. A `needs` with "and" or a comma gives a NOTE line that asks for one entry for each state.
  An old plan. In a plan of version 1 with a session of version 2, `facts` and `items` hold the rows of the new sessions, whose ids open
with the session, such as `S01-02.rows`.
  Numbers of a check or a run. An `expect_from` that is neither `items`, a fact, a claim, a file part, the `cap` of an
output nor arithmetic on them. Text behind a colon or a comma may explain it. When the number is that of a fact or a
claim, the two commands must have the same programs, flags and paths, or `expect_from` states the arithmetic. The spelling
of the options of a search does not count, and neither does its pattern. A wrapper such as `xargs` counts.
  Own evidence. An `items_from`, `expect_from` or `keeps_from` that names an output of the task, a part of one or a
fact that a step of the task makes. The form `<path> <part> at <commit>` passes, with `base` or a commit id.
  Lists. An `items_from` that names a list of the plan or a fact whose source is an assumption; a list that no check
compares with `same as items` and no `method` visits, unless a command or an expected value names each typed item; and
a check with only `>= n` or `<= n` while its criterion has a list or states an exact number. `>= 1` and a `cap` pass.
  Executed outputs. A created or edited file with an ending of `EXECUTED`, such as `.sql`, or a folder with such an ending, that no
check runs. A program of `READERS`, a syntax test and a `--help` run nothing, also behind a launcher such as `uv run --python 3.12`.
`--version` counts as the last word or in front of a script, and `--co` counts for pytest. The check names the output, a part of it or a folder
above it in its command or in `proves`, where the name of a part is a word of its own, or it stands in the criterion of the output. `static_because` with a reason replaces it.
  Measured runs. A check counts as measured when its step is paid, live or run once, when it or a run of its step runs more than
once, or when it has a `record_rule`. A figure other than 0 in its `expect`, typed there or in a fact or a claim without a command, owes an
`expect_from` that names an item of the kind requirement or exit criterion, unless the criterion has `strength: report`. An exact number that a command such as `grep -c` counts in a
text, and that a file part gives, is no such figure. The check owes
`record_rule`, `tool` and `repeats`. A rule is refused that lacks one of the words missing, empty, double, version and not
exercised, or that names no wrong setting or input. The form of a rule is `<case>: <action>`, such as `empty: run it again`. A sentence
such as "a missing record is dropped" is read too. Two pairs are refused: a case whose action gives the value 0, and a wrong setting whose
action is a FAIL. A clause whose action the lint cannot read is no error.
  Endings. A criterion owes `outcomes` when its output has `when` or `split`, when it judges a verdict, and when a
step of its change may end PARTIAL or go on. A list with one value, or without a word of the verdict, is refused.
  Changes. `_lint_changes` tests the place, the cases and the callers of each change, what a cut or a move keeps, the test of a repair and each used helper. The docstring of `plan_change_rules.py` names each rule.
  Claims. `_lint_claims` tests the evidence of each claim, and the table owes a command, a source or `unverified`.
A claim with a source and no command owes its `commit` and `date`. A `commit` is `base`, a commit id or a fact, a
`date` is YYYY-MM-DD, and `unverified` gives a reason of more than one word. A plan file, a file below `Outputs/` or `Reviews/` or
a backlog item is no evidence for a claim without a command or `unverified`, unless the claim is a quote. A code file below the plans or the backlog folder is evidence. The `command` of a `status` reads
something. The `counted` of an `absence` opens with the number of members that the search saw, or with a fact or a claim that holds it, and it is not 0.
  Verdicts. `_lint_verdicts` tests a verdict that no part of an output holds, and a `status` part or a verdict column
without an entry of `verdicts`. A verdict table owes two or more `controls`, whose items and answers differ, unless its
row count is `items of <criterion>` with one typed item. A DIRECT session takes no `controls` and no such table. An
`answer` is a word of the verdict, and `second` names a later task. An outcome whose `then` names another task owes a
part of the kind `status`.
  Limits of a runner. `_lint_command` tests each simple command, those in a substitution, behind `-exec` of `find` and
in the script of a shell included. The text of a here-document is no command, unless a shell such as `bash <<E` runs it.
The program behind a wrapper such as `sudo -u bob` counts. Tested are the git verbs of `FORBIDDEN_VERBS`, where only a check may run `git add -N`; a command
that deletes or overwrites a path, joined with another one by `&&`, `||`, `;` or a line end, where the commands of one pipe
count as one, a redirect behind `done` belongs to the whole loop, a `read` that feeds a loop does not count, and the commands
of a substitution are no neighbours of those around it; and a command that installs, updates or removes a package, unless it is a run whose step text says so and names each package.
  Forbidden commands. A command that matches a pattern in `forbids` of an item whose `scope` holds the task, or of the
`repos` entry with the longest path at or above a place where the command works: its folder, the folder of `cd`,
`git -C` or an option such as `npm --prefix`, or a path that it names. The folder of a subshell ends with it, and a path outside the project is below no
entry of the project. A pattern matches whole words, and `*` stands for any text. The conditions, the
`undo` and the `control` of an effect count as commands. A fact is bound by an item of the whole plan, and a `handoff`
fact also by one that holds its `made_by`. Only a rule, a constraint or a guardrail has `forbids`, and its `scope` is
`plan`, `S02` or `S02-02`.
  Titles. A title that is the task name, or that opens with the name and a dash or a colon. Case and
the spaces between the words of the name do not count.
  Numbers. A sprint, session or task number that leaves a gap or breaks the order of its list. A list
starts at 1, or at a number whose lower numbers all stand in the plan folder.
  Design. A `design` that names no file and gives no reason in the form `none because <reason>`. With a project root also:
a design file that cannot be read or has a wrong form; each open question of `plan_questions.missing_answers`, as one `ASK:`
line; and a rule or winner in the answer to `binding-rules`, or a choice in the answer to `open-choice`, that no item cites by
words in `source.part` that stand once in the file. With `design_parts` of `lint_spec` also a design part that no item names in
`source.part`, by its heading or by words of its text, and no change names in `design`, by its heading or as `<path>#<heading>`. A
heading alone names no part when two parts bear it. The caller sets it once all changes are typed.
  Answers. An `ask` that is no question of `plan_questions.QUESTIONS`, of the config or of a clause of `SCHEMA_2`, and no hit of a check, by `plan_answer_rules.py`; an `about` that names no field
of the spec and no part of a file; and an answer to a question whose condition does not hold, or that is asked about another
place. The last test runs when the spec has no other error, not for a question that only a clause holds, and not for one whose
condition looks at the project when there is no project root. A field path starts at the task
or the plan that holds the answer, or reads as in an error of this lint, and an index counts from 0. A part of a file is a path alone, with a heading
behind it as in `docs/guide.md ## Rows`, or with quoted words. `store_answers` writes the answers beside the bodies.
  Abbreviation. An `abbrev` that another plan holds in the plans index or in a plan folder; the error
names that plan. The own folder, its `Meta-` and `Exec-` halves and its registered stub do not count.
  Plan items. An `id` that another item holds; an item with neither `tasks` nor `owed_to`, except a
rule whose `check` has a command; an `owed_when` that is neither `{command, expect}` nor
`exists <path>`, where the path need not exist today; a sprint with no session, or a session with no
task, that no deferral names in `owed_to`, such as `S02` or `S02-01`. A `shown_by` that names no fact
with a `command`; a rule whose `check` is neither a check object nor `none because <reason>`, or that
has the second form and no `tasks`; a question for the user with no answer and no gate in `settled_by`;
a `reason_from` that is neither `own judgment` nor a path with quoted words. With a project root also: a
`reason_from` whose file does not hold the words. Found words give a NOTE line beside the reason.
"""

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import re

import plan_questions
from plan_names import _spec_strings
from plan_schema_1 import REPO_FORMS, SCHEMA_1
from plan_spec_base import (
    _IF_APPROVED,
    _IF_CAPPED,
    _IF_COUNT,
    _IF_CRITERIA,
    _IF_FINDING,
    _IF_FOLDER,
    _IF_NEW_CODE,
    _IF_NO_CLAIM,
    _IF_NO_RULE,
    _IF_ONCE,
    _IF_OPEN,
    _IF_READ_AT,
    _IF_REPEATED,
    _IF_SOURCE_ONLY,
    _IF_STEP_NAMED,
    _IF_UNDONE,
    _IF_WRITTEN,
    AGENTS,
    ALWAYS,
    ASKED,
    CHANGE_KINDS,
    FACT_KINDS,
    FROM_RE,
    ITEM_KINDS,
    LINTED,
    MODES,
    RUN_KINDS,
    UNTESTED,
    When,
    _absent,
    _below,
    _both,
    _check_named,
    _criterion_id,
    _criterion_refs,
    _file_key,
    _given,
    _has,
    _home_outputs,
    _is,
    _is_code,
    _is_not,
    _is_text,
    _is_texts,
    _judged,
    _no_single_reader,
    _owes_change,
    _place,
    _plain_text,
    _rows,
    _starts_paid_program,
    _states_verdict,
    _twins,
    _writing_steps,
    path_kind,
)
from scaffold_render import (
    RUNTIME_NAME_RE,
    brace_spans,
    fence_step,
    is_int,
    is_number,
    norm,
)
from shell_scan import DELETERS, _in_folder, _is_powershell, _listed, _members, _scan


def _conditional_output(criterion, up):
    """A part or a change of an output with `when` or `split` names the criterion."""
    task = up["task"]
    alone, name = len(_rows(task, "criteria")) == 1, _criterion_id(criterion, task)

    def names(rows):
        return any(alone or row.get("criterion") == name for row in rows)

    return any((_has(out, "when") or _has(out, "split"))
               and (names(_rows(out, "holds"))
                    or names(c for c in _rows(task, "changes") if any(o is out for o in _home_outputs(c, task, up))))
               for out in _rows(task, "outputs"))


def _ends_in_part(criterion, up):
    """A step that makes a change of the criterion may end PARTIAL or go on."""
    task, steps = up["task"], _rows(up["task"], "steps")
    alone, name = len(_rows(task, "criteria")) == 1, _criterion_id(criterion, task)
    for change in _rows(task, "changes"):
        if alone or change.get("criterion") == name:
            numbers = {change["step"]} if is_int(change.get("step")) else {
                n for out in _home_outputs(change, task, up) for n in _writing_steps(out, task, up)}
            if any(1 <= n <= len(steps) and steps[n - 1].get("fail_status") in ("PARTIAL", "go on") for n in numbers):
                return True
    return False


def _removes(run, name, up):
    """A command removes a folder itself, or one above it."""
    if not _is_text(run.get("command")):
        return False
    from plan_fields import _spread
    task, powershell = up["task"], _is_powershell(run, up["task"])
    base = next((_plain_text(obj["folder"], up) for obj in (run, task) if _is_text(obj.get("folder"))), "")
    wanted = _file_key(_plain_text(name, up), up)
    for part in _scan(_spread(run["command"], up), powershell).parts:
        program = (part.bare or [""])[0].lower()
        # A script in another language names the folder between quotes, as in `shutil.rmtree('work')`.
        words = [name for word in _listed(part.bare[1:]) for name in _members(word)] if program in DELETERS else [
            m[2] for word in part.words for m in re.finditer(r"\b(?:rmtree|rmdir|rmSync)\(\s*(['\"])(.+?)\1", word)]
        for word in words:
            keys = {_file_key(_in_folder(folder, word), up) for folder in {part.folder, _in_folder(base, part.folder)}}
            if not word.startswith("-") and any(_below(wanted, key) is not None for key in keys):
                return True
    return False


def _unremoved_scratch(take, up):
    if take.get("kind") != "scratch" or not _is_text(take.get("name")):
        return take.get("kind") == "scratch"
    return sum(any(_removes(run, take["name"], up) for run in _rows(step, "runs")) for step in _rows(up["task"], "steps")) != 1


# What an error says about a value of each form, and the test. A tuple of words is a closed list. `[kind]` is a
# list of objects of that kind, `{kind}` one object, and `text or {kind}` takes both. None: another rule tests it.
FORMS = {
    "text": REPO_FORMS["text"],
    "texts": REPO_FORMS["texts"],
    "int": ("an integer", is_int),
    "amount": ("a number or a non-empty string", lambda v: is_number(v) or _is_text(v)),
    "value": ("a string, a number or a list of them", lambda v: is_number(v) or _is_text(v) or (
        isinstance(v, list) and all(is_number(m) or _is_text(m) for m in v))),
    "text or texts": ("a non-empty string or a list of them", lambda v: _is_text(v) or _is_texts(v)),
    "from": ("`requirement: \"<quote>\"`, `convention: <path> <symbol>` or `assumption`",
             lambda v: isinstance(v, str) and bool(FROM_RE.fullmatch(v))),
    "drift": ("one of substitute, halt, pinned, with a reason behind the word where one is owed",
              lambda v: isinstance(v, str) and bool(re.match(r"(substitute|halt|pinned)\b", v))),
}

# Version 2: {kind of object: {key: (form, clause, ...)}}. A key is owed when one of its clauses holds. A
# clause is ALWAYS, a `When`, LINTED, the id of a question (`asked:`) or the id of a check (`check:`). The author
# answers a question and a check reports a warning, so `_keys` refuses nothing for either one, for LINTED or for
# UNTESTED. The typed field is the answer to the question of its clause, and so is an entry of `answers` that names it.
# A key without a clause is optional: its absence means the default, or a value that the build computes.
# The first key of an object says what the entry is, so it is ALWAYS there, and the list holds its condition.
SCHEMA_2 = {
    "plan": {
        "spec_version": ("int", ALWAYS), "plan_name": ("text", ALWAYS), "abbrev": (None, ALWAYS),
        "created": (None, ALWAYS), "ordering": ("text", ALWAYS), "sprints": (None, ALWAYS),
        "design": ("text or texts", ALWAYS), "parallel_pairs": (None, ASKED), "requirements": (None,),
        "resolves": ("text",), "answers": ("[answer]", UNTESTED), "dependencies": ("[dependency]", UNTESTED, ASKED),
        "items": ("[item]",), "facts": ("[fact]",), "token_saver": ("text",), "prerequisite_for": ("text",),
        "optional_sections": (None,), "meta": (None,)},
    "answer": {
        "ask": ("text", ALWAYS), "about": ("text", When("`ask` names a question", lambda o, up: (
            _is_text(o.get("ask")) and o["ask"] in _question_ids()))), "answer": ("text", ALWAYS),
        "reason": ("text", _is("answer", "dismiss"))},
    "dependency": {
        "plan": ("text", ALWAYS), "artifact": ("text", ALWAYS), "needs": ("text", ALWAYS),
        "command": ("text", ALWAYS), "expect": ("texts", ALWAYS), "tasks": ("texts",)},
    "item": {
        "id": ("text", ALWAYS), "kind": (ITEM_KINDS, ALWAYS), "scope": ("text", ASKED),
        "statement": ("text", When("`source.part` holds no quoted words", lambda o, up: not (
            isinstance(o.get("source"), dict) and _is_text(o["source"].get("part"))
            and not o["source"]["part"].startswith("#")))),
        "reason": ("text", _is("kind", "decision", "deferral")), "reason_from": ("text", _given("reason")),
        "source": ("{source}", "asked:uncovered-source"), "tasks": ("texts", _both(_absent("owed_to"), _IF_NO_RULE), When(
            "`check` is no command", lambda o, up: o.get("kind") == "rule" and _is_text(o.get("check")))),
        "owed_to": ("text", _both(_absent("tasks"), _IF_NO_RULE), _is("kind", "deferral")),
        "owed_when": ("text or {condition}", _given("owed_to")), "finding": ("text", ASKED),
        "shown_by": ("text", _IF_FINDING), "remedy_changes": ("texts", _IF_FINDING),
        "check": ("text or {item check}", _is("kind", "rule")), "forbids": ("texts", ASKED),
        "settled_by": ("text", _both(_IF_OPEN, _absent("answer"))), "decider": ("text", _is("kind", "question")),
        "default": ("text", _is("kind", "question")), "answer": ("text", _both(_IF_OPEN, _absent("settled_by")))},
    "source": {"path": ("text", ALWAYS), "part": ("text", ALWAYS)},
    "condition": {"command": ("text", ALWAYS), "expect": ("texts", ALWAYS)},
    "item check": {
        "command": ("text", ALWAYS), "expect": ("texts", ALWAYS), "fails_on": ("text", ALWAYS),
        "fails_with": ("text", _is_not("fails_on", "today"))},
    "fact": {
        "id": ("text", ALWAYS), "kind": (FACT_KINDS, ALWAYS),
        "value": ("value", _is("kind", "name", "value", "pattern", "set", "text")),
        "from": ("from", _is("kind", "name", "value", "pattern", "set", "words")),
        "made_by": ("text", _is("kind", "handoff"), ASKED), "command": ("text", _is("kind", "measured", "handoff")),
        "counted": ("text", _is("kind", "measured", "handoff")), "tool": ("text", ASKED), "on_drift": ("drift",),
        "matches": ("text", _is("kind", "pattern")), "matches_not": ("text", _is("kind", "pattern")),
        "outcomes": ("[outcome]", _is("kind", "words"))},
    "outcome": {"value": ("text", ALWAYS), "then": ("text", ALWAYS)},
    "sprint": {
        "number": (None, ALWAYS), "name": (None, ALWAYS), "purpose": ("text", ALWAYS), "sessions": (None, ALWAYS),
        "sources": ("[input]", ASKED), "optional_sections": (None,)},
    "input": {
        "path": ("text", ALWAYS), "part": ("text", ASKED), "use": (("primary", "reference"), ALWAYS),
        "sections": ("texts", ALWAYS), "number": ("int", ALWAYS), "left_to": ("text", "asked:uncovered-source")},
    "session": {
        "spec_version": ("int",), "number": (None, ALWAYS), "name": (None, ALWAYS), "objective": ("text", ALWAYS),
        "tasks": (None, ALWAYS), "mode": (MODES,), "mode_reason": ("text", UNTESTED),
        "gates": ("[gate]", When("an effect of the session needs an approval", lambda o, up: any(
            e.get("kind") in (*RUN_KINDS, "outside write") for t in _rows(o, "tasks") for e in _rows(t, "effects"))), ASKED),
        "optional_sections": (None,)},
    "gate": {
        "id": ("text", ALWAYS), "before": ("text", ALWAYS), "hands": ("text", ALWAYS),
        "outcomes": ("[gate answer]", ALWAYS)},
    "gate answer": {"value": ("text", ALWAYS), "allows": (("yes", "no"), ALWAYS), "then": ("text", ALWAYS)},
    "task": {
        "number": (None, ALWAYS), "name": (None, ALWAYS), "title": ("text", ALWAYS), "agent": (AGENTS, ALWAYS),
        "agent_reason": ("text", ALWAYS), "blind_to": (None, ASKED), "runs_in": (None, "check:withheld-tool"),
        "answers": ("[answer]", UNTESTED), "folder": ("text",), "shell": ("text",), "depends_on": ("[edge]", ASKED),
        "outputs": ("[output]", ALWAYS), "untouched": ("[kept path]", "asked:must-stay"),
        "takes": ("[take]", "asked:shared-number"), "steps": ("[step]", ALWAYS), "criteria": ("[criterion]", ALWAYS),
        "claims": ("[claim]",),
        "changes": ("[change]", When("an output without `made_by` is edited, deleted or moved, or is a new code file",
                                     lambda o, up: any(map(_owes_change, _rows(o, "outputs")))), "asked:untyped-statement"),
        "effects": ("[effect]", When("a command starts a program of `repos[].paid`", _starts_paid_program), UNTESTED,
                    "check:hidden-spend", "check:hidden-write", "asked:unknown-command"),
        "verdicts": ("[verdict]", When("an output holds a status or a verdict column", _states_verdict),
                     "asked:who-judges"),
        "over_limit": ("[excess]", LINTED, UNTESTED), "stops": ("[stop]", UNTESTED), "omit_sections": ("[omission]",),
        "optional_sections": (None,)},
    "edge": {"task": ("text", ALWAYS), "why": ("text", ALWAYS)},
    "output": {
        "path": ("text", ALWAYS), "action": (("create", "edit", "delete", "move"), ALWAYS),
        "endings": ("texts", _IF_FOLDER), "moved_from": ("text", _is("action", "move")),
        "section": ("text", When("another task writes the same file", lambda o, up: bool(_twins(o.get("path"), up))), ASKED),
        "line_ends": (("crlf", "lf"), ASKED),
        "split": ("texts", When("an `over_limit` entry for the file has the choice `split`", lambda o, up: any(
            row.get("what") == o.get("path") and row.get("choice") == "split" for row in _rows(up["task"], "over_limit")))),
        "when": ("text", "asked:endings"), "names_from": ("text", _IF_FOLDER),
        "made_by": ("text", "asked:unknown-command"), "adds_bytes": ("amount", _IF_WRITTEN), "cap": ("text",),
        "size_from": ("text", _given("cap"), When("`adds_bytes` is a number other than 0", lambda o, up: is_number(
            o.get("adds_bytes")) and o["adds_bytes"] != 0)),
        "rows": ("texts", When("`holds` has a `column`", lambda o, up: any(
            p.get("kind") == "column" for p in _rows(o, "holds")))),
        "holds": ("[part]", _both(_IF_WRITTEN, When("the file is no code file in `home` of a change", lambda o, up: not (
            _is_code(o) and any(out is o for c in _rows(up["task"], "changes") for out in _home_outputs(c, up["task"], up))))))},
    "part": {
        "name": ("text", ALWAYS),
        "kind": (("column", "key", "symbol", "status", "item"), When("`name` does not begin with `#`", lambda o, up: (
            not str(o.get("name", "")).startswith("#")))),
        "from": ("text", ALWAYS), "criterion": ("text", _IF_CRITERIA)},
    "kept path": {"path": ("text", ALWAYS), "why": ("text", ALWAYS)},
    "take": {
        "kind": (("number", "git index", "scratch", "temp name", "port", "whole tree run"), ALWAYS),
        "name": ("text", ALWAYS), "freed_in": ("amount", _is("kind", "temp name", "port"), When(
            "not exactly one step removes the scratch folder by a command", _unremoved_scratch))},
    "step": {
        "text": ("text", ALWAYS), "number": ("int", _IF_STEP_NAMED), "covers": ("texts", LINTED, UNTESTED),
        "reads": ("[read]", LINTED, "check:text-read", "asked:left-open"), "checks": ("texts", ASKED),
        "runs": ("[run]", "check:loose-command"), "retries": ("int",),
        "fail_status": (("BLOCKED", "PARTIAL", "go on"),),
        "if_fails": ("text", _given("runs"), _given("checks"), When("the step stands in `effects`", lambda o, up: _place(
            o, _rows(up["task"], "steps")) in [e.get("step") for e in _rows(up["task"], "effects")]), LINTED)},
    "read": {
        "path": ("text", ALWAYS), "part": ("text", LINTED, "asked:read-size"),
        "use": (("search", "run", "copy"), "asked:read-size"), "for": ("text", ALWAYS),
        "only_if": ("texts", LINTED, "asked:go-on-values"),
        "if_absent": ("text", When("the output of the producer has `when` or `split`", lambda o, up: any(
            _has(out, "when") or _has(out, "split") for out in _twins(o.get("path"), up))), UNTESTED)},
    "run": {
        "command": ("text", ALWAYS), "folder": ("text",), "shell": ("text",), "tool": ("text", ASKED),
        "expect": ("texts", LINTED), "expect_from": ("text", _IF_COUNT), "minutes": ("amount", UNTESTED),
        "times": ("int", ASKED), "bytes": ("amount", UNTESTED)},
    "criterion": {
        "text": ("text", ALWAYS), "checks": ("[check]", ALWAYS),
        "id": ("text", When("another field names the criterion", lambda o, up: (
            f"C{_place(o, _rows(up['task'], 'criteria'))}" in _criterion_refs(up["task"])))),
        "covers": ("texts", UNTESTED), "strength": (("must", "report"),), "static_because": ("text", LINTED, UNTESTED),
        "items": ("texts", "asked:full-list"),
        "items_from": ("text", _both(_absent("items"), When("a check has `same as items`", lambda o, up: any(
            s.strip() == "same as items" for c in _rows(o, "checks") for s in _spec_strings(c.get("expect"))))),
                       "asked:full-list"),
        "outcomes": ("[outcome]", When("a check has a `record_rule`", lambda o, up: any(
            _has(c, "record_rule") for c in _rows(o, "checks"))),
                     When("its output has `when` or `split`", _conditional_output),
                     When("it judges a verdict", lambda o, up: _judged(o, up)[0]),
                     When("a step of its change may end PARTIAL or go on", _ends_in_part), "asked:endings")},
    "check": {
        "id": ("text", When("another field names the check", _check_named)),
        "command": ("text", _both(_absent("method"), _IF_NO_CLAIM)),
        "method": ("text", _both(_absent("command"), _IF_NO_CLAIM)), "folder": ("text",), "shell": ("text",),
        "tool": ("text", _given("record_rule"), _IF_ONCE, _IF_REPEATED, ASKED), "reads": ("texts", _given("method"), ASKED),
        "expect": ("texts", ALWAYS), "expect_from": ("text", _IF_COUNT), "proves": ("texts", LINTED),
        "base": ("text", ASKED), "exempt": ("text", UNTESTED), "fails_on": ("text", ALWAYS),
        "fails_with": ("text", _is_not("fails_on", "today")), "passes_on": ("text", UNTESTED),
        "literal_from": ("texts", UNTESTED), "minutes": ("amount", UNTESTED), "record_rule": ("text", _IF_ONCE, _IF_REPEATED),
        "repeats": ("int", _IF_ONCE, _IF_REPEATED, _given("record_rule")), "owner": (("runner", "orchestrator"),)},
    "claim": {
        "kind": (("figure", "behavior", "absence", "quote", "status"), ALWAYS), "statement": ("text", ALWAYS),
        "id": ("text", When("a field cites the claim", lambda o, up: any(
            f"{{claim:K{_place(o, _rows(up['task'], 'claims'))}}}" in s for s in _spec_strings(up["task"], skip=None)))),
        "command": ("text", _is("kind", "absence", "status"), _given("on_drift"),
                    _both(_absent("source"), _absent("unverified"))),
        "value": ("amount", UNTESTED), "counted": ("text", _is("kind", "figure", "absence")), "tool": ("text", ASKED),
        "source": ("{claim source}", _is("kind", "quote"), _both(_absent("command"), _absent("unverified"))),
        "commit": ("text", _IF_READ_AT, _IF_SOURCE_ONLY, UNTESTED),
        "date": ("text", _IF_READ_AT, _IF_SOURCE_ONLY, UNTESTED),
        "unverified": ("text", _both(_absent("command"), _absent("source"))), "on_drift": ("drift",)},
    "claim source": {"path": ("text", ALWAYS), "part": ("text", When(
        "the kind of the claim is not quote", lambda o, up: up["claim"].get("kind") != "quote"))},
    "change": {
        "kind": (CHANGE_KINDS, ALWAYS), "old": ("text", _is_not("kind", "add", "design")),
        "new": ("text", _is_not("kind", "remove")),
        "after": ("text", _both(_is("kind", "add"), When("`home` names an edited or a moved file", lambda o, up: any(
            out.get("action") in ("edit", "move") and path_kind(out["path"]) != "folder" for out in _home_outputs(o, up["task"], up))))),
        "defect": ("text", _is("kind", "repair")), "design": ("text", UNTESTED),
        "search": ("text", _is_not("kind", "add", "copy", "design", "rename", "change signature")),
        "dismiss": ("[kept path]", UNTESTED),
        "home": ("texts", When("the task has more than one output", lambda o, up: len(_rows(up["task"], "outputs")) > 1)),
        "step": ("int", When("not exactly one step reads each file of `home`", _no_single_reader)),
        "criterion": ("text", _IF_CRITERIA), "wired_at": ("texts", _is("kind", "design"), _IF_NEW_CODE, LINTED, ASKED),
        "keeps": ("texts", _is("kind", "copy", "remove", "move", "split", "merge", "shorten", "change member list")),
        "keeps_from": ("text", _given("keeps")),
        "cases": ("[case]", _is("kind", "repair", "design", "change signature", "change setting"), _IF_NEW_CODE,
                  "asked:branches")},
    "case": {
        "given": ("text", ALWAYS), "kind": (("works", "fails"), ALWAYS), "result": ("text", ALWAYS),
        "test": ("text", When("the kind of the change is not design", lambda o, up: up["change"].get("kind") != "design"))},
    "effect": {
        "step": ("int", ALWAYS), "kind": ((*RUN_KINDS, "outside write", "hook", "settings", "delete"), ALWAYS),
        "target": ("text", ALWAYS), "approval": ("text", _IF_APPROVED, LINTED),
        "cost_expected": ("text", _IF_APPROVED, LINTED), "cost_per_launch": ("text", _IF_CAPPED),
        "cost_total": ("text", _IF_CAPPED), "before": ("texts", _is("kind", *RUN_KINDS), LINTED),
        "undo": ("text", _IF_UNDONE, LINTED), "log": ("text", _IF_UNDONE, LINTED),
        "control": ("text", _IF_UNDONE, LINTED)},
    "verdict": {
        "name": ("text", ALWAYS), "words": ("text", ALWAYS), "evidence": ("texts", ALWAYS),
        "recompute": ("text", ALWAYS), "second": ("text", UNTESTED), "controls": ("[control]", LINTED)},
    "control": {"item": ("text", ALWAYS), "answer": ("text", ALWAYS)},
    "excess": {"what": ("text", ALWAYS), "choice": ("text", ALWAYS), "why": ("text", ALWAYS)},
    "stop": {"after_step": ("int", ALWAYS), "leaves": ("text", ALWAYS)},
    "omission": {"name": ("text", ALWAYS), "reason": ("text", ALWAYS)},
}
SCHEMA = {1: SCHEMA_1, 2: SCHEMA_2}
# The keys that the build computes and nobody types, by the kind of object of version 2. `derive` writes them, `load` of
# `plan_fields.py` refuses one that somebody typed, and `_keys` accepts them. `because` holds the reason of each typed value
# that differs from the computed one, by its key. `typed_growth` holds what the author typed where the build computed a size.
COMPUTED = {"check": ("kind", "because"), "take": ("cause", "because"), "change": ("because",), "part": ("because",),
            "item": ("because",), "dependency": ("because",), "case": ("because",), "output": ("typed_growth",)}
# The ids of the questions in the clauses of version 2. `plan_questions.QUESTIONS` holds a condition for some of them.
READER_IDS = {clause.partition(":")[2] for keys in SCHEMA_2.values() for _form_of, *clauses in keys.values()
              for clause in clauses if isinstance(clause, str) and clause.startswith("asked:")}
# Each key of version 1 that version 2 refuses, by the kind of object that held it: what replaces it.
DROPPED = {
    "plan": {"decisions": "`items` of the kind `decision`"},
    "dependency": {"dependency": "`plan`", "required_for": "`tasks`", "status": "`needs` with `command`"},
    "session": {"prerequisite": "the dependencies of its tasks"},
    "task": {"required_context": "`steps[].reads`, whose sizes the build measures",
             "cross_sprint_refs": "the reads whose producer stands in another sprint",
             **dict.fromkeys(("estimate_k", "output_k", "working_k"), "the price that the build computes"),
             "token_budget": "`over_limit`",
             "omit_code_sections": "`outputs`: a task that writes no code gets no code block"},
}


def unmasked_braces(text):
    """Brace names that survive outside FILL markers, callouts, fences and the skeleton fence."""
    hits, depth, skel = [], (), False
    for ln in text.split("\n"):
        if skel:
            skel = ln.strip() != "```"
            continue
        if not depth and ln.startswith("```markdown"):
            skel = True
            continue
        if ln.startswith("## "):
            depth = ()
        if depth or ln.startswith(("```", "| Source Task |")) or ln.lstrip().startswith(">"):
            depth = fence_step(ln, depth)
            continue
        cleaned = re.sub(r"<!-- FILL: \{.+?\} -->", "", ln)
        # Layer-member sets such as {1, 2} are the rendered notation of the dispatch layers, not placeholders.
        hits.extend(inner for _a, _b, inner in brace_spans(cleaned)
                    if not re.fullmatch(r"\d+(, \d+)*", inner) and not RUNTIME_NAME_RE.fullmatch(norm(inner)))
    return hits


def _question_ids():
    """Every question that an answer may name."""
    return READER_IDS | {question.id for question in plan_questions.QUESTIONS}
