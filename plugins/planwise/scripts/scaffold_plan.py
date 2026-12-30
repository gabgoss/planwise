#!/usr/bin/env python
"""Render a plan skeleton from the plan templates and one metadata-only JSON spec.

The templates stay the single source of every heading and every line of body
text. This script reads them at run time, substitutes metadata, derives the
tables a spec can compute, and turns every remaining prose placeholder into a
FILL marker (`<!-- FILL: {name} -->`) for the model to write. A run-time
placeholder (`{plugin_root}`, `{census:<name>}`) stays literal, because the run
fills it. It never carries template text of its own, and the spec never names a
heading.

Commands (run with `python -B`):

    render --spec SPEC.json --out PLAN_DIR [--templates DIR] [--date YYYY-MM-DD] [--config FILE]
        Lint the spec, cut every over-cap Name part (see "Name caps" below), then
        write the plan tree into PLAN_DIR:
          {ABBREV}-Master-Plan.md
          Sprint-{NN}-{Name}/{ABBREV}-S{NN}-Sprint-Plan.md
          Sprint-{NN}-{Name}/Session-{NN}-{Name}/{ABBREV}-S{NN}-{NN}-Orchestration.md
          Sprint-{NN}-{Name}/Session-{NN}-{Name}/{ABBREV}-S{NN}-{NN}-Recovery.md
          Sprint-{NN}-{Name}/Session-{NN}-{Name}/{ABBREV}-S{NN}-{NN}-{NN}-{Agent}-{Name}.md
          Sprint-{NN}-{Name}/Session-{NN}-{Name}/Outputs/.gitkeep
        --templates defaults to this plugin's own templates/ folder.
        --date sets every date placeholder; it defaults to the spec's `created`.
        Exit 0 rendered, 1 rendered but a placeholder survived outside a FILL
        marker, 2 refused (spec lint errors, unreadable spec, non-empty PLAN_DIR,
        a generated path over the path cap, or a render failure on a lint-clean
        spec, reported in one line).

    lint-spec --spec SPEC.json [--templates DIR] [--config FILE]
        Validate the spec. Each error quotes the offending row or key. A Name part
        that render would cut prints a NOTE line and does not change the exit code.
        Exit 0 clean, 1 errors found, 2 unreadable spec.

Name caps. The config's `plan_names` block sets three caps, in characters, and --config
names the config (without it the shipped defaults apply). `folder_max` (default 40) bounds
a sprint or session folder name, `Sprint-NN-<Name>` or `Session-NN-<Name>`. `file_max`
(default 80) bounds a task file name, `<ABBR>-SNN-NN-NN-<Agent>-<Name>.md`. Render cuts a
Name part that would pass its cap on a PascalCase word boundary, and prints one NOTE line
per cut. A cut Name also prints a NOTE for each spec value that still holds the old
folder or file text, because the spec's own paths are not rewritten. `path_max` (default
160) bounds the path of any generated file from the working
directory. Render refuses the whole plan and prints one PATH-CAP line per path over it,
with the measured length. An --out folder outside the working directory is measured inside the
plan folder only. The Consolidated Context part names a plan author writes by hand are not
generated here and stay uncapped.

    check-headings PATH... [--templates DIR]
        Heading conformance. PATH is a plan file or a folder (walked for *.md,
        skipping Outputs/ and nested plans). The file kind comes from the name, except that a
        Master Plan whose `**Type:**` line reads `Execution Plan (scaffolded
        from Discovery)` is graded as `scaffolding-master` against
        templates/scaffolding-master-plan.md. Every H2 outside
        the kind's template H2 set is `stray`, and so is every H2 after the
        template's last H2 (the catch-all section, where plan-specific sections
        go as H3s). An H2 inside an open fence is fence content when the
        fence closes later in the file. A fence that never closes is stuck, and
        a template H2 inside it resets the fence depth to 0 and counts as a
        heading. Prints one line per file and a `stray_h2=<n>` total.
        Exit 0 no stray H2, 1 stray H2 found, 2 a PATH does not exist.

    check-scope-line PATH...
        Single-task scope line. PATH is a plan file or a folder (walked for *.md,
        skipping Outputs/ and nested plans). For each Orchestration file whose Mode line is
        DELEGATED, count the `Execute ONLY` clause of the spawn prompt. The
        clause must appear exactly once. A DIRECT Orchestration and any other
        file are skipped. Prints one line per file and a `scope_line_misses=<n>`
        total. Exit 0 every count is 1, 1 a count is 0 or above 1, 2 a PATH does
        not exist.

Spec format (JSON, UTF-8). `spec_version` of the plan names the schema, 1 or 2. A plan without it is
read as version 1, and render and lint-spec print one NOTE line for each plan of version 1. A
session may name a version of its own, which binds that session and its tasks only. Each other
number is a lint error.

Version 2. `SCHEMA_2` lists each kind of object with its keys. Each key has a form and the
conditions under which it is owed, and the comment above the table explains both. The objects are
nested: a task holds `steps`, `criteria` with `checks`, `outputs` with `holds`, `claims`, `changes`
with `cases`, `effects`, `verdicts` and more. The plan holds `items` and `facts`. `design` lists the
design files, or reads `none because <reason>`. An entry of `answers`, in the plan or in a task, holds
`ask` (the id of a question), `about` (a field path or a part of a file), `answer` and `reason`. A cost of an
effect reads `<number> <unit>`. A check of a measured run holds `record_rule`, `tool` and `repeats`, and a criterion
says in `static_because` why nothing can run its output. Render cannot write a version 2 spec, and lint-spec can test one.

Version 1. Required keys are marked *; every other key is optional and takes the default
shown. Any key not listed here is a lint error.

    plan:      plan_name*, abbrev* (2-6 of A-Z0-9, letter first), created*
               (YYYY-MM-DD), ordering* (the declared ordering string),
               sprints* (list), spec_version (1), token_saver ("inherit"), resolves ("none"),
               requirements ("none" - the path of the requirements copy, relative to
               the Master Plan's folder),
               prerequisite_for ("None - standalone project"),
               parallel_pairs ([] - each a [sprint number, sprint number] pair),
               dependencies ([] - rows {dependency, required_for, status}),
               decisions ([] - rows {id, decision, rationale}),
               optional_sections ([] - Master Plan OPTIONAL sections to keep)
    sprint:    number*, name* (PascalCase), purpose*, sessions* (list),
               optional_sections ([] - Sprint Plan OPTIONAL sections to keep)
    session:   number*, name*, objective*, mode* (DIRECT or DELEGATED),
               prerequisite*, tasks* (list), spec_version (the plan's),
               optional_sections ([] - Orchestration or Recovery OPTIONAL
               sections to keep; each name is kept in whichever of the two
               templates carries it)
    task:      number*, name*, title*, agent* (Opus, Sonnet or Haiku),
               estimate_k* (number), depends_on* (list of same-session task
               numbers, or literal strings such as "cross-session: <id>"),
               outputs* (list of paths), required_context* (list of typed rows,
               below), token_budget (absent: the field line is dropped),
               cross_sprint_refs ([] - extra Cross-Sprint Refs paths, below), blind_to
               (a one-line string; absent: dropped), runs_in (absent: dropped;
               "main session, because step {n} {cause}" for a task whose step n
               needs the main session, as lint_plan_strategy.RUNS_IN_RE reads it),
               optional_sections ([] - task-file OPTIONAL sections to keep)

    Required Context rows. The task-file template carries three row forms (a
    file row, a span row and a command-corpus row), so a row names its form in
    `kind`. Every kind also needs priority*, kib*, tokens_k* and purpose*.
      kind "path" (the default when `kind` is absent): path* - one file.
      kind "span": path* plus span* - the part of the file the task reads,
          written as the template's span form or a line range, for example
          "§2–§5 (§5 runs to EOF)" or "lines 1-80". The path is checked like a
          plain path; the span text is kept verbatim.
      kind "command": command* plus lines* and bytes* - the command whose
          OUTPUT the task reads, and that output's measured size from a dry run
          (a number or a short text such as "~9,400"). A command's output is not
          a file, so it carries no path and no path check.
    Why these names: `path` keeps the plain row's own key, so a span row is a
    path row plus one field. `span` holds the free text because a span is
    either a section range or a line range. `lines` and `bytes` are the two
    measured quantities the template's command-corpus row prints. Each typed
    row renders in the template's own row form: the purpose cell keeps the
    template row's class suffix, and the command cell keeps the template's
    size tail.
    The `Role` cell is derived, so no row key carries it. A path in the task's
    `outputs`, or below a folder in `outputs`, reads EDIT when it exists under
    the project root and CREATE when it does not. A folder needs no trailing
    slash and need not exist. Every other row, a command row included, reads
    READ. A CREATE cell carries the plan-time estimate flag, and so does a READ
    cell whose path names one file or folder that is not on disk, a session
    `Outputs/` path included. A trailing qualifier
    on an output or a row, such as `(new)` or `:10`, is not part of the name. The project
    root of these cells and of the path lint is the one the --config file names. Without
    --config, or when it cannot be read, the root is the working directory.
    The Sprint Plan's Write-Set rows derive their Role and size cells the same way, with each
    row's own task. A row sized by the task's output share also carries the plan-time flag.
    The Master Plan's Write-Sets rows and total line sum those Sprint Plan cells, each path once.

The `**Cross-Sprint Refs:**` line of a task is derived, from each row path under another
`Sprint-NN` folder of this plan, the path words of a command row included. The
`cross_sprint_refs` key adds a file that another sprint owns outside such a folder, such as a
Consolidated Context part. Each entry meets a row path and sits under no `Sprint-NN` folder.
A path whose folder before `Sprint-NN` names another plan is no sprint of this one.

An `optional_sections` entry is the heading text without `## ` and without its
marker comment, for example "Out of Scope". Every OPTIONAL section, including
the catch-all last section, is omitted unless its document's list names it.

Lint rules of both versions: a `spec_version` that is no known version; a missing required key; a key not listed above (the spec is
metadata only and declares no headings); a name that is not PascalCase; an
agent outside Opus, Sonnet and Haiku; a sprint, session or task `number` that
is not an integer (a bool is not an integer); a duplicate sprint number, a
duplicate session number within a sprint, or a duplicate task number within a
session (two rendered files would share a path); an `estimate_k`, `kib` or
`tokens_k` that is not a number; `outputs` that is not a non-empty list of
non-empty strings; a `depends_on` that is not a list of integers and strings,
or whose number is not an earlier task of the same session; a
`parallel_pairs` entry that is not a list of two different declared sprint
numbers; a `sprints`, `sessions`, `tasks`, `required_context`, `dependencies`,
`decisions` or `optional_sections` value that is not a list; a `requirements`
value that is not one non-empty line of text; an
optional_sections entry that is not an OPTIONAL heading of that document's
template; a Required Context row with an unknown kind or a missing field of its
kind (the row is quoted); and a path or span row whose path is prose, not a
path. The prose rule: the value holds two or more whitespace-separated words,
and either it has no path separator (/ or \\) and no extension, or
`token_saver_scan.unresolved_reason` classes it as not a path (prose or command
output). A one-word value is always a path, so `Makefile`, `Dockerfile`,
`src/orchard/` and `src/output_writer.py` pass. A command-corpus row belongs in
kind "command", never in a plain row's path. A task title that starts with the
task's own name and a colon is also an error, because the task tables render
the cell as name, colon, title. The rules on `estimate_k`, `outputs`, `depends_on`,
`required_context`, `dependencies` and `decisions` hold for version 1 only.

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
  Answers. An `ask` that is no question of `plan_questions.QUESTIONS` and of no clause of `SCHEMA_2`; an `about` that names no field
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

Rendering rules: the render engine lives in `scaffold_render.py`, and that module's
docstring states them. This module re-exports every name the engine defines, so
`scaffold_plan.<name>` keeps resolving for each of them.
"""

import argparse
import contextlib
import copy
import fnmatch
import hashlib
import io
import json
import os
import posixpath
import re
import sys
from collections import deque, namedtuple
from itertools import pairwise
from pathlib import Path, PurePosixPath

sys.dont_write_bytecode = True  # a direct run must not grow scripts/__pycache__
sys.path.insert(0, str(Path(__file__).resolve().parent))

import plan_questions
from constants import PLAN_BUILD_DIRNAME
from lint_plan_strategy import RUNS_IN_CAUSES, RUNS_IN_RE
from markdown_parser import fenced_lines, split_row_cells
from parse_plans import (
    EXEC_DIR_PREFIX,
    META_DIR_PREFIX,
    normalize_status,
    parse_index_table,
)
from read_limits import READ_TOKEN_WARN, estimate_file_tokens, estimate_tokens
from scaffold_render import (
    DATE_RE,
    DEFAULT_TEMPLATES,
    DEFAULTS,
    DERIVED_FILL_NAMES,
    FIELD_RE,
    FILL,
    KEEP_COMMENT,
    KIND_HANDLERS,
    MASTER,
    ORCH,
    PLUGIN_ROOT,
    RECOVERY,
    ROW_CLASS,
    RUNTIME_NAME_RE,
    SELF_LABEL,
    SELF_ROW_RENDERS,
    SEPARATOR,
    SPRINT,
    SPRINT_INNER,
    TASK,
    TASK_FILE_RE,
    TEMPLATE_FILES,
    D,
    H,
    M,
    Rec,
    brace_spans,
    brace_sub,
    build_owned_lines,
    comment_open_after,
    consume,
    context_row,
    cross_sprint_ref_problems,
    dep_text,
    derived_cross_sprint_refs,
    extract_body,
    fence_step,
    field_sub,
    footer_separator,
    h_derived,
    h_field,
    header_cells,
    heading_text,
    int_deps,
    is_int,
    is_number,
    is_outputs_path,
    layers,
    lint_command,
    lookup,
    m_intersection,
    m_ordering,
    m_rows,
    m_sprint_criteria,
    m_sprint_rows,
    m_tracking,
    m_writeset_total,
    m_writesets,
    names_absent_file,
    norm,
    norm_heading,
    o_intersection,
    o_layers,
    o_required_context,
    o_surface,
    o_surface_total,
    o_task_files,
    optional_headings,
    output_phrase,
    passthrough,
    plan_paths,
    process,
    r_step_rows,
    rc_kind,
    read_lf,
    render_all,
    render_doc,
    resolution_forms,
    resolution_gaps,
    role_cell,
    role_column,
    role_for,
    role_key,
    row_cell,
    row_forms,
    row_role,
    s_session_block,
    s_session_rows,
    s_writeset_rows,
    self_row,
    session_dir,
    session_id,
    session_total,
    signoff_path,
    sized_row,
    skel_line,
    split_sections,
    sprint_dir,
    sprint_plan_path,
    sprint_total,
    sprint_write_set,
    sprint_writeback,
    strip_comments,
    strip_plain_comments,
    sub_line,
    t_context_rows,
    t_cross_sprint_refs,
    t_depends,
    t_output,
    t_subtotal,
    table_header,
    table_run,
    task_filename,
    task_id,
    task_rows,
    write_paths,
    write_tree,
)
from token_saver_derived import plain_path, role_spellings
from token_saver_scan import (
    _clean_file_cell,
    config_project_root,
    content_class_for,
    unresolved_reason,
)
from token_saver_writeback import _fmt_k, _fmt_kib

# The render engine lives in scaffold_render.py. Callers and tests read every engine name and five
# imported helpers from this module, so this list re-exports each of them.
__all__ = [
    "DATE_RE",
    "DEFAULTS",
    "DEFAULT_TEMPLATES",
    "DERIVED_FILL_NAMES",
    "FIELD_RE",
    "FILL",
    "KEEP_COMMENT",
    "KIND_HANDLERS",
    "MASTER",
    "ORCH",
    "PLUGIN_ROOT",
    "RECOVERY",
    "ROW_CLASS",
    "RUNTIME_NAME_RE",
    "SELF_LABEL",
    "SELF_ROW_RENDERS",
    "SEPARATOR",
    "SPRINT",
    "SPRINT_INNER",
    "TASK",
    "TASK_FILE_RE",
    "TEMPLATE_FILES",
    "D",
    "H",
    "M",
    "Rec",
    "_fmt_k",
    "_fmt_kib",
    "brace_spans",
    "brace_sub",
    "build_owned_lines",
    "comment_open_after",
    "consume",
    "content_class_for",
    "context_row",
    "cross_sprint_ref_problems",
    "dep_text",
    "derived_cross_sprint_refs",
    "estimate_tokens",
    "extract_body",
    "fence_step",
    "field_sub",
    "footer_separator",
    "h_derived",
    "h_field",
    "header_cells",
    "heading_text",
    "int_deps",
    "is_int",
    "is_number",
    "is_outputs_path",
    "layers",
    "lint_command",
    "lookup",
    "m_intersection",
    "m_ordering",
    "m_rows",
    "m_sprint_criteria",
    "m_sprint_rows",
    "m_tracking",
    "m_writeset_total",
    "m_writesets",
    "names_absent_file",
    "norm",
    "norm_heading",
    "o_intersection",
    "o_layers",
    "o_required_context",
    "o_surface",
    "o_surface_total",
    "o_task_files",
    "optional_headings",
    "output_phrase",
    "passthrough",
    "plan_paths",
    "process",
    "r_step_rows",
    "rc_kind",
    "read_lf",
    "render_all",
    "render_doc",
    "resolution_forms",
    "resolution_gaps",
    "role_cell",
    "role_column",
    "role_for",
    "role_key",
    "row_cell",
    "row_forms",
    "row_role",
    "s_session_block",
    "s_session_rows",
    "s_writeset_rows",
    "self_row",
    "session_dir",
    "session_id",
    "session_total",
    "signoff_path",
    "sized_row",
    "skel_line",
    "split_row_cells",
    "split_sections",
    "sprint_dir",
    "sprint_plan_path",
    "sprint_total",
    "sprint_write_set",
    "sprint_writeback",
    "strip_comments",
    "strip_plain_comments",
    "sub_line",
    "t_context_rows",
    "t_cross_sprint_refs",
    "t_depends",
    "t_output",
    "t_subtotal",
    "table_header",
    "table_run",
    "task_filename",
    "task_id",
    "task_rows",
    "write_paths",
    "write_tree",
]

# check-headings grades a scaffolding Master Plan against its own template. The extra key lives in a
# heading-only map because render, plan_preflight and its test iterate TEMPLATE_FILES and must not see it.
HEADING_TEMPLATE_FILES = {**TEMPLATE_FILES, "scaffolding-master": "scaffolding-master-plan.md"}
SCAFFOLDING_MASTER_RE = re.compile(r"^\*\*Type:\*\* Execution Plan \(scaffolded from Discovery\)", re.MULTILINE)
AGENTS = ("Opus", "Sonnet", "Haiku")
MODES = ("DIRECT", "DELEGATED")
NAME_RE = re.compile(r"^[A-Z][A-Za-z0-9]*$")
ABBREV_RE = re.compile(r"^[A-Z][A-Z0-9]{1,5}$")
# The names that make a folder a plan folder. `file_kind` matches any `-Master-Plan.md` ending.
PLAN_MASTER_RE = re.compile(r"^(?:Meta-)?[A-Z][A-Z0-9]{1,5}(?:-META)?-Master-Plan\.md$")


def _is_text(value):
    return isinstance(value, str) and bool(value.strip())


def _is_texts(value):
    return isinstance(value, list) and all(_is_text(v) for v in value)


# The value forms of the project config's `repos` list: what an error says, and the test.
REPO_FORMS = {
    "text": ("a non-empty string", _is_text),
    "maybe text": ("a string", lambda v: isinstance(v, str)),
    "texts": ("a list of non-empty strings", _is_texts),
    "some texts": ("a non-empty list of non-empty strings", lambda v: _is_texts(v) and bool(v)),
    "rows": ("a list of objects", lambda v: isinstance(v, list)),
    "yes or no": ("true or false", lambda v: isinstance(v, bool)),
    "agent": ("Opus, Sonnet or Haiku", lambda v: v in AGENTS),
    "gate kind": ("lint, test or other", lambda v: v in ("lint", "test", "other")),
}
# Each key of a `repos` entry and of its three lists of objects: the form, and whether the object owes it.
REPO_KEYS = {
    "repos": {"path": ("text", True), "rules": ("texts", False), "gates": ("rows", False),
              "sweep": ("maybe text", False), "generated": ("rows", False), "paid": ("texts", False),
              "min_agent": ("agent", False), "public": ("yes or no", False), "forbids": ("texts", False),
              "ships": ("texts", False), "reload": ("rows", False)},
    "generated": {"from": ("some texts", True), "writes": ("some texts", True), "command": ("text", True),
                  "check": ("text", False)},
    "gates": {"kind": ("gate kind", True), "paths": ("texts", False), "command": ("text", False),
              "expect": ("texts", False), "fails_on": ("maybe text", False), "fails_with": ("maybe text", False),
              "version": ("text", False)},
    "reload": {"paths": ("some texts", True), "how": ("text", True)},
}

# ---- the build spec: one schema per version

# Version 1: each kind of object with its required and its optional keys.
SCHEMA_1 = {
    "plan": ({"plan_name", "abbrev", "created", "ordering", "sprints"},
             {"spec_version", "token_saver", "resolves", "requirements", "prerequisite_for", "parallel_pairs",
              "dependencies", "decisions", "optional_sections"}),
    "sprint": ({"number", "name", "purpose", "sessions"}, {"optional_sections"}),
    "session": ({"number", "name", "objective", "mode", "prerequisite", "tasks"},
                {"spec_version", "optional_sections"}),
    "task": ({"number", "name", "title", "agent", "estimate_k", "depends_on",
              "outputs", "required_context"},
             {"token_budget", "cross_sprint_refs", "blind_to", "runs_in", "optional_sections"}),
    "rc:path": ({"priority", "path", "kib", "tokens_k", "purpose"}, {"kind"}),
    "rc:span": ({"kind", "priority", "path", "span", "kib", "tokens_k", "purpose"}, set()),
    "rc:command": ({"kind", "priority", "command", "lines", "bytes", "kib", "tokens_k", "purpose"}, set()),
    "dependencies": ({"dependency", "required_for", "status"}, set()),
    "decisions": ({"id", "decision", "rationale"}, set()),
}


# A condition that the spec decides: the words an error prints behind "owed when", and the test. The test
# gets the object and `up`, which maps each kind of object around it, and "config", to its value.
When = namedtuple("When", "text test")


def _has(obj, key):
    """True when a key holds a value. An empty list or object counts as absent."""
    return obj.get(key) not in (None, [], {})


def _rows(obj, key):
    """The objects of a list; a value of another type gives none, because `_keys` reports it."""
    value = obj.get(key)
    return [row for row in value if isinstance(row, dict)] if isinstance(value, list) else []


def _place(row, rows):
    return next((k for k, other in enumerate(rows, 1) if other is row), 0)


def _is(key, *words):
    return When(f"`{key}` is {' or '.join(words)}", lambda o, up: o.get(key) in words)


def _is_not(key, *words):
    return When(f"`{key}` is not {' or '.join(words)}", lambda o, up: _has(o, key) and o[key] not in words)


def _costs_none(effect):
    """The expected cost of an effect is the word none."""
    return str(effect.get("cost_expected")).strip().lower() == "none" and effect.get("cost_expected") is not None


def _given(key):
    return When(f"`{key}` is given", lambda o, up: _has(o, key))


def _absent(key):
    return When(f"`{key}` is absent", lambda o, up: not _has(o, key))


def _both(*parts):
    return When(" and ".join(p.text for p in parts), lambda o, up: all(p.test(o, up) for p in parts))


TEXT_ENDINGS = {".md", ".txt", ".rst", ".csv", ".tsv", ".json", ".jsonl", ".yaml", ".yml", ".toml", ".ini",
                ".cfg", ".xml", ".log"}
MEDIA_ENDINGS = {".png", ".jpg", ".jpeg", ".gif", ".svg", ".ico", ".pdf"}


def path_kind(path):
    """The type of a written path: folder, text, media or code. A file with an unknown ending or none is code."""
    ending = Path(path).suffix.lower()
    return ("folder" if path.endswith("/") else "text" if ending in TEXT_ENDINGS
            else "media" if ending in MEDIA_ENDINGS else "code")


def file_kinds(output):
    """The types that an output writes: the kind of its file, or for a folder the kind of each of its `endings`."""
    path, endings = output.get("path"), output.get("endings")
    if not _is_text(path):
        return set()
    if path_kind(path) != "folder":
        return {path_kind(path)}
    return {path_kind("file" if e == "none" else f"file{e}") for e in endings} if _is_texts(endings) else set()


def _plan_tasks(plan):
    return [t for sp in _rows(plan, "sprints") for se in _rows(sp, "sessions") for t in _rows(se, "tasks")]


def _twins(path, up):
    """The outputs of every other task that name this path. An `Outputs/` path is a file of its own session."""
    own = _is_text(path) and is_outputs_path(path)
    return [out for task in (_rows(up["session"], "tasks") if own else _plan_tasks(up["plan"])) if task is not up["task"]
            for out in _rows(task, "outputs") if out.get("path") == path]


def _outputs_named(names, task, up=None):
    """The outputs that these names of `home` mean: by the path, by the old path of a move or by a part of a split, or by its end."""
    def spelled(path):
        return posixpath.normpath(_plain_text(path, up or {}).replace("\\", "/"))
    outputs = [(out, {spelled(p) for p in (out["path"], out.get("moved_from"), *_split_paths(out)) if _is_text(p)})
               for out in _rows(task, "outputs") if _is_text(out.get("path"))]
    whole, wanted = set().union(*(own for _out, own in outputs)), [spelled(name) for name in names if _is_text(name)]
    return [out for out, own in outputs if any(
        name in own or (name not in whole and any(f"/{path}".endswith(f"/{name}") for path in own)) for name in wanted)]


def _home_outputs(change, task, up=None):
    """The outputs in which a change is made. A task with one output needs no `home`."""
    outputs = [out for out in _rows(task, "outputs") if isinstance(out.get("path"), str)]
    if len(outputs) == 1:
        return outputs
    return _outputs_named(change["home"] if isinstance(change.get("home"), list) else [], task, up)


def _is_code(out):
    return isinstance(out.get("path"), str) and path_kind(out["path"]) == "code"


def _owes_change(out):
    """An output that some change explains: an edited, deleted or moved one, or a new code file, unless a command writes it."""
    return not _has(out, "made_by") and (out.get("action") in ("edit", "delete", "move") or _is_code(out))


def _step_named(step, up):
    """A field names a step by its number or in the words "step <n>"."""
    task, n = up["task"], _place(step, _rows(up["task"], "steps"))
    typed = [row.get(key) for name, key in (("changes", "step"), ("effects", "step"), ("stops", "after_step"),
                                            ("takes", "freed_in")) for row in _rows(task, name)]
    return n in typed or any(re.search(rf"\bstep {n}\b", s) for s in _spec_strings(task, skip="text"))


def _criterion_refs(task):
    """The criterion and check ids, such as C2 or C2.1, that the fields of a task name."""
    outputs, changes = _rows(task, "outputs"), _rows(task, "changes")
    values = [[s.get("checks") for s in _rows(task, "steps")], [out.get("rows") for out in outputs],
              [row.get("criterion") for row in changes + [p for out in outputs for p in _rows(out, "holds")]],
              [case.get("test") for change in changes for case in _rows(change, "cases")]]
    return {ref for text in _spec_strings(values) for ref in re.findall(r"\bC\d+(?:\.\d+)?\b", text)}


def _criterion_id(criterion, task):
    return str(criterion["id"]) if _has(criterion, "id") else f"C{_place(criterion, _rows(task, 'criteria'))}"


def _check_named(check, up):
    criterion = up["criterion"]
    return f"{_criterion_id(criterion, up['task'])}.{_place(check, _rows(criterion, 'checks'))}" in _criterion_refs(up["task"])


def _check_steps(check, up):
    """{number: step} of the steps that run a check, by its own id or by the id of its criterion."""
    task, name = up["task"], _criterion_id(up["criterion"], up["task"])
    ids = {name, f"{check.get('id')}" if _has(check, "id") else f"{name}.{_place(check, _rows(up['criterion'], 'checks'))}"}
    return {k: step for k, step in enumerate(_rows(task, "steps"), 1) if ids & set(_spec_strings(step.get("checks")))}


def _once(check, up):
    """The check runs in a step whose effect is paid, live or run once."""
    return any(e.get("kind") in RUN_KINDS and is_int(e.get("step")) and e["step"] in _check_steps(check, up)
               for e in _rows(up["task"], "effects"))


def _repeated(check, up):
    """The result needs several runs, or a run of the step of the check has `times` above 1."""
    counts = [check.get("repeats")] + [run.get("times") for step in _check_steps(check, up).values() for run in _rows(step, "runs")]
    return any(is_int(n) and n > 1 for n in counts)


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


def _typed_count(obj, up):
    found = [re.match(r"\s*[<>]?=\s*(-?\d+(?:\.\d+)?)", s) for s in _spec_strings(obj.get("expect"))]
    return any(float(number[1]) != 0 for number in found if number)


def _cited(name, up, task):
    """The fact or the claim behind a citation such as `fact:rows` or `claim:K1`, or None."""
    kind, _colon, key = name.partition(":")
    rows = _rows(up.get("plan") or {}, "facts") if kind == "fact" else _rows(task, "claims")
    return next((row for k, row in enumerate(rows, 1)
                 if (row["id"] if _is_text(row.get("id")) else f"K{k}" if kind == "claim" else None) == key), None)


def _cites_zero(name, up, task):
    """The fact or the claim behind a citation holds a typed 0, such as `0` or `0 files`."""
    value = (_cited(name, up, task) or {}).get("value")
    return not isinstance(value, bool) and bool(re.match(r"\s*0+(?:\.0+)?(?!\S)", str(value)))


def _claimed_command(check, up):
    """The command of the first claim that `expect` cites and that has one, or None."""
    names = [name for s in _spec_strings(check.get("expect")) for name in re.findall(r"\{(claim:[^{}]+)\}", s)]
    claims = [_cited(name, up, up.get("task") or {}) or {} for name in names]
    return next((claim["command"] for claim in claims if _is_text(claim.get("command"))), None)


def _judged(criterion, up):
    """(True when a criterion judges a verdict, the verdicts that it judges). A part or `proves` names them, or the task has one criterion."""
    task = up["task"]
    alone, name = len(_rows(task, "criteria")) == 1, _criterion_id(criterion, task)
    parts = [part for out in _rows(task, "outputs") for part in _rows(out, "holds") if alone or part.get("criterion") == name]
    named = {str(part.get("name")).strip() for part in parts}
    proved = " ".join(s for check in _rows(criterion, "checks") for s in _spec_strings(check.get("proves")))
    verdicts = [row for row in _rows(task, "verdicts") if _is_text(row.get("name")) and (
        alone or row["name"].strip() in named or re.search(rf"(?<!\w){re.escape(row['name'].strip())}(?!\w)", proved))]
    return bool(verdicts) or any(_gives_verdict(part) for part in parts), verdicts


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


def _no_single_reader(change, up):
    """No single step reads each file in which the change is made."""
    paths = [out["path"] for out in _home_outputs(change, up["task"], up)]
    reads = [[str(r.get("path")) for r in _rows(step, "reads")] for step in _rows(up["task"], "steps")]
    return sum(all(any(_same_file(read, path, up) for read in names) for path in paths) for names in reads) != 1


def _starts_paid_program(task, up):
    """A step or a check of the task starts a program of `repos[].paid`, by the same rule as the test of its effects."""
    from plan_output_rules import _paid_programs
    rows = [run for step in _rows(task, "steps") for run in _rows(step, "runs")] + [check for crit in _rows(task, "criteria") for check in _rows(crit, "checks")]
    return any(_is_text(row.get("command")) and _paid_programs(row["command"], row, up.get("config"), {**up, "task": task}) for row in rows)


def _postponed_finding(item, up):
    """A deferral that names a finding, or whose source lies below `Reviews/` or the backlog folder."""
    source = item.get("source")
    folders = Path(str(source.get("path"))).parts[:-1] if isinstance(source, dict) else ()
    backlog = (up.get("config") or {}).get("backlog_dir") or "Backlog"
    return item.get("kind") == "deferral" and (_has(item, "finding") or bool({"Reviews", Path(str(backlog)).name} & set(folders)))


def _plain_text(text, up):
    """A text with each fact that holds one text or number in place of its citation."""
    def value(match):
        given = (_cited(f"fact:{match[1]}", up, {}) or {}).get("value")
        return str(given) if isinstance(given, str) or is_number(given) else match[0]
    return re.sub(r"(?<!\{)\{fact:([^{}]+)\}(?!\})", value, text)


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


def _gives_verdict(part):
    return part.get("kind") == "status" or (part.get("kind") == "column" and part.get("name") in
                                            ("Verdict", "Result", "Class", "Route", "Disposition"))


def _states_verdict(task, up):
    return any(_gives_verdict(part) for out in _rows(task, "outputs") for part in _rows(out, "holds"))


ALWAYS = "always"
# The condition needs a measurement, a run record, another file or a reading of the text. `_keys` cannot decide it.
UNTESTED = "untested"
# A `_lint_` function of version 2 tests the condition, and its error holds an example.
LINTED = "linted"
ASKED = "asked:absent-fields"

ITEM_KINDS = ("requirement", "deliverable", "decision", "rule", "constraint", "guardrail", "exit criterion",
              "hypothesis", "risk", "question", "flag", "deferral")
FACT_KINDS = ("name", "value", "pattern", "set", "words", "measured", "handoff", "text")
CHANGE_KINDS = ("add", "copy", "rename", "remove", "move", "split", "merge", "shorten", "repair", "change text",
                "change signature", "change setting", "change member list", "design")
RUN_KINDS = ("paid", "live", "run once")
FROM_RE = re.compile(r'requirement: ".+"|convention: \S+ \S.*|assumption', re.DOTALL)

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

_IF_STEP_NAMED = When("another field names the step", _step_named)
_IF_CRITERIA = When("the task has more than one criterion", lambda o, up: len(_rows(up["task"], "criteria")) > 1)
_IF_COUNT = When("`expect` holds a typed number other than 0", _typed_count)
_IF_ONCE = When("the step of the check is paid, live or run once", _once)
_IF_REPEATED = When("the check or its step runs more than once", _repeated)
_IF_WRITTEN = _is("action", "create", "edit")
_IF_FOLDER = _both(When("`path` is a folder", lambda o, up: str(o.get("path", "")).endswith("/")), _IF_WRITTEN)
_IF_NEW_CODE = _both(_is("kind", "add"), When("`home` holds a code file", lambda o, up: any(
    _is_code(out) for out in _home_outputs(o, up["task"], up))))
_IF_NO_RULE = When("the item is no `rule` whose `check` has a command", lambda o, up: not (
    o.get("kind") == "rule" and isinstance(o.get("check"), dict) and _has(o["check"], "command")))
_IF_FINDING = When("the item postpones a finding", _postponed_finding)
_IF_OPEN = _is("kind", "hypothesis", "question", "risk")
_IF_APPROVED = _is("kind", *RUN_KINDS, "outside write")
_IF_CAPPED = _both(_given("cost_expected"), When("`cost_expected` is not none", lambda o, up: not _costs_none(o)))
_IF_UNDONE = _is("kind", "hook", "settings", "delete")
_IF_NO_CLAIM = When("no claim in `expect` gives a command", lambda o, up: _claimed_command(o, up) is None)
_IF_READ_AT = _both(_absent("command"), _absent("unverified"))
_IF_SOURCE_ONLY = _both(_absent("command"), _given("source"))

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
# that differs from the computed one, by its key.
COMPUTED = {"check": ("kind", "because"), "take": ("cause", "because"), "change": ("because",), "part": ("because",),
            "item": ("because",), "dependency": ("because",), "case": ("because",)}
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


# ---------------------------------------------------------------- spec lint

def _keys(obj, kind, where, errors, version=1, up=None):
    """Test one object against the schema of its version; True when each key that is always owed can be read.

    Version 2 also tests the form of each value and visits each object below this one. `up` maps the kinds
    of the objects around this one, and "config", to their values, for the conditions of `SCHEMA_2`.
    """
    if not isinstance(obj, dict):
        errors.append(f"{where}: expected an object, got {json.dumps(obj, ensure_ascii=False)}")
        return False
    if version == 2:
        return _keys_2(obj, kind, where, errors, {**(up or {}), kind: obj})
    required, optional = SCHEMA[version][kind]
    for k in sorted(required - obj.keys()):
        errors.append(f"{where}: missing required key '{k}'")
    for k in sorted(obj.keys() - required - optional):
        errors.append(f"{where}: unknown key '{k}' (the spec is metadata only and declares no headings)")
    return not (required - obj.keys())


def _keys_2(obj, kind, where, errors, up):
    schema, usable = SCHEMA[2][kind], True
    for k in obj:
        if k in DROPPED.get(kind, ()):
            errors.append(f"{where}: key '{k}' belongs to version 1; version 2 takes {DROPPED[kind][k]}")
        elif k not in schema and k not in COMPUTED.get(kind, ()):
            errors.append(f"{where}: unknown key '{k}' (the keys are {', '.join(schema)})")
    for k, (form, *clauses) in schema.items():
        # Another rule tests a key without a form, so a list of sprints, sessions or tasks may stand empty here.
        if k not in obj or (form is not None and not _has(obj, k)):
            why = next((c for c in clauses if c == ALWAYS or (isinstance(c, When) and c.test(obj, up))), None)
            if why:
                errors.append(f"{where}: missing required key '{k}'"
                              + ("" if why == ALWAYS else f" (owed when {why.text})"))
                usable = usable and why != ALWAYS
            continue
        if form is not None and not _form(obj[k], k, form, where, errors, up) and ALWAYS in clauses:
            usable = False
    return usable


def _form(value, key, form, where, errors, up):
    """Test one value of version 2 against its form, and visit the objects it holds."""
    below = re.search(r"[\[{](.+)[\]}]", form) if isinstance(form, str) else None
    if isinstance(form, tuple):
        what, ok = f"one of {', '.join(form)}", value in form
    elif below is None:
        what, ok = FORMS[form][0], FORMS[form][1](value)
    elif form.startswith("["):
        what, ok = "a list of objects", isinstance(value, list)
    else:
        what = "an object" if form.startswith("{") else "a non-empty string or an object"
        ok = isinstance(value, dict) or (form.startswith("text") and _is_text(value))
    if not ok:
        errors.append(f"{where}: '{key}' must be {what}, got {json.dumps(value, ensure_ascii=False)}")
    elif isinstance(value, dict):
        _keys(value, below[1], f"{where}.{key}", errors, 2, up)
    elif below and isinstance(value, list):
        for k, row in enumerate(value):
            _keys(row, below[1], f"{where}.{key}[{k}]", errors, 2, up)
    return ok


def _name(obj, key, where, errors):
    if not NAME_RE.match(str(obj.get(key, ""))):
        errors.append(f"{where}: '{key}' must be PascalCase letters and digits, got {json.dumps(obj.get(key))}")


def _list_of(obj, key, where, errors, what, item_ok=None, nonempty=False):
    """Check that obj[key] (default []) is a list whose items pass item_ok; quote the value when not."""
    value = obj.get(key, [])
    if (not isinstance(value, list) or (nonempty and not value)
            or (item_ok is not None and not all(item_ok(v) for v in value))):
        errors.append(f"{where}: '{key}' must be {what}, got {json.dumps(value, ensure_ascii=False)}")
        return False
    return True


def _number(obj, label, where, errors, taken, rows=None, on_disk=()):
    """An integer `number`, unique among its siblings (a duplicate gives two files one path).

    `rows` is the list that holds the object, and only version 2 passes it. The numbers of that list have no
    gap. They start at 1, or at a number whose lower numbers all stand in `on_disk`.
    """
    n = obj["number"]
    if not is_int(n):
        errors.append(f"{where}: 'number' must be an integer, got {json.dumps(n, ensure_ascii=False)}")
        return
    if n in taken:
        errors.append(f"{where}: duplicate {label} number {n}; each {label} needs its own number, "
                      "or two rendered files share one path")
    elif rows is not None:
        place = _place(obj, rows)
        before = rows[place - 2].get("number") if place > 1 and isinstance(rows[place - 2], dict) else None
        owed = before + 1 if is_int(before) else n
        if place == 1:
            owed = next(k for k in range(1, len(on_disk) + 2) if k == n or k not in on_disk)
        if n != owed:
            errors.append(f"{where}: 'number' is {n} and must be {owed}; the {label} numbers count from 1 without a "
                          "gap, or go on after the numbers in the plan folder")
    taken.add(n)


def _pairs(spec, numbers, errors):
    if not _list_of(spec, "parallel_pairs", "plan", errors, "a list of [sprint number, sprint number] pairs"):
        return
    for pair in spec.get("parallel_pairs", []):
        # Element types first: set() over an unhashable element would raise, not report.
        ok = (isinstance(pair, list) and len(pair) == 2 and all(is_int(n) for n in pair)
              and pair[0] != pair[1] and set(pair) <= numbers)
        if not ok:
            errors.append(f"plan.parallel_pairs: {json.dumps(pair, ensure_ascii=False)} is not a pair of "
                          "two different declared sprint numbers")


def _optional(obj, kinds, opt, where, errors):
    if not _list_of(obj, "optional_sections", where, errors, "a list of section names",
                    item_ok=lambda v: isinstance(v, str)):
        return
    allowed = set().union(*(opt[k] for k in kinds))
    for name in obj.get("optional_sections", []):
        if name not in allowed:
            errors.append(f"{where}: optional_sections entry {json.dumps(name)} is not an OPTIONAL "
                          f"section of {' or '.join(TEMPLATE_FILES[k] for k in kinds)}")


def _version(obj, default, where, errors):
    """The schema version an object names, `default` when it names none, or None after an error."""
    version = obj.get("spec_version", default) if isinstance(obj, dict) else default
    if is_int(version) and version in SCHEMA:
        return version
    errors.append(f"{where}: 'spec_version' must be one of {', '.join(map(str, SCHEMA))}, the versions this "
                  f"plugin knows, got {json.dumps(version, ensure_ascii=False)}")
    return None


def _found_config(root):
    """The config of a project root, or None. The search never leaves the root."""
    import config_loader
    return load_render_config(config_loader.find_config_upward(Path(root), stop_at=Path(root)))


def lint_spec(spec, templates_dir=DEFAULT_TEMPLATES, project_root=None, config=None, notes=None, design_parts=False, *, shared=None):
    """Return a list of error strings; an empty list means the spec obeys the schema of its version.

    `config` is the loaded project config. Without it a version 2 spec reads the config below `project_root`.
    With neither one, the rules that need the config do not run. Without `project_root` no version 2 rule
    looks for a file on disk. `notes` is a list that receives each line that is no error. With `design_parts` a
    design part that no item and no change names is an error. Set it when the spec holds the changes of all tasks.
    `shared` is the dict that a build also gives to `resolve`, `edges` and `to_core` of `plan_fields.py`, so one index serves them all.

    The lint changes two things in the spec. Each version 2 gate without the outcome `no answer` receives it, and each entry of
    `depends_on` that `edges` of `plan_fields.py` finds itself goes, with a line in `notes`.
    """
    errors, site = [], None
    version = _version(spec, 1, "plan", errors)
    if version is None:
        return errors
    if version == 1 and notes is not None:
        notes.append("the spec is read as version 1, so no rule of version 2 runs on its plan")
    late = version == 1 and any(se.get("spec_version") == 2 for sp in (_rows(spec, "sprints") if isinstance(spec, dict) else [])
                                for se in _rows(sp, "sessions"))
    if version == 2 or late:
        if config is None and project_root:
            config = _found_config(project_root)
        _lint_repos(config, errors)
        site = Site(Path(project_root) if project_root else None, _plan_folder(spec, config), [])
    up = {"config": config, "notes": notes, "design_parts": design_parts, "texts": {}, "search": shared}
    root = Path(project_root) if project_root else Path.cwd()
    opt = optional_headings(templates_dir)
    # The merged spec of an old plan holds the facts and items of its new sessions.
    added = {key: spec[key] for key in ("facts", "items") if key in spec} if late else {}
    if not _keys({key: value for key, value in spec.items() if key not in added} if added else spec, "plan", "plan", errors, version, up):
        return errors
    up.update(plan=spec, site=site)
    for key, value in added.items():
        _form(value, key, SCHEMA_2["plan"][key][0], "plan", errors, up)
        errors.extend(f"{at}: 'id' is {row['id']}, and a plan of version 1 holds only the {key} of its sessions of version 2, such as "
                      f"S01-02.{row['id']}. Type this one in the fields file of its session"
                      for at, row in _located(spec, key, "plan") if _is_text(row.get("id")) and not re.match(r"S\d{2,}-\d{2,}\.", row["id"]))
    if not ABBREV_RE.match(str(spec["abbrev"])):
        errors.append(f"plan: 'abbrev' must be 2-6 of A-Z and 0-9, letter first, got {json.dumps(spec['abbrev'])}")
    elif version == 2 and (other := _other_plan(spec, config)):
        errors.append(f"plan: the plan {other} already holds the abbreviation {spec['abbrev']}; take another one")
    if not DATE_RE.match(str(spec["created"])):
        errors.append(f"plan: 'created' must be YYYY-MM-DD, got {json.dumps(spec['created'])}")
    req = spec.get("requirements", DEFAULTS["requirements"])
    if not (isinstance(req, str) and req.strip() and len(req.splitlines()) == 1):
        errors.append("plan: 'requirements' must be one line of text, the path of the requirements copy "
                      f"or \"none\", got {json.dumps(req, ensure_ascii=False)}")
    _optional(spec, ("master",), opt, "plan", errors)
    for key in ("dependencies", "decisions") if version == 1 else ():
        if _list_of(spec, key, "plan", errors, "a list of rows"):
            for k, row in enumerate(spec.get(key, [])):
                _keys(row, key, f"plan.{key}[{k}]", errors)
    if not _list_of(spec, "sprints", "plan", errors, "a list of sprints"):
        return errors
    if version == 2:
        _lint_facts(spec, errors, site)
        _lint_design(spec, errors, site, design_parts, config)
        _lint_items(spec, errors, site, notes)
        _lint_dependencies(spec, errors, up, notes)
        _lint_commands(spec, "plan", "plan", errors, _citations(spec), up)
    elif added:
        _lint_facts(spec, errors, site)
        _lint_items(spec, errors, site, notes)
        _lint_commands(added, "plan", "plan", errors, _citations(spec), up)
    _lint_empty(spec, errors, version)
    numbers = {s["number"] for s in spec["sprints"] if isinstance(s, dict) and is_int(s.get("number"))}
    _pairs(spec, numbers, errors)
    sprint_numbers, sprint_folders = set(), _on_disk(site and site.folder, SPRINT_FOLDER_RE, _folder_names("Sprint", spec["sprints"], config))
    for si, sp in enumerate(spec["sprints"]):
        sw = f"sprint[{si}]"
        if not _keys(sp, "sprint", sw, errors, version, up):
            continue
        _number(sp, "sprint", sw, errors, sprint_numbers, spec["sprints"] if version == 2 else None, sprint_folders)
        _name(sp, "name", sw, errors)
        _optional(sp, ("sprint",), opt, sw, errors)
        if not _list_of(sp, "sessions", sw, errors, "a list of sessions"):
            continue
        session_numbers = set()
        session_folders = _on_disk(sprint_folders.get(sp["number"]) if is_int(sp["number"]) else None, SESSION_FOLDER_RE, _folder_names("Session", sp["sessions"], config))
        for ei, se in enumerate(sp["sessions"]):
            ew = f"{sw}.session[{ei}]"
            own = _version(se, version, ew, errors)
            around = {**up, "sprint": sp}
            if own is None or not _keys(se, "session", ew, errors, own, around):
                continue
            _number(se, "session", ew, errors, session_numbers, sp["sessions"] if version == 2 else None, session_folders)
            _name(se, "name", ew, errors)
            _optional(se, ("orchestration", "recovery"), opt, ew, errors)
            if own == 1 and se["mode"] not in MODES:
                errors.append(f"{ew}: 'mode' must be DIRECT or DELEGATED, got {json.dumps(se['mode'])}")
            if _list_of(se, "tasks", ew, errors, "a list of tasks"):
                folder = session_folders.get(se["number"]) if is_int(se["number"]) else None
                around.update(session=se, folder=folder)
                _lint_tasks(se["tasks"], ew, opt, root, errors, own, around)
                if own == 2:
                    _lint_gates(se, ew, errors, around)
    if site:
        _lint_answers(spec, errors, site, config)
    return errors


def _lint_tasks(tasks, ew, opt, root, errors, version, up):
    from plan_lint_rules import drop_order, explained_order
    seen, task_numbers = set(), set()
    explained = explained_order(tasks, ew, up) if version == 2 else []
    task_files, statuses = _on_disk(up["folder"], NUMBERED_TASK_RE), _recovery_statuses(up["folder"])
    for ti, t in enumerate(tasks):
        tw = f"{ew}.task[{ti}]"
        ok = _keys(t, "task", tw, errors, version, up)
        site = up["site"]
        if version == 2 and isinstance(t, dict):
            status = statuses.get(t.get("number") if is_int(t.get("number")) else None, "PENDING")
            around = {**up, "pending": status == "PENDING", "before": site._replace(acts=list(site.acts))}
            _lint_held(t, tw, errors, up, status)
        elif site and isinstance(t, dict) and _is_texts(t.get("outputs")):
            for path in t["outputs"]:
                if name := role_spellings(plain_path(_clean_file_cell(path)), root)[-1]:
                    site.acts.append(Act("name", _file_key(name, up), _numbered_id(up, t)))
        if isinstance(t, dict) and is_int(t.get("number")) and not ok:
            seen.add(t["number"])
        if not ok:
            continue
        _number(t, "task", tw, errors, task_numbers, tasks if version == 2 else None, task_files)
        _name(t, "name", tw, errors)
        if str(t["title"]).lstrip().startswith(f"{t['name']}:"):
            errors.append(
                f"{tw}: 'title' repeats the task name {json.dumps(t['name'] + ':')}; "
                f"the task tables render '{{name}}: {{title}}', so drop the prefix from the title, "
                f"got {json.dumps(t['title'], ensure_ascii=False)}"
            )
        elif version == 2 and _repeats_name(t["title"], t["name"]):
            errors.append(f"{tw}: 'title' repeats the task name {json.dumps(t['name'])} and must say what the task "
                          f"does, got {json.dumps(t['title'], ensure_ascii=False)}")
        _optional(t, ("task",), opt, tw, errors)
        runs_in = t.get("runs_in")
        if runs_in is not None and not (isinstance(runs_in, str) and RUNS_IN_RE.match(runs_in)):
            errors.append(
                f"{tw}: 'runs_in' must read \"main session, because step {{n}} {{cause}}\" with a cause of "
                f"{', '.join(RUNS_IN_CAUSES)}, got {json.dumps(runs_in, ensure_ascii=False)}"
            )
        for key, sample in (("blind_to", "01, census:{name}"), ("token_budget", "~40K (exception: none)")):
            value = t.get(key) if version == 1 or key == "blind_to" else None
            if value is not None and not (isinstance(value, str) and value.strip() and value.splitlines() == [value]):
                errors.append(
                    f"{tw}: '{key}' must be a one-line string such as \"{sample}\", "
                    f"got {json.dumps(value, ensure_ascii=False)}"
                )
        if version != 1:  # `_keys` tested the other fields of version 2
            _lint_outputs(t, tw, errors, around)
            _lint_steps(t, tw, errors, up)
            _lint_effects(t, tw, errors, up)
            _lint_criteria(t, tw, errors, around)
            _lint_changes(t, tw, errors, {**around, "task": t})
            _lint_claims(t, tw, errors, up)
            _lint_verdicts(t, tw, errors, up)
            _lint_commands(t, "task", tw, errors, _citations(up["plan"], t), {**up, "task": t})
            continue
        if t["agent"] not in AGENTS:
            errors.append(f"{tw}: 'agent' must be Opus, Sonnet or Haiku, got {json.dumps(t['agent'])}")
        if not is_number(t["estimate_k"]):
            errors.append(f"{tw}: 'estimate_k' must be a number, got {json.dumps(t['estimate_k'])}")
        _list_of(t, "outputs", tw, errors, "a non-empty list of non-empty path strings",
                 item_ok=lambda v: isinstance(v, str) and bool(v.strip()), nonempty=True)
        if _list_of(t, "depends_on", tw, errors, "a list of task numbers (integers) and literal strings",
                    item_ok=lambda v: is_int(v) or isinstance(v, str)):
            for d in int_deps(t):
                if d not in seen:
                    errors.append(f"{tw}: depends_on {d} is not an earlier task of this session")
        if is_int(t["number"]):
            seen.add(t["number"])
        if _list_of(t, "required_context", tw, errors, "a list of Required Context rows"):
            found = len(errors)
            for ri, row in enumerate(t["required_context"]):
                _lint_rc_row(row, f"{tw}.required_context[{ri}]", root, errors)
            if len(errors) == found:
                _lint_cross_sprint_refs(t, tw, errors)
    if explained:
        drop_order(explained, up["notes"])


def _lint_changes(task, where, errors, up):
    """The changes of one version 2 task: where each one is made, which examples prove it and who calls what is new."""
    from plan_change_rules import CHANGE_RULES
    for _name, rule in CHANGE_RULES:
        rule(task, where, errors, up)


# What the rules of version 2 know of the files: the project root, or None; the folder that the build writes the plan
# into, or None; and `acts`, each action of the tasks read so far on a path, in the order of the tasks. `_state` reads
# the last action on a path from it. `up["before"]` is the site before the task that a rule tests, and `up["pending"]`
# says that this task has not started, so the disk may answer for it.
Site = namedtuple("Site", "root folder acts")
# One action: its kind; the `_file_key` of the path; the id of the task; the output of version 2 behind it, or None; for
# the new path of a move the old path and the number of actions before the task; and whether the task is COMPLETE, so
# that the disk shows its work. The kinds are `create`, `bring` (the new path of a move, or a part of a split), `split`
# (the file that is split), `write` (an edit), `name` (an output of version 1, which says not what the task does with the
# file) and `remove` (a delete, or the old path of a move).
Act = namedtuple("Act", "kind key task out source done", defaults=(None, None, False))
SPRINT_FOLDER_RE = re.compile(r"Sprint-(\d+)-")
SESSION_FOLDER_RE = re.compile(r"Session-(\d+)-")
NUMBERED_TASK_RE = re.compile(r".+-S\d+-\d+-(\d+)-.+\.md$")
TASK_ID_RE = re.compile(r"[A-Z][A-Z0-9]+(?:-META)?-S(\d+)-(\d+)-(\d+)\b")


def _plan_folder(spec, config):
    """The folder below the plans folder that the build writes this spec into, or None without a config."""
    plans = (config or {}).get("_plans_dir")
    if not plans or not isinstance(spec, dict) or not _is_text(spec.get("plan_name")):
        return None
    folder = Path(plans) / spec["plan_name"]
    if spec.get("meta"):
        return folder / f"{META_DIR_PREFIX}{spec.get('abbrev')}"
    half = folder / f"{EXEC_DIR_PREFIX}{spec.get('abbrev')}"
    return half if half.is_dir() else folder


def _other_plan(spec, config):
    """The name of a plan other than this one that holds its abbreviation, or None.

    The plans index and the plan folders both count. A row or a folder belongs to this plan when a folder of
    its path has the plan's name, so its two halves and its registered stub are its own.
    """
    plans, abbrev = (config or {}).get("_plans_dir"), spec["abbrev"]
    if not plans:
        return None
    import plan_preflight
    plans, paths = Path(plans), []
    try:
        if abbrev in plan_preflight.index_abbreviations(config, plan_preflight.index_shapes(config).get("plans", "absent")):
            table = parse_index_table(Path(config["_plans_index"]).read_text(encoding="utf-8-sig"))
            paths = [Path(row.path) for row in table.rows if row.abbrev == abbrev]
    except plan_preflight.Unavailable:
        pass  # no generated index, so the folders decide alone
    if abbrev in plan_preflight.folder_abbreviations(plans):
        for path in sorted([*plans.rglob("*Master-Plan.md"), *plans.rglob(f"{META_DIR_PREFIX}*")]):
            folder = path if path.is_dir() else path.parent
            pattern = plan_preflight.META_FOLDER_RE if path.is_dir() else plan_preflight.MASTER_PLAN_RE
            held, folder = pattern.match(path.name), folder.relative_to(plans)
            if held and held[1] == abbrev and PLAN_BUILD_DIRNAME not in folder.parts:
                paths.append(folder)
    for path in paths:
        if spec["plan_name"] not in path.parts:
            names = [part for part in path.parts if not part.startswith((META_DIR_PREFIX, EXEC_DIR_PREFIX))]
            return (names or path.parts or (str(plans),))[-1]
    return None


def _on_disk(folder, pattern, wanted=()):
    """{number: path} of the entries of a folder whose name matches; no folder gives none.

    A renamed sprint leaves its old folder behind. Of two entries with one number the one whose name is in `wanted` counts, else the last one.
    """
    if not folder or not folder.is_dir():
        return {}
    return {int(m[1]): path for path in sorted(folder.iterdir(), key=lambda path: (path.name in wanted, path)) if (m := pattern.match(path.name))}


def _folder_name(word, obj, config):
    """The folder that a build gives a sprint or a session, with the name as the caps of the config cut it."""
    from config_loader import get_plan_names_config
    head = f"{word}-{obj['number']:02d}-"
    return head + fit_name(str(obj.get("name")), max(get_plan_names_config(config or {})["folder_max"] - len(head), 1))


def _folder_names(word, objects, config):
    return {_folder_name(word, obj, config) for obj in objects if isinstance(obj, dict) and is_int(obj.get("number"))} if isinstance(objects, list) else set()


def _recovery_statuses(folder):
    """{task number: status word} from the Recovery file of a session folder; no file gives none."""
    from dispatch_preflight import step_statuses
    path = next(iter(sorted(folder.glob("*-Recovery.md"))), None) if folder else None
    if not path:
        return {}
    rows = step_statuses(path.read_text(encoding="utf-8", errors="replace"))
    return {number: normalize_status(cell.upper()) for (number, letter), cell in rows.items() if not letter}


def _numbered_id(up, task):
    numbers = [obj.get("number") for obj in (up["sprint"], up["session"], task)]
    a, b, c = (f"{n:02d}" if is_int(n) else str(n) for n in numbers)
    return f"{up['plan'].get('abbrev')}{'-META' if up['plan'].get('meta') else ''}-S{a}-{b}-{c}"


def _file_key(path, up):
    """One spelling for each file: relative to the project root, with a session's own `Outputs/` below its folder."""
    root, plan, text = up["site"].root, up["site"].folder, path.replace("\\", "/")
    if is_outputs_path(posixpath.normpath(text)):
        # The folder that the build writes into. After a rename the disk still holds the old one.
        named = "/".join(_folder_name(word, obj, up.get("config")) if is_int(obj.get("number")) else word
                         for word, obj in (("Sprint", up["sprint"]), ("Session", up["session"])))
        text = f"{((plan or Path()) / named).as_posix()}/{text}"
    if re.match(r"~(?:/|$)", text):  # the home folder of another user stays as typed, because nobody can look it up
        text = os.path.expanduser("~").replace("\\", "/") + text[1:]
    if root and Path(text).is_absolute() and Path(text).is_relative_to(os.path.abspath(root)):
        text = Path(text).relative_to(os.path.abspath(root)).as_posix()
    return posixpath.normpath(text)


def _below(key, folder):
    """The rest of a path behind a folder above it, with its slash; "" for the folder itself, and None elsewhere."""
    return key[len(folder):] if f"{key}/".startswith(f"{folder}/") else None


def _state(site, key, disk, end=None):
    """(word, action) for a path after the first `end` actions, or after all of them.

    The words: `there`; `removed` by a task; `absent`, when neither the disk nor a task holds it; and `open`, when
    nobody can tell. With `there` the action is the first one that made the file since its last removal, else the first
    one that wrote it, else None. `disk` says that the disk shows the tree before the plan.

    An action on the path itself decides, and so does the removal of a folder above it. Any other action on a folder
    above, and an output of version 1, say only that the file may be there. A folder that moved brings the files that it
    held. A file that a task wrote below the path shows that this folder is there.
    """
    made = wrote = None
    there = maybe = False
    for act in reversed(site.acts[:end]):
        rest = _below(key, act.key)
        if rest is None:
            there = there or (act.kind != "remove" and _below(act.key, key) is not None)
        elif act.kind == "remove":
            return ("there" if there else "open" if maybe else "removed"), made or wrote
        elif act.kind == "name":
            maybe = True
        elif not rest:
            there = True
            made, wrote = (act, wrote) if act.kind in ("create", "bring") else (made, act)
        elif act.source and _state(site, act.source[0] + rest, disk, act.source[1])[0] == "there":
            there, made = True, act
        else:
            maybe = True
    if not there and disk and site.root and "{" not in key and not re.match(r"~[^/]*/", key):
        there = (site.root / key).exists()
        maybe = maybe or there
    else:
        maybe = True
    return ("there" if there else "open" if maybe else "absent"), made or wrote


def _replaced(site, key):
    """True when the disk of today does not show the size of a file, because a task removed, made or split it since."""
    return any(not act.done and ((rest == "" and act.kind not in ("write", "name")) or (rest and (act.kind == "remove" or act.source)))
               for act in site.acts if (rest := _below(key, act.key)) is not None)


def _lost(path, site, up):
    """What keeps a file from being there, in words that take the file as object, or None. Without a project root only
    the tasks can tell."""
    return {"absent": "neither the disk nor an earlier task holds", "removed": "an earlier task removed"}.get(
        _state(site, _file_key(path, up), True)[0])


def _path_fault(path, root):
    """Why a value is not one path, or None."""
    if re.search(r"[*?]|\{[^{}]*,[^{}]*\}", path):
        return "this is a glob"
    parts = re.split(r"\s*[,;\n]\s*|\s+(?:and|or|&|\+)\s+", path)
    if len(parts) > 1 and all(re.search(r"[/\\]", p) or Path(p).suffix for p in parts) and not (root / path).exists():
        return "this is more than one path"
    reason = prose_reason(path, root)
    return f"this is prose ({reason})" if reason else None


def _lint_outputs(task, where, errors, up):
    """Each write target of one version 2 task, its size and its parts, and `untouched`, `takes` and `over_limit`."""
    root = up["site"].root or Path.cwd()

    def one_path(row, key, at):
        for value in row[key] if isinstance(row.get(key), list) else [row.get(key)]:
            fault = _path_fault(value, root) if _is_text(value) else None
            if fault:
                errors.append(f"{at}: '{key}' must be one path, and {fault}: {json.dumps(value, ensure_ascii=False)}")

    for at, out in _located(task, "outputs", where):
        for key in ("path", "moved_from", "split"):
            one_path(out, key, at)
        if _has(out, "endings") and _is_text(out.get("path")):
            if path_kind(out["path"]) != "folder":
                errors.append(f"{at}: 'endings' belongs to a folder, and {out['path']} does not end in /")
            elif _is_texts(out["endings"]) and not all(e == "none" or re.fullmatch(r"\.[^/\\\s*?]+", e) for e in out["endings"]):
                errors.append(f"{at}: 'endings' must hold endings such as .md, or none, got {json.dumps(out['endings'])}")
        if _has(out, "line_ends") and out.get("action") not in ("edit", "move"):
            errors.append(f"{at}: 'line_ends' belongs to the action edit or move, got {json.dumps(out.get('action'))}")
    for at, row in _located(task, "untouched", where):
        one_path(row, "path", at)
    steps = len(task["steps"]) if isinstance(task.get("steps"), list) else 0
    for at, row in _located(task, "takes", where):
        if row.get("kind") == "scratch":
            one_path(row, "name", at)
        if _has(row, "freed_in"):
            named = re.match(r"\s*(?:step\s+)?(\d+)\b(?!\.)", str(row["freed_in"]))
            if not named or not 1 <= int(named[1]) <= steps:
                errors.append(f"{at}: 'freed_in' must name a step of the task, 1 to {steps}, got "
                              f"{json.dumps(row['freed_in'], ensure_ascii=False)}")
    files = [r.get("path") for r in _rows(task, "outputs") + [r for s in _rows(task, "steps") for r in _rows(s, "reads")]]
    checks = [check for c in _rows(task, "criteria") for check in _rows(c, "checks")]
    files += [r for check in checks for r in _spec_strings(check.get("reads"))]
    files += [claim["source"].get("path") for claim in _rows(task, "claims") if isinstance(claim.get("source"), dict)]
    sources = [*checks, *(r for s in _rows(task, "steps") for r in _rows(s, "runs")), *(r for name in ("criteria", "verdicts", "changes") for r in _rows(task, name))]
    sources = [row[key].replace("\\", "/") for row in sources for key in ("expect_from", "items_from", "keeps_from", "recompute") if _is_text(row.get(key))]
    for at, row in _located(task, "over_limit", where):
        what, choice = row.get("what"), row.get("choice")
        if _is_text(what) and what != "task" and not any(_same_file(f, what, up) for f in files if _is_text(f)) \
                and not any(what.replace("\\", "/").strip() in text for text in sources):
            errors.append(f"{at}: 'what' must be `task` or a file that the task writes or reads, got "
                          f"{json.dumps(what, ensure_ascii=False)}")
        if _is_text(choice) and not re.fullmatch(r"1M|paged read|split|[A-Za-z]+-\d+", choice):
            errors.append(f"{at}: 'choice' must be 1M, paged read, split or a backlog id, got "
                          f"{json.dumps(choice, ensure_ascii=False)}")
    _lint_sizes(task, where, errors, up)
    _lint_limits(task, where, errors, up)
    _lint_parts(task, where, errors, up)


def _quoted(value):
    return json.dumps(value, ensure_ascii=False)


def _same_file(one, other, up):
    """Two spellings of one file. A field may name a file by the end of its path, unless a file has this short name itself."""
    a, b = (posixpath.normpath(p.replace("\\", "/")) for p in (one, other))
    if a == b or _file_key(one, up) == _file_key(other, up):
        return True
    short, long = sorted((a, b), key=len)
    if not f"/{long}".endswith(f"/{short}"):
        return False
    if is_outputs_path(short):  # the folder of its session stands in front
        return True
    site, key = up["site"], _file_key(short, up)
    return not (any(act.key == key for act in site.acts) or (site.root and "{" not in key and (site.root / key).exists())
                or any(_is_text(out.get("path")) and _file_key(out["path"], up) == key for out in _rows(up.get("task") or {}, "outputs")))


def _fact_ids(plan, task, *kinds):
    """The ids of the facts of these kinds, or of each kind. A version 1 plan holds only the facts of its new sessions, and
    without any of them each id counts that the task cites."""
    if plan.get("spec_version") != 2 and "facts" not in plan:
        return {name for text in _spec_strings(task or {}, skip=None) for name in re.findall(r"\{fact:([^{}]+)\}", text)}
    return {fact["id"] for fact in _rows(plan, "facts") if _is_text(fact.get("id")) and (not kinds or fact.get("kind") in kinds)}


def _citations(plan, task=None):
    """The text between the braces of each citation that a field may hold: `fact:<id>`, `claim:<id>`, `plugin_root`."""
    facts = _fact_ids(plan, task)
    claims = [claim["id"] if _is_text(claim.get("id")) else f"K{k}" for k, claim in enumerate(_rows(task or {}, "claims"), 1)]
    return {"plugin_root", "fact:own_ids", *(f"fact:{i}" for i in facts), *(f"claim:{i}" for i in claims)}


def _lint_sizes(task, where, errors, up):
    """The forms of `adds_bytes`, `cap` and `size_from`. `_keys` tested when each one is owed."""
    site, known = up["site"], _citations(up["plan"], task)

    def unmeasured(path):
        """Why nobody can measure a named file, or None."""
        fault = _path_fault(path, site.root or Path.cwd())
        reason = _lost(path, up["before"], up) if not fault and up["pending"] else None
        own = site.acts[len(up["before"].acts):] if reason else ()
        if any(act.kind != "remove" and (_below(key, act.key), _below(act.key, key)) != (None, None)
               for key in [_file_key(path, up)] for act in own):
            return None  # the task itself may write the file
        return f"{reason} it" if reason else fault

    for at, out in _located(task, "outputs", where):
        adds, cap, source = out.get("adds_bytes"), out.get("cap"), out.get("size_from")
        share = re.fullmatch(r"-?\d+(?:\.\d+)? x (\S.*)", adds) if _is_text(adds) else None
        lines = re.fullmatch(r"-?\d+ lines?(?: like (\S.*))?", adds) if _is_text(adds) else None
        if _has(out, "adds_bytes"):
            named = share[1] if share and share[1] != "reads" else lines[1] if lines else None
            fault = unmeasured(named) if named else None
            if fault or not (share or lines or is_int(adds)):
                errors.append(f"{at}: 'adds_bytes' must be `<n> lines`, `<factor> x <path>`, `<factor> x reads` or a whole "
                              f"number of bytes{f', and of {named} {fault}' if fault else ''}, got {_quoted(adds)}")
            elif not share:
                for kind in ("split", "merge"):
                    if any(c.get("kind") == kind and any(o is out for o in _home_outputs(c, task, up)) for c in _rows(task, "changes")):
                        errors.append(f"{at}: 'adds_bytes' must be a share, such as 0.5 x <path>, because a change of the kind "
                                      f"{kind} follows the size of its input, got {_quoted(adds)}")
        if _is_text(cap):
            form = re.fullmatch(r"(?:\d+|\{[^{}]+\})(?:\s+(\S.*))?", cap.strip())
            if not form:
                errors.append(f"{at}: 'cap' must be a number with its unit, such as 40000 bytes, got {_quoted(cap)}")
            elif not form[1]:
                errors.append(f"{at}: 'cap' has no unit; type bytes or lines behind the number, got {_quoted(cap)}")
            elif form[1] not in ("bytes", "lines"):
                errors.append(f"{at}: the unit of 'cap' must be bytes or lines, got {_quoted(cap)}")
        if _is_text(source):
            cited = re.findall(r"\{([^{}]+)\}", source)
            words = [w.rstrip(":.") for w in WORD_BREAK_RE.split(re.sub(r"\{[^{}]+\}", "{}", source))]
            files = [w for w in words if re.search(r"\w/|/\w|\.[A-Za-z]\w*$", w) and "{" not in w]
            unknown = next((c for c in cited if c not in known), None)
            faults = [] if cited else [(file, unmeasured(file)) for file in files]
            if unknown:
                errors.append(f"{at}: 'size_from' names {{{unknown}}}, which no fact or claim holds")
            elif faults and all(fault for _file, fault in faults):
                # A word such as bytes/row looks like a path too, so a name with an ending goes first.
                file, fault = next((row for row in faults if Path(row[0]).suffix), faults[0])
                errors.append(f"{at}: 'size_from' names {file}, which nobody can measure ({fault})")
            elif not cited and not files:
                errors.append(f"{at}: 'size_from' must name a measured file, a fact or a claim, got {_quoted(source)}")


def _share_of(out):
    """(factor, path) of an `adds_bytes` such as `0.5 x docs/a.md`, else (None, None)."""
    form = re.fullmatch(r"(-?\d{1,9}(?:\.\d+)?) x (\S.*)", out["adds_bytes"].strip()) if _is_text(out.get("adds_bytes")) else None
    return (float(form[1]), form[2]) if form else (None, None)


def _size_on_disk(path, unit):
    data = path.read_bytes()
    return len(data.splitlines()) if unit == "lines" else len(data)


def _size_after(size, unit, out, key, up):
    """The size of a file behind the typed change of an output, or None when the units do not fit. A share of the file
    itself is what stays of it, or with a minus what goes; any other share comes on top."""
    adds = out.get("adds_bytes")
    lines = re.fullmatch(r"(-?\d{1,15}) lines?(?: like \S.*)?", adds.strip()) if _is_text(adds) else None
    if is_int(adds) or lines:
        number = int(lines[1]) if lines else max(min(adds, 10**15), -10**15)
        return max(size + number, 0) if number == 0 or (unit == "lines") == bool(lines) else None
    factor, source = _share_of(out)
    if factor is None:
        return size
    if source != "reads" and _file_key(source, up) == key:
        return max(size * (factor if factor >= 0 else 1 + factor), 0)
    other = up["site"].root / _file_key(source, up)
    return max(size + factor * _size_on_disk(other, unit), 0) if source != "reads" and other.is_file() else None


def _shortens(out, key, up):
    adds, (factor, source) = out.get("adds_bytes"), _share_of(out)
    if factor is not None:
        return factor < 0 or (factor < 1 and source != "reads" and _file_key(source, up) == key)
    return adds < 0 if is_int(adds) else _is_text(adds) and adds.strip().startswith("-")


def _lint_limits(task, where, errors, up):
    """The `over_limit` entry that a large file owes by its size today. A `cap` replaces the limit of its file, and
    a cap that cites its number gives none that the lint can compare.

    The disk shows the size before the work only while the task is pending and no earlier task replaced the file. After
    an earlier task that shortens it, only the size behind the typed changes counts. A cap holds for the file as the
    task leaves it, so there the change of the task itself counts too.
    """
    site = up["site"]
    if not site.root or not up["pending"]:
        return
    written = [out for out in _rows(task, "outputs") if _is_text(out.get("path"))]
    reads = [read for step in _rows(task, "steps") for read in _rows(step, "reads") if _is_text(read.get("path"))]
    whole = [read["path"] for read in reads if not _has(read, "part") and not _has(read, "use")
             and not any(_same_file(read["path"], out["path"], up) for out in written)]
    entries = [row["what"] for row in _rows(task, "over_limit") if _is_text(row.get("what"))]
    caps = {_file_key(o["path"], up): o["cap"].strip() for o in written if _is_text(o.get("cap"))}
    seen = set()

    def after(size, outs):
        for out in outs:
            size = None if size is None else _size_after(size, unit, out, key, up)
        return size

    for path, edited in [(o["path"], True) for o in written if o.get("action") == "edit"] + [(p, False) for p in whole]:
        key = _file_key(path, up)
        if key in seen or path_kind(path) == "media" or _replaced(up["before"], key) or not (site.root / key).is_file():
            continue
        seen.add(key)
        limit = re.fullmatch(r"(\d{1,15})\s+(bytes|lines)", caps.get(key, ""))
        if key in caps and not limit:
            continue
        most, unit = (int(limit[1]), limit[2]) if limit else (READ_TOKEN_WARN, "tokens")
        today = size = _size_on_disk(site.root / key, unit)
        earlier = [act.out for act in up["before"].acts if act.key == key and act.kind == "write" and act.out and not act.done]
        if any(_shortens(out, key, up) for out in earlier):
            size = after(size, earlier)
            if size is None:
                continue
        if limit:
            left = after(size, [out for out in written if out.get("action") == "edit" and _file_key(out["path"], up) == key])
            size = size if left is None else left
        if unit == "tokens":  # a change is typed in bytes, and the ratio of the file prices it
            tokens = estimate_file_tokens(str(site.root / key))[0]
            today, size = tokens, tokens * size / today if today and size != today else tokens
        if size * 100 >= most * 95 and not any(_same_file(path, what, up) for what in entries if what != "task"):
            way = "" if edited else ", or give each read of it a `part` or a `use`"
            then = "" if size == today else f" and about {round(size):,} after the typed changes"
            errors.append(f"{where}.over_limit: {path} holds {today:,} {unit} today{then}, which is 95 percent of its limit of {most:,} "
                          f"or more. Add an entry with `what`, `choice` and `why`{way}")


def _step_of(part):
    """(step number, text behind the colon) of the `from` of a part, or None."""
    form = re.fullmatch(r"step (\d+)(?::\s*(\S.*))?", str(part.get("from")).strip(), re.DOTALL)
    return (int(form[1]), form[2]) if form else None


def _lint_parts(task, where, errors, up):
    """The source of each part in `holds`, and the count of each entry of `rows`."""
    steps, criteria = _rows(task, "steps"), {_criterion_id(c, task): c for c in _rows(task, "criteria")}
    measured = _fact_ids(up["plan"], task, "measured", "handoff")
    for at, out in _located(task, "outputs", where):
        for spot, part in _located(out, "holds", at):
            if not _is_text(part.get("from")):
                continue
            source = _step_of(part)
            if not source or not 1 <= source[0] <= len(steps):
                errors.append(f"{spot}: 'from' must be `step <n>` or `step <n>: <read or command>`, with a step from 1 to "
                              f"{len(steps)}, got {_quoted(part['from'])}")
                continue
            number, named = source
            step = steps[number - 1]
            sources = [r[key] for rows, key in (("reads", "path"), ("runs", "command")) for r in _rows(step, rows) if _is_text(r.get(key))]
            checks = list(_spec_strings(step.get("checks")))
            if not sources and not checks:
                errors.append(f"{spot}: 'from' names step {number}, which reads and runs nothing that supplies the part")
            elif (not named and len(sources) > 1) or (named and not any(s in named or named in s for s in sources + checks)):
                errors.append(f"{spot}: 'from' must name the read or the command of step {number} that supplies the part, such as "
                              f"`step {number}: {(sources + checks)[0]}`, got {_quoted(part['from'])}")
        columns = {str(part.get("name")).strip() for part in _rows(out, "holds") if part.get("kind") == "column"}
        for row in out["rows"] if _is_texts(out.get("rows")) else []:
            form = re.fullmatch(r"(\S.*?):\s*(?:= \{fact:([^{}]+)\}|items of (\S+)|>= 1)", row.strip())
            if not form:
                errors.append(f"{at}: 'rows' must read `<column>: <count>`, with the count `= {{fact:<id>}}`, `items of <criterion>` "
                              f"or `>= 1`, got {_quoted(row)}")
            elif form[1] not in columns:
                errors.append(f"{at}: 'rows' names the column {form[1]}, which `holds` does not have")
            elif form[2] and form[2] not in measured:
                errors.append(f"{at}: 'rows' must cite a measured fact, which has a `command`, got {_quoted(row)}")
            elif form[3] and not any(_has(criteria.get(form[3], {}), key) for key in ("items", "items_from")):
                errors.append(f"{at}: 'rows' must cite a criterion with `items` or `items_from`, got {_quoted(row)}")


def _located(obj, key, where):
    """(where, object) for each object of a list, with its place in the list."""
    rows = obj.get(key)
    return [(f"{where}.{key}[{k}]", row) for k, row in enumerate(rows if isinstance(rows, list) else []) if isinstance(row, dict)]


def _split_paths(out):
    """The parts of a split file. A name without a folder stands beside the file that it replaces."""
    folder = posixpath.dirname(out["path"].replace("\\", "/"))
    return [posixpath.normpath(p.replace("\\", "/") if re.search(r"[/\\]", p) else posixpath.join(folder, p))
            for p in (out["split"] if _is_texts(out.get("split")) else [])]


def _lint_untouched(rows, targets, moves, errors, up):
    """Refuse a path of `untouched` that an output of the same task writes or takes away, itself or with its folder."""
    gone = {at: moves[at][0] if at in moves else key for at, out, key in targets if at in moves or out.get("action") == "delete"}
    for at, row in rows:
        own = _file_key(row["path"], up)
        for spot, out, key in targets:
            named = [key, *([gone[spot]] if spot in gone else []), *(_file_key(p, up) for p in _split_paths(out))]
            if any(_below(k, own) is not None for k in named) or (spot in gone and _below(own, gone[spot]) is not None):
                does = "splits" if out.get("split") else {"create": "creates", "edit": "edits", "delete": "deletes", "move": "moves"}.get(out.get("action"), "names")
                errors.append(f"{at}: 'path' is {row['path']}, which {spot.rsplit('.', 1)[-1]} {does}. Drop one of the two entries, because an "
                              "untouched file stays as it is")
                break


def _lint_held(task, where, errors, up, status):
    """Test the write targets of a version 2 task against the earlier tasks and the disk, then record its actions.

    The disk is the tree before the plan runs only for a task whose `status` is PENDING, so a task that has
    started is not measured against it.
    """
    site, name, pending = up["site"], _numbered_id(up, task), status == "PENDING"

    def usable(value):
        return _is_text(value) and not _path_fault(value, site.root or Path.cwd())

    kept = [(at, row) for at, row in _located(task, "untouched", where) if usable(row.get("path"))]
    for at, row in kept:
        if pending and (reason := _lost(row["path"], site, up)):
            errors.append(f"{at}: 'path' is {row['path']}, which {reason}")
    targets = [(at, out, _file_key(out["path"], up)) for at, out in _located(task, "outputs", where) if usable(out.get("path"))]
    moves = {at: (_file_key(out["moved_from"], up), key) for at, out, key in targets
             if out.get("action") == "move" and usable(out.get("moved_from"))}
    _lint_untouched(kept, targets, moves, errors, up)
    doubled = _lint_doubled(targets, errors, up)

    def nowhere(path):
        """Why the task finds no such file, or None. A move of the same task brings a file to its new place."""
        reason, key = _lost(path, site, up) if pending else None, _file_key(path, up)
        brought = reason and any(_state(site, old + rest, True)[0] in ("there", "open")
                                 for old, new in moves.values() if (rest := _below(key, new)) is not None)
        return None if brought else reason

    for at, out, _key in targets:
        if out.get("action") in ("edit", "delete") and at not in doubled and (reason := nowhere(out["path"])):
            errors.append(f"{at}: '{out['action']}' of {out['path']}, which {reason}")
        if at in moves and at not in doubled and (reason := nowhere(out["moved_from"])):
            errors.append(f"{at}: 'moved_from' is {out['moved_from']}, which {reason}")
    # The outputs of a task have no order, so what it removes leaves before its new files arrive.
    start, done = len(site.acts), status == "COMPLETE"
    for at, out, key in targets:
        if out.get("action") == "delete" or at in moves:
            site.acts.append(Act("remove", moves[at][0] if at in moves else key, name, done=done))
    arrived = []

    def held(path, key):
        """The words behind "which exists" when a file stands where a new one arrives, else None."""
        word, act = _state(site, key, pending)
        if word != "there" or (path_kind(path) == "folder" and not (act and act.kind == "bring")):
            return None
        return f", because {act.task} writes it" if act else ""

    for at, out, key in targets:
        path, action = out["path"], out.get("action")
        if action == "delete":
            continue
        if action == "create" and at not in doubled:
            _word, act = _state(site, key, pending)
            if act and act.kind == "create":
                errors.append(f"{at}: {act.task} already creates {path}, so {name} must take the action 'edit'")
            elif (writer := held(path, key)) is not None:
                errors.append(f"{at}: 'create' of {path}, which exists{writer}; take the action 'edit'")
        # A new name that differs in case only is the same file on some disks.
        if at in moves and pending and at not in doubled and moves[at][0].lower() != key.lower() and (writer := held(path, key)) is not None:
            errors.append(f"{at}: 'move' to {path}, which exists{writer}; the move would replace that file, so give the new file another name, "
                          "or delete the old one in an earlier task")
        parts = {_file_key(p, up): p for p in _split_paths(out)}
        for part, typed in parts.items():
            if pending and part != key and at not in doubled and (writer := held(typed, part)) is not None:
                errors.append(f"{at}: 'split' names {typed}, which exists{writer}; give the part a name that no file has")
        kind = "create" if action == "create" else "bring" if action == "move" else "split" if parts else "write"
        arrived.append(Act(kind, key, name, out, (moves[at][0], start) if at in moves else None, done))
        arrived += [Act("bring", part, name, out, None, done) for part in parts if part != key]
    site.acts.extend(arrived)


def _lint_doubled(targets, errors, up):
    """Refuse a file that two outputs of one task name, and an edit below a folder that the task removes. Return the
    places of the refused entries.

    Two entries may share a path when each has a `section` of its own. A move may leave a path that a new file takes.
    """
    refused = set()

    def section(out):
        return out["section"].strip() if _is_text(out.get("section")) else None

    def spot(at):
        return at.rsplit(".", 1)[-1]

    for k, (at, out, key) in enumerate(targets):
        first = next((a for a, other, same in targets[:k] if same == key and (
            None in (section(out), section(other)) or section(out) == section(other))), None)
        if first:
            refused.add(at)
            errors.append(f"{at}: 'path' is {out['path']}, which {spot(first)} names too. Keep one entry with one action for the "
                          "file, or give each entry a `section` of its own")
    moves = [(at, out, _file_key(out["moved_from"], up)) for at, out, _key in targets
             if out.get("action") == "move" and _is_text(out.get("moved_from"))]
    for k, (at, out, old) in enumerate(moves):
        first = next((a for a, other, key in targets if key == old and other.get("action") in ("edit", "delete")), None)
        first = first or next((a for a, _other, same in moves[:k] if same == old), None)
        if first:
            refused.add(first)
            errors.append(f"{at}: 'moved_from' is {out['moved_from']}, which {spot(first)} names too. The move takes the whole file "
                          "away, so keep one of the two entries")
    removed = [(at, out["path"], key) for at, out, key in targets if out.get("action") == "delete"]
    removed += [(at, out["moved_from"], old) for at, out, old in moves]
    for at, out, key in targets:
        above = next(((a, folder) for a, folder, old in removed if _below(key, old)), None)
        if above and out.get("action") == "edit":
            refused.add(at)
            errors.append(f"{at}: 'path' is {out['path']}, which lies below {above[1]}, and {spot(above[0])} removes that folder. Name the "
                          "file at its new place, take the action 'create' for a new file, or drop one of the two entries")
    return refused


def _repeats_name(title, name):
    """The title is the task name, or opens with the name and a dash or a colon; case and spaces do not count."""
    # A hyphen inside a word, as in "Load config-driven rules", is part of the title and no dash.
    words = r"\s*".join(map(re.escape, "".join(str(name).split())))
    return bool(re.match(rf"\s*{words}(?:[\s.]*$|\s*[:\u2013\u2014]|\s+-|-\s)", str(title), re.IGNORECASE))


def _lint_facts(spec, errors, site):
    """The facts of a version 2 plan of the kinds words, handoff and pattern. `_keys` tested the owed keys."""
    writes = {}
    named = [verdict.get("words") for task in _plan_tasks(spec) for verdict in _rows(task, "verdicts")]
    judged = {re.sub(r"^\{fact:(.+)\}$", r"\1", name.strip()) for name in named if _is_text(name)}
    for sprint in _rows(spec, "sprints"):
        for session in _rows(sprint, "sessions"):
            for task in _rows(session, "tasks"):
                paths = [o.get("path") for o in _rows(task, "outputs") if o.get("action") != "delete"]
                numbers = (sprint.get("number"), session.get("number"), task.get("number"))
                if all(is_int(n) for n in numbers):
                    writes[numbers] = [p for p in paths if _is_text(p)]
    for at, fact in _located(spec, "facts", "plan"):
        if fact.get("kind") == "pattern":
            for key in ("matches", "matches_not"):
                if _is_text(fact.get(key)) and len(fact[key].splitlines()) != 1:
                    errors.append(f"{at}: '{key}' must be one line, got {json.dumps(fact[key], ensure_ascii=False)}")
        if fact.get("kind") == "words":
            _lint_words(fact, at, errors, _is_text(fact.get("id")) and fact["id"] in judged)
        counted = fact.get("counted")
        if fact.get("kind") != "handoff" or not _is_text(counted):
            continue
        quoted = json.dumps(counted, ensure_ascii=False)
        form = re.match(r"(number|text|list):\s*(.*)", counted, re.DOTALL)
        if not form or not form[2].strip():
            errors.append(f"{at}: 'counted' must open with number:, text: or list: and say what it counts, got {quoted}")
        elif form[1] == "number" and sum(bool(p.strip()) for p in form[2].split(",")) < 3:
            errors.append(f"{at}: 'counted' must name the set, the tree or build, and the unit behind number:, "
                          f"with a comma between them, got {quoted}")
        elif form[1] == "list" and _is_text(fact.get("made_by")) and _is_text(fact.get("command")):
            named = TASK_ID_RE.match(fact["made_by"])
            numbers = tuple(int(n) for n in named.groups()) if named else None
            if numbers in writes:
                if not any(path in fact["command"] for path in writes[numbers]):
                    errors.append(f"{at}: 'command' must read a file that {named[0]} writes, because no status block "
                                  f"holds a list, got {json.dumps(fact['command'], ensure_ascii=False)}")
            elif not named or not _task_on_disk(site.folder, numbers):
                errors.append(f"{at}: 'made_by' names no task of this plan, got {json.dumps(fact['made_by'], ensure_ascii=False)}")


# The words that the list of a verdict owes, and those that a list with exit codes owes.
BAD_OUTCOMES = ("FAIL", "BLOCKED", "UNCERTAIN", "PARTIAL")
BAD_CALLS = ("crash", "wrong call")


def _lint_words(fact, where, errors, judged):
    """The closed list of a fact of the kind words. A verdict uses the list when `judged` is true."""
    values = [row["value"].strip() for row in _rows(fact, "outcomes") if _is_text(row.get("value"))]
    if not values:
        return  # `_keys` reported the absent list
    codes = []
    for value in values:
        form = re.fullmatch(r"([^:]*[^:\s]): exit (\d+)", value)
        if not form and re.search(r":|\bexit\s+\d", value):
            errors.append(f"{where}: 'outcomes' must hold a word, or `<word>: exit <n>`, got {json.dumps(value, ensure_ascii=False)}")
            return
        codes.append((form[1], int(form[2])) if form else (value, None))
    words = {word for word, _code in codes}
    errors.extend(f"{where}: 'outcomes' lacks {word}, which each verdict owes" for word in BAD_OUTCOMES if judged and word not in words)
    if all(code is None for _word, code in codes):
        return
    errors.extend(f"{where}: 'outcomes' lacks {word}, which each list with exit codes owes" for word in BAD_CALLS if word not in words)
    holder = {}
    for word, code in codes:
        if code is None:
            errors.append(f"{where}: 'outcomes' gives an exit code to some words and none to {word}")
        elif code in holder:
            errors.append(f"{where}: 'outcomes' gives exit {code} to {holder[code]} and to {word}")
        else:
            holder[code] = word


def _lint_gates(session, where, errors, up):
    """The user gates of one version 2 session: what each one blocks, and the answers it takes.

    The rules count a typed `no answer` neither as a yes nor as a no. After them the lint adds this outcome to
    each list of outcomes that lacks it.
    """
    ids = [_numbered_id(up, task) for task in _rows(session, "tasks")]
    ids += [_numbered_id(up, {"number": number}) for number in _on_disk(up["folder"], NUMBERED_TASK_RE)]
    outputs = [path.replace("\\", "/") for task in _rows(session, "tasks") for out in _rows(task, "outputs") if out.get("action") != "delete"
               for path in _spec_strings([out.get("path"), out.get("split")])]

    def names_output(text):
        """A path in the text is an output of the session, stands in an output folder, or is the end of either path."""
        named = [word.lstrip("`'\"([<").rstrip("`'\")]>,;:.") for word in text.replace("\\", "/").split()]
        return any(f"/{path}".endswith(f"/{word}") or f"/{word}".endswith(f"/{path}") or (path.endswith("/") and f"/{path}" in f"/{word}")
                   for word in named if "/" in word or "." in word for path in outputs)

    def takes_back(answer):
        """The action is a task of the session, or a command between backticks. One word in backticks is a name."""
        then = str(answer.get("then"))
        return any(re.search(rf"(?<![\w-]){re.escape(i)}(?!\d)", then) for i in ids) or bool(re.search(r"`[^`\s]+\s[^`]+`", then))

    for at, gate in _located(session, "gates", where):
        before, hands = gate.get("before"), gate.get("hands")
        if _is_text(before) and before not in ("session end", *ids):
            errors.append(f"{at}: 'before' must be a task id of this session or `session end`, got {json.dumps(before, ensure_ascii=False)}")
        answers = []
        for spot, answer in _located(gate, "outcomes", at):
            if str(answer.get("value")).strip() != "no answer":
                answers.append(answer)
            elif answer.get("allows") == "yes":
                errors.append(f"{spot}: 'no answer' always has `allows: no`, because silence allows nothing")
        lacking = [word for word in ("yes", "no") if all(a.get("allows") != word for a in answers)] if _has(gate, "outcomes") else []
        errors.extend(f"{at}: 'outcomes' lacks a typed answer with `allows: {word}`" for word in lacking)
        if (before == "session end" and _is_text(hands) and names_output(hands) and _has(gate, "outcomes") and "no" not in lacking
                and not any(a.get("allows") == "no" and takes_back(a) for a in answers)):
            errors.append(f"{at}: 'outcomes' lacks an answer with `allows: no` that takes the work back; its 'then' names a "
                          "task of this session, or a command between backticks")
        if _has(gate, "outcomes") and isinstance(gate["outcomes"], list) and len(answers) == len(_rows(gate, "outcomes")):
            gate["outcomes"].append({"value": "no answer", "allows": "no", "then": "stop, and ask again"})


LINE_PART_RE = re.compile(r"(?:lines?\s*|:)?L?\d+(?:\s*(?:-|\u2013|to|,|and)\s*L?\d+)*", re.IGNORECASE)


def _writing_steps(out, task, up):
    """The numbers of the steps that write an output: by its changes, else by the reads, else by its parts."""
    steps = _rows(task, "steps")
    changed = {c.get("step") for c in _rows(task, "changes")
               if is_int(c.get("step")) and any(o is out for o in _home_outputs(c, task, up))}
    reading = {k for k, step in enumerate(steps, 1) if any(
        _is_text(r.get("path")) and _same_file(r["path"], out["path"], up) for r in _rows(step, "reads"))}
    parts = {source[0] for part in _rows(out, "holds") if (source := _step_of(part))}
    return changed or reading or parts or ({1} if len(steps) == 1 else set())


def _repository(path):
    """The nearest folder at or above a path that holds `.git`, or None."""
    return next((folder for folder in (path, *path.parents) if (folder / ".git").exists()), None)


def _outside(path, up):
    """A file path lies in another repository than the plan. Without a project root the text decides."""
    root, text = up["site"].root, posixpath.normpath(path.replace("\\", "/"))
    if text.startswith("{") or is_outputs_path(text):
        return False
    absolute = text.startswith(("/", "~")) or bool(re.match(r"[A-Za-z]:", text))
    if not root or text.startswith("~"):
        return absolute or text.startswith("../")
    full = Path(posixpath.normpath((root / text).as_posix()))
    own, other = _repository(root), _repository(full)
    return other != own or (own is None and not full.is_relative_to(root))


def _guarded(path, up):
    """Why the host may deny a write of this path, or None."""
    if is_outputs_path(path):
        return None
    key = _file_key(path, up)
    if "/.claude/" in f"/{key}":
        return "lies below .claude/"
    if re.fullmatch(r"(?:\.claude|settings(?:\.local)?)\.json", posixpath.basename(key)):
        return "is a settings file"
    return "lies in another repository" if _outside(path, up) else None


def _lint_steps(task, where, errors, up):
    """What each step of a version 2 task reads, and what it does when it fails."""
    site, own = up["site"], [out for out in _rows(task, "outputs") if _is_text(out.get("path"))]
    root, steps = site.root or Path.cwd(), _rows(task, "steps")

    def fault_of(path):
        return "this names a line number, which moves" if re.search(r":\d+(?:-\d+)?$|#L\d", path) else _path_fault(path, root)

    verdicts = {str(row.get("name")).strip() for row in _rows(task, "verdicts")}
    judging = {source[0] for out in own for part in _rows(out, "holds")
               if (_gives_verdict(part) or str(part.get("name")).strip() in verdicts) and (source := _step_of(part))}
    if verdicts and not judging and len(steps) == 1:
        judging = {1}
    writes = {}
    for out in own:
        reason = _guarded(out["path"], up)
        for number in _writing_steps(out, task, up) if reason else ():
            writes.setdefault(number, (out["path"], reason))
    acting = [effect.get("step") for effect in _rows(task, "effects")]
    writers = {}
    for act in site.acts:
        if act.out is not None:
            writers.setdefault(act.key, []).append((act.task, act.out))

    for n, (at, step) in enumerate(_located(task, "steps", where), 1):
        if is_int(step.get("number")) and step["number"] != n:
            errors.append(f"{at}: 'number' is {step['number']} and must be {n}, the place of the step in the list")
        if n in writes:
            path, reason = writes[n]
            if _is_text(step.get("if_fails")):
                if not re.search(r"\b(?:den(?:y|ied|ies|ial)|refus\w+)\b", step["if_fails"], re.IGNORECASE):
                    errors.append(f"{at}: 'if_fails' must say who writes {path} when the write is denied, because the file {reason}; "
                                  "for example `When the write is denied, hand the text to the user`")
            elif not (_has(step, "runs") or _has(step, "checks") or n in acting):
                errors.append(f"{at}: missing required key 'if_fails': the step writes {path}, which {reason}; for example "
                              "`When the write is denied, hand the text to the user`")
        for spot, read in _located(step, "reads", at):
            path, part = read.get("path"), read.get("part")
            fault = fault_of(path) if _is_text(path) else None
            if fault:
                errors.append(f"{spot}: 'path' must be one file or folder, such as docs/guide.md, and {fault}: {_quoted(path)}")
            if _is_text(part) and LINE_PART_RE.fullmatch(part.strip()):
                errors.append(f"{spot}: 'part' must be a heading, a symbol or quoted words, such as ## Ledger, because a line "
                              f"number moves, got {_quoted(part)}")
            elif _is_text(part) and len(re.findall(r"(?:^|[,;]\s*|\band\s+)#{1,6}\s", part)) > 1:
                errors.append(f"{spot}: 'part' must be one part; give each further part an entry of its own, got {_quoted(part)}")
            if not _is_text(path) or fault:
                continue
            earlier = [(name, out) for name, out in writers.get(_file_key(path, up), []) if not any(o is out for o in own)]
            # A folder has no part, and a read with a `use` takes no text into the context.
            if not _has(read, "part") and not _has(read, "use") and path_kind(path) != "folder":
                why = "the step gives a verdict" if n in judging else f"{earlier[0][0]} writes {path}" if earlier else None
                if why:
                    errors.append(f"{spot}: missing required key 'part': {why}, so name the heading, the symbol or quoted words, "
                                  "for example `## Ledger`")
            for name, out in earlier if _is_text(part) and not _has(read, "only_if") else ():
                given = [str(p.get("name")).strip() for p in _rows(out, "holds") if _gives_verdict(p)]
                verdict = next((v for v in given if re.search(rf"(?<!\w){re.escape(v)}(?!\w)", part)), None)
                if verdict:
                    errors.append(f"{spot}: missing required key 'only_if': {name} gives the verdict {verdict}, so list the values "
                                  "with which the task goes on, for example [\"PASS\"]")
                    break
        for spot, run in _located(step, "runs", at):
            _lint_source(run, spot, errors, up, task)
    for at, out in _located(task, "outputs", where):
        path = out.get("path")
        if out.get("action") == "edit" and _is_text(path) and not any(
                _is_text(r.get("path")) and (_same_file(r["path"], path, up) or (path.endswith("/") and f"/{path}" in f"/{r['path']}"))
                for step in steps for r in _rows(step, "reads")):
            errors.append(f"{at}: no step reads {path}, which the task edits. Add it to `reads` of the step that edits it, because "
                          f"a command that names the path is no read; for example {{\"path\": {_quoted(path)}, \"for\": \"The old text\"}}")
    for at, criterion in _located(task, "criteria", where):
        for spot, check in _located(criterion, "checks", at):
            for path in check["reads"] if _is_texts(check.get("reads")) else []:
                fault = fault_of(path) if path.strip() != "none" else None
                if fault:
                    errors.append(f"{spot}: 'reads' must hold one file or folder in each entry, such as docs/guide.md, and {fault}: "
                                  f"{_quoted(path)}")


# The names that bash and PowerShell set for each command. Those of PowerShell have no case. An environment variable of the machine is none of them.
SHELL_NAME_RE = re.compile(
    "HOME|PATH|PWD|OLDPWD|SHELL|IFS|RANDOM|SECONDS|LINENO|REPLY|PPID|UID|EUID|HOSTNAME|OSTYPE|HOSTTYPE|MACHTYPE|BASH|BASHPID|"
    "BASH_SOURCE|BASH_VERSION|BASH_REMATCH|FUNCNAME|OPTARG|OPTIND|PIPESTATUS|EPOCHSECONDS|EPOCHREALTIME|_|"
    "(?i:null|true|false|args|input|this|LASTEXITCODE|PSScriptRoot|PSVersionTable)")
# The variables of the temp folder and of the profile, which the host sets. PowerShell reads them behind `$env:` only.
HOST_NAME_RE = re.compile("TMPDIR|TEMP|TMP|LOCALAPPDATA|APPDATA|USERPROFILE")
ASSIGN_RE = re.compile(r"([A-Za-z_]\w*)(?:\[[^\[\]]*\])?\+?=")
_SEARCHES = ("grep", "egrep", "fgrep", "zgrep", "rg")


# A property that holds a number, and a value of PowerShell in front of the parentheses that such a property follows.
COUNT_PROPERTY_RE = re.compile(r"(?:\$[\w.]+)?\.(?:Count|Length|LongLength|Lines|Words|Characters|Sum)", re.IGNORECASE)
VALUE_RE = re.compile(r"@|[$.][\w.]+|\[[\w.,\[\]]+\]::\w+")
# An expression of PowerShell in the place of a program: a type with a variable or a member, a cast, a range, an array.
EXPRESSION_RE = re.compile(r"\[[A-Za-z][\w.,\[\]]*\](?:\$|::).*|\[(?:void|xml|int|long|double|decimal|string|bool|char|byte|datetime|version|regex|guid|array)(?:\[\])?\]|"
                           r"-?\d+\.\.-?\d+|@", re.IGNORECASE | re.DOTALL)
# Programs that hand a count on from their input, and those that only stand in when the count fails.
FILTERS = {"tr", "cat", "tee", "head", "tail", "cut", "sort", "sed", "awk", "xargs", "out-string", "out-host", "select-object"}
FALLBACKS = {"echo", "printf", "exit"}


def _program(command, powershell=False):
    """The first word of a command behind its assignments, or None when it holds assignments only."""
    for part in _scan(command, powershell).parts:
        if part.script == 0 and not part.nested:
            for word in part.words:
                if word not in ("!", "{") and not ASSIGN_RE.match(word):
                    return word
    return None


def _is_program(word):
    """The word has the form of a program or a script. Nobody looks for it on this machine."""
    if word.startswith(("$", "((")) or word in ("[", "[[", ".", ":") or EXPRESSION_RE.fullmatch(word):
        return True
    if word.startswith("-") or not re.fullmatch(r"[\w.~@%+/\\: &()-]+;?", word) or not re.search(r"[A-Za-z]", word):
        return False
    if re.search(r"[&()]", word) and not re.search(r"[/\\]", word):  # only a folder such as `Program Files (x86)` has these signs
        return False
    # A capital word opens prose or names a tool of the host, such as Grep. A cmdlet has a hyphen.
    return word == "Rscript" or not (re.fullmatch(r"[A-Z][a-z]+", word) or path_kind(word.rstrip(";")) != "code")


def _to_file(part):
    """A file takes the output of a command."""
    return any(re.fullmatch(r"(?:1?|&)>[>|]?|>&", sign) and not _is_stream(sign, target) for sign, target in part.redirects)


def _hands_on(part):
    """A command at the end of a pipe prints the count that it reads."""
    program, rest = part.bare[0].lower() if part.bare else "", part.bare[1:]
    if program == "echo":
        return part.front[:1] == ["xargs"]
    return program in FILTERS and not (program in ("sed", "awk") and any(re.search(r"\bexit\b|\bq\d*\b", word) for word in rest))


def _is_value(part):
    """The part begins a command, or goes on behind a value of PowerShell and its parentheses."""
    while part.behind is not None:
        part = part.behind
        if len(part.words) != 1 or not VALUE_RE.fullmatch(part.words[0]):
            return False
    return True


def _prints_count(command, powershell=False):
    """The last program of a command prints a count, and no file takes it. A filter behind the count prints it too, and
    a command such as `|| echo 0` only stands in for it."""
    parts = [part for part in _scan(command, powershell).parts if part.script == 0 and not part.nested]
    while parts:
        last = parts[-1]
        if last.bare[:1] in (["true"], [":"]) or (last.before == "||" and last.bare and last.bare[0] in FALLBACKS):
            parts.pop()
        elif _to_file(last):
            return False
        elif last.before in PIPES and len(parts) > 1 and _hands_on(last):
            parts.pop()
        else:
            break
    if not parts:
        return False
    if len(last.words) == 1 and COUNT_PROPERTY_RE.fullmatch(last.words[0]):
        return _is_value(last)
    program, words, kind = (last.bare or [""])[0], last.bare[1:], "grep"
    if program == "git":
        program, words, kind = (words or [""])[0], words[1:], "git"
        if program == "rev-list":
            return "--count" in words
    if program in _SEARCHES:
        return "-c" in _search_words(words, "rg" if program == "rg" else kind)[0]
    return program == "wc" or program.lower() in ("measure-object", "measure")


# The git verbs that rewrite the shared tree or index, each with the words behind it that change nothing. The prompt
# skeleton of the orchestration template gives a runner the same list.
FORBIDDEN_VERBS = {"stash": ("list", "show"), "checkout": (), "switch": (), "reset": (), "restore": (), "clean": ("-n",), "add": ("-N",),
                   "commit": ()}
SHELL_KEYWORDS = {"if", "then", "else", "elif", "while", "until", "do", "!", "{", "}"}
SHELL_FRAMES = {"for", "case", "select", "function", "done", "fi", "esac"}
# The words that open a compound command, and those that close one.
SHELL_OPENERS = {"if", "for", "while", "until", "select", "case", "{"}
SHELL_CLOSERS = {"}", "done", "fi", "esac"}
PIPES = ("|", "|&")


def _valued(letters, names=""):
    """The pattern of an option whose value is the next word: a cluster that ends in such a letter, or a long name without `=`."""
    return re.compile(rf"-[^\W{letters}]*[{letters}]" + (f"|--(?:{names})" if names else ""))


# Programs that run the command behind them, each with its options that take the next word as their value.
SHELL_WRAPPERS = {
    "sudo": _valued("ughpCTrtUDR", "user|group|host|prompt|close-from|command-timeout|role|type|other-user|chdir|chroot"),
    "env": _valued("uCP", "unset|chdir"), "command": None, "exec": _valued("a"), "nohup": None, "nice": _valued("n", "adjustment"),
    "timeout": _valued("sk", "signal|kill-after"), "time": _valued("fo", "format|output"),
    "xargs": _valued("adEILnPs", "arg-file|delimiter|max-args|max-chars|max-lines|max-procs|process-slot-var"),
    "setsid": None, "stdbuf": _valued("ioe", "input|output|error"), "winpty": None, "unbuffer": None, "ionice": _valued("cnpPu", "class|classdata"), "doas": _valued("uC"),
}
SHELLS = {"bash", "sh", "zsh", "dash", "pwsh", "powershell"}
SHELL_VALUES = _valued("oO", "rcfile|init-file")
# The commands of PowerShell that run a text.
TEXT_RUNNERS = {"iex", "invoke-expression"}
# The options of PowerShell with a value behind them. Each may be cut short.
POWERSHELL_VALUES = re.compile(r"-(?:ex\w*|ep|w\w*|v\w*|inp\w*|if|o\w*|config\w*|cus\w*|ps\w*|se\w*)")
# The options of a wrapper and of a program that name the folder in which the command works. `-C` of git stands in `_bare_words`.
WRAPPER_FOLDERS = {"env": ("-C", "--chdir"), "sudo": ("-D", "--chdir")}
WORKS_IN = {
    "make": ("-C", "--directory"), "gmake": ("-C", "--directory"), "ninja": ("-C",), "npm": ("-C", "--prefix"), "pnpm": ("-C", "--dir", "--prefix"),
    "yarn": ("--cwd",), "bun": ("--cwd",), "uv": ("--directory",), "poetry": ("-C", "--directory"), "go": ("-C",),
    "cargo": ("-C",), "tar": ("-C", "--directory"), "just": ("-d", "--working-directory"),
}
# The options that only select a project, so the other paths still start from the folder of the caller.
PROJECTS = {"uv": ("--project",), "poetry": ("-P", "--project"), "cargo": ("--manifest-path",)}
# The options whose file a program opens before it changes its folder.
OPENS_FIRST = {"tar": ("-f", "--file"), "just": ("-f", "--justfile")}
# The letters of tar with a value, and a cluster of its letters in which `-C` or `-f` takes one.
TAR_VALUES = "bCfFgHIKLNTVX"
TAR_CLUSTER_RE = re.compile(rf"-([^\W{TAR_VALUES}]*)([Cf])(.*)", re.DOTALL)
# Programs that set the variables named behind them, each with its options that take the next word as their value.
SETTERS = {"read": _valued("dinNptu"), "mapfile": _valued("dnOsuCc"), "readarray": _valued("dnOsuCc"),
           **dict.fromkeys(("declare", "local", "typeset", "export", "readonly"))}
EXECUTES = {"-exec", "-execdir", "-ok", "-okdir"}
GOES_TO = {"cd", "chdir", "pushd", "set-location", "push-location"}
GOES_BACK = {"popd", "pop-location"}
# A path that starts at a drive or at a home folder.
ANCHORED_RE = re.compile(r"[A-Za-z]:|~")

BLANK_RE = re.compile(r"(?:[^\S\n]|\\\n)+")
BLANK_PS_RE = re.compile(r"(?:[^\S\n]|`\n)+")  # in PowerShell a backtick takes the place of the backslash
MARK_RE = re.compile(r"(?P<sign>\d*(?:<<<|<<-?|<&|<>|<(?!\()|>>|>&|>\||>(?!\())|&>>?)|;;&|;[;&]?|&&|\|\||\|&?|&|[\n()]")
PLAIN_RE = re.compile(r"[^\s;&|<>()'\"\\$`]+")
HEREDOC_END_RE = re.compile(r"""(?:'[^'\n]+'|"[^"\n]+"|\\.|[^\s;|&<>()'"\\])+""")
WINDOWS_RE = re.compile(r"(?:[A-Za-z]:|\.\.?|~)\\")
IN_SUM_RE = re.compile(r"""\\.|'[^']*'|"(?:\\.|[^"\\])*"|[()]""", re.DOTALL)
SUM_SETS_RE = re.compile(r"(?<!\w)([A-Za-z_]\w*)(?:\+\+|--|\s*(?:[-+*/%&|^]|<<|>>)?=(?!=))")
IN_BACKTICKS_RE = re.compile(r"(?:\\.|[^\\`])*", re.DOTALL)
# `$name:text` of PowerShell is no variable of bash, and `${name:-text}` holds its own default.
VARIABLE_RE = re.compile(r"\$(?:(?i:env):(?P<outer>\w+)|(?P<name>[A-Za-z_]\w*)(?!\w|:[A-Za-z]))")
BRACE_RE = re.compile(r"(?i:env):(?P<outer>\w+)\}|(?P<name>[A-Za-z_]\w*)(?P<default>:?[-=+])?")


class Word(str):
    """A word as the program gets it, without its quotes. `outer` has `$()` for each substitution and 0 for arithmetic.

    `marks` is None, or it holds `text` and `outer` once more with NUL in place of each sign that a quote or a backslash
    protects or a variable gives. A word has it where a brace of bash or a comma of PowerShell may part it.
    """

    def __new__(cls, text, outer=None, marks=None):
        word = super().__new__(cls, text)
        word.outer = text if outer is None else outer
        word.marks = marks
        return word

    @property
    def live(self):
        return "$()" in self.outer and self.outer != self


# A word whose brace lists give more names than this stays one word.
MOST_NAMES = 1000
RANGE_RE = re.compile(r"\{(?:(-?\d{1,9})\.\.(-?\d{1,9})|([A-Za-z])\.\.([A-Za-z]))(?:\.\.(-?\d{1,9}))?\}")


def _expanded(word):
    """The words for which a word of bash with `{x,y}` or `{1..3}` stands. A quoted brace, `${name}` and `{x}` stand for themselves."""
    if word.marks is None:
        return [word]
    try:
        pairs = zip(_brace_names(word, word.marks[0]), _brace_names(word.outer, word.marks[1]), strict=True)
    except OverflowError:
        return [Word(word, word.outer)]
    return [Word(text, outer) for text, outer in pairs if text] or [Word(word, word.outer)]


def _brace_names(text, marks):
    """The names for which a text stands. More than `MOST_NAMES` of them end in an OverflowError, so no caller sees a part of them."""
    start = marks.find("{") if marks.count("{") <= 20 else -1
    while start >= 0:
        depth, cuts, end = 0, [start], None
        for k in range(start, len(marks)):
            depth += {"{": 1, "}": -1}.get(marks[k], 0)
            if depth == 0:
                end = k
                break
            if depth == 1 and marks[k] == ",":
                cuts.append(k)
        if end is not None:
            ranged, names = RANGE_RE.fullmatch(marks, start, end + 1), []
            if len(cuts) > 1:
                names = [name for a, b in pairwise([*cuts, end]) for name in _brace_names(text[a + 1:b], marks[a + 1:b])]
            elif ranged:
                names = _range_names(ranged)
            if names:
                tails = _brace_names(text[end + 1:], marks[end + 1:])
                if len(names) * len(tails) > MOST_NAMES:
                    raise OverflowError
                return [text[:start] + name + tail for name in names for tail in tails]
        start = marks.find("{", start + 1)
    return [text]


def _range_names(found):
    """The members of `{1..3}`, `{01..10}` or `{a..e..2}`."""
    first, last, letter, end, step = found.groups()
    one, two = (ord(letter), ord(end)) if letter else (int(first), int(last))
    step = max(abs(int(step or 1)), 1)
    if abs(two - one) // step >= MOST_NAMES:
        raise OverflowError
    numbers = range(one, two + 1, step) if one <= two else range(one, two - 1, -step)
    if letter:
        return [chr(number) for number in numbers]
    width = max(len(first), len(last)) if any(re.match(r"-?0\d", side) for side in (first, last)) else 0
    return [f"{number:0{width}d}" for number in numbers]


def _listed(words):
    """The words of a command of PowerShell in which each list is one word, as in `out1, out2`. In bash a comma is a letter."""
    found = []
    for word in words:
        marks = getattr(word, "marks", None)
        before = getattr(found[-1], "marks", None) if found else None
        if (before and before[0].endswith(",")) or (found and marks and marks[0].startswith(",")):
            last = found.pop()
            before, marks = (own or ("\0" * len(one), "\0" * len(getattr(one, "outer", one))) for own, one in ((before, last), (marks, word)))
            word = Word(str(last) + word, getattr(last, "outer", last) + getattr(word, "outer", word), (before[0] + marks[0], before[1] + marks[1]))
        found.append(word)
    return found


def _members(word):
    """The members of a list of PowerShell that stands in one word."""
    marks = getattr(word, "marks", None)
    if not marks or "," not in marks[0]:
        return [word]

    def pieces(text, own):
        cuts = [-1, *(k for k, sign in enumerate(own) if sign == ","), len(own)]
        return [text[a + 1:b] for a, b in pairwise(cuts)]
    return [Word(text, outer) for text, outer in zip(pieces(word, marks[0]), pieces(word.outer, marks[1]), strict=True) if text]


class CommandList:
    """The commands of one text, between two parentheses, or of one compound command such as a loop.

    `now` is the number of the entry that the walk reads, and the commands of one pipe share an entry. `above` is the
    list around this one and `place` its entry there, or None. The commands of a substitution have no list above.
    `head` says that the walk is between `while` or `until` and its `do`.
    """

    __slots__ = ("above", "head", "now", "place")

    def __init__(self, above=None, head=False):
        self.above, self.place, self.now, self.head = above, above.now if above else 0, 0, head


class Part:
    """One simple command.

    `words` are its words, with each brace list of bash expanded, and `typed` holds them as they were typed, with the redirects. `redirects` holds [sign, target], where the
    target of a here-document is its text. `bare` starts at the program, and `front` holds the wrappers and the options
    of git before it. `plain` is `bare` without the options that name a folder. `list` and `place` say which entry of
    which `CommandList` it is, where a word that closes a compound command stands beside the whole one, and `head` that
    it is a condition of a loop. `script` is 0 for the line itself, and `nested` marks a command of a substitution or
    of `find -exec`. `folder` is where an option or an earlier `cd` lets it work, and `shell` the folder of the shell,
    which opens the redirects there. `named` holds (folder, path) for each other path that it names. `before` and
    `after` are the operators around it, and `behind` is the command in front of the parentheses that it follows.
    """

    def __init__(self, script, nested, before="\n", behind=None):
        self.words, self.typed, self.redirects, self.bare, self.front, self.plain, self.named = [], [], [], [], [], [], []
        self.list, self.place, self.head = None, 0, False
        self.script, self.nested, self.folder, self.shell = script, nested, "", ""
        self.before, self.after, self.behind = before, "\n", behind


Scan = namedtuple("Scan", "parts names uses left_open")


class _Scanner:
    """The walk of `_scan` over one text. `at` is the place of the walk, and each method reads on from there."""

    DEEPEST = 30  # an opening sign below this depth is text, so the work stays in proportion to the length
    RUNS = 4  # the levels that a script counts for, because its text is read once more

    def __init__(self, text, powershell=False):
        self.text, self.at, self.depth, self.powershell = text.replace("\r\n", "\n"), 0, 0, powershell
        self.parts, self.names, self.uses, self.exported = [], set(), [], set()
        self.caseless = set()  # the names that PowerShell sets, in lower case
        self.scripts, self.script, self.nested, self.quiet, self.list = 1, 0, False, False, CommandList()
        # The folders of `pushd` with the current one last, the folder that `cd -` goes back to, and whether a sourced
        # file may have set any name.
        self.place = self.begun = (("",), "", False)
        self.waiting = []  # the here-documents whose text starts on the next line
        self.left_open = False  # a quote, a parenthesis, a brace or a backtick never closes

    # ---- the walk

    def commands(self, inside=False):
        """Read commands up to the end of the text, or `inside` parentheses up to the closing one, and then return True."""
        part, sign, opened, behind, leading, test = None, "", "\n", None, True, False
        base, blanks = self.list, BLANK_PS_RE if self.powershell else BLANK_RE
        while self.at < len(self.text):
            blank = blanks.match(self.text, self.at)
            if blank:
                self.at = blank.end()
                continue
            if self.text[self.at] == "#":
                end = self.text.find("\n", self.at)
                self.at = end if end >= 0 else len(self.text)
                continue
            start = self.at
            word = self.arithmetic(start, start) if not test and self.text.startswith("((", start) else None
            mark = None if word else MARK_RE.match(self.text, self.at)
            if mark and not mark["sign"] and (not test or mark[0] in (";", "\n")):
                self.at = mark.end()
                if part is None and mark[0] == "\n" and opened in (*PIPES, "&&", "||"):  # the operator waits for its command
                    self.heredocs()
                    continue
                self.end(part, opened, mark[0], base)
                behind, part, sign, opened, leading, test = part, None, "", mark[0], True, False
                if opened not in (*PIPES, "(", ")"):
                    self.list.now += 1
                if opened == "&":  # the list ran in the background
                    self.place = self.begun
                elif opened[0] in ";\n":
                    self.begun = self.place
                if opened == "\n":
                    self.heredocs()
                elif opened == ")" and inside:
                    return True
                elif opened == "(" and self.depth < self.DEEPEST:
                    opened = ")"
                    self.group(self.nested)
                    continue
                behind = None
                continue
            if part is None:
                part = Part(self.script, self.nested, opened, behind)
                self.parts.append(part)
            if mark and not test:
                self.at, sign = mark.end(), mark[0]
                part.typed.append(Word(sign))
                if sign.lstrip("0123456789") in ("<<", "<<-"):
                    self.await_heredoc(part, sign)
                    sign = ""
                continue
            if mark:  # an operator of `[[ ]]`
                self.at = mark.end()
                word = Word(mark[0])
            word = Word(*word) if isinstance(word, tuple) else word or self.word(leading or part.words[-1:] == ["{"])
            part.typed.append(word)
            if sign:
                part.redirects.append([sign, word])
                sign = ""
            else:
                sets = ASSIGN_RE.match(word) and all(ASSIGN_RE.match(own) for own in part.words)
                part.words += [word] if self.powershell or test or sets else _expanded(word)
                test = (leading and word == "[[") or (test and word != "]]")
                leading = leading and word in SHELL_KEYWORDS
        self.end(part, opened, "\n", base)
        return False

    def word(self, first=False):
        """One word. `first` says that it opens a command, where PowerShell sets a variable."""
        start, text, outer, plains, parted = self.at, [], [], [], False
        windows = self.powershell or WINDOWS_RE.match(self.text, start)  # outside quotes, the backslash of a Windows path separates folders
        while self.at < len(self.text):
            plain = PLAIN_RE.match(self.text, self.at)
            char = self.text[self.at]
            if plain:
                self.at = plain.end()
                piece = plain[0], plain[0]
                parted = parted or ("," if self.powershell else "{") in plain[0]
            elif char == "'":
                piece = self.single(self.at + 1)
            elif char == '"':
                piece = self.quoted()
            elif char == "\\":
                after = self.text[self.at + 1:self.at + 2]
                folder = self.powershell or (windows and after.strip("\"'").strip())
                self.at += 1 if folder else 2
                piece = ("/" if folder else after.strip("\n") or ("" if after else char),) * 2
            elif char == "$":
                piece = self.dollar(first=first and len(text) < 2 and re.fullmatch(r"\{?(?:\[[\w.\[\]]+\])?", "".join(text)))
            elif char == "`":
                piece = self.escaped() if self.powershell else self.backticks()
            elif char in "<>" and self.text.startswith("(", self.at + 1) and self.depth < self.DEEPEST:
                piece = self.substitution()
            elif char == "(" and self.depth < self.DEEPEST and len(text) == 1 and ASSIGN_RE.fullmatch(text[0]):
                piece = self.array()
            elif self.at > start:
                break
            else:
                self.at += 1
                piece = char, char
            text.append(piece[0])
            outer.append(piece[1])
            plains.append(plain is not None)
        marks = tuple("".join(one if plain else "\0" * len(one) for one, plain in zip(own, plains, strict=True)) for own in (text, outer)) if parted else None
        return Word("".join(text), "".join(outer), marks)

    def single(self, start, form=None):
        """The text between single quotes. An open quote stays in the word, which then runs to the end of the text."""
        escaped = form and form.match(self.text, start)
        end = escaped.end() if escaped else self.text.find("'", start)
        closed = end >= 0 and self.text.startswith("'", end)
        text = self.text[start:end] if closed else "'" + self.text[start:]
        self.at = end + 1 if closed else len(self.text)
        self.left_open = self.left_open or not closed
        return text, text

    def quoted(self):
        """The text between double quotes. The commands of its substitutions are a script of their own."""
        script, self.script = self.script, self.new_script()
        self.at += 1
        text, outer, closed = self.expand('"')
        self.script = script
        self.left_open = self.left_open or not closed
        return (text, outer) if closed else ('"' + text, '"' + outer)

    def escaped(self):
        """The sign behind a backtick of PowerShell."""
        after = self.text[self.at + 1:self.at + 2].strip("\n")
        self.at += 2
        return after, after

    def expand(self, stop=""):
        """(text, outer, closed) of a text where only `$`, a backtick and a backslash have a meaning, up to the sign `stop`."""
        text, outer = [], []
        plain = re.compile(r'[^"\\$`]+' if stop else r"[^\\$`]+")
        while self.at < len(self.text):
            found, char = plain.match(self.text, self.at), self.text[self.at]
            if found:
                self.at = found.end()
                piece = found[0], found[0]
            elif char == stop:
                self.at += 1
                return "".join(text), "".join(outer), True
            elif char == "\\" and self.powershell:
                self.at += 1
                piece = char, char
            elif char == "`" and self.powershell:
                piece = self.escaped()
            elif char == "\\":
                after = self.text[self.at + 1:self.at + 2]
                self.at += 2
                piece = ((after.strip("\n") if after in tuple('"\\$`\n') else char + after),) * 2
            else:
                piece = self.dollar(quoted=True) if char == "$" else self.backticks()
            text.append(piece[0])
            outer.append(piece[1])
        return "".join(text), "".join(outer), False

    def dollar(self, quoted=False, first=False):
        """What stands behind a `$`: arithmetic, a substitution, a variable, a quote or nothing."""
        start, deep = self.at, self.depth >= self.DEEPEST
        if self.text.startswith("$(", start) and not deep:
            total = self.arithmetic(start, start + 1) if self.text.startswith("((", start + 1) else None
            return total or self.substitution()
        if self.text.startswith("${", start) and not deep:
            return self.brace(quoted, first)
        if not quoted and self.text.startswith("$'", start):
            return self.single(start + 2, re.compile(r"(?:\\.|[^'\\])*", re.DOTALL))
        if not quoted and self.text.startswith('$"', start):
            self.at += 1
            return self.quoted()
        found = VARIABLE_RE.match(self.text, start)
        self.at = found.end() if found else start + 1
        if found:
            self.variable(found["name"], found["outer"], first)
        return (self.text[start:self.at],) * 2

    def variable(self, name, outer, first):
        """Note a name that is read, or one that PowerShell sets where a command begins. A name of the environment has no case."""
        if self.quiet:
            return
        if first and re.compile(r"\s*\+?=(?!=)" if outer else r"\s*=(?!=)|\s+in\s").match(self.text, self.at):
            if outer:
                self.exported.add(outer.upper())
            else:
                self.names.add(name)
                self.caseless.add(name.lower())
        elif self.place[2]:
            return
        elif name:
            self.uses.append(name)
        elif outer.upper() not in self.exported and not any(names.fullmatch(outer.upper()) for names in (SHELL_NAME_RE, HOST_NAME_RE)):
            self.uses.append(outer)

    def brace(self, quoted, first):
        """`${name}`, with the text behind the name, which may hold quotes and substitutions."""
        start, outer = self.at, ["${"]
        self.at += 2
        self.depth += 1
        found = BRACE_RE.match(self.text, self.at)
        if found and found["outer"]:
            self.at = found.end()
            self.variable(None, found["outer"], first)
            self.depth -= 1
            return (self.text[start:self.at],) * 2
        if found and not found["default"]:
            self.variable(found["name"], None, False)
        elif found and found["default"].endswith("=") and not self.quiet:
            self.names.add(found["name"])
        while self.at < len(self.text):
            plain, char = re.compile(r"[^}'\"\\$`]+").match(self.text, self.at), self.text[self.at]
            if plain:
                self.at = plain.end()
                outer.append(plain[0])
            elif char == "$":
                outer.append(self.dollar(quoted)[1])
            elif char == "`":
                outer.append(self.backticks()[1])
            elif char == '"':
                outer.append(self.quoted()[1])
            elif char == "'" and not quoted:
                outer.append(self.single(self.at + 1)[1])
            else:
                self.at += 2 if char == "\\" else 1
                outer.append(char)
                if char == "}":
                    break
        else:
            self.left_open = True
        self.depth -= 1
        return self.text[start:self.at], "".join(outer)

    def group(self, nested):
        """The commands up to the closing parenthesis. They run in a subshell, so their folder ends with it."""
        kept = self.place, self.begun, self.nested, self.list
        self.begun, self.nested, self.list = self.place, nested, CommandList(None if nested else self.list)
        self.depth += 1
        self.left_open = not self.commands(inside=True) or self.left_open
        self.depth -= 1
        self.place, self.begun, self.nested, self.list = kept

    def substitution(self):
        """`$(...)`, `<(...)` or `>(...)`."""
        start = self.at
        self.at += 2
        self.group(True)
        return self.text[start:self.at], self.text[start] + "()"

    def backticks(self):
        if self.depth >= self.DEEPEST:
            self.at += 1
            return "`", "`"
        found = IN_BACKTICKS_RE.match(self.text, self.at + 1)
        self.at = found.end() + 1
        self.left_open = self.left_open or self.at > len(self.text)
        text = re.sub(r"\\([\\$`])", r"\1", found[0])
        kept = self.place, self.begun, self.nested, self.list
        self.begun, self.nested, self.list = self.place, True, CommandList()
        self.within(text, self.commands)
        self.place, self.begun, self.nested, self.list = kept
        return f"$({text})", "$()"

    def arithmetic(self, start, opened):
        """The text of `((...))` or `$((...))` whose parentheses open at `opened`, or None when a subshell opens there."""
        if self.depth >= self.DEEPEST:
            return None
        level = 0
        for found in IN_SUM_RE.finditer(self.text, opened + 2):
            level += {"(": 1, ")": -1}.get(found[0], 0)
            if level < 0:
                break
        if level >= 0 or not self.text.startswith("))", found.start()):
            return None
        self.at = found.end() + 1
        inner, nested, self.nested = self.text[opened + 2:found.start()], self.nested, True
        if not self.quiet:
            self.names.update(SUM_SETS_RE.findall(inner))
        self.within(inner, self.expand)
        self.nested = nested
        return self.text[start:self.at], "0"

    def array(self):
        """The members of `name=(...)`, which are words and no commands."""
        start, outer = self.at, []
        self.at += 1
        self.depth += 1
        while self.at < len(self.text) and self.text[self.at] != ")":
            blank = re.compile(r"\s+").match(self.text, self.at)
            if blank:
                self.at = blank.end()
            else:
                outer.append(self.word().outer)
        self.at += 1
        self.depth -= 1
        return self.text[start:self.at], f"({' '.join(outer)})"

    def within(self, text, read):
        """Read another text with this method, and then go on behind it in the text of now."""
        kept = self.text, self.at, self.waiting
        self.text, self.at, self.waiting = text, 0, []
        self.depth += 1
        found = read()
        self.depth -= 1
        self.text, self.at, self.waiting = kept
        return found

    def await_heredoc(self, part, sign):
        blank = BLANK_RE.match(self.text, self.at)
        self.at = blank.end() if blank else self.at
        end = HEREDOC_END_RE.match(self.text, self.at)
        if end:
            self.at = end.end()
            name = re.sub(r"['\"\\]", "", end[0])
            entry = [sign, Word("")]
            part.redirects.append(entry)
            part.typed.append(Word(end[0]))
            last = re.compile(("^\t*" if sign.endswith("-") else "^") + re.escape(name) + r"[ \t\r]*$", re.MULTILINE)
            self.waiting.append((last, name == end[0], part, entry))

    def heredocs(self):
        """The text of the here-documents that wait at a line end. A shell without a script of its own runs it."""
        waiting, self.waiting = self.waiting, []
        for name, plain, part, entry in waiting:
            last = name.search(self.text, self.at)
            text = outer = self.text[self.at:last.start() if last else len(self.text)]
            self.at = last.end() if last else len(self.text)
            if plain and self.depth < self.DEEPEST:
                script, nested, self.script, self.nested = self.script, self.nested, self.new_script(), True
                text, outer, _closed = self.within(text, self.expand)
                self.script, self.nested = script, nested
            entry[1] = Word(text, outer)
            if _script_of(part.bare)[1]:
                self.run(outer, part)

    # ---- what one command does

    def new_script(self):
        self.scripts += 1
        return self.scripts - 1

    def end(self, part, opened, mark, base):
        """The end of a simple command at an operator. A compound command that it opens or closes ends within the list `base`."""
        if part is None:
            return
        part.after = mark
        for word in part.words:
            if word in SHELL_OPENERS:
                self.list = CommandList(self.list, head=word in ("while", "until"))
            elif word in SHELL_CLOSERS and self.list is not base:
                self.list = self.list.above
            elif word == "do":
                self.list.head = False
            if word not in SHELL_KEYWORDS:
                break
        part.list, part.place, part.head = self.list, self.list.now, self.list.head
        self.finish(part)
        if part.bare and not {"|", "|&"} & {opened, mark}:  # a side of a pipe runs in a subshell, so its `cd` does not last
            self.go(part.bare)

    def finish(self, part):
        """Fill in the program, its folder and the names that it sets, and read the scripts that it runs."""
        part.bare, folder, part.front = _bare_words(part.words)
        part.shell = self.place[0][-1]
        begins = _in_folder(part.shell, folder) if folder else part.shell
        part.folder, part.plain, part.named = _work_folders(part.bare, begins)
        if not self.quiet:
            self.names.update(_names_set(part))
        if self.depth >= self.DEEPEST or not part.bare:
            return
        script, reads_input = _script_of(part.bare)
        if script:
            self.run(script, part)
        for sign, target in part.redirects if reads_input else []:
            if sign.endswith("<<<"):
                self.run(target.outer, part)
        if part.bare[0] == "find":
            part.bare, clauses = _find_clauses(part.bare)
            for words in filter(None, clauses):
                own = Part(part.script, True)
                own.words, own.typed, own.list, own.place, own.head = words, list(words), part.list, part.place, part.head
                self.parts.append(own)
                self.depth += 1
                self.finish(own)
                self.depth -= 1

    def run(self, text, part):
        """Read a text that a shell of its own runs. The `$name` in it is not for the outer shell."""
        if self.depth >= self.DEEPEST:
            return
        kept = self.place, self.begun, self.script, self.nested, self.quiet, self.list, self.powershell
        self.place = self.begun = ((part.folder,), "", False)
        self.script, self.nested, self.quiet, self.list = self.new_script(), False, True, CommandList()
        # `cmd` reads a backslash as PowerShell does, as the sign between two folders.
        self.powershell = part.bare[0].lower() == "cmd" or (self.powershell and part.bare[0].lower() in ("pwsh", "powershell", *TEXT_RUNNERS))
        self.depth += self.RUNS
        self.within(text, self.commands)
        self.depth -= self.RUNS
        self.place, self.begun, self.script, self.nested, self.quiet, self.list, self.powershell = kept

    def go(self, bare):
        """What a command leaves for those behind it in the same shell: the folder of `cd` and its kin, where one that a
        substitution names is not known, so the folder stays; and that a sourced file, or `eval` of an output, set names."""
        (*below, cwd), back, loose = self.place
        goes = bare[0].lower()
        if (goes in ("source", ".") and len(bare) > 1) or (goes == "eval" and any(word.live for word in bare)):
            self.place = ((*below, cwd), back, True)
        elif goes in GOES_BACK:
            self.place = (tuple(below) or (cwd,), cwd, loose)
        elif goes in GOES_TO:
            to = next((word for word in bare[1:] if word == "-" or not word.startswith("-")), None)
            if (to is None and goes.startswith("push")) or getattr(to, "live", False):
                return
            target = back if to == "-" else _in_folder(cwd, to or "~")
            if len(target) <= 1024:  # a longer one comes from no real command, and each step would cost its length
                self.place = ((*below, *([cwd] if goes.startswith("push") else []), target), cwd, loose)


def _scan(command, powershell=False):
    """The commands of a text as a shell reads them. Every rule on a typed command reads this result, and none the text.

    `parts` holds one `Part` for each simple command, in the order in which they begin. `names` holds the variables that
    the text sets. `uses` holds those that it reads, and a variable of the environment only when nothing set it before.
    Behind a sourced file no use counts, because the file may set each name. A name that `$name =` sets has no case.
    `left_open` says that a quote, a parenthesis, a brace or a backtick never closes, so a shell would run nothing.
    With `powershell` a backslash separates folders, a backtick is the escape sign, and no name has a case.
    The walk knows escapes, a backslash at a line end, the quotes, `$(...)`, backticks, `<(...)`, `${...}`, `$((...))`,
    `((...))`, `[[...]]`, arrays, comments and here-documents, each in the others. The commands of a substitution stand
    beside the others, and those between double quotes or in a here-document form a script of their own. So do the texts
    that `bash -c`, `pwsh -Command`, `cmd /c`, `eval`, `iex`, or a shell with a here-document or `<<<` runs.

    An open sign runs to the end of the text, and an open quote stays in its word. No text raises an error. Left out are
    the text that a pipe or a file gives to a shell, an encoded PowerShell command, the here-strings of PowerShell and,
    without `powershell`, its escapes, aliases, the body of a function at its call, and a pattern of `case` within `$(...)`, whose `)` ends it.
    """
    walk = _Scanner(command, powershell)
    walk.commands()
    caseless = walk.caseless | {name.lower() for name in walk.names} if powershell else walk.caseless
    names = walk.names | {name for name in walk.uses if name.lower() in caseless or (powershell and SHELL_NAME_RE.fullmatch(name.upper()))}
    return Scan([part for part in walk.parts if part.typed], names, walk.uses, walk.left_open)


def _is_powershell(row, task=None):
    """The `shell` of a command, or else of its task, is PowerShell."""
    shell = next((obj["shell"] for obj in (row, task or {}) if _is_text(obj.get("shell"))), "")
    return bool(re.match(r"\s*(?:powershell|pwsh)", shell, re.IGNORECASE))


def _shell_words(text, powershell=False):
    """The words of one command, such as a pattern of `forbids`."""
    return [word for part in _scan(text, powershell).parts if part.script == 0 and not part.nested for word in part.typed]


def _in_folder(folder, path):
    path = re.sub(r"^(?:\$HOME|\$\{HOME\}|\$env:(?:HOME|USERPROFILE))(?=[\\/]|$)", "~", path)
    return path if ANCHORED_RE.match(path) else posixpath.join(folder, path)


def _options(words, valued, mixed=False):
    """The options in front of the operands, without the values behind them. With `mixed`, those behind an operand too."""
    rest = iter(words)
    for word in rest:
        if word == "--" or not (mixed or re.match(r"-.", word)):
            return
        if re.match(r"-.", word):
            yield word
            if valued and valued.fullmatch(word):
                next(rest, None)


def _option_words(bare, valued):
    """(option or "", its value, the words that both take) for the words behind a program. Only the options in `valued` take a value."""
    rest, tar = iter(bare[1:]), bare[0] == "tar"
    if tar and re.match(r"[^-]", "".join(bare[1:2])):  # the old form `tar xfC a.tar docs`: the values follow in the order of the letters
        letters = next(rest)
        yield "", None, [letters]
        for letter in letters:
            value = next(rest, None) if letter in TAR_VALUES else None
            if value is not None:
                yield f"-{letter}" if f"-{letter}" in valued else "", value, [value]
    for word in rest:
        name, equals, value = word.partition("=")
        cluster = TAR_CLUSTER_RE.fullmatch(word) if tar else None
        if cluster:
            name, value = f"-{cluster[2]}", cluster[3]
            if name == "-C" and cluster[1]:
                yield "", None, [Word(f"-{cluster[1]}")]
        elif word[:2] in valued:
            name, value = word[:2], word[2:]
        elif word == "--" or name not in valued or not name.startswith("--"):
            yield "", None, [word]
            if word == "--":
                yield from (("", None, [operand]) for operand in rest)
            continue
        behind = next(rest, None) if not value and not equals else None
        yield name, Word(value, word.outer) if behind is None else behind, [word] if behind is None else [word, behind]


def _work_folders(bare, begins):
    """(the folder in which a program works, its words without the options that name this folder or a project, the paths that it names).

    `begins` is the folder in which the program starts. Each path stands as (the folder from which it counts, path). tar takes
    its words in their order, so each `-C` holds for the words behind it only.
    """
    if not bare:
        return begins, bare, []
    works, projects, first = (table.get(bare[0], ()) for table in (WORKS_IN, PROJECTS, OPENS_FIRST))
    folder, kept, named = begins, bare[:1], []
    for option, value, typed in _option_words(bare, (*works, *projects, *first)):
        if option in works:
            to = _in_folder(folder, value) if value and not value.live else folder
            folder = to if len(to) <= 1024 else folder  # a longer one comes from no real command
            if bare[0] == "tar":
                named.append((folder, ""))
            continue
        if option not in projects:
            kept += typed
        if option:
            paths = [value] if value not in ("", "-") and not value.live else []
        else:
            paths = [word for word in typed if "/" in word and "://" not in word and not word.startswith("-") and not word.live]
        named += [(begins if option in first else folder if bare[0] == "tar" else None, path) for path in paths]
    return folder, kept, [(folder if start is None else start, path) for start, path in named]


def _bare_words(words):
    """(the words from the program on, the folder of git or of a wrapper, the wrappers and the options of git before it)."""
    rest, front, folder, alone = deque(words), [], None, []
    while rest:
        wrapper = posixpath.basename(rest[0])
        if rest[0] in SHELL_KEYWORDS:
            front.append(rest.popleft())
        elif ASSIGN_RE.match(rest[0]):
            rest.popleft()
        elif wrapper in SHELL_WRAPPERS:
            if wrapper == "command" and len(rest) > 1 and re.fullmatch(r"-p*[vV][pvV]*", rest[1]):
                break  # it only looks the program up
            alone = [Word(wrapper)]
            front.append(rest.popleft())
            while rest and rest[0].startswith("-"):
                option, valued = rest.popleft(), SHELL_WRAPPERS[wrapper]
                script = re.match(r"-[^\W\duCPS]*S|--split-string=?", option) if wrapper == "env" else None
                if script:  # its value holds the command
                    rest.extendleft(reversed(_shell_words(option[script.end():] or (rest.popleft() if rest else ""))))
                    break
                front.append(option)
                if option == "--":
                    break
                value = option.partition("=")[2]
                if valued and valued.fullmatch(option) and rest:
                    front.append(rest.popleft())
                    value = front[-1]
                if value and option.partition("=")[0] in WRAPPER_FOLDERS.get(wrapper, ()) and not (option.live or front[-1].live):
                    folder = _in_folder(folder or "", value)
            if wrapper == "timeout" and rest:  # the duration
                front.append(rest.popleft())
        else:
            break
    if not rest:
        return alone, None, front  # a wrapper with nothing behind it, such as `env`, is the program itself
    if rest[0] in SHELL_FRAMES:
        return [], None, front
    program = rest.popleft()
    if not program.outer.startswith(("$", "((")):
        program = Word(posixpath.basename(program.replace("\\", "/")).removesuffix(".exe") or program)
    while program == "git" and rest and rest[0].startswith("-"):
        front.append(rest.popleft())
        if front[-1] in ("-C", "-c", "--git-dir", "--work-tree", "--namespace") and rest:
            if front[-1] == "-C" and not rest[0].live:
                folder = _in_folder(folder or "", rest[0])
            front.append(rest.popleft())
    return [program, *rest], folder, front


def _script_of(bare):
    """(the text that a shell or `eval` runs from its own words or None, whether it runs its standard input)."""
    program, rest = (bare or [""])[0].lower(), deque(bare[1:])
    if program == "eval":
        return " ".join(word.outer for word in rest), False
    if program in TEXT_RUNNERS:
        return " ".join(word.outer for word in rest if not re.fullmatch(r"-c\w*", word, re.IGNORECASE)) or None, False
    if program == "cmd":  # Git Bash writes `//c`
        while rest and re.fullmatch(r"//?[A-Za-z](?::\w+)?", rest[0]):
            if rest.popleft().lower().strip("/") in ("c", "k"):
                return " ".join(word.outer for word in rest) or None, False
        return None, False
    if program not in SHELLS:
        return None, False
    if program in ("pwsh", "powershell"):
        while rest:
            word = rest.popleft()
            low = word.lower()
            if not low.startswith("-"):  # the first operand is a script file for pwsh, and a command for powershell
                return (" ".join(w.outer for w in (word, *rest)) if program == "powershell" else None), False
            if len(low) > 1 and "-command".startswith(low):
                return " ".join(w.outer for w in rest), False
            if len(low) > 1 and "-file".startswith(low):
                return None, False
            if POWERSHELL_VALUES.fullmatch(low) and rest:
                rest.popleft()
        return None, True
    given = piped = False
    while rest and re.match(r"[-+].", rest[0]) and rest[0] != "--":
        word = rest.popleft()
        given = given or bool(re.match(r"-\w*c", word))
        piped = piped or bool(re.match(r"-\w*s", word))
        if SHELL_VALUES.fullmatch(word.replace("+", "-", 1)) and rest:
            rest.popleft()
    if rest and rest[0] in ("--", "-"):
        rest.popleft()
    if given:
        return (rest[0].outer if rest else None), False
    return None, piped or not rest


def _find_clauses(bare):
    """(the words of `find` itself, the command of each `-exec` and its kin)."""
    kept, clauses, clause = [], [], None
    for word in bare:
        if clause is None:
            kept.append(word)
            if word in EXECUTES:
                clause = []
                clauses.append(clause)
        elif word in (";", "+"):
            clause = None
        else:
            clause.append(word)
    return kept, clauses


def _names_set(part):
    """The variables that a command sets: by `NAME=`, as the variable of a loop, or as an operand of `read` and its kin."""
    names = {found[1] for word in part.words if (found := ASSIGN_RE.match(word))}
    opening = next((k for k, word in enumerate(part.words) if word not in SHELL_KEYWORDS), len(part.words))
    if part.words[opening:opening + 1] in (["for"], ["select"]):
        names.update(part.words[opening + 1:opening + 2])
    program, rest = (part.bare or [""])[0], iter(part.bare[1:])
    if program in SETTERS:
        for word in rest:
            if SETTERS[program] and SETTERS[program].fullmatch(word):
                next(rest, None)
            elif not word.startswith("-"):
                names.add(word.split("=")[0])
    elif program == "printf":
        option = next(rest, "")
        names.update([option[2:] or next(rest, "")] if option.startswith("-v") else [])
    elif program == "getopts":
        names.update(part.bare[2:3])
    elif program == "let":
        names.update(name for word in rest for name in SUM_SETS_RE.findall(word))
    return names


def _shell_scripts(command, powershell=False):
    """The simple commands of a command line, one list for the line and one for each script in it.

    A command that only closes a loop or a subshell stands here for its redirect, and its `bare` is empty.
    """
    scripts = {0: []}
    for part in _scan(command, powershell).parts:
        if part.bare or part.redirects:
            scripts.setdefault(part.script, []).append(part)
    return [scripts[number] for number in sorted(scripts)]


def _forbidden_verb(bare, kind):
    """The git verb of a command that a runner may not use, or None. Only a check may run `git add -N`."""
    if len(bare) < 2 or bare[0] != "git" or bare[1] not in FORBIDDEN_VERBS:
        return None
    verb, rest = bare[1], bare[2:]
    if verb == "stash" and rest[:1] and rest[0] in FORBIDDEN_VERBS[verb]:
        return None
    if verb == "clean" and any(re.fullmatch(r"-[dfiqxX]*n[dfinqxX]*|--dry-run", word) for word in rest):
        return None
    if verb == "add" and kind in ("check", "item check") and any(word in ("-N", "--intent-to-add") for word in rest):
        return None
    return verb


DELETERS = {"rm", "rmdir", "unlink", "shred", "truncate", "del", "erase", "rd", "remove-item", "clear-content"}
# Programs that write a file, each with the options that leave a file on the disk as it is or add to it.
_KEEPS = re.compile(r"-[abdfHiLlPprRsTuvxZ]*n\w*|--no-clobber")
_KEEPS_PS = re.compile(r"-(?:noc|app)\w*", re.IGNORECASE)
WRITERS = {"mv": _KEEPS, "cp": _KEEPS, "tee": re.compile(r"-[ip]*a[aip]*|--append"),
           **dict.fromkeys(("move-item", "copy-item", "set-content", "out-file"), _KEEPS_PS)}
# The options of perl and sed with a value behind them, and their switch for an edit in place. A letter with a value ends a cluster.
IN_PLACE = {"perl": (re.compile(r"-(?:[acgnpsStTuUwWX]|[l0][0-7]*)*[eEI]"), re.compile(r"-(?:[acgnpsStTuUwWX]|[l0][0-7]*)*i")),
            "sed": (_valued("efl", "expression|file|line-length"), re.compile(r"-[bEnrsuz]*i|--in-place"))}


def _is_stream(sign, target):
    """A redirect goes to a stream such as `2>&1`, to a process, and to no file."""
    return target.startswith(">(") or (sign.endswith("&") and bool(re.fullmatch(r"\d+-?|-|\$\w+", target)))


def _is_no_file(sign, target):
    """A redirect goes to a stream or to the null device."""
    return _is_stream(sign, target) or bool(re.match(r"/dev/|(?i:NUL|\$null)\b|$", target))


def _replaces(part):
    """A command deletes or overwrites a path. `>>` adds to a file, and the null device is none."""
    for sign, target in part.redirects:
        if re.fullmatch(r"\d*>[|&]?|&>", sign) and not _is_no_file(sign, target):
            return True
    if not part.bare:
        return False
    program, rest = part.bare[0].lower(), part.bare[1:]
    if program in DELETERS:
        return True
    if program in WRITERS:
        return not any(WRITERS[program].fullmatch(word) for word in rest)
    if program == "find":
        return "-delete" in rest
    if program == "git":
        return rest[:1] == ["rm"]
    if program not in IN_PLACE:
        return False
    valued, switch = IN_PLACE[program]
    return any(switch.match(word) for word in _options(rest, valued, mixed=program == "sed"))


INSTALLERS = {"pip", "pip3", "pipx", "uv", "conda", "mamba", "poetry", "npm", "pnpm", "yarn", "bun", "gem", "cargo", "go", "dotnet", "apt",
              "apt-get", "apk", "dnf", "yum", "brew", "choco", "scoop", "winget", "claude", "make"}
INSTALL_WORDS = {"install", "i", "ci", "add", "sync", "uninstall", "remove", "update", "upgrade"}
# Options of the installers with a value behind them, in front of the verb or behind it, and those of one program.
FRONT_VALUES = {"-C", "--prefix", "--cwd", "--directory", "--dir", "--project", "--registry", "--index-url", "--python", "--proxy", "--log", "--cache",
                "--cache-dir", "--loglevel", "--filter", "--userconfig", "--config-file", "--manifest-path"}
OWN_VALUES = {"npm": {"-w", "--workspace"}, "pnpm": {"-F"}, "make": {"-f", "--file", "--makefile", "-I", "-o", "-W"}, "uv": {"--color", "-p"}, "cargo": {"--color", "--config", "-Z"},
              "poetry": {"-P"}, "claude": {"--plugin-dir", "--model", "--settings"}, **{name: {"-o", "--option", "-c", "-t", "--target-release"} for name in ("apt", "apt-get")}}
# Options of the verb with a value that names no package.
INSTALL_VALUES = FRONT_VALUES | {"-i", "--index-url", "--extra-index-url", "-c", "--constraint", "-t", "--target", "--prefix", "--registry", "-n", "--name", "--python"}
# The names among them that take no value in one program, and `--name` of winget, whose value is the package.
SWITCHES = {"conda": {"-C"}, "mamba": {"-C"}, "dnf": {"-C"}, "yum": {"-C"}, "npm": {"-n"}, "uv": {"-n"}, "poetry": {"-n"}, "cargo": {"-n"}, "dotnet": {"-n"},
            "pnpm": {"-i"}, "yarn": {"-i"}, "bun": {"-i"}, "apk": {"-i"}, "scoop": {"-i"}, "brew": {"-i", "-n"}, "choco": {"-i", "-n"}, "go": {"-i", "-n"},
            "make": {"-i", "-n", "-t"}, "winget": {"-i", "--name"}}


def _installed(bare):
    """The packages that an install command names, an empty list when it names none, or None for another command."""
    if bare and re.fullmatch(r"(?i)(?:install|uninstall|update)-(?:module|package|script)", bare[0]):
        return [word for word in bare[1:] if not word.startswith("-")]
    if bare and re.fullmatch(r"python[\d.]*|py", bare[0]) and "-m" in bare:
        bare = bare[bare.index("-m") + 1:]
    if not bare or bare[0] not in INSTALLERS:
        return None
    rest, own, switches = bare[1:], OWN_VALUES.get(bare[0], set()), SWITCHES.get(bare[0], set())
    while rest and (rest[0].startswith("-") or rest[0] in ("pip", "tool", "plugin", "global")):
        del rest[:2 if rest[0] in (FRONT_VALUES | own) - switches else 1]
    if not rest or rest[0] not in INSTALL_WORDS or (bare[0] == "make" and rest[0] != "install"):
        return None
    valued = (INSTALL_VALUES | own) - switches
    names = [word for k, word in enumerate(rest[1:], 1) if not word.startswith("-") and not word.live and rest[k - 1] not in valued]
    return [name for word in names if re.search(r"\w", name := re.split(r"(?<=.)[=<>~!@\[;]", posixpath.basename(word.rstrip("/")))[0])]


def _names_install(names, step):
    """The text of a step says that it installs, and names each package."""
    text = step["text"].lower() if step and _is_text(step.get("text")) else ""
    return bool(re.search(r"\b(?:re|un)?install|\bupdat|\bupgrad|\bremov", text)) and all(name.lower() in text for name in names)


SCOPE_RE = re.compile(r"plan|(?:[A-Z][A-Z0-9]*-(?:META-)?)?S(\d+)(?:-(\d+))?")


def _item_scope(item):
    """The numbers of the sprint and the session that an item binds, none for the whole plan. None: the scope has no known form."""
    if not _has(item, "scope"):
        return ()
    form = SCOPE_RE.fullmatch(item["scope"].strip()) if _is_text(item["scope"]) else None
    return tuple(int(n) for n in form.groups() if n) if form else None


def _repo_of(path, up):
    """(place, entry) of the `repos` entry of the config with the longest path at or above this one, or None."""
    root = up["site"].root if up.get("site") else None

    def spelled(text):
        text = text.replace("\\", "/")
        if root and Path(text).drive == "" and Path(root).drive:
            text = re.sub(r"^/([A-Za-z])(?=/|$)", r"\1:", text)  # the form of Git Bash
        # The home folder of another user, or a drive on a system without drives, is no path here, so its text decides.
        full = os.path.expanduser(text)
        if root and (os.path.isabs(full) or not ANCHORED_RE.match(full)):
            return Path(os.path.abspath(os.path.join(root, full)))
        return PurePosixPath(text if ANCHORED_RE.match(text) else posixpath.normpath(text))

    def holds(above, own):
        if not own.is_relative_to(above):
            return False
        rest = own.relative_to(above).parts
        return rest[:1] != ("..",) and bool(above.parts or not rest or not ANCHORED_RE.match(rest[0]))

    own, found = spelled(path or "."), []
    repos = (up.get("config") or {}).get("repos")
    for k, entry in enumerate(repos if isinstance(repos, list) else []):
        if isinstance(entry, dict) and _is_text(entry.get("path")):
            above = spelled(entry["path"])
            if type(above) is type(own) and holds(above, own):
                found.append((len(above.parts), k, entry))
    return max(found, key=lambda row: row[0])[1:] if found else None


def _pattern_re(words):
    """A pattern matches whole words. `*` stands for any text, and a space between quotes belongs to its word."""
    text = " ".join(re.escape(word.replace(" ", "\0")).replace(r"\*", ".*") for word in words)
    return re.compile(rf"(?:^| ){text}(?: |$)", re.DOTALL)


def _joined_words(parts):
    """The words of the commands of one script, with the operators between them. A line end joins like `;`."""
    parts = [part for part in parts if not part.nested]
    return [word for k, part in enumerate(parts, 1) for word in (*part.typed, *([part.after.replace("\n", ";")] if k < len(parts) else []))]


def _bars(command, row, up):
    """(pattern, who forbids it) for each pattern of an item in scope, or of a `repos` entry, that a command matches."""
    task, plan, found = up.get("task"), up.get("plan") or {}, []
    powershell = _is_powershell(row, task)
    scripts = _shell_scripts(command, powershell)
    lines = [_joined_words(script) for script in scripts]

    def hits(patterns, used):
        for pattern in patterns if isinstance(patterns, list) else []:
            own = _shell_scripts(pattern, powershell)[0] if _is_text(pattern) else []
            words = _shell_words(pattern, powershell) or pattern.split() if _is_text(pattern) else []
            if not words:
                continue
            if len(own) > 1:  # the pattern itself joins two commands
                form, texts = _pattern_re(_joined_words(own)), lines
            else:
                form, texts = _pattern_re(words), [one for part in used for one in (part.typed, part.bare, part.plain)]
            if any(form.search(" ".join(word.replace(" ", "\0") for word in one)) for one in texts):
                yield pattern

    if task:
        numbers = tuple(obj.get("number") for obj in (up["sprint"], up["session"]))
    else:  # a fact of a hand-off belongs to the task that makes it
        made_by = TASK_ID_RE.match(row["made_by"].strip()) if _is_text(row.get("made_by")) else None
        numbers = tuple(int(n) for n in made_by.groups()) if made_by else ()
    for item in _rows(plan, "items"):
        scope = _item_scope(item)
        if _has(item, "forbids") and scope is not None and numbers[:len(scope)] == scope:
            found += [(pattern, str(item.get("id"))) for pattern in hits(item["forbids"], [part for script in scripts for part in script])]

    folder = next((obj["folder"] for obj in (row, task or {}) if _is_text(obj.get("folder"))), "")
    entries, held = {}, {}  # the parts of an entry are the keys of a dict, so each part counts once
    for part in (part for script in scripts for part in script):
        opened = [(part.shell, target) for sign, target in part.redirects if "<<" not in sign and not _is_no_file(sign, target) and not target.live]
        for start, path in [(part.folder, ""), *part.named, *opened]:
            place = _in_folder(_in_folder(folder, start), path)
            if place not in held:
                held[place] = _repo_of(place, up)
            repo = held[place]
            if repo:
                entries.setdefault(repo[0], (repo[1], {}))[1][part] = True
    for k, (entry, used) in entries.items():
        found += [(pattern, f"config.repos[{k}]") for pattern in hits(entry.get("forbids"), used)]
    return list(dict.fromkeys(found))


def _lint_bars(command, row, where, errors, up, key="command"):
    """Refuse a command that an item of the plan or a `repos` entry of the config forbids."""
    to = f" to {_numbered_id(up, up['task'])}" if up.get("task") else ""
    errors.extend(f"{where}: '{key}' matches `{pattern}`, which {who} forbids{to}; use another command: {_quoted(command)}"
                  for pattern, who in _bars(command, row, up))


def _joined_replacement(script):
    """A command that deletes or overwrites a path has a neighbour: a command in another entry of its list, or of a list
    around it. The commands of one pipe share an entry. The `read` that feeds a loop, with the test beside it, is no neighbour."""
    fed = {part.list for part in script if part.head and part.bare[:1] == ["read"]}
    entries = {}
    for part in script:
        if part.list in fed and part.head and part.bare and part.bare[0] in ("read", "test", "[", "[["):
            continue
        level, place = part.list, part.place
        while level and place not in entries.setdefault(level, set()):
            entries[level].add(place)
            level, place = level.above, level.place
    alone = set()
    for part in filter(_replaces, script):
        level = part.list
        while level and level not in alone:
            if len(entries.get(level, ())) > 1:
                return True
            alone.add(level)
            level = level.above
    return False


def _lint_shell(typed, kind, where, errors, up, powershell=False):
    """What a runner may not do: a forbidden git verb, a delete that is joined with its check, and an install that nobody asked for."""
    scripts = _shell_scripts(typed, powershell)
    parts = [part for script in scripts for part in script]
    for verb in dict.fromkeys(filter(None, (_forbidden_verb(part.bare, kind) for part in parts))):
        errors.append(f"{where}: 'command' runs `git {verb}`, which rewrites the shared tree or index. The orchestrator stages and commits. "
                      f"To read an earlier state, use `git show <commit>:<path>`: {_quoted(typed)}")
    if any(map(_joined_replacement, scripts)):
        errors.append(f"{where}: 'command' deletes or overwrites a path and is joined with another command by `&&`, `||` or `;`. Give the "
                      f"delete a run of its own, and its check the next one: {_quoted(typed)}")
    if any(names is not None and not _names_install(names, up.get("step") if kind == "run" else None) for names in (_installed(p.bare) for p in parts)):
        errors.append(f"{where}: 'command' installs, updates or removes a package, and no step text asks for it. Run it in a step whose text "
                      f"names the install, such as \"Install pandas.\": {_quoted(typed)}")


def _lint_command(row, kind, where, errors, known, up):
    """One typed command, by its text alone: the slots, the variables, the program and the expected count.

    `kind` is the kind of its object in `SCHEMA_2`. `known` holds the citations that a brace may name, and a check or a run
    of a task may name `{base}` too. `up` holds the objects around it, with "task" and "step" when the command stands in one.
    """
    from lint_verification_gates import _holds_slot
    typed, powershell = row["command"], _is_powershell(row, up.get("task"))
    if kind in ("check", "run") and up.get("task"):
        known = {*known, "base"}  # the run writes the base commit into `{base}`
    command = re.sub(r"(?<!\$)\{([^{}]*)\}", lambda m: "x" if m[1] in known else m[0], typed)
    unknown = re.search(r"(?<!\$)\{(?:fact|claim):[^{}]*\}", command)
    if unknown:
        errors.append(f"{where}: 'command' names {unknown[0]}, which no fact or claim holds: {_quoted(typed)}")
    elif _holds_slot(command):
        errors.append(f"{where}: 'command' holds an open slot, which no fact and no claim fills: {_quoted(typed)}")
    if any(word.strip("\"'`") == "..." for word in command.split()):
        errors.append(f"{where}: 'command' holds a word that is only `...`: {_quoted(typed)}")
    scan = _scan(command, powershell)
    names = scan.names | {name.removeprefix("fact:") for name in known if name.startswith("fact:")}
    # `derive` writes the text of a `text` fact into the command, and this text may read a variable.
    names |= {name for fact in _rows(up["plan"], "facts") if fact.get("kind") == "text" and _is_text(fact.get("value"))
              for name in re.findall(r"\$\{?(?:(?i:env):)?([A-Za-z_]\w*)", fact["value"])}
    names |= {name for name in scan.uses if not powershell and HOST_NAME_RE.fullmatch(name)}
    errors.extend(f"{where}: 'command' uses ${name}, which neither the command nor a fact sets: {_quoted(typed)}"
                  for name in dict.fromkeys(scan.uses) if name not in names and not SHELL_NAME_RE.fullmatch(name))
    word = _program(command, powershell)
    if not scan.parts or (word is not None and not _is_program(word)):
        errors.append(f"{where}: 'command' must open with a program or a script, got {_quoted(typed)}")
    owed, expects = SCHEMA_2[kind].get("expect"), list(_spec_strings(row.get("expect")))
    if owed and (expects or ALWAYS not in owed) and all(re.fullmatch(r"\s*exit \d+\s*", e) for e in expects) and _prints_count(command, powershell):
        errors.append(f"{where}: 'expect' must state the count, for example `= 0`, because the exit code of this program passes a "
                      f"wrong count: {_quoted(typed)}")
    _lint_shell(typed, kind, where, errors, up, powershell)
    _lint_bars(typed, row, where, errors, up)


def _lint_commands(obj, kind, where, errors, known, up):
    """`_lint_command` for each object at or below this one that has a `command`, by the forms of `SCHEMA_2`."""
    if "command" in SCHEMA_2[kind] and _is_text(obj.get("command")):
        _lint_command(obj, kind, where, errors, known, up)
    up = {**up, "step": obj} if kind == "step" else up
    for key, (form, *_clauses) in SCHEMA_2[kind].items():
        below = re.search(r"[\[{](.+)[\]}]", form) if isinstance(form, str) else None
        if below and isinstance(obj.get(key), dict):
            _lint_commands(obj[key], below[1], f"{where}.{key}", errors, known, up)
        elif below:
            for at, row in _located(obj, key, where):
                _lint_commands(row, below[1], at, errors, known, up)


BEFORE_WORDS = ("review", "rehearsal", "condition")
_NUMBER = r"(?:-?\d+(?:\.\d+)?|\{(?:fact|claim):[^{}]+\})"
# The forms of `expect` that a command can meet.
EXPECT_RE = re.compile(rf'exit \d+|(?:=|>=|<=) {_NUMBER}|empty|(?:has|not) ".+"|same as (?:items|base|\{{(?:fact|claim):[^{{}}]+\}})', re.DOTALL)
PUBLISH_RE = re.compile(r"(?<![A-Za-z])(?:push|publish|release|upload)(?![A-Za-z])")


# A cost: one number and one unit without a space, so that the costs of all tasks can be added.
COST_RE = re.compile(r"\d+(?:\.\d+)? ([^\W\d_][^\s\d,;]*|[$\u20ac\u00a3])")
COST_KEYS = ("cost_expected", "cost_per_launch", "cost_total")


def _cost_unit(cost):
    """The unit of a well-formed cost, or None."""
    form = COST_RE.fullmatch(cost.strip()) if _is_text(cost) else None
    return form[1] if form else None


def _lint_costs(effect, where, errors, plan):
    """The three costs of an effect: their form, the unit of the first cost in the plan, and no cost beside `cost_expected: none`."""
    free, owes = _costs_none(effect), effect.get("kind") in ("paid", "live")
    first = next((unit for task in _plan_tasks(plan) for row in _rows(task, "effects") for key in COST_KEYS
                  if (unit := _cost_unit(row.get(key)))), "")
    for key in COST_KEYS:
        cost = effect.get(key)
        if not _is_text(cost) or (free and cost.strip().lower() == "none"):
            continue
        unit = _cost_unit(cost)
        if free and not owes:
            errors.append(f"{where}: '{key}' is {cost.strip()}, and 'cost_expected' is none, which stands for all three costs. Drop '{key}', or type "
                          "the expected cost")
        elif unit is None:
            errors.append(f"{where}: '{key}' must read `<number> <unit>`, such as `3 USD`, with no range, no band and no word such as "
                          f"about, so that the costs of the plan can be added, got {_quoted(cost)}")
        elif unit.lower().removesuffix("s") != first.lower().removesuffix("s"):
            errors.append(f"{where}: '{key}' is in {unit}, and the plan counts its costs in {first}; one plan uses one unit, got {_quoted(cost)}")


def _is_output(word, path, up):
    """A word names an output of a task: by its path, by the end of its path, or by the path of a file in it."""
    key, own = _file_key(word, up), _file_key(path, up)
    return _below(key, own) is not None or (f"/{own}".endswith(f"/{key}") and _same_file(word, path, up))


# The start of a word that hides a folder: a variable of a shell, `~/` or `../`. An option or a sign such as `@` may stand in front of it.
AFAR_RE = re.compile(r"(?:-\w|\w+:(?://)?|[^\w/\\$%~.]+)?(?:(?:\$(?:env:)?\w+|%\w+%)[^/]*|~|(?:\./)*\.\.)/")


def _names_afar(text, path, up):
    """A word of a text ends in the whole path of an output, and it starts with a variable, a command in its place, `~/` or `../`."""
    own = posixpath.normpath(path.replace("\\", "/"))
    # Each sign that would end a word inside the path gives way to one that does not.
    joined = WORD_BREAK_RE.sub("\x01", own)
    text = re.sub(r"`[^`\n]*`(?=/)", "$_", re.sub(r"[\"']", "", text.replace("\\", "/")))
    for _depth in range(2):  # a command may stand inside another one
        text = re.sub(r"\$\([^()]*\)|\$\{\{?[^{}]*\}\}?", "$_", text)
    text = text.replace(own, joined)
    ends = r"(?![\w.-])" if path.endswith(("/", "\\")) else r"(?![\w-]|[./]\w)"
    for word in _words_of(text):
        start = AFAR_RE.match(word)
        rest = posixpath.normpath(word[start.end():]) if start else ""
        found = re.search(rf"(?:^|/)({re.escape(joined)}){ends}", rest)
        # The folder of another session in front of an `Outputs/` path makes it another file.
        folder = re.search(r"(?:^|/)((?:Sprint|Session)-.*)$", rest[:found.end(1)]) if found and is_outputs_path(own) else None
        if found and (not folder or f"/{_file_key(path, up)}".endswith(f"/{folder[1]}")):
            return True
    return False


def _step_files(task, number, up):
    """The outputs of a task that a step reads or names in a command. A step that names none stands for all of them.

    So does a step that names them only behind a folder which nobody can look up, because this may be another file.
    """
    step = _rows(task, "steps")[number - 1]
    paths = [out["path"] for out in _rows(task, "outputs") if _is_text(out.get("path"))]
    texts = [r["command"] for r in _rows(step, "runs") if _is_text(r.get("command"))]
    reads = [r["path"] for r in _rows(step, "reads") if _is_text(r.get("path"))]

    def named(path, text):
        # The second test finds a path with a space, and one behind a colon as in `HEAD:docs/rows.md`.
        return any(_is_output(word, path, up) for word in _words_of(text)) or re.search(rf"(?<![\w./\\-]){re.escape(path)}(?![\w-]|[./\\]\w)", text)

    near = [p for p in paths if any(named(p, text) for text in texts) or any(_is_output(r, p, up) for r in reads)]
    return [p for p in paths if p in near or any(_names_afar(text, p, up) for text in texts + reads)] if near else paths


def _live_checks(task, number, target, up):
    """(check id, command or None, live step) of each check of a live step on the output that this step sends out."""
    tasks, files = _rows(up["session"], "tasks"), _step_files(task, number, up)
    for other in tasks[:_place(task, tasks)]:
        steps = _rows(other, "steps")
        for effect in _rows(other, "effects"):
            live = effect.get("step")
            if effect.get("kind") != "live" or not is_int(live) or not 1 <= live <= len(steps) or (other is task and live == number):
                continue
            if effect.get("target") != target and not any(_same_file(a, b, up) for a in _step_files(other, live, up) for b in files):
                continue
            named = set(_spec_strings(steps[live - 1].get("checks")))
            for criterion in _rows(other, "criteria"):
                name = _criterion_id(criterion, other)
                for k, check in enumerate(_rows(criterion, "checks"), 1):
                    check_id = check["id"] if _is_text(check.get("id")) else f"{name}.{k}"
                    if named & {name, check_id}:
                        yield check_id, check["command"].strip() if _is_text(check.get("command")) else None, live


def _lint_effects(task, where, errors, up):
    """The approval, the cost, the tests before and the undo of each effect of a version 2 task."""
    steps, known = _rows(task, "steps"), _citations(up["plan"], task)
    measured = _fact_ids(up["plan"], task, "measured", "handoff")
    number = task.get("number")
    ids = [_numbered_id(up, {"number": n}) for n in range(1, number + 1)] if is_int(number) else []
    gates = [gate.get("id") for gate in _rows(up["session"], "gates") if gate.get("before") in ids]
    scratch = [str(take.get("name")).replace("\\", "/").rstrip("/") for take in _rows(task, "takes") if take.get("kind") == "scratch"]

    for at, effect in _located(task, "effects", where):
        kind, step, target = effect.get("kind"), effect.get("step"), effect.get("target")
        text = target.strip().replace("\\", "/") if _is_text(target) else ""
        folder = next((s for s in scratch if s and f"{text}/".startswith(f"{s}/")), None)
        if folder and kind in ("delete", "outside write"):
            errors.append(f"{at}: 'target' lies in the scratch folder {folder} of `takes`, so this is no effect; drop the entry")
            continue
        placed = is_int(step) and 1 <= step <= len(steps)
        if is_int(step) and not placed:
            errors.append(f"{at}: 'step' must name a step of the task, 1 to {len(steps)}, got {step}")
        runs = [r["command"] for r in _rows(steps[step - 1], "runs") if _is_text(r.get("command"))] if placed else []
        if placed and kind in RUN_KINDS and (len(runs) > 1 or (not runs and kind != "live")):
            errors.append(f"{at}: step {step} holds {len(runs)} entries in `runs`, and the step of a {kind} effect holds the one run "
                          "that has the effect; give each other command a step of its own")
        _lint_target(target, at, errors, measured)

        foreign = bool(re.search(r"/|\.\w+$", text)) and not re.search(r"\s|://", text) and _outside(text, up)
        owed = [key for key in ("approval", "cost_expected") if (foreign or "://" in text) and kind not in (*RUN_KINDS, "outside write")]
        owed += [key for key in ("undo", "log", "control") if foreign and kind not in ("hook", "settings", "delete")]
        errors.extend(f"{at}: missing required key '{key}': {text} lies outside the repository" for key in owed if not _has(effect, key))
        if _is_text(effect.get("approval")) and effect["approval"] not in gates:
            errors.append(f"{at}: 'approval' must name a gate of this session whose `before` is this task or an earlier one, got "
                          f"{_quoted(effect['approval'])}")
        if kind in ("paid", "live") and _costs_none(effect):
            errors.append(f"{at}: 'cost_expected' must be a cost, because the kind is {kind}, got \"none\"")

        _lint_costs(effect, at, errors, up["plan"])

        conditions = _lint_before(effect, at, errors, known, {**up, "task": task})
        for key in ("undo", "control"):
            text = effect[key] if _is_text(effect.get(key)) else ""
            for command in re.findall(r"`([^`]+)`", text) or ([text] if text and key == "control" else []):
                _lint_bars(command, effect, at, errors, {**up, "task": task}, key)
        if placed and kind == "outside write" and any(PUBLISH_RE.search(command) for command in runs):
            checks = list(_live_checks(task, step, target, up))
            lacking = [(name, live) for name, command, live in checks if command and command not in conditions]
            errors.extend(f"{at}: 'before' lacks a `condition:` with the command of the check {name} of live step {live}, which tests "
                          "the same output" for name, live in lacking)
            if not lacking and len(conditions) < len(checks):
                errors.append(f"{at}: 'before' holds {len(conditions)} `condition:` entries, and the live steps on the same output have "
                              f"{len(checks)} checks")


def _lint_target(target, where, errors, measured):
    """The target of an effect: one known thing, or `{fact:<id>}; none: <what happens>` when a query picks it."""
    if not _is_text(target):
        return
    cited = re.match(r"\{fact:([^{}]+)\}\s*(?:;|$)", target.strip())
    if cited:
        if not re.fullmatch(r"\{fact:[^{}]+\}; none: \S.*", target.strip(), re.DOTALL):
            errors.append(f"{where}: 'target' must read `{{fact:<id>}}; none: <what happens>` when a query picks it, got {_quoted(target)}")
        elif cited[1] not in measured:
            errors.append(f"{where}: 'target' must cite a measured fact, which counts the searched set, got {_quoted(target)}")
    elif re.search(r"\$\{?\w|%\w+%", target):
        errors.append(f"{where}: 'target' holds a shell variable, so nobody knows what the step reaches, got {_quoted(target)}")
    elif re.search(r"\*|\{[^{}]*,[^{}]*\}", target) or ("?" in target and "://" not in target):
        errors.append(f"{where}: 'target' holds a glob, so nobody knows what the step reaches, got {_quoted(target)}")


def _lint_before(effect, where, errors, known, up):
    """The entries of `before`; returns the command of each condition."""
    entries = effect["before"] if _is_texts(effect.get("before")) else []
    found, conditions = set(), []
    for entry in entries:
        word, _colon, text = entry.strip().partition(":")
        text = text.strip()
        if word not in BEFORE_WORDS or not _colon:
            errors.append(f"{where}: 'before' must hold entries that open with review:, rehearsal: or condition:, got {_quoted(entry)}")
            continue
        found.add(word)
        if word == "condition":
            form = re.fullmatch(r"`([^`]+)` expect (.+)", text, re.DOTALL)
            if not form or not EXPECT_RE.fullmatch(form[2].strip()):
                errors.append(f"{where}: a condition of 'before' must read `condition: `<command>` expect <form>`, such as "
                              f"condition: `git diff --quiet` expect exit 0, got {_quoted(entry)}")
                continue
            conditions.append(form[1].strip())
            _lint_command({"command": form[1], "expect": [form[2]]}, "condition", f"{where}.before", errors, known, up)
            continue
        named = re.match(rf"(?:step (\d+)|{TASK_ID_RE.pattern})(?=,\s*\S|$)", text)
        if re.match(r"none\b", text):
            if not re.fullmatch(r"none,\s*\S.*", text, re.DOTALL):
                errors.append(f"{where}: 'before' gives no reason behind `{word}: none`; type `{word}: none, <reason>`")
        elif not named:
            errors.append(f"{where}: 'before' must open `{word}:` with `step <n>` or a task id, or read `none, <reason>`, got {_quoted(entry)}")
        elif named[1] and is_int(effect.get("step")) and effect["step"] > 0 and not 1 <= int(named[1]) < effect["step"]:
            errors.append(f"{where}: 'before' must name a step before step {effect['step']}, got {_quoted(entry)}")
    if entries and effect.get("kind") in RUN_KINDS:
        errors.extend(f"{where}: 'before' lacks an entry `{word}:`, which each {effect['kind']} step owes" for word in BEFORE_WORDS if word not in found)
    return conditions


# What a word of a source or a command can be separated by.
WORD_BREAK_RE = re.compile(r"[\s\"'`;|&<>(),=]+")
# The one form in which an output of the task itself is a source: its state at a commit.
AT_COMMIT_RE = re.compile(r"[^\s{]\S*\s+\S.*\s+at\s+(?:base|[0-9a-f]{7,40}|\{fact:[^{}]+\})", re.DOTALL)
CAP_RE = re.compile(r"\bcap\b(?: of \S+)?")
# Commands that print or compare what was typed, and the words that only order them.
SHELL_WORDS = {"test", "[", "[[", "echo", "printf", "true", "false", ":", "exit", "set", "export", "local", "read", "let", "expr", "cd",
               "if", "then", "else", "elif", "fi", "for", "while", "until", "do", "done", "case", "esac", "]", "]]",
               "Write-Output", "Write-Host"}
# A number that a sentence gives as exact. A word in front of it can make it a limit or a name.
_COUNT = r"(?:\d+|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)"
EXACT_RE = re.compile(rf"(?<![\w./#-]){_COUNT}(?![\w/-]|\.\d)", re.IGNORECASE)
NO_COUNT_RE = re.compile(r"\b(?:least|most|than|up to|under|over|below|above|within|about|around|roughly|approximately|nearly|almost|as many as|as few as|"
                         r"(?:max|min)(?:imum|\.)?(?: number)?(?: of)?|(?:limit|cap) of|exceeds?|exit|code|status|step|version|line|part|phase|check|"
                         r"rule|item|case|gate|level|sprint|session|task|python|section|chapter|page|row|column|table|figure|appendix)\s+$|(?:[<>~\u2264\u2265]|[<>]=)\s*$", re.IGNORECASE)
# A range, a list of names such as "steps 3 and 4", and a number with the words of a limit behind it.
LIMIT_RE = re.compile(rf"(?<![\w./#-]){_COUNT}\s*\u2013\s*{_COUNT}(?![\w/-]|\.\d)|"
                      rf"\b(?:step|line|part|phase|check|rule|item|case|gate|level|sprint|session|task|section|chapter|page|row|column|table|figure)s\s+"
                      rf"{_COUNT}(?:\s*(?:,\s*and|,|and|\u2013)\s*{_COUNT})+\b|"
                      rf"\b(?:between\s+{_COUNT}(?:\s+\w+)?\s+and|from\s+{_COUNT}(?:\s+\w+)?\s+(?:up\s+)?to|{_COUNT}\s+(?:to|or))\s+{_COUNT}\b|"
                      rf"\b{_COUNT}(?:\+(?!\s*\d)|(?:\s+\w+){{0,2}}?\s+(?:or\s+(?:more|fewer|less|above|below|over|under|smaller|larger|bigger|greater|higher|lower|shorter|longer)\b|at\s+(?:the\s+)?(?:most|least)\b(?!\s+\w)))",
                      re.IGNORECASE)
# A list that the plan itself made: a word for a part of the plan, or a field of the spec.
PLAN_LIST_RE = re.compile(rf"(?:the|a|an|all|any|each|every|this|these|its|our|my|same)\s.*|(?:plan|sprint|session|task)s?(?:\[\d*\])?\.\w.*|"
                          rf"(?:outputs|changes|edits|steps|tasks|items|facts|criteria|reads|sessions|sprints)\b(?![./-]).*|{TASK_ID_RE.pattern}.*",
                          re.IGNORECASE | re.DOTALL)


def _words_of(text):
    return [word for word in WORD_BREAK_RE.split(text) if word]


def _is_path_word(word):
    return "/" in word or bool(re.search(r"\.[A-Za-z]\w*$", word)) or "*" in word


def _own_files(task):
    """(path, new) of each file that a task writes, the names of a split included. A new one does not exist before the work."""
    files = []
    for out in _rows(task, "outputs"):
        if _is_text(out.get("path")):
            files.append((out["path"], out.get("action") in ("create", "move")))
            files += [(name, True) for name in _split_paths(out) if name != posixpath.normpath(out["path"].replace("\\", "/"))]
    return files


def _names_file(text, path, up, above=False):
    """A word of the text names this file, or a file in this folder. With `above`, a folder or a glob that covers it counts too."""
    own = posixpath.normpath(path.replace("\\", "/"))
    for word in _words_of(text):
        name = posixpath.normpath(word.replace("\\", "/"))
        if name in (".", "/"):
            if above and name == ".":
                return True
            continue
        covers = f"/{name}/" in f"/{own}" or ("*" in name and fnmatch.fnmatch(own, name))  # something of `own` stands below the folder
        if _same_file(name, own, up) or f"/{own}/" in f"/{name}/" or (above and covers):
            return True
    return False


def _own_evidence(text, task, up):
    """Why a source is the work of the task itself, or None."""
    text = text.strip()
    if AT_COMMIT_RE.fullmatch(text) or CAP_RE.match(text):
        return None
    own = re.escape(_numbered_id(up, task))
    for name in re.findall(r"\{(fact:[^{}]+)\}", text):
        fact = _cited(name, up, task) or {}
        if _is_text(fact.get("made_by")) and re.match(rf"{own}(?!\d)", fact["made_by"].strip()):
            return f"a step of this task makes {{{name}}}"
    for out in _rows(task, "outputs"):
        if any(_is_text(part.get("name")) and part["name"].strip() == text for part in _rows(out, "holds")):
            return f"{text} is a part of an output of this task"
    for path, _new in _own_files(task):
        key = _file_key(path, up)
        for word in _words_of(text):
            if f"{_file_key(word, up)}/".startswith(f"{key}/"):
                return f"{path} is an output of this task"
            if _same_file(word, path, up):
                return f"{path} is an output of this task"
    return None


# The options of a search with a value behind them, by letter and by long name, and the long names of the other letters.
_GREP_LONG = {"count": "c", "recursive": "r", "dereference-recursive": "R", "ignore-case": "i", "invert-match": "v", "word-regexp": "w",
              "line-regexp": "x", "extended-regexp": "E", "fixed-strings": "F", "basic-regexp": "G", "perl-regexp": "P", "files-with-matches": "l",
              "files-without-match": "L", "line-number": "n", "no-filename": "h", "with-filename": "H", "only-matching": "o", "quiet": "q",
              "silent": "q", "no-messages": "s", "text": "a", "null": "Z", "null-data": "z", "byte-offset": "b"}
_GREP_VALUES = {"regexp": "e", "file": "f", "max-count": "m", "after-context": "A", "before-context": "B", "context": "C"}
SEARCHES = {
    "grep": ("efmABCdD", {**_GREP_VALUES, "directories": "d", "devices": "D"}, ("include", "exclude", "exclude-from", "exclude-dir", "label"), _GREP_LONG),
    "rg": ("efmABCgtTjMrEd", {**_GREP_VALUES, "glob": "g", "type": "t", "type-not": "T", "threads": "j", "max-columns": "M", "replace": "r",
                              "encoding": "E", "max-depth": "d"}, ("iglob", "sort", "sortr"),
           {"count": "c", "ignore-case": "i", "smart-case": "S", "case-sensitive": "s", "invert-match": "v", "word-regexp": "w", "line-regexp": "x",
            "fixed-strings": "F", "files-with-matches": "l", "line-number": "n", "no-line-number": "N", "no-filename": "I", "with-filename": "H",
            "only-matching": "o", "quiet": "q", "text": "a", "multiline": "U", "pcre2": "P", "hidden": ".", "unrestricted": "u", "follow": "L"}),
    "git": ("efmABC", _GREP_VALUES, ("max-depth", "threads"), {**_GREP_LONG, "name-only": "l"}),
}


def _search_words(words, kind):
    """(the options in one spelling each with its value, the files) of a search. The pattern is in neither."""
    letters, valued, others, plain = SEARCHES[kind]
    flags, files, operands, given, rest = [], [], [], False, iter(words)

    def take(letter, value):
        nonlocal given
        given = given or letter in ("e", "f")
        if letter == "f":
            files.append(value)
        flags.append(f"-{letter}" if letter in ("e", "f") else f"-{letter}{value}")

    for word in rest:
        name, equals, value = word[2:].partition("=")
        if word == "--":
            operands += [w.outer for w in rest]
        elif not re.match(r"-.", word):
            operands.append(word.outer)
        elif word.startswith("--"):
            if name in valued:
                take(valued[name], value if equals else next(rest, ""))
            elif name in others:
                flags.append(f"--{name}={value if equals else next(rest, '')}")
            else:
                flags.append(f"-{plain[name]}" if name in plain and not equals else str(word))
        else:
            for k, letter in enumerate(word[1:], 2):
                if letter in letters:
                    take(letter, word[k:] or next(rest, ""))
                    break
                flags.append(f"-{letter}")
    return flags, files + operands[0 if given else 1:]


def _counted_by(command, powershell=False):
    """What a command counts: for each program its name with its wrappers, its options and its other words, without a bare number."""
    counted = []

    def spelled(path):
        return posixpath.normpath(path.replace("\\", "/") if powershell else path)

    for part in _scan(command, powershell).parts:
        program, *words = part.bare or [w for w in part.words if not ASSIGN_RE.match(w)] or [""]
        read = [target.outer for sign, target in part.redirects if "<" in sign and not _is_stream(sign, target)]
        if program in ("true", ":") or not (program or read):
            continue
        front, kind = [w.outer for w in part.front if not re.fullmatch(r"\d+", w)], "rg" if program == "rg" else "grep"
        if program == "git" and words[:1] == ["grep"]:
            front, kind, words = [*front, "git"], "git", words[1:]
            program = "grep"
        if program in _SEARCHES:
            flags, others = _search_words(words, kind)
        else:
            flags = [w.outer for w in words if w.startswith("-")]
            others = [w.outer for w in words if not w.startswith("-") and not re.fullmatch(r"\d+", w)]
        counted.append((" ".join([*front, program]), sorted(flags), sorted(map(spelled, others + read))))
    return counted


def _counts_alike(command, other, folder, powershell=False):
    """Two commands have the same programs, flags and paths. `folder` is where the first one runs, when it is not the project
    root. The shell of the first one reads both, because a fact names no shell."""
    one, two = _counted_by(command, powershell), _counted_by(other, powershell)
    if folder and len(one) == len(two):
        one = [(program, flags, sorted(w if w in theirs else posixpath.normpath(posixpath.join(folder, w)) for w in words))
               for (program, flags, words), (_p, _f, theirs) in zip(one, two, strict=True)]
    return one == two


def _judges_nothing(command, powershell=False):
    """The command holds only shell words and literals: no path, and no program that reads the repository."""
    parts = _scan(command, powershell).parts
    for part in parts:
        bare = part.bare
        if bare and bare[0] not in SHELL_WORDS and not bare[0].startswith("(("):
            return False
        if any(sign.endswith("<") and "<<" not in sign for sign, _target in part.redirects):
            return False
        texts = [word.outer for word in part.words] + [target.outer for _sign, target in part.redirects]
        if any(_is_path_word(piece) for text in texts for piece in _words_of(text)):
            return False
        # An operand of a file test, such as `test -e Makefile`, is a path without a mark of its own.
        if bare[:1] in (["test"], ["["], ["[["]) and any(
                re.fullmatch(r"-(?:[a-hkprstuwxGLNOS]|nt|ot|ef)", word) and after not in ("]", "]]") for word, after in pairwise(bare)):
            return False
    return bool(parts)


def _is_measured(check, up):
    """The check judges a live, paid, single or repeated run, whose figures nobody can fix before the run."""
    return _has(check, "record_rule") or _once(check, up) or _repeated(check, up)


def _names_wish(source, plan, kinds=ITEM_KINDS):
    """A source names an item of the plan of one of these kinds. A version 1 plan holds no items, so there the form of an id counts."""
    text = re.sub(r"\{[^{}]*\}", " ", source)
    if plan.get("spec_version") != 2:
        return bool(re.fullmatch(r"[A-Za-z]+-?\d+(?:[:,;]\s.*)?", text.strip(), re.DOTALL))
    return any(item.get("kind") in kinds and _is_text(item.get("id"))
               and re.search(rf"(?<![\w./#-]){re.escape(item['id'].strip())}(?![\w/-]|\.\w)", text) for item in _rows(plan, "items"))


def _types_figure(check, up):
    """`expect` holds a number other than 0 that a person typed, in the entry itself or in the fact or the claim that it cites."""
    names = [name for entry in _spec_strings(check.get("expect")) for name in re.findall(r"^\s*[<>]?= \{((?:fact|claim):[^{}]+)\}", entry)]
    rows = [row for name in names if (row := _cited(name, up, up["task"])) and not _cites_zero(name, up, up["task"])]
    return _typed_count(check, up) or any(not _is_text(row.get("command")) for row in rows)


def _counts_text(check, up):
    """The check counts something in a text, such as the headings of a report: its command runs nothing, each number is exact, and
    a file part gives it. A lower or an upper limit is a figure of the run, also when a search reads it from a log."""
    command, source = check.get("command"), check.get("expect_from")
    first = source.split()[0] if _is_text(source) else ""
    return (_is_text(command) and not _executes(command, _is_powershell(check, up["task"])) and _is_path_word(first) and not first.startswith("{")
            and not any(re.match(r"\s*[<>]=", entry) for entry in _spec_strings(check.get("expect"))))


def _lint_measured(check, where, errors, up, criterion):
    """A figure decides over a measured run only when a requirement or an exit criterion of the plan asks for it."""
    if criterion.get("strength") == "report" or not _is_measured(check, {**up, "criterion": criterion}) or not _types_figure(check, up) or _counts_text(check, up):
        return
    source = check.get("expect_from")
    if not (_is_text(source) and _names_wish(source, up["plan"], ("requirement", "exit criterion"))):
        errors.append(f"{where}: 'expect' lets a figure of a measured run decide whether the work passes, and 'expect_from' names no item of the "
                      "kind requirement or exit criterion. Name the item that asks for it, such as `R2`, or give the criterion "
                      f"`strength: report`, so that the value is only printed, got {_quoted(source)}")


# The kinds of record that a rule must mention: the words of an error, the word that the rule must hold, and the forms that name such a record.
_NO_OUTPUT = r"\b(?:no|without(?:\s+(?:any|an?))?)\s+(?:output|results?|answers?|records?|data|content|text|reply)\b"
_ODD = r"(?:wrong|bad|false|invalid|incorrect|unexpected|mismatched|different|another|other(?!\s+than\b))"
RECORD_KINDS = (
    ("missing", r"\bmissing\b", rf"\bmissing\b|{_NO_OUTPUT}"), ("empty", r"\bempty\b", r"\bempty\b"), ("double", r"\bdoubled?\b", r"\bdoubled?\b"),
    ("of a wrong version", r"\bversions?\b", rf"\b{_ODD}\s+versions?\b|^versions?$"),
    ("not exercised", r"\bnot[\s-]+exercised\b", r"\bnot[\s-]+exercised\b"),
)
_SETTINGS = r"(?:settings?|inputs?|switch(?:es)?|flags?|options?|arguments?|parameters?|config(?:uration)?s?)\b"
_SETTING = rf"\b{_SETTINGS}"
# The odd word stands in front of the setting, with one word between them at most, or behind it as in "a run whose flag is wrong".
WRONG_SETTING = rf"\b{_ODD}\s+(?:(?!than\b|and\b|or\b)\w+\s+)?{_SETTINGS}|{_SETTING}\s+(?:(?:is|are|was|were)\s+{_ODD}\b|differs?\b|does\s+not\s+match\b)"
_KIND_FORM = "|".join(form for _name, _word, form in RECORD_KINDS)
BAD_RECORD_RE = re.compile(rf"(?<!\bnot )(?<!\bnon-)(?<!\bno )(?:{_KIND_FORM})", re.IGNORECASE)
WRONG_SETTING_RE = re.compile(rf"(?<!\bnot )(?<!\bno )(?:{WRONG_SETTING})", re.IGNORECASE)

# The words of a clause. A clause goes on with the kind of the one before it when it opens with a pronoun, a word for the record or its
# result, or a verb. A clause that opens with another subject speaks of something else.
_RECORDS = r"(?:records?|runs?|cases?|ones?|outputs?)"
_RESULTS = r"(?:values?|results?|scores?|marks?|rates?|points?|grades?|verdicts?|outcomes?)"
_AUX = (r"(?:is|are|was|were|be|been|being|do|does|did|has|have|must|may|might|can|could|will|would|shall|should|also|always|never|not|cannot|don't|doesn't|"
        r"then|still|simply|just|therefore|thus|to|by|mean|it|they|them)")
_GIVE = (r"(?:count|scor|treat|mark|rat|grad|us|enter|earn|receiv|add|contribut|weigh|becom|equal|set)(?:e|s|es|ed|d|ing)?|gets?|got|getting")
_READ = r"(?:read|record|log|report|tak|regard|consider|class|judg|giv|return|yield)(?:e|s|es|ed|d|en|n|ing)?|classif(?:y|ies|ied)|took|gave"
_FILL = rf"(?:(?:it|them|this|that|these|the|a|an|its|their|such|each|every|all|any|in|of|as|for|with|or|bad|{_RECORDS}|{_RESULTS}|mean|average|total)\s+|(?:{_KIND_FORM}|{WRONG_SETTING})\s+){{0,9}}?"
_UNIT = r"(?:points?|scores?|percent)"
# What may stand behind a value that alone is the action: its unit, and what the value is for.
_THE = r"(?:the|this|that)"
_BEHIND = (rf"(?:\s*%|\s+{_UNIT})?(?:\s+(?:in|for|to|of)\s+(?:it|{_THE}\s+(?:(?:run|record|case|work|task|check|criterion|session|mean|average|total|sum)|{_RESULTS})))*")
_TAIL = (rf"(?=\W*$|\s+(?:{_UNIT}|(?:in|for|to)\s+(?:it|{_THE})|of\s+(?:it|{_THE}\s+(?:run|record|case|work|task|check))|by|on|or|today)\b|\s*%)")
_ZERO, _FAIL = rf"(?:0(?:\.0+)?(?!\.?\d)|zero){_TAIL}", rf"(?:fail(?:s|ed|ures?)?)(?:\s+(?:runs?|records?|checks?))?{_TAIL}"
_IS = r"(?:is|are|was|were|means?|equals?|becomes?)\s+(?:then\s+|always\s+|also\s+)?(?:an?\s+|the\s+)?"
_WORK = r"(?:the|this|that|its)\s+(?:run|work|check|task|test|criterion|session)|it|them"
CLAUSE_RE = re.compile(r"\s*(?:,\s|[()]|\b(?:and|but|while|whereas|then|so)\s)\s*", re.IGNORECASE)
LABEL_RE = re.compile(r"\s*(?::(?=\s|$)|[-=]+>|\u2192|=|\||\s[-\u2013\u2014]+\s)\s*")
CONDITION_RE = re.compile(r"\b(when(?:ever)?|if|unless|until|once|because|since|where|as soon as|as long as)\b.*", re.IGNORECASE | re.DOTALL)
PRONOUN_RE = re.compile(r"(?:it|they|this|these|those|them|such)\b", re.IGNORECASE)
GOES_ON_RE = re.compile(rf"(?:or\s+)?(?:{PRONOUN_RE.pattern}|(?:(?:the|its|their|each|every|that)\s+)?(?:{_RECORDS}|{_RESULTS})\b(?!\s+(?:that|which|whose|with|without)\b)|"
                        rf"which\b|{_AUX}\b|(?:{_GIVE}|{_READ}|makes?|making|lets?|fails?|failed)\b)", re.IGNORECASE)
NEW_SUBJECT_RE = re.compile(rf"(?:only\s+)?(?:an?|the|any|each|every|all|other|another|our|no|nothing|{_RECORDS}|answers?|{_ODD}|right|failed)\b", re.IGNORECASE)
# A verb that somebody denies: "never counts", "must not be read", "do not drop or count", "instead of counting".
_DENIAL = r"(?:\b(?:not(?![\s-]+exercised)|never|cannot|neither|nor|without|instead\s+of|rather\s+than)\b|n't\b)"
DENIED_RE = re.compile(rf"{_DENIAL}(?:(?:\s+\w+){{1,4}}\s+n?or)?(?:\s+{_AUX})*\s*$", re.IGNORECASE)
DENIES_RE = re.compile(rf"(?:none|nothing|nobody|neither)\b|no\s+(?:\w+\s+)*?{_RECORDS}\b", re.IGNORECASE)
# The verb of a clause that only describes the record: "a file that counts 0", "a file whose result is 0".
DESCRIBES_RE = re.compile(r"\S\s+(?:that|which|who|whose(?:\s+(?!is\b|are\b|was\b|were\b)\w+){1,3})\s+$", re.IGNORECASE)
AGAIN_RE = re.compile(r"\b(?:again|rerun|repeat(?:ed)?|drop(?:ped)?|discard(?:ed)?|ignored?|remove[d]?)\b", re.IGNORECASE)


def _gives(value, read, more=""):
    """The pattern of a verb that gives a record this value, in the group "verb", or that says it is this value, in the group "is".

    `read` is the pattern of the words between a verb such as `read` or `give` and the value. Such a verb alone may describe the record."""
    subject = rf"(?:^|\b(?:{PRONOUN_RE.pattern}|{_RECORDS}|{_RESULTS}|{_KIND_FORM}{more})\s+)"
    return re.compile(rf"\b(?P<verb>(?:{_GIVE})\s+{_FILL}(?:as\s+|for\s+|to\s+|of\s+|at\s+)?(?:an?\s+|the\s+)?{value}|"
                      rf"(?:{_READ})\s+{read}(?:an?\s+|the\s+)?{value})|{subject}(?P<is>{_IS}{value})", re.IGNORECASE)


GIVES_0_RE = _gives(_ZERO, rf"(?:{_FILL}(?:as|to|for|of)|it|them|{_RESULTS})\s+")
GIVES_FAIL_RE = _gives(_FAIL, rf"(?:{_FILL}(?:as|to|for)\s+)?", f"|{WRONG_SETTING}")
IS_0_RE = re.compile(rf"(?:as\s+)?(?:(?:the\s+|its\s+|an?\s+)?{_RESULTS}\s+(?:of\s+)?)?(?:an?\s+)?{_ZERO}{_BEHIND}", re.IGNORECASE)
IS_FAIL_RE = re.compile(rf"(?:an?\s+|the\s+)?{_FAIL}{_BEHIND}", re.IGNORECASE)
MAKES_FAIL_RE = re.compile(rf"\b(?P<verb>fail(?:s|ed)?\s+(?:{_WORK})\b|(?:makes?|making|lets?)\s+(?:{_WORK})\s+(?:an?\s+)?{_FAIL})", re.IGNORECASE)
ENDS_FAILED_RE = re.compile(r"(?P<verb>\bfails|\b(?:has|have)\s+failed)\W*$", re.IGNORECASE)


def _clauses(rule):
    """(number of the sentence, clause, a label stands in front of it, it is a label itself, the sentence behind it) for each clause
    of a record rule. A label is a text in front of a sign such as a colon."""
    for number, sentence in enumerate(re.split(r"[;\n]|\.(?:\s|$)", re.sub(r"[*`\"]", "", rule))):
        breaks = sorted((hit.start(), hit.end(), form is LABEL_RE) for form in (CLAUSE_RE, LABEL_RE) for hit in form.finditer(sentence))
        begin, labelled = 0, False
        for stop, following, label in [*breaks, (len(sentence), len(sentence), False)]:
            clause = sentence[begin:stop].strip(" -+\t")
            if clause:
                yield number, clause, labelled, label, sentence[stop:]
                labelled = label
            begin = max(begin, following)


def _acts(clause, forms):
    """A verb of the clause gives this value. A verb behind a denial or in a description of the record gives none."""
    return any(not DENIED_RE.search(clause[:at]) and not DESCRIBES_RE.search(clause[:at])
               for form in forms for hit in form.finditer(clause)
               for at in [hit.start("verb") if hit["verb"] else hit.start("is")])


def _record_faults(rule):
    """The faults of a record rule: "0" when the action of a bad record gives the value 0, "FAIL" when that of a wrong setting is a FAIL.

    The rule is cut into clauses. A clause names the kind of a record, and its verb is the action, as in `empty: run it again` or
    "a missing record is dropped". A clause without a kind goes on with the kind before it. An unknown action is no fault.
    """
    faults, last, kinds, denied, condition = [], None, set(), False, False
    for number, clause, labelled, label, rest in _clauses(rule):
        own = CONDITION_RE.sub("", clause).strip()
        named = "" if re.match(r"unless\b", clause, re.IGNORECASE) else re.sub(r"\bunless\b.*", "", clause, flags=re.IGNORECASE)
        found = {"0"} if BAD_RECORD_RE.search(named) else set()
        found |= {"0", "FAIL"} if WRONG_SETTING_RE.search(named) else set()
        bare = labelled or condition  # behind a label or a condition the value alone is the action
        goes_on = bool(GOES_ON_RE.match(own)) and (number == last or bool(PRONOUN_RE.match(own)))
        goes_on = goes_on or (number == last and bare and bool(IS_0_RE.match(own) or IS_FAIL_RE.match(own)))
        inherits = denied and number == last and bool(re.match(r"n?or\b", own, re.IGNORECASE))
        if found:
            kinds = found
        elif not goes_on and (number != last or label or NEW_SUBJECT_RE.match(own)):
            kinds = set()
        denied = inherits or bool(re.search(_DENIAL, own, re.IGNORECASE))
        condition, last = bool(clause) and not own, number
        if not kinds or not (found or goes_on) or inherits or DENIES_RE.match(own):
            continue
        if "0" in kinds and (_acts(own, [GIVES_0_RE]) or (bare and IS_0_RE.fullmatch(own))):
            faults.append("0")
        if "FAIL" in kinds and (_acts(own, [GIVES_FAIL_RE, MAKES_FAIL_RE]) or (bare and IS_FAIL_RE.fullmatch(own))
                                or (_acts(own, [ENDS_FAILED_RE]) and not AGAIN_RE.search(rest))):
            faults.append("FAIL")
    return faults


def _lint_records(check, where, errors):
    """The rule on the records of a measured run: each record that does not count, and the run with a wrong setting."""
    if is_int(check.get("repeats")) and check["repeats"] < 1:
        errors.append(f"{where}: 'repeats' must be 1 or more, the number of runs that the result needs, got {check['repeats']}")
    if not _is_text(check.get("record_rule")):
        return
    rule = check["record_rule"]
    lacking = [name for name, word, _form in RECORD_KINDS if not re.search(word, rule, re.IGNORECASE)]
    if lacking:
        errors.append(f"{where}: 'record_rule' does not say what happens to a record that is {', '.join(lacking)}. Name each case in these words, "
                      f"such as `empty: run it again`, got {_quoted(rule)}")
    if not re.search(_SETTING, rule, re.IGNORECASE):
        errors.append(f"{where}: 'record_rule' does not say what happens to a record with a wrong setting or input, and how the reader tells it from "
                      f"a failed run, such as `wrong setting: drop it, the header shows it`, got {_quoted(rule)}")
    faults = _record_faults(rule)
    form = "Write each case as `<case>: <action>`, such as"
    if "0" in faults:
        errors.append(f"{where}: 'record_rule' lets a record that does not count read as 0, which changes the result. {form} "
                      f"`empty: run it again`, got {_quoted(rule)}")
    if "FAIL" in faults:
        errors.append(f"{where}: 'record_rule' counts a run with a wrong setting as a FAIL, and such a run tested nothing. {form} "
                      f"`wrong setting: drop it`, got {_quoted(rule)}")


def _lint_source(row, where, errors, up, task, criterion=None):
    """The source of the number in `expect` of a check, or of a run when `criterion` is None. `_keys` tested that it is given."""
    known = _citations(up["plan"], task)
    numbers = [name for entry in _spec_strings(row.get("expect")) for name in re.findall(r"^\s*(?:[<>]?=|same as) \{((?:fact|claim):[^{}]+)\}", entry)]
    source, computed, single = row.get("expect_from"), False, None
    measured = criterion is not None and _is_measured(row, {**up, "criterion": criterion})
    if _is_text(source):
        own = _own_evidence(source, task, up)
        head = re.split(r"[:,;]\s", source.strip(), maxsplit=1)[0]  # the words behind it explain the source
        flat = re.sub(r"\{(?:fact|claim):[^{}]+\}", "@", head)
        if any(_has(out, "cap") for out in _rows(task, "outputs")):
            flat = CAP_RE.sub("@", flat)
        if criterion is not None and (_has(criterion, "items") or _has(criterion, "items_from")):
            flat = re.sub(r"\bitems\b", "@", flat)
        first = source.split()[0]
        formed = "@" in flat and re.fullmatch(r"[@\d.\s()+\-*/x]+", flat)
        if own:
            errors.append(f"{where}: 'expect_from' names the work of the task itself, because {own}. Name a source outside the task, or "
                          f"`<path> <part> at <commit>`, such as `docs/guide.md ## Rows at base`, got {_quoted(source)}")
        elif not formed and not (measured and _names_wish(source, up["plan"])) and not (_is_path_word(first) and not first.startswith("{") or first.startswith("{plugin_root}/")):
            errors.append(f"{where}: 'expect_from' must be {'' if criterion is None else '`items`, '}a fact, a claim, a file part, or arithmetic "
                          f"on them, such as `{{fact:rows_before}} + 2`, got {_quoted(source)}")
        computed = bool(formed and re.search(r"[-+*/x]", flat))
        single = re.fullmatch(r"\{((?:fact|claim):[^{}]+)\}", head)
        numbers += re.findall(r"\{((?:fact|claim):[^{}]+)\}", source)
    for name in dict.fromkeys(numbers):
        if name not in known:
            errors.append(f"{where}: 'expect' names {{{name}}}, which no fact or claim holds")
    if computed or not _is_text(row.get("command")):
        return
    counts = [name for entry in _spec_strings(row.get("expect")) for name in re.findall(r"^\s*[<>]?= \{((?:fact|claim):[^{}]+)\}", entry)]
    for name in dict.fromkeys(counts + ([single[1]] if single else [])):
        other = (_cited(name, up, task) or {}).get("command")
        # A fact is measured from the project root, and a claim from the folder of the task.
        folder = row.get("folder") or (task.get("folder") if name.startswith("fact:") else None)
        if _is_text(other) and not _counts_alike(row["command"], other, folder if _is_text(folder) else None, _is_powershell(row, task)):
            errors.append(f"{where}: 'expect' takes its number from {{{name}}}, whose command has another program, flag or path, so it counts "
                          f"something else: {_quoted(other)} against {_quoted(row['command'])}. State the arithmetic in 'expect_from', such as "
                          f"`{{{name}}} + 2`, or give the command a fact of its own")


# The endings of a file that a program executes as it stands.
EXECUTED = {".ipynb", ".sql", ".py", ".sh", ".bash", ".zsh", ".ps1", ".bat", ".cmd", ".js", ".mjs", ".cjs", ".ts", ".rb", ".pl", ".php", ".r", ".lua"}
# Programs that read, compare or format a file and run nothing of it.
READERS = {*SHELL_WORDS, *_SEARCHES, *FILTERS, "cd", "pwd", "ls", "dir", "wc", "find", "diff", "cmp", "comm", "uniq", "stat", "file", "less", "more", "nl", "od",
           "xxd", "du", "jq", "yq", "git", "touch", "cp", "mv", "rm", "mkdir", "cksum", "md5sum", "sha1sum", "sha256sum", "py_compile", "compileall", "json.tool",
           "tokenize", "ruff", "flake8", "pylint", "mypy", "pyright", "black", "isort", "pycodestyle", "bandit", "eslint", "prettier", "tsc", "shellcheck", "shfmt",
           "sqlfluff", "sqlfmt", "nbqa", "nbstripout", "select-string", "get-content", "get-item", "get-childitem", "get-filehash", "test-path",
           "compare-object", "measure-object", "resolve-path", "write-output", "write-host", "invoke-scriptanalyzer"}
# The option with which an interpreter tests the syntax only.
SYNTAX_ONLY = {"node": ("--check", "-c"), "php": ("-l",), "ruby": ("-c",), "perl": ("-c",), **dict.fromkeys(SHELLS, ("-n",))}
# Programs that start the program behind them: the verbs in front of it, or none, and the options with a value behind them.
LAUNCHERS = {
    "npx": ((), {"-p", "--package"}), "bunx": ((), {"-p", "--package"}), "uvx": ((), {"-p", "--from", "--with"}),
    "uv": ((("run",), ("tool", "run")), {"-p", "--from", "--with", "--with-editable", "--with-requirements", "--env-file", "--extra", "--group", "--only-group", "--package"}),
    "poetry": ((("run",),), {"-P"}), "pipenv": ((("run",),), {"--pypi-mirror"}), "pipx": ((("run",),), {"--spec", "--pip-args"}),
    "hatch": ((("run",),), {"-e", "--env", "-p"}), "pnpm": ((("exec",), ("dlx",), ("run",)), {"-F"}), "npm": ((("exec",),), {"-w", "--workspace", "-p", "--package"}),
    "yarn": ((("exec",), ("dlx",)), {"-p", "--package"}),
}
# The options of an interpreter that take the next word as their value.
PYTHON_VALUES = re.compile(r"-[WX]")


def _behind_options(words, valued):
    """The words from the first one that is neither an option nor the value of one."""
    k = 0
    while k < len(words) and words[k].startswith("-"):
        if words[k] == "--":
            return words[k + 1:]
        k += 2 if words[k] in valued else 1
    return words[k:]


def _launched(words):
    """The words from the program on that a launcher such as `uv run` starts, without a version such as that of `ruff@0.16`."""
    while words and words[0] in LAUNCHERS:
        verbs, own = LAUNCHERS[words[0]]
        valued = FRONT_VALUES | own
        rest = _behind_options(words[1:], valued)
        if verbs:
            verb = next((verb for verb in verbs if tuple(rest[:len(verb)]) == verb), None)
            if verb is None:
                return words
            rest = _behind_options(rest[len(verb):], valued)
        words = [re.sub(r"(?<=.)@.*", "", word) if k == 0 else word for k, word in enumerate(rest)]
    return words


def _executes(command, powershell=False):
    """A program of the command does more than read text, so it can run a file. An unknown program counts."""
    for part in _scan(command, powershell).parts:
        words = _launched(list(part.bare))
        python = bool(words) and re.fullmatch(r"py(?:thon)?[\d.]*", words[0]) is not None
        valued = PYTHON_VALUES if python else SHELL_VALUES if words and words[0] in SHELLS else None
        operand = next((k for k in range(1, len(words)) if not words[k].startswith("-") and not (valued and valued.fullmatch(words[k - 1]))), len(words))
        front = words[1:operand]
        if python and words[operand - 1] == "-m":
            words, front = words[operand:], []
        if not words or words[0].startswith("((") or words[0].lower() in READERS:
            continue
        if words[0] in SHELLS and any(re.fullmatch(r"-[a-z]*c|-command", word, re.IGNORECASE) for word in front):
            continue  # the scan holds the commands of its script too
        # Behind a script `--version 2` is an argument of its own, and only pytest knows `--co`.
        interprets = python or words[0] in SYNTAX_ONLY
        if "--help" in words or words[-1] == "--version" or (interprets and "--version" in front) or set(SYNTAX_ONLY.get(words[0], ())) & set(front):
            continue
        tester = next((k for k, word in enumerate(words) if word in ("pytest", "py.test")), len(words))
        if {"--collect-only", "--co"} & set(words[tester:]):
            continue
        if "nbconvert" in words[0] + " ".join(words[1:2]) and "--execute" not in words:
            continue
        return True
    return False


# The options behind which a test runner takes the name of a test.
SELECTS = {"-k", "-t", "-g", "-run", "--run", "--test", "--tests", "--grep", "--filter", "--testNamePattern"}


def _names_part(text, part):
    """The name of a part stands in a text as a word of its own."""
    return re.search(rf"(?<!\w){re.escape(part)}(?!\w)", text) is not None


def _runs_part(command, part, powershell=False):
    """A command names a part. The first plain word behind a program is its verb, as in `npm run build`, and names none."""
    for one in _scan(command, powershell).parts:
        words = _launched(list(one.bare))
        verb = next((k for k in range(1, len(words)) if not words[k].startswith("-")), None)
        if any(_names_part(word, part) and not (k == verb and word == part and words[k - 1] not in SELECTS) for k, word in enumerate(words)):
            return True
    return False


def _lint_executed(task, where, errors, up):
    """Each output that a program executes owes a check that runs it, or a criterion that says why nothing can."""
    criteria, files = _rows(task, "criteria"), [path for path, _new in _own_files(task)]
    for at, out in _located(task, "outputs", where):
        path = out.get("path")
        if not _is_text(path) or out.get("action") not in ("create", "edit"):
            continue
        endings = out["endings"] if path.endswith("/") and _is_texts(out.get("endings")) else [Path(path).suffix]
        if not EXECUTED & {ending.lower() for ending in endings}:
            continue
        changes = [change for change in _rows(task, "changes") if any(o is out for o in _home_outputs(change, task, up))]
        serves = {row.get("criterion") for row in [*_rows(out, "holds"), *changes] if _is_text(row.get("criterion"))}
        parts = [str(name).split("(")[0].strip() for name in [*(p.get("name") for p in _rows(out, "holds")), *(c.get("new") for c in changes)]
                 if _is_text(name)]
        own = [path, *_split_paths(out)]

        def named(text, own=own):
            return any(_names_file(text, name, up, above=True) for name in own)

        def proven(entry, parts=parts):
            """An entry of `proves` names the output, or a part of it and no other file of the task."""
            return named(entry) or (any(part and _names_part(entry, part) for part in parts) and not any(_names_file(entry, name, up) for name in files))

        settled = False
        for criterion in criteria:
            linked = len(criteria) == 1 or _criterion_id(criterion, task) in serves
            for check in _rows(criterion, "checks"):
                command = check["command"] if _is_text(check.get("command")) else _claimed_command(check, up) or ""
                proves, powershell = list(_spec_strings(check.get("proves"))), _is_powershell(check, task)
                spoken = [name for name in files if command and _names_file(command, name, up, above=True)]
                # A test file that the task writes stands for the modules of the same criterion.
                speaks = any(map(proven, proves)) or (command and (named(command) or any(part and _runs_part(command, part, powershell) for part in parts))) or (
                    linked and not proves and (not spoken or any(path_kind(name) == "code" for name in spoken)))
                settled = settled or bool(speaks and ((command and _executes(command, powershell))
                                                      or _has(criterion, "static_because")))
            settled = settled or (linked and _has(criterion, "static_because"))
        if not settled:
            errors.append(f"{at}: no check runs {path}, and a program executes it, so a search of its text proves nothing about its result. Add a check "
                          "whose program runs it on a named input and whose command or `proves` names it, such as `python -m pytest "
                          "tests/test_load.py`, or say in `static_because` of its criterion why nothing can run it")


def _lint_criteria(task, where, errors, up):
    """The criteria of a version 2 task: the evidence of each check, the full lists and the accepted endings."""
    from plan_lint_rules import earlier_state, searched_texts, stored_values
    up = {**up, "task": task}
    for at, criterion in _located(task, "criteria", where):
        for spot, check in _located(criterion, "checks", at):
            _lint_check(check, spot, errors, up, criterion)
            searched_texts(check, spot, errors, up)
            earlier_state(check, spot, errors, {**up, "criterion": criterion})
        _lint_members(criterion, at, errors, up)
        _lint_endings(criterion, at, errors, up)
        if _is_text(criterion.get("static_because")) and len(criterion["static_because"].split()) < 2:
            errors.append(f"{at}: 'static_because' must say why nothing can run the output, such as \"No database stands on this machine\", got "
                          f"{_quoted(criterion['static_because'])}")
        if _is_all_absence(criterion, up):
            errors.append(f"{at}: each check expects `empty`, `not`, 0 or an upper limit, which an empty file and a wrong path meet too. Add a "
                          "check that something is present, such as `>= 1` or `has \"<text>\"`")
    # A criterion with the strength `report` refuses nothing, and before `derive` a check has no kind.
    checks = [(criterion, check) for criterion in _rows(task, "criteria") for check in _rows(criterion, "checks")]
    if _rows(task, "outputs") and checks and all(_has(check, "kind") for _criterion, check in checks) and not any(
            check["kind"] == "work" and criterion.get("strength") != "report" for criterion, check in checks):
        errors.append(f"{where}: each check of the task passes on the tree that the task receives, so its gates pass with no work done. Add a check "
                      "with `fails_on: today`, in a criterion that is no `report`")
    _lint_executed(task, where, errors, up)
    stored_values(task, where, errors, up)
    for at, change in _located(task, "changes", where):
        own = _own_evidence(change["keeps_from"], task, up) if _is_text(change.get("keeps_from")) else None
        if own:
            errors.append(f"{at}: 'keeps_from' names the work of the task itself, because {own}. Name a source outside the task, or "
                          f"`<path> <part> at <commit>`, got {_quoted(change['keeps_from'])}")


def _is_all_absence(criterion, up):
    """Each check of a criterion expects that something is absent or small, and none that something is there.

    `exit 0` beside `not` or a limit says that the program ran through. Beside an empty result, and alone with another code, it says no more.
    """
    def nothing(entry):
        form = re.fullmatch(r"[<>]?= (?:0+(?:\.0+)?|\{((?:fact|claim):[^{}]+)\})", entry)
        return entry == "empty" or bool(form and (not form[1] or _cites_zero(form[1], up, up["task"])))

    def absent(check):
        entries = [entry.strip() for entry in _spec_strings(check.get("expect"))]
        results = [entry for entry in entries if not re.fullmatch(r"exit \d+", entry)]
        small = [entry for entry in results if not nothing(entry)]
        return bool(results) and all(re.match(r"not\b|<=", entry) for entry in small) and not (small and "exit 0" in entries)

    checks = _rows(criterion, "checks")
    return bool(checks) and all(map(absent, checks))


def _lint_check(check, where, errors, up, criterion):
    """One check: the forms of `expect`, what it proves, the input on which it fails, and the source of its number."""
    task, site = up["task"], up["site"]
    expects = [entry.strip() for entry in check["expect"]] if _is_texts(check.get("expect")) else []
    typed = check["command"] if _is_text(check.get("command")) else None
    command = typed or _claimed_command(check, up)
    for entry in expects:
        if re.match(r"seen\b", entry):
            if typed or not _is_text(check.get("method")):
                errors.append(f"{where}: 'expect' holds `seen`, which only a check with a `method` and no `command` may use, got {_quoted(entry)}")
            elif not re.fullmatch(r'seen ".+"', entry, re.DOTALL):
                errors.append(f"{where}: 'expect' must read `seen \"<what must be seen>\"`, got {_quoted(entry)}")
        elif not EXPECT_RE.fullmatch(entry):
            errors.append(f"{where}: 'expect' must hold entries such as `exit 0`, `= 3`, `>= 1`, `<= 90`, `empty`, `has \"<text>\"`, "
                          "`not \"<text>\"`, `same as items`, `same as base`, `same as {fact:<id>}`, or `seen \"<text>\"` for a method, "
                          f"got {_quoted(entry)}")
    files = _own_files(task)
    if command and files and not _has(check, "proves") and not any(_names_file(command, path, up, above=True) for path, _new in files):
        errors.append(f"{where}: missing required key 'proves': the command names no output, so list the outputs or the parts that the "
                      f"result speaks about, for example [{_quoted(files[0][0])}]")
    if typed and _judges_nothing(typed, _is_powershell(check, task)):
        errors.append(f"{where}: 'command' reads nothing of the repository, so it only compares two typed values. Name the file or the "
                      f"program that gives the value, such as `test -s docs/guide.md`, got {_quoted(typed)}")
    cited = [form[1] for entry in expects if (form := re.fullmatch(r"(?:=|<=) \{((?:fact|claim):[^{}]+)\}", entry))]
    if check.get("fails_on") == "today" and (any(re.fullmatch(r"empty|(?:=|<=) 0+(?:\.0+)?", entry) for entry in expects)
                                             or any(_cites_zero(name, up, task) for name in cited)):
        reads = check["reads"] if _is_texts(check.get("reads")) else []
        texts = [command or "", *reads, *(check["proves"] if _is_texts(check.get("proves")) else [])]
        absent = next((path for path, new in files if new and any(_names_file(text, path, up) for text in texts)), None)
        absent = absent or next((path for path in reads if path.strip() != "none" and up["pending"]
                                 and not _path_fault(path, site.root or Path.cwd()) and _lost(path, up["before"], up)), None)
        if absent:
            errors.append(f"{where}: 'fails_on' is today, and {absent} does not exist before the work, so an empty result proves nothing about "
                          "the pattern. Give a sample with a hit, such as `TODO: name the rows`, and in 'fails_with' what the check then prints")
    _lint_source(check, where, errors, up, task, criterion)
    _lint_measured(check, where, errors, up, criterion)
    _lint_records(check, where, errors)
    limits = [entry for entry in expects if not re.fullmatch(r"exit \d+", entry)]
    if limits and all(re.match(r"[<>]=", entry) for entry in limits) and (
            _has(criterion, "items") or _has(criterion, "items_from") or _states_count(criterion.get("text"))):
        capped = _is_text(check.get("expect_from")) and CAP_RE.match(check["expect_from"].strip())
        if not all(entry == ">= 1" or (entry.startswith("<=") and capped) for entry in limits):
            errors.append(f"{where}: 'expect' holds only a limit, and the criterion names an exact number or a list. Type the number, such as "
                          f"`= 3`, or compare the members with `same as items`, got {_quoted(limits)}")


def _states_count(text):
    """A sentence gives an exact number. A limit, such as "at least 3" or "3 to 5", and a name, such as "step 3", are none."""
    text = LIMIT_RE.sub("Q", re.sub(r"`[^`]*`|\"[^\"]*\"", "Q", text)) if _is_text(text) else ""
    return any(not NO_COUNT_RE.search(text[:hit.start()]) for hit in EXACT_RE.finditer(text))


def _lint_members(criterion, where, errors, up):
    """The members that a criterion names in `items` or takes from `items_from`: their source and their comparison."""
    items = criterion["items"] if _is_texts(criterion.get("items")) else []
    source = criterion["items_from"].strip() if _is_text(criterion.get("items_from")) else None
    if source:
        own = _own_evidence(source, up["task"], up)
        cited = re.fullmatch(r"\{((?:fact|claim):[^{}]+)\}", source)
        fact = _cited(cited[1], up, up["task"]) if cited else None
        first = source.strip("`").split()[:1]
        named = first and (_is_path_word(first[0]) or _is_program(first[0]))
        if own:
            errors.append(f"{where}: 'items_from' names the work of the task itself, because {own}. Name a source outside the task, or "
                          f"`<path> <part> at <commit>`, such as `docs/guide.md ## Rows at base`, got {_quoted(source)}")
        elif cited and cited[1] not in _citations(up["plan"], up["task"]):
            errors.append(f"{where}: 'items_from' names {source}, which no fact or claim holds")
        elif (str(fact.get("from")).strip().startswith("assumption") if fact else not cited and (PLAN_LIST_RE.fullmatch(source) or not named)):
            errors.append(f"{where}: 'items_from' must name a file part or a command of the repository, or a fact with such a source, because a "
                          f"list that the plan made proves nothing; for example `git ls-files src`, got {_quoted(source)}")
    if not items and not source:
        return
    checks = _rows(criterion, "checks")
    methods = " ".join(check["method"] for check in checks if _is_text(check.get("method")))
    expects = [entry.strip() for check in checks for entry in _spec_strings(check.get("expect"))]
    if "same as items" in expects or re.search(r"\b(?:each|every|all)\b", methods, re.IGNORECASE):
        return
    seen = " \n ".join([methods, *expects, *(check["command"] for check in checks if _is_text(check.get("command")))])
    seen += seen.replace("\\", "")
    missing = [item for item in items if not re.search(rf"(?<!\w){re.escape(item.strip())}(?!\w)", seen)]
    if missing:
        errors.append(f"{where}: 'items' holds {', '.join(missing)}, which no check compares. Compare the whole list with `same as items`, or give "
                      "a check whose `method` visits each item")
    elif not items:
        errors.append(f"{where}: 'items_from' owes a check with `same as items`, whose command prints one member per line, or a check whose "
                      "`method` visits each member")


def _lint_endings(criterion, where, errors, up):
    """The accepted results of a criterion. `SCHEMA_2` holds the four causes for which it owes them."""
    values = _plain_words(criterion)
    if not values:
        return
    if len(set(values)) == 1:
        errors.append(f"{where}: 'outcomes' holds one value, {values[0]}, which allows no other ending. Add each result that the work can "
                      "correctly end with, such as `not applicable`")
    for verdict in _judged(criterion, up)[1]:
        errors.extend(f"{where}: 'outcomes' lacks {word}, a word of the verdict {verdict.get('name')}"
                      for word in _plain_words(_word_list(verdict, up)) if word not in values)


def _word_list(verdict, up):
    """The fact that lists the words of a verdict, or an empty object."""
    named = re.sub(r"^\{fact:(.+)\}$", r"\1", str(verdict.get("words")).strip())
    return _cited(f"fact:{named}", up, up["task"]) or {}


def _plain_words(obj):
    """The values of `outcomes`, without their exit codes."""
    return [re.sub(r":\s*exit \d+$", "", row["value"].strip()) for row in _rows(obj, "outcomes") if _is_text(row.get("value"))]


COMMIT_RE = re.compile(r"base|[0-9a-f]{7,40}|\{fact:[^{}]+\}")


PLAN_FILE_RE = re.compile(r"[A-Z][A-Z0-9]{1,5}(?:-META)?-S\d+(?:-\d+)?-(?:Sprint-Plan|Orchestration|Recovery)\.md")


def _plan_document(path, up):
    """What makes a path a document of a plan and no evidence, or None. A code file in a folder named Reviews is code."""
    text, config = posixpath.normpath(path.strip().replace("\\", "/")), up.get("config") or {}
    name, root = posixpath.basename(text), up["site"].root
    if is_outputs_path(text):
        return "a file below Outputs/"
    if re.fullmatch(r"[A-Z]{2,}-\d+", text):
        return "a backlog item"
    if PLAN_MASTER_RE.match(name) or PLAN_FILE_RE.fullmatch(name) or TASK_FILE_RE.search(name):
        return "a plan file"
    folders, code = text.split("/")[:-1], path_kind(text) == "code"
    for key, usual, what in (("_plans_dir", "Plans", "a plan file"), ("_backlog_dir", "Backlog", "a backlog item")):
        if config.get(key) and root:
            if not code and Path(posixpath.normpath((root / text).as_posix())).is_relative_to(config[key]):
                return what
        elif usual in folders and not code:
            return what
    return next((f"a file below {folder}/" for folder in ("Outputs", "Reviews") if folder in folders and not code), None)


def _lint_claims(task, where, errors, up):
    """The claims of a version 2 task: the evidence that each kind needs, and its form. `_keys` tested that it has some."""
    known = _citations(up["plan"], task)
    for at, claim in _located(task, "claims", where):
        kind, command, source = claim.get("kind"), claim.get("command"), claim.get("source")
        path = source.get("path") if isinstance(source, dict) else None
        if kind != "quote" and _is_text(path) and not _has(claim, "command") and not _has(claim, "unverified") and (what := _plan_document(path, up)):
            errors.append(f"{at}: 'source' names {path}, {what}, which only repeats the claim. Give a 'command' that tests it, the code file, or "
                          "'unverified' with the reason")
        if kind == "status" and _is_text(command) and _judges_nothing(command, _is_powershell(claim, task)):
            errors.append(f"{at}: 'command' reads neither the item, the plan nor the repository, so it cannot show a status, got {_quoted(command)}")
        if kind == "absence" and _is_text(claim.get("counted")):
            seen = re.match(r"\s*(?:(\d[\d,]*)|\{((?:fact|claim):[^{}]+)\})(?=\s|$)", claim["counted"])
            if not seen or (seen[1] and not int(seen[1].replace(",", ""))) or (
                    seen[2] and (seen[2] not in known or _cites_zero(seen[2], {**up, "task": task}, task))):
                errors.append(f"{at}: 'counted' must open with the number of members that the search saw, and 0 proves nothing, such as "
                              f"`12 files below src`, got {_quoted(claim['counted'])}")
        reason, commit, date = (claim.get(key) for key in ("unverified", "commit", "date"))
        if _is_text(reason) and len(reason.split()) < 2:
            errors.append(f"{at}: 'unverified' must say why nobody could test the claim, such as \"The host hides its log\", got {_quoted(reason)}")
        if _is_text(commit) and not COMMIT_RE.fullmatch(commit.strip()):
            errors.append(f"{at}: 'commit' must be the commit at which the source was read, 7 to 40 hex digits, `base` or a fact, got "
                          f"{_quoted(commit)}")
        if _is_text(date) and not DATE_RE.match(date.strip()):
            errors.append(f"{at}: 'date' must be YYYY-MM-DD, the day on which the source was read, got {_quoted(date)}")


def _several_rows(out, task):
    """A table of an output may have more than one row. Only `items of <criterion>` with one typed item gives one."""
    for entry in out["rows"] if _is_texts(out.get("rows")) else []:
        named = re.search(r"items of (\S+)$", entry.strip())
        criterion = next((c for c in _rows(task, "criteria") if named and _criterion_id(c, task) == named[1]), {})
        if not (isinstance(criterion.get("items"), list) and len(criterion["items"]) == 1):
            return True
    return False


def _lint_verdicts(task, where, errors, up):
    """The verdicts of a version 2 task: the part that holds each one, the known answers and the second reader."""
    up, own = {**up, "task": task}, _numbered_id(up, task)
    verdicts = _located(task, "verdicts", where)
    parts = [(at, out, part) for place, out in _located(task, "outputs", where) for at, part in _located(out, "holds", place)]
    names = {verdict["name"].strip() for _at, verdict in verdicts if _is_text(verdict.get("name"))}
    # A verdict and a part with different names belong together in the order in which they stand.
    alone = [row for row in parts if _gives_verdict(row[2]) and str(row[2].get("name")).strip() not in names]
    unheld = False
    for at, verdict in verdicts:
        name = str(verdict.get("name")).strip()
        held = [row for row in parts if str(row[2].get("name")).strip() == name] or alone[:1]
        if held and held[0] in alone:
            alone.remove(held[0])
        if not held:
            unheld = True
            errors.append(f"{at}: no output holds the verdict {name}, so nobody can read it. Add a part of the kind `status` to `holds` of an "
                          f"output, such as {json.dumps({'name': name, 'kind': 'status', 'from': 'step 1'}, ensure_ascii=False)}")
        table = any(part.get("kind") != "status" and any(p.get("kind") == "column" for p in _rows(out, "holds")) and _several_rows(out, task)
                    for _at, out, part in held)
        controls = _located(verdict, "controls", at)
        if (controls or table) and up["session"].get("mode") == "DIRECT":
            errors.append(f"{at}: a DIRECT session would read the known answers in `controls`, which {'a verdict table owes' if table else 'the runner never sees'}; "
                          "the planner sets `mode: DELEGATED` for this session")
        elif table and min(len({str(c.get(key)).strip() for _at, c in controls}) for key in ("item", "answer")) < 2:
            errors.append(f"{at}: a verdict table with more than one row owes two or more `controls`: items whose right answers are known and "
                          f"differ, such as {json.dumps([{'item': 'Rule 4', 'answer': 'PASS'}, {'item': 'Rule 9', 'answer': 'FAIL'}])}")
        words = _plain_words(_word_list(verdict, up))
        errors.extend(f"{spot}: 'answer' must be a word of the verdict {name}, one of {', '.join(words)}, got {_quoted(control['answer'])}"
                      for spot, control in controls if words and _is_text(control.get("answer")) and control["answer"].strip() not in words)
        if _is_text(verdict.get("second")):
            form = TASK_ID_RE.fullmatch(verdict["second"].strip())
            numbers = tuple(int(n) for n in form.groups()) if form else ()
            this = tuple(obj.get("number") for obj in (up["sprint"], up["session"], task))
            if not (form and all(is_int(n) for n in this) and numbers > this and _knows_task(numbers, up)):
                errors.append(f"{at}: 'second' must name a later task of the plan, which judges the same evidence again, got {_quoted(verdict['second'])}")
    if verdicts:
        errors.extend(f"{at}: the part {part.get('name')} gives a verdict, and no entry of `verdicts` describes it" for at, _out, part in alone)
    if unheld or any(part.get("kind") == "status" for _at, _out, part in parts):
        return
    lists = [*_rows(task, "criteria"), *(_word_list(verdict, up) for _at, verdict in verdicts)]
    sent = [form[0] for obj in lists for row in _rows(obj, "outcomes") if _is_text(row.get("then"))
            for form in TASK_ID_RE.finditer(row["then"]) if form[0] != own]
    if sent:
        errors.append(f"{where}: an outcome sends the work to {sent[0]}, and no output holds a part of the kind `status`, in which that task "
                      "reads the result")


def _knows_task(numbers, up):
    """The spec or the plan folder holds the task with these sprint, session and task numbers."""
    return _task_on_disk(up["site"].folder, numbers) or any(
        (sprint.get("number"), session.get("number"), task.get("number")) == numbers for sprint in _rows(up["plan"], "sprints")
        for session in _rows(sprint, "sessions") for task in _rows(session, "tasks"))


def _lint_items(spec, errors, site, notes):
    """The plan items: the ids, and the rules on each kind that need more than one key. `_keys` tested the owed keys."""
    seen, root = {}, site.root or Path.cwd()
    shown = {fact["id"] for fact in _rows(spec, "facts") if _is_text(fact.get("id")) and _is_text(fact.get("command"))}
    gates = {gate["id"] for sprint in _rows(spec, "sprints") for session in _rows(sprint, "sessions")
             for gate in _rows(session, "gates") if _is_text(gate.get("id"))}
    for at, item in _located(spec, "items", "plan"):
        name, when, kind = item.get("id"), item.get("owed_when"), item.get("kind")
        if _is_text(name) and seen.setdefault(name, at) != at:
            errors.append(f"{at}: 'id' is {name}, which {seen[name]} already holds")
        if _is_text(when):
            path = re.fullmatch(r"exists\s+(\S.*)", when.strip(), re.DOTALL)
            fault = _path_fault(path[1], root) if path else "this is prose"
            if fault:
                errors.append(f"{at}: 'owed_when' must be {{command, expect}} or `exists <path>`, and {fault}: "
                              f"{json.dumps(when, ensure_ascii=False)}")
        if _is_text(item.get("shown_by")) and item["shown_by"] not in shown:
            errors.append(f"{at}: 'shown_by' must name a fact with a `command` that shows the fault, got "
                          f"{json.dumps(item['shown_by'], ensure_ascii=False)}")
        if kind == "rule" and _is_text(item.get("check")) and not re.match(r"none because \S", item["check"]):
            errors.append(f"{at}: 'check' must be {{command, expect, fails_on, fails_with}} or `none because <reason>`, got "
                          f"{json.dumps(item['check'], ensure_ascii=False)}")
        if (kind == "question" and item.get("decider") == "user" and not _has(item, "answer")
                and not (_is_text(item.get("settled_by")) and item["settled_by"] in gates)):
            errors.append(f"{at}: nobody settles the question {name}. Its decider is the user, so type the 'answer', or add a "
                          "gate before the first task that uses it and name the gate in 'settled_by', got "
                          f"{json.dumps(item.get('settled_by'), ensure_ascii=False)}")
        if _has(item, "forbids"):
            if kind not in ("rule", "constraint", "guardrail"):
                errors.append(f"{at}: 'forbids' belongs to an item of the kind rule, constraint or guardrail, got the kind {_quoted(kind)}")
            if _item_scope(item) is None:
                errors.append(f"{at}: 'scope' must be `plan`, a sprint such as `S02` or a session such as `S02-02`, because `forbids` holds "
                              f"there, got {_quoted(item['scope'])}")
        if _is_text(item.get("reason_from")) and item["reason_from"].strip() != "own judgment":
            _lint_reason(item, at, errors, site, notes)


def _lint_dependencies(spec, errors, up, notes):
    """What another plan must deliver: a result that a command can meet, tasks that exist, and one state in each entry."""
    own = f"{spec.get('abbrev')}{'-META' if spec.get('meta') else ''}"
    for at, row in _located(spec, "dependencies", "plan"):
        for entry in row["expect"] if _is_texts(row.get("expect")) else []:
            if not EXPECT_RE.fullmatch(entry.strip()):
                errors.append(f"{at}: 'expect' must hold entries such as `exit 0`, `>= 1`, `empty` or `has \"<text>\"`, which the output of "
                              f"'command' can meet, got {_quoted(entry)}")
        for name in row["tasks"] if _is_texts(row.get("tasks")) else []:
            form = TASK_ID_RE.fullmatch(name.strip())
            if not form or name.strip().rpartition("-S")[0] != own or not _knows_task(tuple(map(int, form.groups())), up):
                errors.append(f"{at}: 'tasks' names {name}, which is no task of this plan")
        needs = re.sub(r"`[^`]*`|\"[^\"]*\"", "Q", row["needs"]) if _is_text(row.get("needs")) else ""
        if notes is not None and re.search(r",\s|\band\b", needs, re.IGNORECASE):
            notes.append(f"{at}: 'needs' may join two states: {_quoted(row['needs'])}. Write one entry for each state, with a 'command' of its own")


def _lint_reason(item, where, errors, site, notes):
    """Look for the quoted words of `reason_from` in the named file, and note them beside the reason."""
    form = re.fullmatch(r'([^\s"][^"]*?)\s+"(.*\S.*)"', item["reason_from"].strip(), re.DOTALL)
    if not form or _path_fault(form[1], site.root or Path.cwd()):
        errors.append(f"{where}: 'reason_from' must be a path with quoted words, or `own judgment`, got "
                      f"{json.dumps(item['reason_from'], ensure_ascii=False)}")
        return
    if not site.root:
        return
    path, words = form[1], json.dumps(form[2], ensure_ascii=False)
    if not (site.root / path).is_file():
        errors.append(f"{where}: 'reason_from' names {path}, which is no file")
    # The words may run over a line end of the file, so each run of white space counts as one space.
    elif " ".join(form[2].split()) not in " ".join((site.root / path).read_text(encoding="utf-8", errors="replace").split()):
        errors.append(f"{where}: 'reason_from' quotes words that {path} does not hold: {words}")
    elif notes is not None and _is_text(item.get("reason")):
        notes.append(f"{where}: the reason {json.dumps(item['reason'], ensure_ascii=False)} rests on these words of {path}: {words}")


def _lint_empty(spec, errors, version):
    """A sprint without a session and a session without a task, unless a deferral names it in `owed_to`."""
    owed = {item.get("owed_to") for item in _rows(spec, "items") if item.get("kind") == "deferral" and _is_text(item.get("owed_to"))}

    def test(obj, key, at, *numbers):
        if obj.get(key) != [] or not all(is_int(n) for n in numbers):
            return
        name = "S" + "-".join(f"{n:02d}" for n in numbers)
        if not owed & {name, f"{spec.get('abbrev')}-{name}", f"{spec.get('abbrev')}-META-{name}"}:
            errors.append(f"{at}: '{key}' is empty, and no deferral names {name} in `owed_to`")

    for si, sprint in enumerate(spec["sprints"]):
        if not isinstance(sprint, dict):
            continue
        if version == 2:
            test(sprint, "sessions", f"sprint[{si}]", sprint.get("number"))
        for ei, session in enumerate(sprint["sessions"] if isinstance(sprint.get("sessions"), list) else []):
            if isinstance(session, dict) and session.get("spec_version", version) == 2:
                test(session, "tasks", f"sprint[{si}].session[{ei}]", sprint.get("number"), session.get("number"))


# ---- the design of version 2, and the answers to its questions

NO_DESIGN_RE = re.compile(r"none because [^\s{<].*", re.DOTALL)
# The text behind `wins:` says that no rule wins over another one.
_BOTH_RULES = r"(?:them|these|those|(?:the|these|those)\s+(?:(?:two|three)\s+)?rules?|(?:the\s+)?(?:two|both))"
_CLASHES = r"(?:wins?|clash(?:es)?|conflicts?|appl(?:y|ies)|stands?)"
NO_WINNER_RE = re.compile(
    rf"\W*(?:(?:there\s+(?:is|are)\s+)?(?:none|nobody|nothing|neither|n/?a|not\s+applicable|no\s+(?:rules?|one|winners?|conflicts?|clash(?:es)?|need))"
    rf"(?:\s+(?:of|between|among)\s+{_BOTH_RULES})?(?:\s+(?:rule\s+)?{_CLASHES}(?:\s+(?:over\s+)?(?:another|the\s+others?|any\s+other|each\s+other)(?:\s+(?:one|rule))?)?)?"
    rf"|(?:they|{_BOTH_RULES})\s+(?:do\s+not|don't|never|cannot)\s+(?:clash|conflict))"
    r"(?:\W*|\W*(?:[,.;:]|\sbecause\b).*)", re.IGNORECASE | re.DOTALL)
WINS_RE = re.compile(r"\s*(?:[-*+]\s+)?(?:\*\*)?wins(?:\*\*)?\s*:(?:\*\*)?\s*(.*)", re.IGNORECASE)


@contextlib.contextmanager
def _work_folder(folder):
    """Work in this folder for a while, because `plan_questions` reads each path from the working folder."""
    before = os.getcwd()
    os.chdir(folder)
    try:
        yield
    finally:
        os.chdir(before)


def _flat(text):
    return " ".join(text.split())


def _heading_words(text):
    return text.strip().strip("#").strip().strip("`*").strip()


def _lint_design(spec, errors, site, design_parts, config=None):
    """The design files of the plan: each open question, each line that no item cites, and on demand each part that
    nothing names. Without a project root no file is read. `_keys` tested the form of the value."""
    design, root = spec.get("design"), site.root or Path.cwd()
    if _is_text(design) and re.match(r"\s*none\b", design, re.IGNORECASE):
        if not NO_DESIGN_RE.fullmatch(design.strip()):
            errors.append(f"plan.design: name the design files, or write `none because <reason>`, got {_quoted(design)}")
        return
    files = [design] if _is_text(design) else design if _is_texts(design) else []
    faults = [f"plan.design: {fault}: {_quoted(path)}. Name one design file per entry, or write `none because <reason>`"
              for path in files if (fault := _path_fault(path, root))]
    if site.root:
        faults = faults or [f"plan.design: {path} is no file" for path in files if not (root / path).is_file()]
    errors += faults
    if faults or not files or not site.root:
        return
    try:
        with _work_folder(root):
            asks = plan_questions.missing_answers(files, config)
            designs = [plan_questions.read_design(path) for path in files]
    except plan_questions.DesignError as error:
        errors += [f"plan.design: {fault}" for fault in error.errors]
        return
    except (OSError, UnicodeDecodeError) as error:
        errors.append(f"plan.design: a design file or the config cannot be read: {_flat(str(error))}")
        return
    errors += [f"plan.design: {ask.line()}" for ask in asks]
    sources = [(item["source"]["path"], item["source"]["part"]) for item in _rows(spec, "items") if isinstance(item.get("source"), dict)
               and _is_text(item["source"].get("path")) and _is_text(item["source"].get("part"))]
    # A change names a part by its heading alone, or behind the path of the design file.
    named_by = [name for task in _plan_tasks(spec) for change in _rows(task, "changes") if _is_text(change.get("design"))
                for file, _mark, heading in [change["design"].strip().partition("#")]
                for name in (("", _heading_words(change["design"])), (file.strip(), _heading_words(heading)))]
    names = [part.name for one in designs for part in one.parts]
    for one in designs:
        text = _flat((root / one.path).read_text(encoding="utf-8-sig"))
        parts = [part for path, part in sources if _on_disk_same(root, path, one.path)]
        # Words that stand in more than one place of the file do not say which line they cite.
        quotes = [words for part in parts if not part.lstrip().startswith("#")
                  and text.count(words := _flat(part).removeprefix('"').removesuffix('"')) == 1]
        for name in ("binding-rules", "open-choice"):
            errors += [f"plan.design: {one.path}: no item cites this line of `{name}`: {line}. Add an item whose `source.path` is the file "
                       "and whose `source.part` quotes words that stand in this line only"
                       + (". When no rule wins, write `none because <reason>` behind `wins:`" if WINS_RE.fullmatch(line) else "")
                       for line in _answer_lines(one.answers.get(name, "")) if not any(words in line for words in quotes)]
        if design_parts:
            named = {_heading_words(part) for path, part in sources if part.lstrip().startswith("#") and _is_design(root, one, path)}
            # A name that two parts bear says of neither one that a task builds it.
            named |= {heading for path, heading in named_by if (_is_design(root, one, path) if path else names.count(heading) == 1)}
            errors += [f"plan.design: {one.path}#{part.name}: no item names this part in `source.part` and no change names it in `design`, "
                       "so no task builds it. Name it by its path and its heading" for part in one.parts
                       if part.name not in named and not any(words in _flat(part.text) for words in quotes)]


def _is_design(root, design, path):
    """A path names a design file, or the design to which this file holds the answers."""
    return _on_disk_same(root, path, design.path) or bool(design.answers_for) and any(
        _on_disk_same(folder, path, design.answers_for, root) for folder in (root, (root / design.path).parent))


def _on_disk_same(folder, path, other, root=None):
    """True when `path`, from the project root, and `other`, from `folder`, name one file."""
    return os.path.normcase(os.path.abspath(Path(root or folder) / path)) == os.path.normcase(os.path.abspath(Path(folder) / other))


def _answer_lines(answer):
    """The lines of an answer that hold a rule, a winner or an open choice, each on one line."""
    lines = re.sub(r"<!--.*?-->", "", answer, flags=re.DOTALL).splitlines()
    found, table, wins, fenced = [], [], None, fenced_lines(lines)
    for k, line in enumerate(lines):
        starts = WINS_RE.fullmatch(line) if k not in fenced else None
        # A bar alone makes no table: its first row has the line of dashes below it.
        opens = "|" in line and k + 1 < len(lines) and re.fullmatch(r"[\s|:-]*-[\s|:-]*", lines[k + 1])
        table = [*table, line] if "|" in line and k not in fenced and not starts and (table or opens) else []
        if starts:
            wins = None
            if not NO_WINNER_RE.fullmatch(starts[1]):
                found.append(_flat(line))
                wins = len(found) - 1
        elif table or not line.strip() or k in fenced:
            wins = None
        elif wins is not None:
            found[wins] = _flat(f"{found[wins]} {line}")
        if len(table) > 2 and {_heading_words(cell).lower() for cell in split_row_cells(table[0])} & {"limits", "choice"}:
            found.append(_flat(line))
    return found


# The first word of a field path that names the object around an answer: the length of the place of that object.
AROUND = {"plan": 0, "sprint": 2, "session": 4, "task": 6}
LISTS = {"sprint": "sprints", "session": "sessions", "task": "tasks"}
UNIT_RE = re.compile(r'(?P<path>[^\s#"\[\]]+)(?:\s*#+\s*(?P<heading>\S.*)|\s+"(?P<words>.*\S.*)")?', re.DOTALL)


def _question_ids():
    """Every question that an answer may name."""
    return READER_IDS | {question.id for question in plan_questions.QUESTIONS}


def _place_of(about, base):
    """The place of a field path in the spec, as a tuple of keys and indexes, or None when the text is no path. The place of the
    plan itself is the empty tuple.

    A path starts at the object that holds the answer, whose place is `base`, or at the plan as in an error of the lint.
    """
    if not re.fullmatch(r"\w+(?:\[\d+\])?(?:\.\w+(?:\[\d+\])?)*", about):
        return None
    steps = [int(number) if number else word for word, number in re.findall(r"([A-Za-z_]\w*)|\[(\d+)\]", about)]
    if not steps:
        return None
    indexed = steps[1:] and isinstance(steps[1], int)
    if steps[0] in AROUND and not indexed:
        size = AROUND[steps.pop(0)]
        if size > len(base):
            return None
        base = base[:size]
        if not steps:
            return base
    elif steps[0] in ("sprint", "sprints"):
        base = ()
    if len(base) < 6:
        steps = [LISTS.get(step, step) if isinstance(below, int) else step for step, below in zip(steps, [*steps[1:], None], strict=True)]
    return (*base, *steps)


def _field_at(spec, place):
    """(value, the nearest object around it) of a place in a version 2 spec, or None when the place names no field.

    The value of a field that is absent is None, and its key must stand in the schema.
    """
    kind, value, holder = "plan", spec, spec
    for step in place:
        if isinstance(step, int):
            if not isinstance(value, list) or step >= len(value):
                return None
            value = value[step]
        else:
            form = SCHEMA_2.get(kind, {}).get(step, (None,))[0]
            if value is None and kind:  # an absent object still has the fields of its kind
                value = {}
            if not isinstance(value, dict) or (step not in value and step not in SCHEMA_2.get(kind, {})):
                return None
            value = value.get(step)
            below = re.search(r"([\[{])(.+)[\]}]", form) if isinstance(form, str) else None
            kind = below[2] if below else {"sprints": "sprint", "sessions": "session", "tasks": "task"}.get(step) if form is None else None
            if value is None and below and below[1] == "[":
                kind = None
        holder = value if isinstance(value, dict) else holder
    return value, holder


def _unit_text(about, root):
    """The text of a file, of one of its sections or of the paragraph around quoted words, or None when `about` names none.

    Without a project root nobody can look, so each text that has the form of a unit gives an empty text.
    """
    form = UNIT_RE.fullmatch(about.strip())
    if not form:
        return None
    path, heading, words = form["path"], form["heading"], form["words"]
    if not root:
        return "" if heading or words or "/" in path or Path(path).suffix.lower() in TEXT_ENDINGS else None
    if not (root / path).is_file():
        return None
    text = (root / path).read_text(encoding="utf-8-sig", errors="replace")
    if words:
        return next((part for part in re.split(r"\n\s*\n", text) if _flat(words) in _flat(part)), None)
    if not heading:
        return text
    lines, level, found = text.splitlines(), 0, []
    fenced = fenced_lines(lines)
    for k, line in enumerate(lines):
        title = re.match(r"(#{1,6})\s+(.*)", line) if k not in fenced else None
        if title and level and len(title[1]) <= level:
            break
        if title and not level and _heading_words(title[2].split("<!--")[0]) == _heading_words(heading):
            level = len(title[1])
        if level:
            found.append(line)
    return "\n".join(found) if found else None


def _answers(spec):
    """(where, place of the object that holds it, answer) for each answer of a version 2 plan and of its version 2 sessions."""
    version = spec.get("spec_version", 1)
    found = [(at, (), answer) for at, answer in _located(spec, "answers", "plan")] if version == 2 else []
    for sprint_at, sprint in _located(spec, "sprints", "plan"):
        for session_at, session in _located(sprint, "sessions", sprint_at):
            for task_at, task in _located(session, "tasks", session_at) if session.get("spec_version", version) == 2 else ():
                at = re.sub(r"(sprint|session|task)s\[", r"\1[", task_at.removeprefix("plan."))
                found += [(where, _place_of(at, ()), answer) for where, answer in _located(task, "answers", at)]
    return found


def _asked(spec, names, root, config):
    """(the asked questions with these ids, answered or not; the ids of which nobody can say whether they are asked).

    Without a project root the second value holds each question whose condition looks at the project. It also holds the questions of
    a moment whose conditions cannot read a design or the config.
    """
    asks, unsure = [], set()
    with _work_folder(root or Path.cwd()):
        for moment in dict.fromkeys(question.moment for question in plan_questions.QUESTIONS if question.id in names):
            looked = set()
            try:
                asks += [ask for ask in plan_questions.owed(spec, moment, answered=True, config=config, looked=looked) if ask.id in names]
            except (plan_questions.DesignError, OSError, UnicodeDecodeError):
                looked = {question.id for question in plan_questions.QUESTIONS if question.moment == moment}
                unsure |= looked
            unsure |= set() if root else looked
    return asks, unsure


def _asks_for(asks, name, about, base):
    """The asked questions with this id, and the one of them that is about this place, or None."""
    same, place = [ask for ask in asks if ask.id == name], _place_of(about, base)
    return same, next((ask for ask in same if ask.about == about or (place is not None and place in (_place_of(ask.about, base), _place_of(ask.about, ())))), None)


def _lint_answers(spec, errors, site, config):
    """Each answer of version 2: a known question, a place that exists, and a question that somebody asked. A condition reads
    the whole spec, so nobody can say what is asked while the spec has another error."""
    clean, known, moments = not errors, _question_ids(), {question.id: question.moment for question in plan_questions.QUESTIONS}
    rows = [row for row in _answers(spec) if _is_text(row[2].get("ask"))]
    # Without a project root no design file is read, so the questions about a design stay out of this test.
    judged = {row[2]["ask"] for row in rows if clean and row[2]["ask"] in moments and (site.root or moments[row[2]["ask"]] != "design")}
    asks, unsure = _asked(spec, judged, site.root, config) if judged else ([], set())
    judged -= unsure
    for where, base, answer in rows:
        name, about = answer["ask"], answer.get("about")
        if name not in known:
            errors.append(f"{where}: 'ask' must be the id of a question, one of {', '.join(sorted(known))}, got {_quoted(name)}")
        if name not in known or not _is_text(about):
            continue
        same, asked = _asks_for(asks, name, about, base)
        place = _place_of(about, base)
        if not asked and not (place is not None and _field_at(spec, place)) and _unit_text(about, site.root) is None:
            if _plan_changed(about, spec, config, site.root):
                continue  # the text went with the work of the plan, and the question about it went too
            errors.append(f"{where}: 'about' must be the path of a field, such as `steps[0].reads`, or a part of a file, such as "
                          f"`docs/guide.md ## Rows`, and `{about}` names nothing")
        elif name in judged and not same:
            errors.append(f"{where}: 'ask' answers {name}, which nobody asked, because its condition does not hold in this spec. Remove the answer")
        elif name in judged and not asked:
            errors.append(f"{where}: 'about' is {about}, and {name} is asked about {', '.join(dict.fromkeys(ask.about for ask in same))}")


def _plan_changed(about, spec, config, root):
    """A task of the plan that has started writes the file that an answer is about."""
    from plan_fields import _walk
    from plan_source_rules import _begun
    form = UNIT_RE.fullmatch(about.strip())
    tasks = list(_walk(spec, config, root)) if form and root else []
    return bool(tasks) and _begun(form["path"], tasks)


def _without_answers(value):
    if isinstance(value, dict):
        return {key: _without_answers(below) for key, below in value.items() if key != "answers"}
    return [_without_answers(below) for below in value] if isinstance(value, list) else value


def store_answers(spec, folder, project_root=None, config=None):
    """Write one line per answer of a lint-clean spec into `{Abbrev}-answers.jsonl` in `folder`, and return its path.

    A line is an object with `at` (the place of the answer), `ask`, `about`, `question` (its words), `evidence` (what owes
    it), `answer`, `reason` and `hash`. `question` and `evidence` are empty for an id that only the schema holds. `hash` is
    the SHA-256 of the text that the answer is about: the value of a field, the object around an absent field, or a part of a
    file. It leaves the answers out. A spec without answers gets no new file and returns None, and an old file is emptied.
    """
    root, lines = Path(project_root) if project_root else Path.cwd(), []
    rows, path = _answers(spec), Path(folder) / f"{spec['abbrev']}-answers.jsonl"
    if not rows and not path.exists():
        return None
    asks, _unsure = _asked(spec, {answer["ask"] for _where, _base, answer in rows}, root, config)
    for where, base, answer in rows:
        about = answer["about"]
        _same, ask = _asks_for(asks, answer["ask"], about, base)
        place = _place_of(about, base)
        field = _field_at(spec, place) if place is not None else None
        if field:
            text = json.dumps(_without_answers(field[1] if field[0] is None else field[0]), ensure_ascii=False, sort_keys=True)
        else:
            text = _unit_text(about, root) or (ask.seen if ask else "")
        lines.append(json.dumps({
            "at": where, "ask": answer["ask"], "about": about, "question": ask.words if ask else "", "evidence": ask.seen if ask else "",
            "answer": answer["answer"], "reason": answer.get("reason", ""), "hash": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        }, ensure_ascii=False) + "\n")
    path.write_bytes("".join(lines).encode("utf-8"))
    return path



def _task_on_disk(folder, numbers):
    """The plan folder holds the sprint, the session or the task with these numbers. A renamed sprint can have two folders, and each one counts."""
    found = [folder]
    for pattern, number in zip((SPRINT_FOLDER_RE, SESSION_FOLDER_RE, NUMBERED_TASK_RE), numbers, strict=False):
        found = [path for one in found if one and one.is_dir() for path in one.iterdir() if (m := pattern.match(path.name)) and int(m[1]) == number]
    return bool(found)


def _lint_cross_sprint_refs(task, where, errors):
    """The extra Cross-Sprint Refs paths of a task whose rows linted clean."""
    if "cross_sprint_refs" not in task:
        return
    if not _list_of(task, "cross_sprint_refs", where, errors, "a list of Required Context paths",
                    item_ok=lambda v: isinstance(v, str) and bool(v.strip()) and "`" not in v):
        return
    reasons = {
        "sprint folder": "which sits under a Sprint-NN folder: the build derives this plan's, and another "
                         "plan's sprint is no sprint of this one; delete the entry",
        "unread": "which no required_context row names; list a file the task reads, and keep a producer's "
                  "Task ID in depends_on",
    }
    for entry, reason in cross_sprint_ref_problems(task):
        errors.append(f"{where}: cross_sprint_refs names {json.dumps(entry, ensure_ascii=False)}, {reasons[reason]}")


def _lint_rc_row(row, where, root, errors):
    quoted = json.dumps(row, ensure_ascii=False)
    kind = rc_kind(row)
    if f"rc:{kind}" not in SCHEMA[1]:
        errors.append(f"{where}: Required Context row kind must be path, span or command: {quoted}")
        return
    required, optional = SCHEMA[1][f"rc:{kind}"]
    missing, unknown = sorted(required - row.keys()), sorted(row.keys() - required - optional)
    if missing or unknown:
        detail = "; ".join(filter(None, [missing and f"missing {', '.join(missing)}",
                                         unknown and f"unknown {', '.join(unknown)}"]))
        errors.append(f"{where}: Required Context {kind} row is malformed ({detail}): {quoted}")
        return
    for key in ("kib", "tokens_k"):
        if not is_number(row[key]):
            errors.append(f"{where}: Required Context '{key}' must be a number, got "
                          f"{json.dumps(row[key], ensure_ascii=False)}: {quoted}")
    if kind in ("path", "span"):
        if not isinstance(row["path"], str) or not row["path"].strip():
            errors.append(f"{where}: Required Context 'path' must be a non-empty string: {quoted}")
            return
        reason = prose_reason(row["path"], root)
        if reason:
            errors.append(f"{where}: Required Context path is prose, not a path ({reason}); a command's "
                          f"output belongs in a kind \"command\" row: {quoted}")


def _lint_repos(config, errors):
    """The `repos` list of the project config; no config, no key and a blank key all mean the empty list.

    A key with a blank YAML value counts as absent, so a required one is reported as missing.
    """
    def quoted(value):
        return json.dumps(value, ensure_ascii=False, default=str)

    def visit(rows, kind, where):
        keys = REPO_KEYS[kind]
        for k, row in enumerate(rows):
            at = f"{where}[{k}]"
            if not isinstance(row, dict):
                errors.append(f"{at}: expected an object, got {quoted(row)}")
                continue
            errors.extend(f"{at}: unknown key '{key}' (the keys are {', '.join(keys)})"
                          for key in row if key not in keys)
            for key, (form, required) in keys.items():
                value = row.get(key)
                what, ok = REPO_FORMS[form]
                if value is None:
                    if required:
                        errors.append(f"{at}: missing required key '{key}'")
                elif not ok(value):
                    errors.append(f"{at}: '{key}' must be {what}, got {quoted(value)}")
                elif form == "rows":
                    visit(value, key, f"{at}.{key}")

    repos = (config or {}).get("repos")
    if repos is None:
        return
    if not isinstance(repos, list):
        errors.append(f"config: 'repos' must be a list of objects, got {quoted(repos)}")
        return
    visit(repos, "repos", "config.repos")


def prose_reason(path, root):
    """Why a path cell is prose, or None when it reads as a path (the prose rule in the module docstring).

    Only a value of two or more whitespace-separated words can be prose. Such a
    value is prose when it has no path separator and no extension, or when
    `unresolved_reason` classes it as not a path. A one-word value is always a
    path: `Makefile`, `src/orchard/` and `src/output_writer.py` all pass.
    """
    if len(path.split()) < 2:
        return None
    if not re.search(r"[/\\]", path) and not Path(path).suffix:
        return "words with no path separator and no extension"
    reason = unresolved_reason(path, root)
    return reason if reason.startswith("not a path") else None


# ---------------------------------------------------------------- name caps

# A PascalCase word: an acronym run, a capital with its lower-case tail, or a digit run.
NAME_WORD_RE = re.compile(r"[A-Z]+(?![a-z])[0-9]*|[A-Z][a-z0-9]*|[0-9]+")
DEFAULT_NAME_CAPS = {"folder_max": 40, "file_max": 80, "path_max": 160}


def fit_name(name, room):
    """`name` cut to at most `room` characters, on a PascalCase word boundary when a whole word fits."""
    if len(name) <= room:
        return name
    words = NAME_WORD_RE.findall(name)
    if "".join(words) != name:
        words = []
    kept = ""
    for word in words:
        if len(kept) + len(word) > room:
            break
        kept += word
    return kept or name[:max(room, 0)]


def load_name_caps(config_path):
    """(caps, error): the `plan_names` caps of a config file, or the defaults when no path is given.

    An unreadable config returns the defaults and a one-line reason, so the caller can say so.
    """
    if not config_path:
        return dict(DEFAULT_NAME_CAPS), None
    import config_loader
    try:
        # A config the YAML parser rejects raises its own error type, and load_config exits the
        # process on some bad shapes. The caps are optional, so every failure reads as "defaults",
        # and the build's own gates report the broken config.
        config = config_loader.load_config(config_path=Path(config_path))
    except (Exception, SystemExit) as exc:  # noqa: BLE001
        # A ValueError's text says what to do, such as which command installs PyYAML.
        detail = f": {exc}" if isinstance(exc, ValueError) else ""
        return dict(DEFAULT_NAME_CAPS), f"cannot read plan_names from {config_path} ({type(exc).__name__}{detail}); the default caps apply"
    return config_loader.get_plan_names_config(config), None


def load_render_config(config_path):
    """The project config dict the render receives, or None when there is no path or it cannot be read.

    `load_name_caps` reads the same file and reports why it cannot be read, so this read prints nothing.
    """
    if not config_path:
        return None
    import config_loader
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            return config_loader.load_config(config_path=Path(config_path))
    except (Exception, SystemExit):  # noqa: BLE001
        return None


def config_root(config_path):
    """The project root a config file names, or None when there is no path or it cannot be read.

    `load_name_caps` reads the same file and reports why it cannot be read, so this read prints nothing.
    """
    if not config_path:
        return None
    import config_loader
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            return config_project_root(config_loader.load_config(config_path=Path(config_path)))
    except (Exception, SystemExit):  # noqa: BLE001
        return None


def _spec_strings(value, skip="name"):
    """Every string of a spec, leaving out the values of `skip` keys (the Name parts themselves)."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            if key != skip:
                yield from _spec_strings(item, skip)
    elif isinstance(value, list):
        for item in value:
            yield from _spec_strings(item, skip)


def cap_spec_names(spec, caps):
    """(copy of the spec with every over-cap Name part cut, NOTE lines, error lines).

    The spec must already pass `lint_spec`. A sprint or session Name keeps
    `Sprint-NN-<Name>` or `Session-NN-<Name>` inside `folder_max`. A task Name keeps
    `<ABBR>-SNN-NN-NN-<Agent>-<Name>.md` inside `file_max`. Each cut is on a PascalCase word
    boundary. A cut leaves a spec string that still names the old text, so each such string is
    reported. A cap with no room for even one character is an error, and nothing is cut then.
    """
    out = copy.deepcopy(spec)
    strings = list(_spec_strings(spec))
    notes, errors = [], []

    def cut(obj, where, head, tail, limit, label):
        room = limit - len(head) - len(tail)
        if room < 1:
            errors.append(f"{where}: {label}_max {limit} leaves no room for a Name after '{head}'")
            return
        old = obj["name"]
        new = fit_name(old, room)
        if new == old:
            return
        notes.append(f"{where}: name {old} cut to {new} ({len(new)} of {room} characters; {label}_max {limit})")
        stale = sum(1 for s in strings if f"{head}{old}{tail}" in s)
        if stale:
            notes.append(f"{where}: {stale} spec value(s) still name {head}{old}{tail}; change them to {head}{new}{tail}")
        obj["name"] = new

    for sprint in out["sprints"]:
        cut(sprint, f"sprint {sprint['number']:02d}", f"Sprint-{sprint['number']:02d}-", "",
            caps["folder_max"], "folder")
        for session in sprint["sessions"]:
            where = f"sprint {sprint['number']:02d} session {session['number']:02d}"
            cut(session, where, f"Session-{session['number']:02d}-", "", caps["folder_max"], "folder")
            for task in session["tasks"]:
                head = f"{task_id(out, sprint, session, task)}-{task['agent']}-"
                cut(task, f"{where} task {task['number']:02d}", head, ".md", caps["file_max"], "file")
    return out, notes, errors


def repo_prefix(out_dir, root=None):
    """(the plan folder's path from the project root with forward slashes, whether it could be measured).

    The root is the working directory unless given. An output folder outside it cannot be measured,
    and the prefix is then empty, so only the path inside the plan folder is counted.
    """
    base = Path(root).resolve() if root else Path.cwd().resolve()
    try:
        rel = Path(out_dir).resolve().relative_to(base).as_posix()
    except ValueError:
        return "", False
    return ("" if rel == "." else rel), True


def over_cap_paths(paths, prefix, cap):
    """[(path from the project root, its length)] for each path longer than `cap` characters."""
    base = prefix.strip("/")
    full = [f"{base}/{p}" if base else p for p in paths]
    return [(p, len(p)) for p in full if len(p) > cap]


def path_cap_lines(paths, out_dir, caps):
    """PATH-CAP lines for every path over `path_max` once joined to the plan folder, and the summary line."""
    prefix, measured = repo_prefix(out_dir)
    hits = over_cap_paths(paths, prefix, caps["path_max"])
    lines = [f"PATH-CAP: {p} is {n} characters, over the {caps['path_max']} cap" for p, n in hits]
    if lines:
        where = "from the project root" if measured else "inside the plan folder only, because --out is outside the project root"
        lines.append(f"REFUSED: {len(hits)} generated path(s) are over the path cap, measured {where}. "
                     "Fix: shorten a sprint, session or task Name in the spec, or pass a shorter --out folder.")
    return lines


# ---------------------------------------------------------------- heading conformance

def file_kind(name):
    n = name.replace("\\", "/").rsplit("/", 1)[-1]
    for suffix, kind in (("-Master-Plan.md", "master"), ("-Sprint-Plan.md", "sprint"),
                         ("-Orchestration.md", "orchestration"), ("-Recovery.md", "recovery")):
        if n.endswith(suffix):
            return kind
    return "task" if TASK_FILE_RE.search(n) else None


def heading_pattern(heading):
    """Exact text, or a regex when the template heading carries a placeholder (an instance heading)."""
    spans = brace_spans(heading)
    if not spans:
        return heading
    parts, pos = [], 0
    for a, b, _inner in spans:
        parts.append(re.escape(heading[pos:a]) + ".+?")
        pos = b
    parts.append(re.escape(heading[pos:]))
    return re.compile("".join(parts) + r"\Z")


def template_heading_sets(templates_dir=DEFAULT_TEMPLATES):
    """Per kind: (ordered template H2 patterns, catch-all heading = the template's last H2)."""
    out = {}
    for kind, fname in HEADING_TEMPLATE_FILES.items():
        _pre, secs = split_sections(extract_body(Path(templates_dir) / fname))
        heads = [norm_heading(s[0]) for s in secs]
        out[kind] = ([heading_pattern(h) for h in heads], heads[-1])
    return out


def _matches(heading, patterns):
    return any(p == heading if isinstance(p, str) else p.match(heading) for p in patterns)


def _fence_closes_later(lines, k, depth):
    """Whether the fence open at line k returns to an empty stack on some later line."""
    for ln in lines[k + 1:]:
        depth = fence_step(ln, depth)
        if not depth:
            return True
    return False


def check_text(text, patterns, catch_all):
    """Return (H2 count, stray H2 list). Fence-aware; a template H2 inside a stuck fence resyncs it.

    A fence is stuck when it never closes later in the file. A template H2 inside
    a fence that does close is fence content (a pasted example), so it leaves the
    depth alone and the fence's own closing line still closes it.
    """
    count, strays, depth, after = 0, [], (), False
    lines = text.replace("\r\n", "\n").split("\n")
    for k, ln in enumerate(lines):
        if ln.startswith("## "):
            h = norm_heading(ln)
            if depth and (not _matches(h, patterns) or _fence_closes_later(lines, k, depth)):
                continue
            depth = ()
            count += 1
            if after or not _matches(h, patterns):
                strays.append(h)
            if h == catch_all:
                after = True
            continue
        depth = fence_step(ln, depth)
    return count, strays


def collect_plan_files(paths):
    """Each file path as given, and the `*.md` files of each folder.

    A folder's walk skips `Outputs/` and every plan nested in another plan's folder.
    """
    files = []
    for p in map(Path, paths):
        if p.is_dir():
            files.extend(_outside_nested_plans(
                [f for f in sorted(p.rglob("*.md")) if "Outputs" not in f.relative_to(p).parts]))
        else:
            files.append(p)
    return files


def _outside_nested_plans(files):
    """`files` without the trees of nested plans.

    A folder that holds an `{Abbrev}-Master-Plan.md` or an `{Abbrev}-META-Master-Plan.md`
    is a plan folder. A plan folder below another one is nested, as a fixture tree is.
    A plan's own `Exec-` or `Meta-` child is a half of it, not a nested plan. A folder
    with no Master Plan nests nothing. A file that only ends like a Master Plan does not
    count, so it cannot hide the session that holds it.
    """
    plans = {f.parent for f in files if PLAN_MASTER_RE.match(f.name)}
    nested = {folder for folder in plans
              if not plans.isdisjoint(folder.parents)
              and not (folder.parent in plans and folder.name.startswith((EXEC_DIR_PREFIX, META_DIR_PREFIX)))}
    return [f for f in files if nested.isdisjoint(f.parents)]


def check_headings(paths, templates_dir=DEFAULT_TEMPLATES):
    """Per file: {path, kind, h2, stray}; kind None means the name is not a plan file (skipped)."""
    sets = template_heading_sets(templates_dir)
    results = []
    for f in collect_plan_files(paths):
        kind = file_kind(str(f))
        if kind is None:
            results.append({"path": str(f), "kind": None, "h2": 0, "stray": []})
            continue
        text = read_lf(f)
        if kind == "master" and SCAFFOLDING_MASTER_RE.search(text):
            kind = "scaffolding-master"
        count, strays = check_text(text, *sets[kind])
        results.append({"path": str(f), "kind": kind, "h2": count, "stray": strays})
    return results


SCOPE_CLAUSE = "Execute ONLY"
DELEGATED_MODE_RE = re.compile(r"^\*\*Mode:\*\* DELEGATED\b", re.MULTILINE)


def check_scope_lines(paths):
    """Per DELEGATED Orchestration file: {path, count}; the clause must occur exactly once."""
    results = []
    for f in collect_plan_files(paths):
        if file_kind(str(f)) != "orchestration":
            continue
        text = read_lf(f)
        if DELEGATED_MODE_RE.search(text):
            results.append({"path": str(f), "count": text.count(SCOPE_CLAUSE)})
    return results


# ---------------------------------------------------------------- CLI

def load_spec(path):
    try:
        return json.loads(Path(path).read_bytes().decode("utf-8")), None
    # ValueError covers UnicodeDecodeError, JSONDecodeError and the integer digit limit;
    # RecursionError covers nesting deeper than the interpreter's recursion limit.
    except (OSError, ValueError, RecursionError) as exc:
        return None, f"cannot read spec {path}: {exc}"


# Every error class a malformed spec value can raise inside render_all (LookupError covers KeyError
# and IndexError, ArithmeticError covers a zero division).
SPEC_VALUE_ERRORS = (ArithmeticError, AssertionError, AttributeError, LookupError, StopIteration,
                     TypeError, ValueError)


def cmd_render(args):
    spec, err = load_spec(args.spec)
    if err:
        print(f"REFUSED: {err}. Fix: pass a readable UTF-8 JSON spec.")
        return 2
    root = config_root(args.config)
    config, version_notes = load_render_config(args.config), []
    errors = lint_spec(spec, args.templates, root, config=config, notes=version_notes)
    for line in version_notes:
        print(f"NOTE: {line}")
    if errors:
        for e in errors:
            print(f"LINT: {e}")
        print(f"REFUSED: {len(errors)} spec lint error(s). Fix: correct the spec, then re-run "
              f"`scaffold_plan.py lint-spec --spec {args.spec}` until it prints `lint=clean`.")
        return 2
    out = Path(args.out)
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        print(f"REFUSED: {out} exists and is not an empty folder. Fix: pass a new or empty --out folder; "
              "the renderer never overwrites plan files.")
        return 2
    caps, cap_note = load_name_caps(args.config)
    spec, notes, cap_errors = cap_spec_names(spec, caps)
    for line in filter(None, [cap_note, *notes]):
        print(f"NOTE: {line}")
    if cap_errors:
        for e in cap_errors:
            print(f"LINT: {e}")
        print(f"REFUSED: {len(cap_errors)} name cap error(s). Fix: raise the cap in the config's plan_names block.")
        return 2
    try:
        files, _rec = render_all(spec, args.templates, date=args.date, project_root=root, plan_dir=out, config=config)
    except SPEC_VALUE_ERRORS as exc:  # defence in depth: lint_spec should reject any spec that fails here
        reason = " ".join(f"{type(exc).__name__}: {exc}".split())
        print(f"REFUSED: the render failed on a lint-clean spec ({reason}). Fix: correct the spec; "
              "lint-spec did not catch this case.")
        return 2
    over = path_cap_lines(list(files), out, caps)
    if over:
        print("\n".join(over))
        return 2
    write_tree(files, out)
    fills = sum(t.count("<!-- FILL: ") for t in files.values())
    leaked = {rel: unmasked_braces(t) for rel, t in files.items() if rel.endswith(".md")}
    leaked = {rel: names for rel, names in leaked.items() if names}
    print(f"rendered {len(files)} files to {out}; fill_markers={fills}; surviving_placeholders="
          f"{sum(len(v) for v in leaked.values())}")
    for rel, names in leaked.items():
        print(f"SURVIVING: {rel}: {', '.join(names)}")
    return 1 if leaked else 0


def cmd_lint(args):
    spec, err = load_spec(args.spec)
    if err:
        print(f"ERROR: {err}")
        return 2
    version_notes = []
    errors = lint_spec(spec, args.templates, config_root(args.config), config=load_render_config(args.config),
                       notes=version_notes)
    for line in version_notes:
        print(f"NOTE: {line}")
    for e in errors:
        print(f"LINT: {e}")
    if not errors:
        caps, cap_note = load_name_caps(args.config)
        _capped, notes, cap_errors = cap_spec_names(spec, caps)
        for line in filter(None, [cap_note, *notes]):
            print(f"NOTE: {line}")
        errors = cap_errors
        for e in errors:
            print(f"LINT: {e}")
    print("lint=clean" if not errors else f"lint_errors={len(errors)}")
    return 1 if errors else 0


def cmd_check(args):
    missing = [p for p in args.paths if not Path(p).exists()]
    if missing:
        print(f"ERROR: no such path: {', '.join(missing)}")
        return 2
    results = check_headings(args.paths, args.templates)
    total = 0
    for r in results:
        if r["kind"] is None:
            print(f"{r['path']}: skip (not a plan file name)")
            continue
        total += len(r["stray"])
        tail = "; ".join(r["stray"])
        print(f"{r['path']}: kind={r['kind']} h2={r['h2']} stray={len(r['stray'])}" + (f" [{tail}]" if tail else ""))
    print(f"stray_h2={total} files={sum(1 for r in results if r['kind'])}")
    return 1 if total else 0


def cmd_scope_line(args):
    missing = [p for p in args.paths if not Path(p).exists()]
    if missing:
        print(f"ERROR: no such path: {', '.join(missing)}")
        return 2
    results = check_scope_lines(args.paths)
    misses = 0
    for r in results:
        ok = r["count"] == 1
        misses += 0 if ok else 1
        print(f"{r['path']}: kind=orchestration scope_line={r['count']}" + ("" if ok else " MISS"))
    print(f"scope_line_misses={misses} files={len(results)}")
    return 1 if misses else 0


def cmd_writeback(args):
    """Apply `sprint_writeback` to a plan folder on disk, the path a hand-filled scaffold takes."""
    root = Path(args.dir)
    found = [p for p in root.rglob("*.md") if "Outputs" not in p.relative_to(root).parts] if root.is_dir() else []
    found = _outside_nested_plans(found)
    masters = [p for p in found if p.parent == root and PLAN_MASTER_RE.match(p.name)]
    if len(masters) != 1:
        print(f"REFUSED: {args.dir} holds {len(masters)} Master Plan files at its top level. "
              "Fix: pass the plan folder that holds exactly one.")
        return 2
    halves = {p.parent for p in found if PLAN_MASTER_RE.match(p.name)}  # the root and its own Exec- or Meta- half
    changed, notes, findings, sprints = {}, [], [], 0
    for half in sorted(halves):  # each Sprint Plan reads the register of the plan half that holds it
        held = [p for p in found if next((f for f in (p.parent, *p.parents) if f in halves), None) == half]
        own = sorted(p for p in held if p.name.endswith("-Sprint-Plan.md"))
        # The task files and Orchestrations take the derived Depends On entries.
        sessions = sorted(p for p in held if p.name.endswith("-Orchestration.md") or TASK_FILE_RE.search(p.name))
        master = min(p for p in found if p.parent == half and PLAN_MASTER_RE.match(p.name))
        register = sorted((p for p in found if p.parent == half and "-Master-Plan" in p.name),
                          key=lambda p, m=master: (p != m, p.name))
        # A fields copy tells `sprint_writeback` that the session is of version 2, whose lines come from its fields.
        copies = sorted({copy for p in sessions for copy in p.parent.glob("*-Fields.json")})
        files = {p.relative_to(root).as_posix(): p.read_bytes().decode("utf-8")
                 for p in [*register, *own, *sessions, *copies]}
        new, half_notes, half_findings = sprint_writeback(files, re.sub(r"^Meta-|(?:-META)?-Master-Plan\.md$", "", master.name))
        changed.update({rel: text for rel, text in new.items() if text != files[rel]})
        notes, findings, sprints = notes + half_notes, findings + half_findings, sprints + len(own)
    for line in notes + findings:
        print(line)
    if findings:  # write nothing, so the repair still has the rows the tables held
        print(f"writeback changed=0 sprint_plans={sprints} findings={len(findings)}: no file written. "
              "Fix: repair each finding, then run this command again.")
        return 1
    for rel, text in changed.items():
        (root / rel).write_text(text, encoding="utf-8", newline="")
    print(f"writeback changed={len(changed)} sprint_plans={sprints} findings=0")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="Render, lint and check plan skeletons from the plan templates.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("render", help="render the plan tree from a spec")
    r.add_argument("--spec", required=True)
    r.add_argument("--out", required=True)
    r.add_argument("--templates", default=str(DEFAULT_TEMPLATES))
    r.add_argument("--date", help="YYYY-MM-DD for every date placeholder (default: the spec's created)")
    r.add_argument("--config", help="the project config: its plan_names block sets the name caps and its project is the root "
                   "(default: the shipped caps and the working directory)")
    s = sub.add_parser("lint-spec", help="validate a spec")
    s.add_argument("--spec", required=True)
    s.add_argument("--templates", default=str(DEFAULT_TEMPLATES))
    s.add_argument("--config", help="the project config: its plan_names block sets the name caps and its project is the root "
                   "(default: the shipped caps and the working directory)")
    c = sub.add_parser("check-headings", help="report H2 headings outside the template set")
    c.add_argument("paths", nargs="+", metavar="PATH")
    c.add_argument("--templates", default=str(DEFAULT_TEMPLATES))
    k = sub.add_parser("check-scope-line", help="report DELEGATED Orchestrations without exactly one Execute ONLY clause")
    k.add_argument("paths", nargs="+", metavar="PATH")
    w = sub.add_parser("writeback", help="write the Sprint Plan Deliverables totals and Contract Keys rows, and the "
                   "cross-session and cross-sprint Depends On entries, of a filled plan")
    w.add_argument("--dir", required=True, help="the plan folder that holds the Master Plan")
    args = ap.parse_args(argv)
    if args.cmd == "writeback":
        return cmd_writeback(args)
    if args.cmd == "render":
        if args.date and not DATE_RE.match(args.date):
            print(f"REFUSED: --date {args.date} is not YYYY-MM-DD. Fix: pass a date such as 2026-01-31.")
            return 2
        return cmd_render(args)
    if args.cmd == "lint-spec":
        return cmd_lint(args)
    if args.cmd == "check-scope-line":
        return cmd_scope_line(args)
    return cmd_check(args)


if __name__ == "__main__":
    sys.exit(main())
