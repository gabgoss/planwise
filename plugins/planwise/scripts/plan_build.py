#!/usr/bin/env python
"""Build a plan from its spec and bodies files on the skeleton `scaffold_plan.py` renders.

The spec holds metadata and the bodies files hold prose. This script renders the
skeleton in memory, lists what a bodies author must write, lints the bodies files
against that list, and writes the tree with the bodies in place. It carries no
template text of its own, with one exception: FIRST_KEPT_LINES holds the opening of
three template lines, because no template marker says where those three sections end.

Commands (run with `python -B`):

    Name caps. Every command renders the spec after cutting each sprint, session and task
    Name that would pass its cap on a PascalCase word boundary, and prints one `NOTE:` line
    per cut. The caps come from the `plan_names` block of --config. `build` requires it.
    Without it, `keys` and `lint` search the project config upward from the spec file, and
    their first line reads `config: <path>`, or `config: none, shipped defaults` when none
    is found. `scaffold_plan.py` documents the three caps. So each command cuts the same
    names and knows the same repositories. `build` also
    refuses with exit 2, before it writes a file, when a generated path is over `path_max`
    from the working directory, and prints one `PATH-CAP:` line per path.

    Project root. The spec lint and the `Role` cells resolve a path against the project
    root that the config names. Without a config, or when it cannot be read, the root is the
    working directory. The render also receives the same config, or None in those two cases.

    keys --spec SPEC.json [--session SXX-YY] [--templates DIR] [--config FILE]
        Render in memory and print the keys of every document, in tree order:
          doc <ID> markers=<n>
            marker <name> count=<n>      one line per name, first occurrence first
            headings: ## One | ### Two   the H2 and H3 headings outside a fence
        The line before the last reads
          plan_size sessions=<n> tasks=<n> agents_delegated=<n> agents_workflow_max=<n>
        and counts the whole spec, also with --session. With a readable --config, the line
        above it is the plan handler's planned cost for the configured route:
          Planned: <n> sessions, <n> tasks, route <route>, agents <n>
        Without one the route is not known, and no such line prints. `agents_delegated` is one author
        per session. A session whose author returns PARTIAL takes one more dispatch each
        time, and the figure leaves those out. `agents_workflow_max` is one preflight per
        sprint, because a plan chain launches the workflow once per sprint, plus an author,
        a review and an apply agent per session. It leaves out the one reader per cluster
        that a launch with the optional `clusters` argument adds.
        A last line reads `fill_markers=<n> docs=<n>`. --session prints only the
        documents of one session, or only the plan documents when its value is `PLAN`,
        and the last line then totals only those documents.
        Exit 0 printed, 2 refused (unreadable spec, spec lint error, render failure,
        or a --session value that is not in the spec).

    lint --spec SPEC.json --bodies-dir DIR [--session SXX-YY] [--templates DIR] [--config FILE]
        Check the bodies files in DIR against the rendered skeleton. Prints one
        `LINT: doc=<ID> key=<key>: <reason>` line per error. Then it prints one
        `MISSING: doc=<ID> marker=<name> [<k>] under <H2>/<H3>` line per marker
        occurrence with no body, where <k> counts the occurrence in that document and
        <H2> or <H3> reads `none` when the marker has no such heading. Each group
        (the plan documents, then each session) prints at most 20 of these lines
        followed by `MISSING: +<n> more` when more remain. The summary lines follow:
          plan missing=<n> errors=<n>
          session=<SXX-YY> keys_missing=<n> errors=<n>
        The `plan` line comes first and covers the MASTER and sprint documents, which
        belong to no session. Each session then prints one `session=` line, so a count
        of those lines is a count of sessions. --session limits the check to one
        session, or to the plan documents when its value is `PLAN`.
        A missing marker that the last build did not know prints a second line, after
        the MISSING lines and before the summary lines:
          ADDED: doc=<ID> marker=<name> [<k>] (new since the last build: the template or the spec added it)
        Each group prints at most 20 of these lines, followed by `ADDED: +<n> more`,
        and one `added_since_build=<n>` line gives the total. Both print only when a
        marker is new. An ADDED marker keeps its MISSING line and its place in
        `keys_missing`. When the manifest holds no marker record and a marker has no
        body, one `NOTE:` line says so instead. See Marker record below.
        Exit 0 clean, 1 no errors but a marker has no body, 2 refused or any error.

    build --spec SPEC.json --bodies-dir DIR --out PLAN_DIR --config FILE
          [--date YYYY-MM-DD] [--force] [--skip-index] [--templates DIR]
        Run the lint, substitute the bodies into the rendered tree, write the tree to
        PLAN_DIR, and write `<ABBREV>-build-manifest.json` beside the spec, or
        `<ABBREV>-META-build-manifest.json` for a Meta plan. Prints:
          built <n> files to <PLAN_DIR>; fill_remaining=<n>; surviving_placeholders=<n>
        `fill_remaining` equals the lint's `keys_missing` total, because a marker with
        no body stays in the file. The placeholder check reads the skeleton before the
        bodies go in, because a body may hold literal braces. --config must name a
        readable file and feeds the Token Saver steps and the index step. --date sets
        every date placeholder.

        After the write, eight gates run in this order, and none stops the others:
          estimates   `token_saver_scan.main` with --scan --write-estimates, once per
                      session, naming each task file of that session with --task
          headings    `scaffold_plan.check_headings` over the tree
          deviations  `scaffold_deviations.scan` (Class A and B) and `class_c`
          aliases     the path-alias lint check, so a gate path that starts with an alias
                      no shell expands is a finding, an ERROR or a WARNING
          pre-edit    lint Checks 7 and 66, so a stated pre-edit value that the live
                      file contradicts is a finding. A WARNING alone is ok.
          dependencies lint Checks 58 and 60, from the same lint run as pre-edit. A Check 60
                      ERROR, a task that reads another task's file with no Depends On entry
                      for it, is a finding. A WARNING alone is ok. A finding also sets the
                      status of each Master Plan this run wrote to PLANNING.
          scan        the Token Saver scan with --config
          index       `generate_plans_index.py --config FILE --write` as a subprocess,
                      because its `main()` takes no argv. --skip-index skips it.
                      A written index with no row for the built plan's folder is
                      a finding.
        Then `write_manifest(out, spec)` runs again, so the manifest covers the task
        files the estimates gate rewrote. The report, after the `built` line and any
        SURVIVING, STALE and ADDED lines, holds one line per gate:
          gate=<name> status=<ok|finding|skipped> files=<n> <figures>
        `files` is the number of rendered files the gates were handed. At most 20
        indented detail lines follow a gate line, then `  +<k> more` when cut. The
        figures are `sessions= tasks= failed=` (estimates), `h2= stray=` (headings),
        `A= B= C=` (deviations), `aliases=` (aliases),
        `error= warning=` (pre-edit and dependencies),
        `green= notice= warn= critical= handled= exit=` (scan) and `exit=` (index). `failed` counts the sessions whose write-back exited
        non-zero or printed an `ERROR:` line or an unreadable entry, and one detail
        line names each such line. The scan maps its exit code 0 to ok and 1, 2 and 3
        to finding, with the code in the line. The report ends with the lines
          fill_remaining=<n>
          exit=<code>
        Exit 0 built clean, 1 built with a marker left, a placeholder surviving or a
        gate finding, 2 refused (nothing written), 3 a write failed. A failure at or
        after the first file write prints
          FAILED: the write stopped after <k> of <n> files (<reason>). ...
        runs no gate, and leaves a manifest of the files that landed. A manifest
        rewrite that fails after the gates also exits 3.

    add-sessions --spec SPEC.json --bodies-dir DIR --out PLAN_DIR --config FILE
          --session SXX-YY [--session ...] [--date YYYY-MM-DD] [--skip-index] [--templates DIR]
        Render only the named sessions into a plan that `build` already wrote, after the
        spec and the bodies gained them. The lint covers the named sessions and the plan
        bodies. The run writes no existing path, so it has no --force. It refuses a
        rendered path that exists (`EXISTS: <path>`), a session the plan already holds,
        and a spec that renames, renumbers or drops a built session (`MOVED: <path>`).
        The manifest gains the new files and keeps every earlier hash. The eight gates
        run. The estimates, headings, deviations, aliases, pre-edit and dependencies lines are cut to those that
        name a new file or report a failed call, and `outside=<n>` counts the rest. A
        dependencies line that names a new task as the producer stays too. The
        scan and index lines stay whole. A gate line's figures still count the cut lines, so
        estimates reads `failed=1` while the Sprint Plan holds no row for the new
        session. A gate that rewrites an existing file gets its bytes put back, and a
        `KEPT: <path>` line says so. The run edits no Sprint Plan and no Master Plan.
        It prints their new lines as
          ADD-ROW: <path>: <line>     each line that names a session id, or its sprint
                                      and session folders
          BLOCK: <path>: <line>       each named session's `## Session Details` block,
                                      or the whole Sprint Plan of a new sprint
          SESSIONS: sprint=<n> plan=<n>
        A sprint of version 2 that gets its second session also gets its Sprint Signoff. One
        that stands on the disk stays, and its new lines print as ADD-ROW. `sprint=` holds one count for each sprint with a named session, in sprint order.
        The Master Plan totals, such as its Write-Sets rows, are not printed. A printed
        line that still holds a FILL marker adds one `NOTE:` line and exit 1. The new task
        files, their Orchestrations and the printed blocks take the derived `Depends On`
        entries. A built task that an added task produces for gets one `NOTE:` line for
        each line that would change, and exit 1. The report ends as `build` does.

    register --plan-name NAME --abbrev ABBREV --design FILE --chain ID --config FILE
          [--date YYYY-MM-DD] [--skip-index] [--plan-mode-file]
          [--request-file FILE|-] ... [--design-is-request] [--design-file FILE] ...
          [--item-file FILE] ... [--folder DIR] ... [--supersede]
        Register a Standard plan before any task file exists. The source flags name what the
        person gave, and all of them combine: the typed text (`-` reads standard input), the
        --design file when the person wrote it, any other file with requirements, and each
        backlog item. The first file written is then the requirements copy
        `ABBREV-Requirements.md` in the bodies folder `{plans_dir}/Plan-Build/NAME/`, by
        `release_review.capture`. --folder names a folder the work will change, and the copy
        records its repository. --supersede renames the copy of an unfinished attempt first.
        In order, the command then creates `{plans_dir}/NAME/` and the bodies folder, writes
        `ABBREV-Design-Document.md` (line 1 `> Source: <path, home folder as ~>, copied
        <date>`, a blank line, then the source bytes), writes the stub `ABBREV-Master-Plan.md`
        with `**Status:** PLANNING` and a `**Requirements:**` line (the path of the copy, or
        `none`), writes `ABBREV-build-manifest.json` in the bodies folder listing only the
        stub, and runs the index gate. A later `build` with its spec in the bodies folder
        replaces the stub. Before any write it refuses a plan folder that holds a file, an
        existing manifest, a missing or empty design source, an unreadable --config, and with
        --plan-mode-file a source whose first non-blank line is not
        `plan_register.PLAN_MODE_FIRST_LINE` for the chain. It also refuses --folder or
        --supersede with no source flag, and a capture that refuses, such as over the copy of
        another plan. A `refused source:` line names each source that cannot be used. Exit 0 registered with the index gate ok or skipped, 1 a gate
        finding, 2 refused (one `REFUSED:` line, nothing written), 3 a write failed after the
        first write.

Document ids: `MASTER`, `S01` (Sprint Plan), `S01-01-ORCH`, `S01-01-RECOVERY`, and
`S01-01-03` (task 3 of session 01 of sprint 01).

Bodies format. A bodies file is Markdown. Each directive sits alone on one
line outside a fence. A directive inside a fence is body text. Three key grammars exist.

    <!-- doc: ID -->             opens a document block
    <!-- fill: name -->          opens the body of every occurrence of the marker
    <!-- fill: name [k] -->      opens the body of occurrence k only, counted from 1
    <!-- section: ## Heading --> opens the body of a section; H3 headings work too

One example per grammar, with illustrative names. `keys` prints the real ones:

    <!-- doc: S01-01-03 -->
    <!-- fill: Task Title -->              every occurrence of the marker
    Parse the input file.
    <!-- fill: Task Title [2] -->          the second occurrence only
    Parse the input and write the report.
    <!-- section: ## Notes for Agent -->   the whole section text
    Read the spec first.

A body runs to the next directive, without its outer blank lines. A marker name
compares after `scaffold_plan.norm` folds its whitespace, and it omits the marker's
braces. A heading compares as `keys` prints it. An indexed body wins over the bare
body for its occurrence. A section body replaces the text under its heading, so
every marker in that text counts as covered. The text ends where an omission of the
heading would end, so a marker past a first kept line (see Omission) still needs its
own body. A body the section text would replace is a lint error, so a section cannot
lose a fill or a child section. A bare fill with an occurrence outside the section
keeps a place to land, so it stays legal. Text before the first key of a document
block is not a body, and nothing reads it.

A section body ends before the template's closing `---`, which the build keeps. The
build therefore drops a trailing `---` from a body, and the next section follows one
separator. The file footer is the text after the last `---` outside a fence of a span
that runs to end of file, for example `**Next Step:**` or `*Last Updated:*`. The
footer is not section text. The build keeps it, a body never restates it, and a lint
error names a body that does.

A task document asks for two turn-estimate numbers, `turn extra calls` and `turn
dispatches`, on its `**Turn estimate:**` line. Each body is a plain number, as the
`{O}` and `{W}` bodies are. The extra calls are the tool calls the file cannot show: 2
for each edit past one per Output path, rereads, proof runs and fixed overhead. The
dispatches are 1, or the number of dispatches a task that cannot be split is planned
across. `scripts/turn_estimate.py` counts the derived count, so no body types it.
A body of either key that is not a plain number is a lint error.

Discovery: `--bodies-dir` reads `<ABBREV>-bodies-plan.md` and every
`<ABBREV>-bodies-SXX-YY*.md`, sorted by name and merged by doc id. A `-part{n}`
suffix therefore adds documents to its session. Each doc id appears once.

Lint errors: an unknown doc; a fill name that occurs nowhere in the doc, or an index
past its count; a section heading absent from the doc; an H2 line outside a fence;
a key outside a document block; a key given twice in one doc; a doc id given twice;
a fence still open at the end of a file; a body inside the span of a section body;
a body for a footer section that restates the file footer; a section body with text
over a heading whose span holds no marker, because it would replace template text
nobody asked for; a task with no missing Execution Steps marker whose `**Runs In:**`
line does not exempt it, by `lint_plan_strategy.task_marker`, because its cited step is absent or
names no agent, skill or user. A marker under a child H3 counts for its H2. `UNASKED_EXEMPT`
names the exempt sections, whose H3 children are exempt too. A body the plan held
before this check is grandfathered: `lint` and `build` print one `NOTE:` line for it
instead, exit as before, and the build keeps the body. The manifest decides which
bodies count. With no manifest, none does. A readable manifest with no marker record
was built before the check, so every unasked body counts. With a record, each unasked
body of a document whose entry holds names only counts. For an entry that holds counts,
only the headings the manifest's `grandfathered` table lists for the document count. A
document the record lacks keeps none, and any body that does not count is the error.
A fill for a run-time placeholder (`plugin_root`, `census:<name>`) with no marker is
not an error. The build ignores it and keeps the literal, and `lint` and `build` print
one `NOTE:` line for each one that holds text. A bare or indexed fill of an old name the
scaffolder now fills (`scaffold_plan.DERIVED_FILL_NAMES`, by the doc's template kind) with
no marker in the doc is handled the same way: the build keeps the rendered text. A name
an omission cut from the doc stays a lint error, because its marker is gone. An
indexed fill `[k]` whose name's count changed since a record that holds counts is a lint
error, because occurrence k may now name another place. A count that grew passes when
the bodies index every occurrence 1 to the new count, because a fill numbered past the
old count was written for the new layout. A shrink, or a partial set, stays the error.
A record of names only skips that check until the next build writes counts.

Two rendered files with one doc id refuse every command. A task named `Recovery`
or `Orchestration` does this, because `scaffold_plan.file_kind` reads the file suffix.

`keys_missing` counts marker occurrences with no body, so it equals the markers a
build of that session leaves in place. A body with no non-space text counts as no body.

Omission: `omit_sections` on a task names sections of that task file. On a session it
names sections of the session's Orchestration and of each of its task files, and a
document without the heading stays as it is. The key at sprint or plan level is a
lint error. A name is a heading without its `#` marks and without its trailing marker
comment or `(Required ...)` tail. Only a template `##` or `###` heading whose marker
comment says CONDITIONAL, or whose text ends in `(Required when ...)` or
`(Required for ...)`, can be omitted, and `omittable_names` reads that list from the
templates at run time. A section in RENDER_OWNED_SECTIONS is the exception: the render
decides it, so a spec cannot name it. Any other name is a lint error, and every command refuses
it. A cut runs from the heading to the next heading of equal or higher level, so an
H2 takes its H3 sections and its trailing `---` with it. An H3 keeps the `---` that
closes its parent. A cut of a section that runs to end of file stops at the footer's
`---`, so the footer stays. A cut ends sooner at the section's first kept line, when
FIRST_KEPT_LINES names one: the template sets text that belongs to the whole task
file under those headings. A section body ends at that line too, so it replaces none
of that text. The cut leaves one line at the site:

    <!-- OMITTED: <heading> (spec omit_sections) -->

Omission comes first, so `keys` and `lint` see the tree `build` writes. A body for an
omitted marker or heading is therefore a lint error.

Code-only sections. `omit_code_sections` is on for the JSON value true. At plan,
sprint, session or task level it adds the names in CODE_ONLY_SECTIONS to every task
file below it, so a reading or measuring task drops them in one setting. The build
leaves one OMITTED line for each name, as `omit_sections` does, so reviewer Check 131
reads them as authorized. Verification Commands and Comparison-Task Coverage Row are
not in the set, because a reading or measuring task still uses them. A value that is
neither true nor false is a lint error, and every command refuses it. A task that
names one of these headings in its own `omit_sections` is cut once.

Manifest guard: the manifest maps each written path to its sha256, taken with CRLF
folded to LF, so a CRLF checkout of a built tree is no hand edit. A rebuild reads it
first. When a listed file differs or is gone, or a new path would land on a file the
manifest does not list, `build` prints one `CHANGED: <path>` line each and exits 2.
A folder that holds files but has no manifest refuses the same way. --force overwrites
in every case. A rebuild never deletes a file that the spec no longer renders. The
manifest moves that path and its hash to its `stale` key, and every build prints one
`STALE: <path>` line until the file is gone. A path that returns to the spec with its
stale hash is no hand edit. A step that rewrites built files calls
`write_manifest(out, spec)` afterwards, so the final manifest matches the final tree.

Marker record: the manifest's `markers` key maps each doc id to the marker names that
document had at the last build, each with its occurrence count in that render. A build
before the counts wrote a sorted list of names instead. Every reader accepts both shapes
per doc, and a names reader gets the names from either. A first build records every rendered name, and so does a
document that is new to the manifest. A rebuild keeps each name a document knew, and adds
a new name once every occurrence of it has a body. `lint` and `build` read the record from
the manifest beside the spec. A missing occurrence whose name the document's record lacks
prints as ADDED. Two changes cause that: a template that gained the marker in a newer
plugin version, and a spec change that restores a section. A document with no record
prints MISSING only, so a session added to the spec never reads as ADDED. ADDED reads the
names alone, so a second occurrence of a known name prints MISSING only. A manifest
written before the record existed has no `markers` key. `lint` then prints one `NOTE:`
line while a marker has no body, and the next build writes the record. `lint` never
refuses over the manifest, and a missing or unreadable one prints neither line. A write
that stops part-way keeps the record of the last finished build.

The manifest's `grandfathered` key maps a doc id to the unasked section headings (see
Lint errors) its bodies held when a build wrote it. A build over a manifest with no
record, or over a document whose stored entry held names only, lists every unasked body.
A later build keeps each listed heading it still finds. A build with no manifest lists none.
The same write that stores the record stores it, and a document with none gets no
entry. `add-sessions` carries it with the record.

The manifest's `plan_size` key holds `sessions`, `tasks` and `route`: the counts of the
`keys` line, and the size gate's route for them under the config of `--config`. The route is
`inline` at or below `context.plan_inline_max_sessions`, else `context.plan_authoring`. It is
the configured route, so a fallback at run time does not show in it. `build` and
`add-sessions` write it, and a write that stops part-way keeps the last finished one.
`auto_run.py --init` copies it into the run state.

The manifest of a plan with a session of version 2 has the key `plan_dir`, the plan folder relative
to the project root. `keys` and `lint` read the last fields copies there. Without the key they read none.

Build spec format. The spec is the JSON that `scaffold_plan.py` documents under its
"Spec format" section, with its required keys and its lint rules.

Version. `spec_version` of the plan is 1 or 2, and that of a session wins for the session. A
spec without one reads as version 1, and `build` then prints one `NOTE:` line behind the `built`
line. With REFUSE_MISSING_VERSION on, `build` refuses a new plan without a version, and a new
session without one in a plan that has a manifest. `add-sessions` refuses such a session too.

Version 2. The spec holds what the planner types. The author of a session types the file
`<ABBREV>-fields-SXX-YY.json`, and `plan_fields.py` documents its keys. `lint`, `build` and
`add-sessions` read it from --bodies-dir, and `keys` from the folder of the spec. Every command
merges the files, computes the values that nobody types, and tests the merged spec. Without
--config, `keys` and `lint` take the config that they find upward from the spec file (see Name
caps). Each render writes every plan file. The tree and the manifest also hold
`<ABBREV>-SXX-YY-Fields.json` in each session folder, the copy of the fields that the next build
compares with, and a Sprint Signoff for a sprint with two or more sessions. A task that has
started keeps the growth, the producers, the samples and the limits of its copy. The change
log and the dates move only with a changed text. A body `<!-- fill: step <n> -->` gives the long
text of step <n>, and `keys` does not list it. The estimate is computed, so the keys below
marked "version 1" have no place in a session of version 2.

These things refuse a plan of version 2 with exit 2, before a file is written:
  - a fields file that is missing or no JSON, a key that stands twice, and a key of another owner
  - an error of the rules that compute and test the values, and a spec lint error
  - an extra heading in a body that names no item, and in `lint` of the whole plan or of `PLAN`
    a decision of `<ABBREV>-PlanNotes.md` without an item
  - in `build` and `add-sessions`, a template slot that no field, body or run-time name fills
  - in `lint` and `build`, an answer whose text changed while the answer and its reason stayed, unless a
    started task of the plan writes the file that the answer is about

Two files in the bodies folder keep what a person decided. `<ABBREV>-answers.jsonl` has one line
for each answer, with a hash of the typed text that it is about. `lint` writes it when the spec
has no error, and `build` when nothing refuses the build. A line that nobody can read is an
error. Delete the file, and each answer counts as a new one. `build` also appends each changed
value to `<ABBREV>-value-changes.jsonl`.

The build adds five keys that `scaffold_plan.py` does not know: `meta`, `omit_sections`,
`omit_code_sections`, `output_k` and `working_k`. `core_spec` removes them at every
level before it renders, so the core lint never sees them. `scaffold_plan.py` knows
`estimate_k` only as a number, so `core_spec` computes an "auto" estimate first (see
below).

    meta           plan level. true or false. See Meta plan below.
    omit_sections  task or session. Names of template sections to cut (Omission). In
                   version 2 an entry is an object with a name and a reason.
    omit_code_sections  version 1. Plan, sprint, session or task. true or false. See
                   Code-only sections below.
    estimate_k     version 1. Task. A number as in `scaffold_plan.py`, or the string "auto".
    output_k       version 1. Task. A number, in thousands of tokens.
    working_k      version 1. Task. A number, in thousands of tokens.

Auto estimate. A task with `estimate_k: "auto"` gets the sum of its required_context
`tokens_k`, `output_k` and `working_k`, rounded half up as the write-back rounds, so
2.5 gives 3 where Python `round` gives 2. The session and sprint totals derive from
that figure. An auto task needs `output_k` and `working_k` as numbers, and each
`tokens_k` as a finite number that is not negative. A numeric task needs both keys
or neither. No default exists, so a missing addend is a spec error:
  LINT: task <id> (<name>): <reason>        exit 2, nothing written
`output_k` and `working_k` fill the task file's `{O}` and `{W}` markers on any
task, whatever its `estimate_k`, and a numeric figure stays as written. `keys`
stops listing a marker that a spec key fills, and `lint` and `keys_missing` stop
counting it. A body for a marker that a key fills is a lint error:
  LINT: doc=<ID> key=fill: O: <reason>
`--write-estimates` re-prices only the reads term from the live files and keeps
both addends. The header it leaves can differ from the spec figure, and a
difference never fails the build.

Meta plan. `meta` is on only for the JSON value true. A plan-level value that is
neither true nor false is a lint error. A session or task `meta` key has no effect.
`build` writes to `<out>/Meta-<ABBREV>/`, so `--out` names the parent folder. An
`--out` that already ends in `Meta-<ABBREV>` is refused with exit 2. The Master Plan
becomes `<ABBREV>-META-Master-Plan.md`, each Sprint Plan becomes
`<ABBREV>-META-S<XX>-Sprint-Plan.md`, and the plan-level `Outputs/.gitkeep` is added.
A Sprint Signoff of version 2 becomes `<ABBREV>-META-S<XX>-Sprint-Signoff.md`.
The same renames apply to every link and text, bodies included. A path under
`Exec-<ABBREV>/` keeps the plain name, because it names the Exec plan of the same
abbreviation. A longer name such as `<ABBREV>-Master-Plan-Notes.md` stays too. The
rename runs after the bodies go in, so `keys`, `lint` and the doc ids keep the plain
names (`MASTER`, `S01`). The manifest paths and the eight gates read the meta root.
Every command refuses a session whose mode is not DELEGATED and a session
`Outputs/` file that lacks the prefix `<ABBREV>-META-S<XX>-<YY>-`. An output under
the plan-level `Meta-<ABBREV>/Outputs/` folder is exempt from the prefix. A relative
output reads from its session folder, so `../../Outputs/<name>` is that folder too.
A Meta plan and an Exec plan can share an abbreviation and a spec folder, so a Meta
plan keeps its own manifest. Turning `meta` on for a plan already built therefore
writes a new tree and leaves the old tree and its manifest on disk.

Report. `build` prints, in this order: the `built` line, any SURVIVING and STALE
lines, any ADDED lines with their `added_since_build=<n>` line, the eight gate lines
with their detail lines, one delta line per task file, then `fill_remaining=<n>`
and `exit=<code>`. The ADDED lines are the ones `lint` prints. The delta line reads
  delta task=<doc id> spec=<n> measured=<n>
`spec` is the computed auto figure, the numeric `estimate_k` or the price of version 2. `measured` is the
`**Estimated Tokens:**` header read from the built file after the estimates gate,
and `none` stands for a missing value. A pair that differs is the signal to read.
A delta line never changes the exit code.
"""

import argparse
import copy
import hashlib
import json
import math
import posixpath
import re
import sys
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

sys.dont_write_bytecode = True  # a direct run must not grow scripts/__pycache__
sys.path.insert(0, str(Path(__file__).resolve().parent))

import plan_item_links as item_links
import plan_open_slots as open_slots
import plan_typed_build as typed_build
import scaffold_plan as sp
from atomic_replace import write_text_atomic
from lint_plan_strategy import task_marker

BUILD_KEYS = ("meta", "omit_sections", "omit_code_sections", "output_k", "working_k")
AUTO_ESTIMATE = "auto"
AUTO_ESTIMATE_VALUE = 0  # the stand-in for an auto task whose addends are no numbers, which `estimate_errors` refuses
ESTIMATE_KEYS = ("output_k", "working_k")
ESTIMATE_MARKERS = ("O", "W")  # the `{O}` and `{W}` placeholders of the Context subtotal line, in the order of ESTIMATE_KEYS
# The two markers of a task's `**Turn estimate:**` line, and the plain number each body must be.
TURN_MARKERS = {"turn extra calls": re.compile(r"[0-9]+"), "turn dispatches": re.compile(r"[1-9][0-9]*")}
HEADER_RE = re.compile(r"^\*\*Estimated Tokens:\*\*\s*~(\d+(?:\.\d+)?)K", re.MULTILINE)
PLAN_GROUP = "PLAN"
REFUSE_MISSING_VERSION = False  # true: `build` refuses a new plan, and a new session of an old plan, that gives no `spec_version`
PARTIAL_STATUS = "PLANNING"
READY_STATUS_RE = re.compile(r"^(\*\*Status:\*\* )READY_TO_EXECUTE\b", re.MULTILINE)  # the Master Plan template's status line

MARKER_RE = re.compile(r"<!-- FILL: \{(.*?)\} -->")
HEADING_TAIL_RE = re.compile(r"\s*<!--\s*(?:REQUIRED|OPTIONAL|CONDITIONAL)\b.*?-->\s*$")
DOC_FILE_RE = re.compile(r"^[^-]+-S(\d{2,})(?:-(\d{2,}))?(?:-(\d{2,}))?-")
SESSION_RE = re.compile(r"^(S\d{2,}-\d{2,})(?!\d)")

OMIT_KINDS = ("orchestration", "task")
CONDITIONAL_RE = re.compile(r"<!--.*\bCONDITIONAL\b")
REQUIRED_TAIL_RE = re.compile(r"\s*\(Required (?:when|for)\b.*\)\s*$")
SEPARATOR = sp.SEPARATOR
footer_separator = sp.footer_separator  # the render, the build and the lint read one footer rule
# {heading: the start of the first line under it that is not the section's own text}
FIRST_KEPT_LINES = {
    "Schema Pin": "> [!constraint] No `~?` Placeholders in Token Estimates",
    "Cross-Sprint Prerequisite Grep Gate": "**Mapping Disambiguation:**",
    "Success Criteria": "### Measured Output-Size Gate",
}
# the render adds or drops these sections from the task's own metadata, so a spec cannot omit them
RENDER_OWNED_SECTIONS = ("Measured Output-Size Gate",)
# the task-file sections that only a task which writes code, SQL or copied text uses, in template order
CODE_ONLY_SECTIONS = (
    "Change-Surface Census",
    "Schema Pin",
    "Cross-Sprint Prerequisite Grep Gate",
    "Field Mapping",
    "USED-Helper Enumeration",
    "References Moved That May Now Be False",
    "Verbatim-Copy Line-Count Range",
)

DOC_KEY_RE = re.compile(r"^<!--\s*doc:\s*(.+?)\s*-->\s*$")
FILL_KEY_RE = re.compile(r"^<!--\s*fill:\s*(.+?)(?:\s+\[(\d+)\])?\s*-->\s*$")
SECTION_KEY_RE = re.compile(r"^<!--\s*section:\s*(#+\s+.+?)\s*-->\s*$")


# ---------------------------------------------------------------- spec and skeleton

def _dicts(obj, key):
    value = obj.get(key) if isinstance(obj, dict) else None
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []


def _num(value):
    """Whether `value` is a finite number that is not a boolean and not negative."""
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return False
    try:
        return math.isfinite(value) and value >= 0
    except OverflowError:  # a JSON integer past the float range
        return False


def read_costs(task):
    """The `tokens_k` value of each Required Context row of a task dict."""
    rows = task.get("required_context")
    return [r.get("tokens_k") for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []


def auto_figure(task):
    """`sum(tokens_k) + output_k + working_k` of a task dict, rounded half up, or AUTO_ESTIMATE_VALUE when an addend is no number."""
    addends = [*read_costs(task), task.get("output_k"), task.get("working_k")]
    if not all(_num(a) for a in addends):
        return AUTO_ESTIMATE_VALUE
    return int(sum(Decimal(str(a)) for a in addends).to_integral_value(rounding=ROUND_HALF_UP))


def core_spec(spec):
    """A copy of the spec holding only what `scaffold_plan.lint_spec` accepts.

    An "auto" estimate takes its computed figure here, before the render, so the session
    and sprint totals derive from it. Both addend keys are read before they are stripped.
    """
    core = copy.deepcopy(spec)
    sprints = _dicts(core, "sprints")
    sessions = [se for sprint in sprints for se in _dicts(sprint, "sessions")]
    tasks = [t for se in sessions for t in _dicts(se, "tasks")]
    for task in tasks:
        if task.get("estimate_k") == AUTO_ESTIMATE:
            task["estimate_k"] = auto_figure(task)
    for obj in [core, *sprints, *sessions, *tasks]:
        if isinstance(obj, dict):
            for key in BUILD_KEYS:
                obj.pop(key, None)
    return core


def _task_rows(spec):
    """[(doc id, task dict)] of a spec whose numbers and names passed `lint_spec`."""
    return [(f"S{sprint['number']:02d}-{session['number']:02d}-{task['number']:02d}", task)
            for sprint in _dicts(spec, "sprints") for session in _dicts(sprint, "sessions")
            for task in _dicts(session, "tasks")]


def estimate_errors(spec):
    """One lint error per task whose `output_k` and `working_k` are not both numbers, or whose auto figure cannot price a read.

    An "auto" estimate needs both, and a `tokens_k` that is finite and not negative
    on every row. A numeric estimate needs both or neither.
    """
    errors = []
    for doc, task in _task_rows(spec):
        auto = task.get("estimate_k") == AUTO_ESTIMATE
        if auto and not all(_num(value) for value in read_costs(task)):
            errors.append(f'task {doc} ({task["name"]}): estimate_k is "auto", so every required_context '
                          "tokens_k must be a finite number that is not negative")
        if not auto and not any(key in task for key in ESTIMATE_KEYS):
            continue
        bad = [key for key in ESTIMATE_KEYS if not _num(task.get(key))]
        if bad:
            need = 'estimate_k is "auto", so' if auto else "the task sets one of them, so"
            errors.append(f"task {doc} ({task['name']}): {need} output_k and working_k must both be numbers "
                          f"(not a number: {', '.join(bad)})")
    return errors


def task_figures(spec):
    """{doc id: (spec figure, {marker: text})} of a linted spec. The marker texts are empty without both keys."""
    figures = {}
    for doc, task in _task_rows(spec):
        fills = {}
        if all(_num(task.get(key)) for key in ESTIMATE_KEYS):
            fills = {name: f"{task[key]:g}" for name, key in zip(ESTIMATE_MARKERS, ESTIMATE_KEYS)}
        figure = auto_figure(task) if task.get("estimate_k") == AUTO_ESTIMATE else task.get("estimate_k")
        figures[doc] = (figure, fills)
    return figures


def doc_id(rel):
    """The doc id of a rendered path, or None for a path that is not a plan document."""
    name = rel.replace("\\", "/").rsplit("/", 1)[-1]
    kind = sp.file_kind(name)
    if kind == "master":
        return "MASTER"
    m = DOC_FILE_RE.match(name)
    if kind is None or not m:
        return None
    sprint, session, task = m.groups()
    if kind == "sprint":
        return f"S{sprint}"
    if kind == "task":
        return f"S{sprint}-{session}-{task}"
    return f"S{sprint}-{session}-{'ORCH' if kind == 'orchestration' else 'RECOVERY'}"


def session_of(doc):
    """The lint group of a doc id: its SXX-YY session, or the plan group."""
    m = SESSION_RE.match(doc)
    return m.group(1) if m else PLAN_GROUP


def heading_text(line):
    """A heading as `keys` prints it: no trailing REQUIRED, OPTIONAL or CONDITIONAL marker."""
    return sp.norm(HEADING_TAIL_RE.sub("", line))


def heading_name(line):
    """A heading as `omit_sections` names it: no `#` marks, marker comment or Required tail."""
    return REQUIRED_TAIL_RE.sub("", heading_text(line)).lstrip("#").strip()


def heading_levels(lines, patterns):
    """{line index: level} of the H1, H2 and H3 headings outside a fence, in file order.

    An H2 inside a fence follows `scaffold_plan.check_text`: it is fence content unless
    it matches a template H2 and the fence never closes.
    """
    levels, depth = {}, ()
    for k, ln in enumerate(lines):
        if ln.startswith("## "):
            if not depth or (sp._matches(sp.norm_heading(ln), patterns)
                             and not sp._fence_closes_later(lines, k, depth)):
                depth, levels[k] = (), 2
        elif ln.startswith("### ") and not depth:
            levels[k] = 3
        elif ln.startswith("# ") and not depth:
            levels[k] = 1
        else:
            depth = sp.fence_step(ln, depth)
    return levels


def span_end(levels, k, total):
    """The line index where the section opened at heading line k ends."""
    return next((j for j, level in levels.items() if j > k and level <= levels[k]), total)


def footer_leads(text):
    """The label that opens each line of the file footer, such as `**Next Step:` or `*Last Updated:`."""
    lines = text.split("\n")
    tail = lines[footer_separator(lines, 0, len(lines)) + 1:]
    return [ln.split(":", 1)[0] + ":" if ":" in ln else ln for ln in tail if ln.strip()]


def section_end(lines, levels, k):
    """Where the text of the section at heading line k ends, for omission, bodies and the lint alike.

    A span that runs to end of file stops at its footer's `---`, so the footer stays.
    """
    total = len(lines)
    end = span_end(levels, k, total)
    if end == total:
        end = footer_separator(lines, k + 1, total)
    kept = FIRST_KEPT_LINES.get(heading_name(lines[k]))
    return next((j for j in range(k + 1, end) if kept and lines[j].startswith(kept)), end)


def before_separator(lines, k, end):
    """The end of a span without the blank lines and the `---` that close it."""
    while end > k + 1 and not lines[end - 1].strip():
        end -= 1
    return end - 1 if end > k + 1 and lines[end - 1].strip() == SEPARATOR else end


def scan_doc(text, patterns):
    """Return (H2 and H3 headings outside a fence, markers as (name, H2, H3), (H3, its H2) pairs,
    the headings whose section stops at the file footer) in file order."""
    headings, markers, nested, footers = [], [], [], []
    h2, h3, h2_end, h3_end = None, None, 0, 0
    lines = text.split("\n")
    levels = heading_levels(lines, patterns)
    total = len(lines)
    for k, ln in enumerate(lines):
        h2 = h2 if k < h2_end else None
        h3 = h3 if k < h3_end else None
        level = levels.get(k)
        if level == 2 or level == 3:
            heading = heading_text(ln)
            headings.append(heading)
            if span_end(levels, k, total) == total and footer_separator(lines, k + 1, total) < total:
                footers.append(heading)
            if level == 2:
                h2, h2_end = heading, section_end(lines, levels, k)
            else:
                h3, h3_end = heading, section_end(lines, levels, k)
                if h2:
                    nested.append((h3, h2))
        markers.extend((sp.norm(name), h2, h3) for name in MARKER_RE.findall(ln))
    return headings, markers, nested, footers


class DocIdError(ValueError):
    """Two rendered files share one doc id, so one document's bodies would reach the other."""


def doc_index(files, templates_dir=sp.DEFAULT_TEMPLATES):
    """{doc id: {"headings": [...], "markers": [(name, H2, H3), ...], "nested": [...], "footers": [...], "kind": ...}}.

    `footers` names the headings whose section stops at the file footer. `footer_leads` opens each
    footer line, and is empty when `footers` is. The order is tree order.
    Raise DocIdError when two files share a doc id.
    """
    sets = sp.template_heading_sets(templates_dir)
    index, owners = {}, {}
    for rel, text in files.items():
        doc = doc_id(rel)
        if doc is None:
            continue
        if doc in owners:
            raise DocIdError(f"doc id {doc} belongs to two files: {owners[doc]} and {rel}")
        owners[doc] = rel
        kind = sp.file_kind(rel)
        headings, markers, nested, footers = scan_doc(text, sets[kind][0])
        index[doc] = {"headings": headings, "markers": markers, "nested": nested, "footers": footers,
                      "footer_leads": footer_leads(text) if footers else [], "kind": kind,
                      # a task's text, so the lint can read the marker against the authored steps
                      "skeleton": (text, sets[kind][0]) if kind == "task" else None}
    return index


# ---------------------------------------------------------------- omission

def omittable_names(templates_dir=sp.DEFAULT_TEMPLATES):
    """{file kind: [heading name, ...]} of the headings the templates let a spec omit."""
    sets = sp.template_heading_sets(templates_dir)
    names = {}
    for kind in OMIT_KINDS:
        lines = sp.extract_body(Path(templates_dir) / sp.TEMPLATE_FILES[kind]).split("\n")
        names[kind] = [heading_name(lines[k]) for k, level in heading_levels(lines, sets[kind][0]).items()
                       if level > 1 and heading_name(lines[k]) not in RENDER_OWNED_SECTIONS
                       and (CONDITIONAL_RE.search(lines[k]) or REQUIRED_TAIL_RE.search(heading_text(lines[k])))]
    return names


def _omit_names(item, label, allowed, errors):
    """The valid names of one `omit_sections` value. Add one error per invalid name."""
    value = item.get("omit_sections", [])
    if not isinstance(value, list) or not all(isinstance(name, str) for name in value):
        errors.append(f"{label}: omit_sections must be a list of heading names")
        return []
    for name in value:
        if sp.norm(name) not in allowed:
            errors.append(f'{label}: omit_sections names "{name}", which is no CONDITIONAL or '
                          "(Required when|for ...) heading of its template")
    return [sp.norm(name) for name in value if sp.norm(name) in allowed]


def _code_switch(item, label, errors):
    """Whether `omit_code_sections` is on for one spec object. A value that is no boolean adds one error and reads as off."""
    value = item.get("omit_code_sections", False)
    if not isinstance(value, bool):
        errors.append(f"{label}: omit_code_sections must be true or false, got {json.dumps(value)}")
        return False
    return value


def omit_plan(spec, allowed):
    """Return ({doc id: [heading name, ...]}, errors) for the spec's `omit_sections` and `omit_code_sections` keys.

    A true `omit_code_sections` at plan, sprint, session or task level adds CODE_ONLY_SECTIONS to each task file below it.
    A session of version 2 is skipped, because the render omits its blocks itself.
    """
    from plan_fields import version_of

    plan, errors = {}, []
    if "omit_sections" in spec:
        errors.append("plan level: omit_sections belongs on a session or a task")
    plan_code = _code_switch(spec, "plan level", errors)
    for sprint in _dicts(spec, "sprints"):
        if "omit_sections" in sprint:
            errors.append(f"sprint {sprint['number']:02d} level: omit_sections belongs on a session or a task")
        sprint_code = _code_switch(sprint, f"sprint {sprint['number']:02d}", errors) or plan_code
        for session in _dicts(sprint, "sessions"):
            if version_of(spec, session) == 2:
                continue
            sid = f"S{sprint['number']:02d}-{session['number']:02d}"
            shared = _omit_names(session, f"session {sid}", {*allowed["orchestration"], *allowed["task"]}, errors)
            plan[f"{sid}-ORCH"] = shared
            session_code = _code_switch(session, f"session {sid}", errors) or sprint_code
            for task in _dicts(session, "tasks"):
                doc = f"{sid}-{task['number']:02d}"
                own = _omit_names(task, f"task {doc}", set(allowed["task"]), errors)
                code = CODE_ONLY_SECTIONS if _code_switch(task, f"task {doc}", errors) or session_code else ()
                plan[doc] = list(dict.fromkeys([*shared, *own, *code]))
    return plan, errors


def omit_section(text, name, patterns):
    """Cut the named section and leave the OMITTED line. A doc without the heading stays as it is."""
    lines = text.split("\n")
    levels = heading_levels(lines, patterns)
    k = next((j for j, level in levels.items() if level > 1 and heading_name(lines[j]) == name), None)
    if k is None:
        return text
    end = section_end(lines, levels, k)
    if levels[k] > 2:
        end = before_separator(lines, k, end)
    head, tail = lines[:k], lines[end:]
    while head and not head[-1].strip():
        head.pop()
    while tail and not tail[0].strip():
        tail.pop(0)
    return "\n".join([*head, "", f"<!-- OMITTED: {name} (spec omit_sections) -->", "", *tail])


def omit_files(files, plan, templates_dir):
    """A copy of the rendered tree with every section of `plan` cut."""
    sets = sp.template_heading_sets(templates_dir)
    out = dict(files)
    for rel, text in files.items():
        for name in plan.get(doc_id(rel), ()):
            text = omit_section(text, name, sets[sp.file_kind(rel)][0])
        out[rel] = text
    return out


def mark_cut(index, rendered, plan, templates_dir):
    """Give each document the marker names its omissions cut (`cut`), so a fill of one stays a lint error."""
    whole = doc_index({rel: text for rel, text in rendered.items() if plan.get(doc_id(rel))}, templates_dir)
    for doc, info in whole.items():
        if doc in index:
            index[doc]["cut"] = {m[0] for m in info["markers"]} - {m[0] for m in index[doc]["markers"]}
    return index


# ---------------------------------------------------------------- meta plans

META_MODE = "DELEGATED"
OUTPUTS_DIR = "Outputs"


def is_meta(spec):
    """Whether `spec` is a Meta plan. Only `true` at plan level switches it on."""
    return spec.get("meta") is True


def in_session_outputs(path, abbrev):
    """Whether a task output sits under an `Outputs/` folder other than the plan-level `Meta-<ABBREV>/Outputs/`.

    The path reads from its session folder, two folders below the meta root, so `../../Outputs/` is the plan level.
    """
    plain = path.replace("\\", "/").rstrip("/")
    folders = posixpath.normpath(f"Meta-{abbrev}/sprint/session/{plain}").split("/")[:-1]
    return any(name == OUTPUTS_DIR and folders[k - 1:k] != [f"Meta-{abbrev}"] for k, name in enumerate(folders))


def meta_errors(spec):
    """The errors of the plan-level `meta` key: a value that is no boolean, then under `true` one error
    per session that is not DELEGATED and per session output without the META prefix."""
    from render_rows import output_entries

    value = spec.get("meta", False)
    if not isinstance(value, bool):
        return [f"plan level: meta must be true or false, got {json.dumps(value)}"]
    errors, abbrev = [], spec["abbrev"]
    for sprint in _dicts(spec, "sprints") if value else ():
        for session in _dicts(sprint, "sessions"):
            sid = f"S{sprint['number']:02d}-{session['number']:02d}"
            prefix = f"{abbrev}-META-{sid}-"
            if session["mode"] != META_MODE:
                errors.append(f"session {sid}: mode is {session['mode']}, and a meta plan session must be {META_MODE}")
            for task in _dicts(session, "tasks"):
                errors.extend(f'task {sid}-{task["number"]:02d}: output "{path}" must start with {prefix}'
                              for path in (entry["path"] for entry in output_entries(task)) if in_session_outputs(path, abbrev)
                              and not path.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1].startswith(prefix))
    return errors


def meta_tree(files, abbrev, signoff=False):
    """The tree of a Meta plan: the two plan file kinds renamed, their tokens rewritten, and the plan `Outputs/` folder.

    One pattern serves the paths and the texts, so a link and the file it names cannot
    part. It also takes the `{Abbrev}-S{XX}-Sprint-Plan` form, because the task template
    prints that form as a literal example. The doc ids read the plain names, so this
    runs after the bodies go in. A path under `Exec-<ABBREV>/` matches first and stays
    whole, because the Exec plan keeps the plain names. A fields copy keeps its text, because the next build compares its values.
    With `signoff`, which a plan of version 2 gives, the Sprint Signoff gets the name of its siblings too.
    """
    name = re.escape(abbrev)
    token = re.compile(rf"(?<![\w-])Exec-{name}[/\\][^\s()\[\]<>`'\",]*|(?<![\w-])({name}|\{{Abbrev\}})-"
                       rf"(?=(?:Master-Plan|S(?:\d{{2,}}|\{{XX\}})-Sprint-{'(?:Plan|Signoff)' if signoff else 'Plan'})(?![\w-]))")

    def rewrite(text):
        return token.sub(lambda m: f"{m.group(1)}-META-" if m.group(1) else m.group(0), text)

    tree = {rewrite(rel): rewrite(text) if rel.endswith(".md") else text for rel, text in files.items()}
    tree[f"{OUTPUTS_DIR}/.gitkeep"] = ""
    return tree


def name_caps(args):
    """The `plan_names` caps of `--config`, or the shipped defaults. A config that cannot be read prints one NOTE."""
    caps, note = sp.load_name_caps(getattr(args, "config", None))
    if note:
        print(f"NOTE: {note}")
    return caps


def render_config(args):
    """The loaded dict of the config that `render_command` settled, or None. `name_caps` already prints the one NOTE for a config that cannot be read."""
    return sp.load_render_config(getattr(args, "config", None))


def load_or_refuse(spec_path):
    """The spec at `spec_path`, or None after a refusal."""
    spec, err = sp.load_spec(spec_path)
    if err:
        print(f"REFUSED: {err}. Fix: pass a readable UTF-8 JSON spec.")
        return None
    return spec


def refuse_errors(errors, label, fix):
    """Print the errors, then the REFUSED line."""
    for e in errors:
        print(f"LINT: {e}")
    print(f"REFUSED: {len(errors)} {label} error(s). Fix: {fix}")


def render_core(spec_path, templates_dir, *, date=None, caps=None, spec=None, project_root=None, plan_dir=None,
                bodies_dir=None, state=None, config=None):
    """Lint the core spec, cut its over-cap names, render it and cut its omissions. Print the refusal and return None on failure.

    `caps` is the `plan_names` caps dict, and the shipped defaults apply when it is None. Each cut prints a NOTE line.
    `spec` skips the file read. `project_root` is where the lint and the `Role` cells look for a path (default: the working directory).
    `plan_dir` is the folder the sprint folders are written into, and the Cross-Sprint Refs line reads it.
    `bodies_dir` holds the fields files of a spec of version 2, by default beside the spec. `state` is the dict of
    `plan_typed_build.prepare`, which only `build` gives. The tree of a command with a `plan_dir` holds the fields copies.
    `config` is the loaded project config dict, or None. The lint and the render receive it.
    """
    spec = load_or_refuse(spec_path) if spec is None else spec
    if spec is None:
        return None
    ready = None
    try:
        if typed_build.is_typed(spec):
            ready = typed_build.prepare(spec, spec_path, templates_dir, bodies_dir=bodies_dir or Path(spec_path).parent,
                                        project_root=project_root, config=config, plan_dir=plan_dir, state=state)
            for line in ready.notes:
                print(f"NOTE: {line}")
            if ready.errors:
                return refuse_errors(ready.errors, "spec lint", "correct the spec or the fields file, then re-run this command.")
            core = ready.core
        else:
            core = core_spec(spec)
            errors = sp.lint_spec(core, templates_dir, project_root, config=config)
            if errors:
                return refuse_errors(errors, "spec lint", "correct the spec, then re-run this command.")
        core, notes, errors = sp.cap_spec_names(core, caps or sp.DEFAULT_NAME_CAPS)
        for line in notes:
            print(f"NOTE: {line}")
        if errors:
            return refuse_errors(errors, "name cap", "raise the cap in the config's plan_names block.")
        plan, errors = omit_plan(spec, omittable_names(templates_dir))
        if errors:
            return refuse_errors(errors, "omit_sections", "name only an omittable heading.")
        errors = meta_errors({**core, "meta": spec.get("meta", False)} if ready else spec)
        if errors:
            return refuse_errors(errors, "meta plan", "correct the meta value, the session mode or the output name.")
        errors = estimate_errors(spec)
        if errors:
            return refuse_errors(errors, "estimate", "give the task both output_k and working_k as numbers, "
                                 "and each tokens_k a finite figure that is not negative.")
        rendered, _rec = sp.render_all(
            core, templates_dir, date=date, project_root=project_root, plan_dir=plan_dir, config=config,
            **(typed_build.with_names(ready, core) if ready else {}))
        files = omit_files(rendered, plan, templates_dir)
        index = mark_cut(doc_index(files, templates_dir), rendered, plan, templates_dir)
        if ready:
            typed_build.finish(ready, core, files, index, project_root=project_root, plan_dir=plan_dir)
        return core, files, index
    except DocIdError as exc:
        print(f"REFUSED: {exc}. Fix: rename the task, so its file name ends in no session or plan document suffix.")
        return None
    except (OSError, UnicodeDecodeError, *sp.SPEC_VALUE_ERRORS) as exc:
        reason = " ".join(f"{type(exc).__name__}: {exc}".split())
        print(f"REFUSED: the render failed ({reason}). Fix: correct the spec or the --templates folder.")
        return None


# ---------------------------------------------------------------- bodies files

def _key_label(name, k):
    return f"fill: {name}" if k is None else f"fill: {name} [{k}]"


def _new_doc(source):
    return {"source": source, "fills": {}, "sections": {}}


def parse_bodies(text, source="bodies"):
    """Return (docs, errors) for one bodies file.

    docs is {doc id: {"source", "fills": {(name, k or None): body}, "sections": {heading: body}}}.
    errors is a list of (doc id or None, message).
    """
    docs, errors = {}, []
    doc, label, slot, key, buf, depth = None, "none", None, None, [], ()

    def close():
        if slot is not None:
            text = "\n".join(buf).strip("\n")
            slot[key] = text if text.strip() else ""  # no non-space text is no body, for every later check
        buf.clear()

    def open_key(table, new_key, new_label):
        nonlocal slot, key, label
        close()
        label = new_label
        if doc is None:
            errors.append((None, f"doc=none key={new_label}: the key sits outside a document block in {source}"))
            slot = None
        elif new_key in table:
            errors.append((doc, f"doc={doc} key={new_label}: the key appears twice in this doc"))
            slot = None
        else:
            slot, key = table, new_key

    for ln in text.split("\n"):
        hit = None
        if not depth:
            hit = DOC_KEY_RE.match(ln) or FILL_KEY_RE.match(ln) or SECTION_KEY_RE.match(ln)
        if hit and hit.re is DOC_KEY_RE:
            close()
            slot, label, doc = None, "none", hit.group(1)
            if doc in docs:
                errors.append((doc, f"doc={doc} key=doc: the doc id appears twice in {source}"))
            docs.setdefault(doc, _new_doc(source))
        elif hit and hit.re is FILL_KEY_RE:
            k = int(hit.group(2)) if hit.group(2) else None
            name = sp.norm(hit.group(1))
            open_key(docs[doc]["fills"] if doc else {}, (name, k), _key_label(name, k))
        elif hit:
            heading = sp.norm(hit.group(1))
            open_key(docs[doc]["sections"] if doc else {}, heading, f"section: {heading}")
        else:
            if ln.startswith("## ") and not depth:
                errors.append((doc, f"doc={doc or 'none'} key={label}: H2 line outside a fence: {ln.rstrip()}"))
            depth = sp.fence_step(ln, depth)
            buf.append(ln)
    close()
    if depth:
        errors.append((doc, f"doc={doc or 'none'} key={label}: a fence is still open at the end of {source}"))
    return docs, errors


def bodies_files(bodies_dir, abbrev):
    """The bodies files of a plan, sorted by name."""
    pattern = re.compile(rf"^{re.escape(abbrev)}-bodies-(?:plan|S\d{{2,}}-\d{{2,}}.*)\.md$")
    return sorted((p for p in Path(bodies_dir).iterdir() if p.is_file() and pattern.match(p.name)),
                  key=lambda p: p.name)


def _file_group(path, abbrev):
    return session_of(path.name[len(f"{abbrev}-bodies-"):])


def load_bodies(bodies_dir, abbrev):
    """Merge a plan's bodies files by doc id. Return (docs, errors as (group, message))."""
    docs, errors = {}, []
    for path in bodies_files(bodies_dir, abbrev):
        try:
            parsed, found = parse_bodies(sp.read_lf(path), path.name)
        except (OSError, UnicodeDecodeError) as exc:
            errors.append((_file_group(path, abbrev), f"doc=none key=none: cannot read bodies file {path.name}: {exc}"))
            continue
        errors.extend((session_of(doc) if doc else _file_group(path, abbrev), msg) for doc, msg in found)
        for doc, body in parsed.items():
            if doc in docs:
                both = f"{docs[doc]['source']} and {path.name}"
                errors.append((session_of(doc), f"doc={doc} key=doc: the doc id appears in both {both}"))
            else:
                docs[doc] = body
    return docs, errors


def retired_names(info):
    """The old names the scaffolder now fills in this document's kind, less the names an omission cut."""
    return sp.DERIVED_FILL_NAMES.get(info.get("kind"), frozenset()) - info.get("cut", set())


def shift_error(doc, label, k, old, new, indexed=frozenset()):
    """The error for an indexed fill whose name's count moved since a record that holds counts, or None.

    `indexed` holds the occurrence numbers the bodies fill with text. A count that grew passes when they
    cover every occurrence, because a fill numbered past the old count was written for the new layout.
    """
    if k is None or old is None or old == new or (new > old and set(range(1, new + 1)) <= set(indexed)):
        return None
    return (f"doc={doc} key={label}: the marker count changed from {old} at the last build to {new}, so occurrence "
            f"{k} may name another place. Fix: rewrite the fill as a section body, or as a bare fill when every "
            "occurrence takes the same text.")


# Sections a body may replace with no marker: the author writes the task file's Before and After commands, and
# the catch-all section exists to take author text. The H3 children of each are exempt too.
UNASKED_EXEMPT = frozenset({"## Verification Commands", "## Plan-Specific Sections"})


def unasked_sections(body, info):
    """The headings of section bodies with text whose span holds no marker, less the exempt sections.

    A marker counts for its H2 and its H3. A heading absent from the doc has its own error, so it is skipped.
    """
    asked = {heading for _name, h2, h3 in info["markers"] for heading in (h2, h3) if heading}
    exempt = UNASKED_EXEMPT | {child for child, parent in info["nested"] if parent in UNASKED_EXEMPT}
    return [heading for heading, text in body["sections"].items()
            if text and heading in info["headings"] and heading not in asked | exempt]


def grandfathered(doc, body, info, known, granted=None, unrecorded=False):
    """The unasked section headings of `doc` that the plan held before the check, so the build keeps them.

    A readable manifest with no record (`unrecorded`) and a record entry of names only were both written
    before the check, so every unasked heading counts. An entry of counts keeps only the headings `granted`,
    the manifest's grandfathered table, lists for the document. No manifest, or a doc the record lacks, keeps none.
    """
    entry = None if known is None else known.get(doc)
    if body is None or (entry is None and not unrecorded):
        return []
    unasked = unasked_sections(body, info)
    if entry is None or isinstance(entry, list):
        return unasked
    return [h for h in unasked if h in (granted or {}).get(doc, ())]


def grandfather_record(known, granted, index, docs, unrecorded=False):
    """{doc id: [heading, ...]} a build records: the grandfathered headings each document's bodies hold now."""
    table = {doc: grandfathered(doc, docs.get(doc), info, known, granted, unrecorded) for doc, info in index.items()}
    return {doc: headings for doc, headings in table.items() if headings}


def unasked_report(docs, index, known, session=None, granted=None, unrecorded=False):
    """One `NOTE:` line per grandfathered unasked section body, so the build keeps it."""
    return [f"NOTE: doc={doc} key=section: {heading}: no marker asks for this section, and the plan was built "
            "before this check, so the build keeps the body. Fix: delete the body from the bodies file."
            for doc, body in docs.items() if doc in index and session in (None, session_of(doc))
            for heading in grandfathered(doc, body, index[doc], known, granted, unrecorded)]


def key_errors(doc, body, info, recorded=None, kept=(), ids=None):
    """The lint errors of one parsed document against its rendered index entry.

    `recorded` is the document's {name: count} at the last build, or None when the record holds names only.
    `kept` names the grandfathered unasked section headings, each a `NOTE:` line, not an error.
    """
    counts = {}
    for name, _h2, _h3 in info["markers"]:
        counts[name] = counts.get(name, 0) + 1
    errors = []
    for name, k in body["fills"]:
        label = _key_label(name, k)
        if k is None and name in info.get("steps", ()):
            continue  # the long text of a typed step, which the render placed
        if name not in counts:
            # An older render marked the run-time and the now-derived names, so an older bodies file may fill one.
            if not sp.RUNTIME_NAME_RE.fullmatch(name) and name not in retired_names(info):
                errors.append(f"doc={doc} key={label}: the marker occurs nowhere in this doc")
        elif k is not None and not 1 <= k <= counts[name]:
            errors.append(f"doc={doc} key={label}: the marker occurs {counts[name]} time(s) in this doc")
        elif shifted := shift_error(doc, label, k, (recorded or {}).get(name), counts[name],
                                    {i for (n, i), text in body["fills"].items() if n == name and text}):
            errors.append(shifted)
    errors.extend(f"doc={doc} key={_key_label(name, k)}: the body is a plain number, so write digits only"
                  for (name, k), text in body["fills"].items()
                  if name in TURN_MARKERS and text and not TURN_MARKERS[name].fullmatch(text.strip()))
    errors.extend(f"doc={doc} key=section: {heading}: the heading is absent from this doc"
                  for heading in body["sections"] if heading not in info["headings"])
    errors.extend(f"doc={doc} key=section: {heading}: no marker in this doc asks for this section, so the body "
                  "would replace template text. Fix: delete the body from the bodies file."
                  for heading in unasked_sections(body, info) if heading not in kept)
    return errors + overlap_errors(doc, body, info) + footer_errors(doc, body, info) + item_links.heading_errors(doc, body, ids, info)


def footer_errors(doc, body, info):
    """One error per body of a footer section that restates the file footer after its last `---`.

    The build keeps the footer, so a body that carries it would render the footer twice. Other
    text after a `---` is the body's own. `info` may lack the "footers" key, which reads as no
    footer section.
    """
    errors, leads = [], tuple(info.get("footer_leads", ()))
    for heading in info.get("footers", ()):
        lines = body["sections"].get(heading, "").split("\n")
        tail = lines[footer_separator(lines, 0, len(lines)) + 1:]
        if any(ln.startswith(leads) for ln in tail):
            errors.append(f"doc={doc} key=section: {heading}: the body restates the file footer after its last ---; "
                          "the build keeps the footer, so remove it from the body")
    return errors


def overlap_errors(doc, body, info):
    """One error per body that a section body would replace. An empty body replaces nothing and loses nothing."""
    sections = {heading for heading, text in body["sections"].items() if text}
    covers = {}
    for name, h2, h3 in info["markers"]:
        covers.setdefault(name, []).append(h2 if h2 in sections else h3 if h3 in sections else None)
    lost = []
    for (name, k), text in body["fills"].items():
        spots = covers.get(name, [])
        spots = spots[k - 1:k] if k else spots
        if text and spots and all(spots):  # a bare fill with an occurrence outside the section still lands there
            lost.append((_key_label(name, k), spots[0]))
    lost.extend((f"section: {child}", parent) for child, parent in info["nested"]
                if child in sections and parent in sections)
    return [f"doc={doc} key={label}: the section body of {heading} replaces this key, so its body is lost"
            for label, heading in lost]


def missing_keys(body, info):
    """One (name, occurrence, h2, h3) per marker occurrence in this document with no body."""
    fills = body["fills"] if body else {}
    sections = {h for h, text in body["sections"].items() if text} if body else set()
    missing, seen = [], {}
    for name, h2, h3 in info["markers"]:
        seen[name] = seen.get(name, 0) + 1
        covered = fills.get((name, seen[name])) or fills.get((name, None)) or h2 in sections or h3 in sections
        if not covered:
            missing.append((name, seen[name], h2, h3))
    return missing


def section_covers(body, info, name):
    """Whether a section body with text replaces every occurrence of marker `name`."""
    sections = {heading for heading, text in body["sections"].items() if text} if body else ()
    return all(h2 in sections or h3 in sections for marker, h2, h3 in info["markers"] if marker == name)


def fill_estimates(docs, figures, index):
    """Put the spec's `{O}` and `{W}` fills into `docs`, except where a section body replaces the marker.

    Return one (group, error) per marker that a body also fills.
    """
    errors = []
    for doc, (_figure, fills) in figures.items():
        if doc not in index:
            continue
        present = {m[0] for m in index[doc]["markers"]}
        for name, text in fills.items():
            body = docs.get(doc)
            if name not in present:
                continue
            if body and any(n == name and t for (n, _k), t in body["fills"].items()):
                message = (f"doc={doc} key=fill: {name}: the spec fills this marker from "
                           f"output_k and working_k, so a body for it is a second source")
                errors.append((session_of(doc), message))
            elif not section_covers(body, index[doc], name):
                docs.setdefault(doc, _new_doc("spec"))["fills"][(name, None)] = text
    return errors


def load_all_bodies(spec_path, bodies_dir, core, index, spec=None):
    """Return (docs, load errors, figures): the bodies files with the spec's `{O}` and `{W}` fills merged in."""
    docs, load_errors = load_bodies(bodies_dir, core["abbrev"])
    figures = task_figures(sp.load_spec(spec_path)[0] if spec is None else spec)
    return docs, [*load_errors, *fill_estimates(docs, figures, index)], typed_build.with_prices(figures, core)


ADDED_REASON = "(new since the last build: the template or the spec added it)"


def lint_bodies(index, docs, load_errors=(), session=None, known=None, granted=None, unrecorded=False, spec=None):
    """Return (error lines, summary rows {group, keys_missing, errors, missing, added}) in report order.

    `missing` holds one line per marker occurrence with no body, and `keys_missing` is its length.
    `known` is the last build's marker record, names or {name: count} per document. `added` holds one line
    per missing occurrence whose name the document's record lacks. A document with no record adds no line.
    A document whose record holds counts also gets the shift check of `key_errors`. `granted` is the
    manifest's grandfathered table and `unrecorded` says a readable manifest holds no record, both read
    by `grandfathered`.
    """
    groups, added = {PLAN_GROUP: []}, {}
    for doc in index:
        groups.setdefault(session_of(doc), [])
    errors = list(load_errors)
    for doc, body in docs.items():
        if doc in index:
            recorded = None if known is None else known.get(doc)  # a names-only record skips the shift check
            recorded = recorded if isinstance(recorded, dict) else None
            kept = grandfathered(doc, body, index[doc], known, granted, unrecorded)
            errors.extend((session_of(doc), msg) for msg in key_errors(
                doc, body, index[doc], recorded, kept, item_links.item_ids(spec, session_of(doc))))
        else:
            errors.append((session_of(doc), f"doc={doc} key=doc: the doc is not in the rendered tree"))
    for doc, info in index.items():
        group = session_of(doc)
        seen = None if known is None else known.get(doc)
        absent = missing_keys(docs.get(doc), info)
        for name, k, h2, h3 in absent:
            groups[group].append(f"doc={doc} marker={name} [{k}] under {h2 or 'none'}/{h3 or 'none'}")
            if seen is not None and name not in seen:
                added.setdefault(group, []).append(f"doc={doc} marker={name} [{k}] {ADDED_REASON}")
        # A step still to be written cannot be judged. A marker missing elsewhere does not matter.
        if info.get("skeleton") and not any(h2 == "## Execution Steps" for _name, _k, h2, _h3 in absent):
            text, patterns = info["skeleton"]
            marker = task_marker(apply_doc(text, docs.get(doc), patterns)[0])
            if marker and marker[2]:
                errors.append((group, f"doc={doc} key=runs_in: **Runs In:** {marker[2]}"))
    for group, _msg in errors:
        groups.setdefault(group, [])
    wanted = [g for g in groups if session in (None, g)]
    lines = [msg for group, msg in errors if group in wanted]
    rows = [{"group": g, "keys_missing": len(groups[g]), "missing": groups[g], "added": added.get(g, []),
             "errors": sum(1 for e, _m in errors if e == g)} for g in wanted]
    return lines, rows


def ignored_report(docs, index, session=None):
    """One `NOTE:` line per run-time or derived fill with text and no marker, so no run drops text in silence."""
    lines = []
    for doc, body in docs.items():
        if doc not in index or session not in (None, session_of(doc)):
            continue
        names, retired = {name for name, _h2, _h3 in index[doc]["markers"]}, retired_names(index[doc])
        for (name, k), text in body["fills"].items():
            if not text or name in names:
                continue
            if sp.RUNTIME_NAME_RE.fullmatch(name):
                lines.append(f"NOTE: doc={doc} key={_key_label(name, k)}: the run fills this name, so the build "
                             "ignores this body and keeps the literal. Fix: delete the body from the bodies file.")
            elif name in retired:
                lines.append(f"NOTE: doc={doc} key={_key_label(name, k)}: the scaffolder now fills this name, so "
                             "the build ignores this body and keeps the rendered text. Fix: delete the body from "
                             "the bodies file.")
    return lines


def added_report(rows, manifest, unrecorded=False):
    """The lines that say which missing markers are new since the last build, or an empty list.

    Each group gives at most DETAIL_LIMIT `ADDED:` lines, and one `added_since_build=<n>` line follows.
    With `unrecorded`, a manifest that holds no marker record gives one `NOTE:` line while a marker has no body.
    """
    lines, total = [], 0
    for row in rows:
        total += len(row["added"])
        lines.extend(f"ADDED: {line}" for line in row["added"][:DETAIL_LIMIT])
        if len(row["added"]) > DETAIL_LIMIT:
            lines.append(f"ADDED: +{len(row['added']) - DETAIL_LIMIT} more")
    if total:
        return [*lines, f"added_since_build={total}"]
    if unrecorded and any(row["keys_missing"] for row in rows):
        note = (f"NOTE: {manifest.name} holds no marker record, so this run cannot tell a marker that is new since "
                "the last build from an unwritten body. The next build writes the record.")
        return [note]
    return []


# ---------------------------------------------------------------- apply

def drop_closing_separator(body):
    """The body without its trailing blank lines and one closing `---`, when text remains."""
    lines = body.split("\n")
    while lines and not lines[-1].strip():
        lines.pop()
    if lines and lines[-1].strip() == SEPARATOR:
        lines.pop()
        while lines and not lines[-1].strip():
            lines.pop()
    return "\n".join(lines) if lines else body


def apply_doc(text, body, patterns):
    """Substitute one document's bodies. Return (text, markers left in place).

    The walk matches `missing_keys`: an occurrence counts from 1 across the whole
    document, a section span covers its markers, and an empty body is no body. One
    pass over the skeleton means marker text inside a body stays as written.
    """
    fills = body["fills"] if body else {}
    sections = {h: t for h, t in body["sections"].items() if t} if body else {}
    lines = text.split("\n")
    levels = heading_levels(lines, patterns)
    seen, left, out, skip = {}, 0, [], 0

    def count(name):
        seen[name] = seen.get(name, 0) + 1
        return seen[name]

    def fill(match):
        nonlocal left
        name = sp.norm(match.group(1))
        value = fills.get((name, count(name))) or fills.get((name, None))
        left += 0 if value else 1
        return value or match.group(0)

    for k, ln in enumerate(lines):
        if k < skip:
            for name in MARKER_RE.findall(ln):
                count(sp.norm(name))
            continue
        out.append(MARKER_RE.sub(fill, ln))
        section = sections.get(heading_text(ln)) if levels.get(k, 0) > 1 else None
        if section:
            end = section_end(lines, levels, k)
            kept = before_separator(lines, k, end)
            skip = kept if kept < end and lines[kept].strip() == SEPARATOR else end
            if skip < len(lines) and lines[skip].strip() == SEPARATOR:
                section = drop_closing_separator(section)  # the next kept line is a `---`, so the body adds none
            out.extend(["", section, ""])
    return "\n".join(out), left


def apply_bodies(files, docs, templates_dir):
    """Return (the tree with every body in place, marker occurrences left in place)."""
    sets = sp.template_heading_sets(templates_dir)
    out, left = dict(files), 0
    for rel, text in files.items():
        doc = doc_id(rel)
        if doc is not None:
            out[rel], remaining = apply_doc(text, docs.get(doc), sets[sp.file_kind(rel)][0])
            left += remaining
    return out, left


def partial_status(files):
    """Return the tree with the Master Plan's ready status replaced by PARTIAL_STATUS, for a build that leaves markers unfilled."""
    out = dict(files)
    for rel, text in files.items():
        if doc_id(rel) == "MASTER":
            out[rel] = READY_STATUS_RE.sub(rf"\g<1>{PARTIAL_STATUS}", text, count=1)
    return out


# ---------------------------------------------------------------- manifest

MANIFEST_ERRORS = (OSError, UnicodeDecodeError, ValueError, KeyError, TypeError, AttributeError)


def manifest_path(spec, loaded=None):
    """`<ABBREV>-build-manifest.json` beside the spec file at path `spec`, with `-META` after the abbreviation on a Meta plan."""
    if loaded is None:
        loaded, err = sp.load_spec(spec)
        if err:
            raise ValueError(err)
    return Path(spec).parent / f"{loaded['abbrev']}{'-META' if is_meta(loaded) else ''}-build-manifest.json"


def read_manifest(path):
    """{relative path: sha256} of the built files in a manifest file."""
    return dict(json.loads(Path(path).read_text(encoding="utf-8"))["files"])


def read_stale(path):
    """{relative path: sha256} of the files a manifest keeps after the spec dropped them."""
    return dict(json.loads(Path(path).read_text(encoding="utf-8")).get("stale", {}))


def marker_table(path):
    """The record as stored: {doc id: [name, ...] or {name: count}}, or None when the manifest holds no record."""
    table = json.loads(Path(path).read_text(encoding="utf-8")).get("markers")
    return None if table is None else dict(table)


def read_markers(path):
    """{doc id: [marker name, ...]} that the last build recorded, or None when the manifest holds no record."""
    table = marker_table(path)
    return None if table is None else {doc: list(names) for doc, names in table.items()}


def read_marker_counts(path):
    """{doc id: {marker name: count}} the last build recorded, None for a names-only doc, or None with no record."""
    table = marker_table(path)
    return None if table is None else {doc: dict(v) if isinstance(v, dict) else None for doc, v in table.items()}


def marker_record(path):
    """(the last build's marker record as stored, or None; whether a readable manifest holds no record).

    A missing or unreadable manifest gives (None, False), so a command that only reports never refuses over it.
    """
    try:
        known = marker_table(path)
    except MANIFEST_ERRORS:
        return None, False
    return known, known is None


def granted_table(path):
    """{doc id: [heading, ...]} of the manifest's grandfathered table, or {} when it holds none or cannot be read."""
    try:
        return dict(json.loads(Path(path).read_text(encoding="utf-8")).get("grandfathered", {}))
    except MANIFEST_ERRORS:
        return {}


def read_plan_size(path):
    """The manifest's {"sessions", "tasks", "route"} record, or None when it holds none or cannot be read."""
    try:
        record = json.loads(Path(path).read_text(encoding="utf-8")).get("plan_size")
        size = {"sessions": record["sessions"], "tasks": record["tasks"], "route": record["route"]}
    except MANIFEST_ERRORS:
        return None
    return size if [type(value) for value in size.values()] == [int, int, str] else None


def known_markers(old, index, docs):
    """{doc id: {marker name: count}} a build records: each name a document had when its bodies were last built.

    A document absent from `old`, the last build's record, records every rendered name. A document
    in `old` keeps each rendered name it knew, and gains a new name once no occurrence of it lacks a body.
    Each count is the name's occurrences in the current render.
    """
    table = {}
    for doc, info in index.items():
        rendered = [m[0] for m in info["markers"]]
        names = set(rendered)
        if old is not None and doc in old:
            unwritten = {name for name, _k, _h2, _h3 in missing_keys(docs.get(doc), info)}
            names -= unwritten - set(old[doc])
        table[doc] = {name: rendered.count(name) for name in sorted(names)}
    return table


def file_hash(path):
    """sha256 of the file's bytes with CRLF folded to LF, so a checkout's line endings never count as an edit."""
    return hashlib.sha256(Path(path).read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def store_manifest(path, hashes, stale, markers=None, granted=None, size=None, place=None):
    """Write the manifest tables, each sorted by key. `markers` of None writes no marker record.

    `granted` is the grandfathered table, written beside the record when it holds a document.
    `size` is the plan size record, and None writes none. `place` is the plan folder, and None keeps the one on the disk.
    """
    place = typed_build.read_place(path) if place is None else place
    data = {"files": dict(sorted(hashes.items())), "stale": dict(sorted(stale.items()))}
    if markers is not None:
        data["markers"] = {doc: dict(sorted(names.items())) if isinstance(names, dict) else sorted(names)
                           for doc, names in sorted(markers.items())}
        if granted:
            data["grandfathered"] = {doc: sorted(headings) for doc, headings in sorted(granted.items())}
    if size is not None:
        data["plan_size"] = size
    if place is not None:
        data["plan_dir"] = place
    write_text_atomic(path, json.dumps(data, indent=2) + "\n")


def write_manifest(out, spec, rels=None, stale=None, path=None, markers=None, granted=None, size=None, place=None):
    """Hash the built files under `out` into the manifest beside `spec`. Return its path.

    `rels` names the files, `stale` holds the dropped paths with their hashes, `markers`
    holds the marker record, `granted` the grandfathered table, `size` the plan size record and `place` the plan folder.
    Each defaults to what the manifest already lists. A step that rewrites built files calls
    this with `out` and `spec` alone.
    """
    path = manifest_path(spec) if path is None else path
    names = read_manifest(path) if rels is None else rels
    kept = read_stale(path) if stale is None else stale
    known = marker_record(path)[0] if markers is None else markers
    granted = granted_table(path) if granted is None else granted
    size = read_plan_size(path) if size is None else size
    store_manifest(path, {rel: file_hash(Path(out) / rel) for rel in names}, kept, known, granted, size, place)
    return path


def record_landed(out, spec, landed, stale, path=None):
    """Record the files of a write that stopped, so the next build can tell them from hand edits.

    A file the write never reached keeps its earlier hash, because nothing here has
    checked its bytes. The file that stopped the write keeps its earlier hash too. The
    marker record and the plan size stay as the last finished build wrote them.
    """
    path = manifest_path(spec) if path is None else path
    try:
        earlier = read_manifest(path)
    except MANIFEST_ERRORS:
        earlier = {}
    hashes = {rel: digest for rel, digest in earlier.items() if rel not in stale}
    hashes.update({rel: file_hash(Path(out) / rel) for rel in landed})
    store_manifest(path, hashes, stale, marker_record(path)[0], granted_table(path), read_plan_size(path))


def changed_files(out, manifest, rels, stale=None):
    """The listed files that differ or are gone, and the unlisted `rels` a write would replace.

    An unlisted path that still matches its `stale` hash is the build's own earlier file.
    """
    out, stale = Path(out), stale or {}
    changed = [rel for rel, digest in manifest.items()
               if not (out / rel).is_file() or file_hash(out / rel) != digest]
    replaced = [rel for rel in rels if rel not in manifest and (out / rel).exists()
                and not ((out / rel).is_file() and file_hash(out / rel) == stale.get(rel))]
    return sorted({*changed, *replaced})


def guard_refusal(out, path, rels):
    """Return the refusal lines of a build into `out`, or an empty list when it may write."""
    out = Path(out)
    if not path.exists():
        if out.exists() and any(out.iterdir()):
            return [(f"REFUSED: {out} holds files and {path.name} does not exist. "
                     "Fix: pass an empty folder, or re-run with --force to overwrite.")]
        return []
    try:
        changed = changed_files(out, read_manifest(path), rels, read_stale(path))
    except MANIFEST_ERRORS as exc:
        return [(f"REFUSED: cannot read {path.name} ({type(exc).__name__}: {exc}). "
                 "Fix: restore the file, or re-run with --force to overwrite.")]
    if not changed:
        return []
    return [*(f"CHANGED: {rel}" for rel in changed),
            (f"REFUSED: {len(changed)} file(s) differ from {path.name}. "
             "Fix: keep the edits elsewhere, or re-run with --force to overwrite them.")]


def stale_files(path, rels, out):
    """{path: sha256} of the files on disk that an earlier manifest holds and this build does not write."""
    try:
        earlier = {**read_stale(path), **read_manifest(path)}
    except MANIFEST_ERRORS:
        return {}
    return {rel: digest for rel, digest in sorted(earlier.items())
            if rel not in rels and (Path(out) / rel).is_file()}


def write_built(files, out, landed):
    """Write the tree file by file. Each finished path joins `landed`, so a caller that catches an OSError can count them."""
    out = Path(out)
    for rel, text in files.items():
        (out / rel).parent.mkdir(parents=True, exist_ok=True)
        (out / rel).write_bytes(text.encode("utf-8"))
        landed.append(rel)


# ---------------------------------------------------------------- CLI

def sprint_folder_root(args, spec):
    """The folder a build writes the sprint folders into: `--out`, or its `Meta-{abbrev}` child for a
    meta spec. None when the command takes no `--out`."""
    if getattr(args, "out", None) is None:
        return None
    out = Path(args.out)
    meta = f"Meta-{spec['abbrev']}" if is_meta(spec) else None
    return out / meta if meta and out.name != meta else out


def find_config(args):
    """Give a command without `--config` the project config above its spec file, and print which one."""
    from config_loader import find_config_upward

    if not getattr(args, "config", None):
        found = find_config_upward(Path(args.spec).resolve().parent)
        print(f"config: {found or 'none, shipped defaults'}")
        args.config = str(found) if found else None


def render_command(args, date=None, state=None):
    """Read the spec once and render it. Return (caps, spec, core, files, index), or None on refusal. `state` goes to `render_core`."""
    find_config(args)
    caps = name_caps(args)
    spec = load_or_refuse(args.spec)
    root = sp.config_root(getattr(args, "config", None))
    config = render_config(args)
    built = None
    if spec is not None:
        # A spec with no `abbrev` is refused by the lint inside render_core.
        plan_dir = sprint_folder_root(args, spec) if isinstance(spec, dict) and "abbrev" in spec else None
        built = render_core(args.spec, args.templates, date=date, caps=caps, spec=spec, project_root=root,
                            plan_dir=plan_dir, bodies_dir=getattr(args, "bodies_dir", None), state=state, config=config)
    session = getattr(args, "session", None)
    if built and session and session != PLAN_GROUP and session not in {session_of(d) for d in built[2]}:
        print(f"REFUSED: session {session} is not in the spec. Fix: pass a session such as S01-01.")
        return None
    return None if built is None else (caps, spec, *built)


def plan_size(spec):
    """(sessions, tasks) of the whole spec."""
    sessions = [session for sprint in spec["sprints"] for session in sprint["sessions"]]
    return len(sessions), sum(len(session["tasks"]) for session in sessions)


def size_record(spec, config):
    """The manifest's plan size record: the `plan_size` counts, and the size gate's route under `config`."""
    from config_loader import get_token_saver_extension_config

    sessions, tasks = plan_size(spec)
    settings = get_token_saver_extension_config(config or {})
    route = "inline" if sessions <= settings["plan_inline_max_sessions"] else settings["plan_authoring"]
    return {"sessions": sessions, "tasks": tasks, "route": route}


def planned_line(spec, config, agents):
    """The planned cost line of the plan handler's size gate. `agents` maps a `plan_size` field to its figure."""
    from plan_preflight import AGENTS_KEY, PLANNED_LINE

    size = size_record(spec, config)
    return PLANNED_LINE.format(**size, agents=agents.get(AGENTS_KEY.get(size["route"]), 0))


def cmd_keys(args):
    ready = render_command(args)
    if ready is None:
        return 2
    _caps, spec, _core, _files, index = ready
    figures = task_figures(spec)
    total = 0
    shown = 0
    for doc, info in index.items():
        if args.session and session_of(doc) != args.session:
            continue
        shown += 1
        filled = set(figures.get(doc, (None, {}))[1])  # the spec fills these, so no body is needed
        markers = [m for m in info["markers"] if m[0] not in filled]
        total += len(markers)
        print(f"doc {doc} markers={len(markers)}")
        counts = {}
        for name, _h2, _h3 in markers:
            counts[name] = counts.get(name, 0) + 1
        for name, count in counts.items():
            print(f"  marker {name} count={count}")
        print(f"  headings: {' | '.join(info['headings'])}")
    sessions, tasks = plan_size(spec)
    agents = {"agents_delegated": sessions, "agents_workflow_max": len(spec["sprints"]) + 3 * sessions}
    config = render_config(args)
    if config is not None:
        print(planned_line(spec, config, agents))
    print(f"plan_size sessions={sessions} tasks={tasks} {' '.join(f'{key}={n}' for key, n in agents.items())}")
    print(f"fill_markers={total} docs={shown}")
    return 0


def cmd_lint(args):
    state = {}
    ready = render_command(args, state=state)
    if ready is None:
        return 2
    _caps, spec, core, _files, index = ready
    if not Path(args.bodies_dir).is_dir():
        print(f"REFUSED: {args.bodies_dir} is not a folder. Fix: pass the folder that holds the bodies files.")
        return 2
    docs, load_errors, _figures = load_all_bodies(args.spec, args.bodies_dir, core, index, spec)
    manifest = manifest_path(args.spec, spec)
    known, unrecorded = marker_record(manifest)
    granted = granted_table(manifest)
    typed, told = state.get("typed", spec), []
    load_errors = [*load_errors, *((PLAN_GROUP, line) for line in typed_build.keep_answers(state, args.bodies_dir))]
    if args.session in (None, PLAN_GROUP):
        errors, told = item_links.decision_errors(typed, args.bodies_dir)
        load_errors = [*load_errors, *((PLAN_GROUP, line) for line in errors)]
    lines, rows = lint_bodies(index, docs, load_errors, args.session, known, granted, unrecorded, typed)
    for line in lines:
        print(f"LINT: {line}")
    for row in rows:
        for line in row["missing"][:DETAIL_LIMIT]:
            print(f"MISSING: {line}")
        if len(row["missing"]) > DETAIL_LIMIT:
            print(f"MISSING: +{len(row['missing']) - DETAIL_LIMIT} more")
    # Both reports go before the summary lines, which stay last.
    notes = ignored_report(docs, index, args.session) + unasked_report(docs, index, known, args.session, granted,
                                                                       unrecorded)
    for line in [f"NOTE: {line}" for line in told] + notes + added_report(rows, manifest, unrecorded):
        print(line)
    for row in rows:
        if row["group"] == PLAN_GROUP:
            print(f"plan missing={row['keys_missing']} errors={row['errors']}")
        else:
            print(f"session={row['group']} keys_missing={row['keys_missing']} errors={row['errors']}")
    if lines:
        return 2
    return 1 if any(row["keys_missing"] for row in rows) else 0


def build_inputs_refusal(args):
    """The refusal line of a bad `build` argument, or None."""
    from constants import PLAN_BUILD_DIRNAME

    checks = [
        (Path(args.out).name == PLAN_BUILD_DIRNAME,
         f"{PLAN_BUILD_DIRNAME} is the folder that holds the plan bodies, so no plan may use that name. Fix: pass a different plan folder name."),
        (args.date and not sp.DATE_RE.match(args.date), f"--date {args.date} is not YYYY-MM-DD. Fix: pass a date such as 2026-01-31."),
        (not Path(args.config).is_file(), f"{args.config} is not a file. Fix: pass the project's config file."),
        (not Path(args.bodies_dir).is_dir(), f"{args.bodies_dir} is not a folder. Fix: pass the folder that holds the bodies files."),
        (Path(args.out).exists() and not Path(args.out).is_dir(), f"{args.out} is not a folder. Fix: pass a folder for --out."),
    ]
    return next((f"REFUSED: {line}" for bad, line in checks if bad), None)


# ---------------------------------------------------------------- gate chain

GATES = ("estimates", "headings", "deviations", "aliases", "pre-edit", "dependencies", "scan", "index")
DETAIL_LIMIT = 20
INDEX_SCRIPT = Path(__file__).resolve().parent / "generate_plans_index.py"
LEVELS_RE = re.compile(r"(\d+) Green, (\d+) Notice, (\d+) Warn, (\d+) Critical \((\d+) handled")
WORKLIST_ITEM_RE = re.compile(r"^  - \S")
UNREADABLE_HEAD_RE = re.compile(r"^Totals not re-rolled \(\d+\)")


def _first_lines(text, limit=3):
    return [ln.strip() for ln in text.splitlines() if ln.strip()][:limit]


def _call_scan(argv):
    """Run `token_saver_scan.main(argv)` in process. Return (exit code, stdout, stderr)."""
    import contextlib
    import io

    import token_saver_scan

    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = token_saver_scan.main(argv)
    return code, out.getvalue(), err.getvalue()


def session_tasks(files):
    """{SXX-YY: [relative path of each task file]} of the rendered tree, in tree order."""
    groups = {}
    for rel in files:
        if sp.file_kind(rel.replace("\\", "/").rsplit("/", 1)[-1]) == "task":
            groups.setdefault(session_of(doc_id(rel)), []).append(rel)
    return groups


def writeback_problems(stdout):
    """The `ERROR:` lines and the unreadable entries of a write-back report, which can exit 0 with either."""
    problems, listing = [], False
    for ln in stdout.splitlines():
        entry = listing and ln.startswith("  ")
        if entry or ln.startswith("ERROR:"):
            problems.append(ln.strip())
        listing = entry or bool(UNREADABLE_HEAD_RE.match(ln))
    return problems


def gate_estimates(out, config, files):
    """`token_saver.py --scan --write-estimates`, once per session, over that session's task files."""
    groups = session_tasks(files)
    failed, details = 0, []
    for session, rels in groups.items():
        argv = ["--scan", "--write-estimates", "--plan", str(out), "--config", str(config)]
        for rel in rels:
            argv += ["--task", str(Path(out) / rel)]
        code, stdout, stderr = _call_scan(argv)
        problems = [*_first_lines(stderr, 1), *writeback_problems(stdout)]
        if code or problems:
            failed += 1
            details.extend(f"session={session} exit={code}: {reason}"
                           for reason in problems or ["write-back reported errors"])
    status = "finding" if failed else "ok"
    figures = f"sessions={len(groups)} tasks={sum(len(r) for r in groups.values())} failed={failed}"
    return status, figures, details


def gate_headings(out, templates):
    results = sp.check_headings([Path(out)], templates)
    details = [f"{Path(r['path']).relative_to(Path(out)).as_posix()}: {stray}"
               for r in results for stray in r["stray"]]
    status = "finding" if details else "ok"
    return status, f"h2={sum(r['h2'] for r in results)} stray={len(details)}", details


def gate_deviations(out, templates):
    import scaffold_deviations as sd

    root = Path(out).resolve()
    try:
        found = sd.scan(root, sd.load_templates(templates)) + sd.class_c(root)
    except (OSError, UnicodeDecodeError, StopIteration, ValueError, KeyError, sd.PlanReadError) as exc:
        return "finding", "A=0 B=0 C=0", [f"cannot grade the tree: {type(exc).__name__}: {exc}"]
    counts = {c: sum(1 for k, _line in found if k == c) for c in "ABC"}
    return ("finding" if found else "ok"), f"A={counts['A']} B={counts['B']} C={counts['C']}", [ln for _k, ln in found]


def gate_aliases(out):
    """The path-alias lint check: a gate path whose first segment is an alias no shell expands. Runs no command."""
    import lint_verification_gates as lint
    from lint_gate_checks_aliases import CHECKS

    root = Path(out).resolve()
    context = lint.LintContext(plan_root=root, execute=False, commands=lint.extract_commands(root))
    found = [f for check in CHECKS for f in check(context)]
    found.sort(key=lambda f: f["severity"] != lint.SEVERITY_ERROR)  # the report cuts the list, so errors lead
    details = [f"{f['file']}:{f['line']}: Check {f['check']} {f['severity']}: {f['message']}" for f in found]
    return ("finding" if found else "ok"), f"aliases={len(found)}", details


def lint_findings(out):
    """The findings of one lint run over the built tree. The pre-edit and dependencies gates read it."""
    import contextlib
    import io

    import lint_verification_gates as lint

    with contextlib.redirect_stdout(io.StringIO()):
        return lint.lint_plan(Path(out).resolve())


def _finding_line(finding):
    return f"{finding['file']}:{finding['line']}: Check {finding['check']} {finding['severity']}: {finding['message']}"


def gate_pre_edit(out, *, findings=None):
    """Lint Checks 7 and 66: a gate that states a pre-edit value the live file does not hold."""
    import lint_verification_gates as lint

    found = [f for f in (lint_findings(out) if findings is None else findings) if f["check"] in (7, 66)]
    found.sort(key=lambda f: f["severity"] != lint.SEVERITY_ERROR)  # the report cuts the list, so errors lead
    errors = sum(f["severity"] == lint.SEVERITY_ERROR for f in found)
    details = [_finding_line(f) for f in found]
    return ("finding" if errors else "ok"), f"error={errors} warning={len(found) - errors}", details


def gate_dependencies(out, *, findings=None):
    """Lint Checks 58 and 60: a task that reads another task's file and does not declare it.

    Only a Check 60 ERROR is a finding. Check 58 and the Check 60 WARNINGs advise, so they are counted and not listed.
    """
    import lint_verification_gates as lint

    found = [f for f in (lint_findings(out) if findings is None else findings) if f["check"] in (58, 60)]
    errors = [f for f in found if f["check"] == 60 and f["severity"] == lint.SEVERITY_ERROR]
    figures = f"error={len(errors)} warning={len(found) - len(errors)}"
    return ("finding" if errors else "ok"), figures, [_finding_line(f) for f in errors]


def mark_not_ready(out, files):
    """Set the status of each Master Plan this run wrote to PARTIAL_STATUS. Every other byte stays."""
    texts = {rel: (Path(out) / rel).read_bytes().decode("utf-8") for rel in files if doc_id(rel) == "MASTER"}
    for rel, text in partial_status(texts).items():
        if text != texts[rel]:
            (Path(out) / rel).write_bytes(text.encode("utf-8"))


def gate_scan(out, config):
    """The Token Saver scan. Exit 0 is ok, 1 a Warn file or worse, 2 or 3 a refusal. All but 0 are findings."""
    code, stdout, stderr = _call_scan(["--scan", "--plan", str(out), "--config", str(config)])
    levels = LEVELS_RE.search(stdout)
    names = ("green", "notice", "warn", "critical", "handled")
    figures = " ".join(f"{n}={v}" for n, v in zip(names, levels.groups())) + " " if levels else ""
    details = [ln.strip()[2:] for ln in stdout.splitlines() if WORKLIST_ITEM_RE.match(ln)]
    if code in (2, 3):
        details = [*_first_lines(stderr, 1), *details]
    return ("finding" if code else "ok"), f"{figures}exit={code}", details


def gate_index(config, skip, abbrev, out):
    """`generate_plans_index.py --write` as a subprocess: its main() takes no argv, so it cannot run in process.

    The row is matched by abbreviation and folder: its Path must be `out` relative to the plans folder.
    A Meta plan and its Exec plan share one abbreviation, so the abbreviation alone cannot tell them apart.
    A clean write with no such row is a finding, because the index walk never reached the plan.
    """
    if skip:
        return "skipped", "exit=none", []
    import os
    import subprocess

    from config_loader import load_config
    from parse_plans import parse_index_table

    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    proc = subprocess.run([sys.executable, "-B", str(INDEX_SCRIPT), "--config", str(config), "--write", "--json"],
                          capture_output=True, text=True, encoding="utf-8", env=env, check=False)
    figures = f"exit={proc.returncode}"
    if proc.returncode:
        return "finding", figures, _first_lines(proc.stderr, DETAIL_LIMIT + 1)
    index = Path(json.loads(proc.stdout)["index"])
    plans_dir = Path(load_config(config_path=Path(config))["_plans_dir"]).resolve()
    try:
        expected = Path(out).resolve().relative_to(plans_dir).as_posix() + "/"
    except ValueError:
        return "finding", figures, [f"{out} is outside {plans_dir}. Fix: build into a folder the index walk reads."]
    if any(row.abbrev == abbrev and row.path == expected
           for row in parse_index_table(index.read_text(encoding="utf-8")).rows):
        return "ok", figures, []
    return "finding", figures, [(f"{index} holds no row for {abbrev} at {expected}. "
                                 "Fix: build into a folder the index walk reads.")]


def run_chain(args, files, abbrev):
    """Run the eight gates in order after the write. No gate stops the others. Return [(name, status, figures, details)].

    A dependencies finding, a crash of that gate included, sets the written Master Plan status to PARTIAL_STATUS
    before the scan and index gates read the tree.
    """
    lint_run = []  # [(findings, None)] or [(None, the exception)]: one lint run feeds both lint gates, a failed one too

    def found():
        if not lint_run:
            try:
                lint_run.append((lint_findings(args.out), None))
            except Exception as exc:  # noqa: BLE001 - both gates raise it again, and the loop below reports each
                lint_run.append((None, exc))
        findings, error = lint_run[0]
        if error:
            raise error
        return findings

    calls = {
        "estimates": lambda: gate_estimates(args.out, args.config, files),
        "headings": lambda: gate_headings(args.out, args.templates),
        "deviations": lambda: gate_deviations(args.out, args.templates),
        "aliases": lambda: gate_aliases(args.out),
        "pre-edit": lambda: gate_pre_edit(args.out, findings=found()),
        "dependencies": lambda: gate_dependencies(args.out, findings=found()),
        "scan": lambda: gate_scan(args.out, args.config),
        "index": lambda: gate_index(args.config, args.skip_index, abbrev, args.out),
    }
    report = []
    for name in GATES:
        try:
            result = calls[name]()
        except Exception as exc:  # noqa: BLE001 - a gate that raises is a finding, and the next gate still runs
            reason = " ".join(f"{type(exc).__name__}: {exc}".split())
            result = ("finding", "crashed=1", [f"the gate raised {reason[:300]}"])
        if name == "dependencies" and result[0] == "finding":
            try:
                mark_not_ready(args.out, files)
            except (OSError, UnicodeDecodeError) as exc:
                stuck = (f"the Master Plan status is not set to {PARTIAL_STATUS} ({type(exc).__name__}: {exc}). "
                         "Fix: free the --out folder, then re-run.")
                result = (result[0], result[1], [stuck, *result[2]])
        report.append((name, *result))
    return report


def print_gates(gates, count):
    """One line per gate, then at most DETAIL_LIMIT detail lines each."""
    for name, status, figures, details in gates:
        print(f"gate={name} status={status} files={count} {figures}")
        for line in details[:DETAIL_LIMIT]:
            print(f"  {line}")
        if len(details) > DETAIL_LIMIT:
            print(f"  +{len(details) - DETAIL_LIMIT} more")


def delta_lines(out, files, figures):
    """One `delta task=<id> spec=<n> measured=<n>` line per task file: the spec figure against the header on disk.

    The write-back prices the reads from the live files, so a gap is information and never a failure.
    """
    lines = []
    for rel in files:
        if sp.file_kind(rel.replace("\\", "/").rsplit("/", 1)[-1]) != "task":
            continue
        doc = doc_id(rel)
        figure = figures.get(doc, (None, {}))[0]
        try:
            found = HEADER_RE.search((Path(out) / rel).read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError):
            found = None
        shown = "none" if figure is None else figure if abs(figure) > sys.float_info.max else f"{figure:g}"  # `:g` overflows past the float range
        lines.append(f"delta task={doc} spec={shown} measured={found.group(1) if found else 'none'}")
    return lines


def write_failure(args, exc, landed, total, stale, left, path):
    """Report a write that stopped. Record what landed, so the next build can tell it from hand edits. Return 3."""
    reason = " ".join(f"{type(exc).__name__}: {exc}".split())
    print(f"FAILED: the write stopped after {len(landed)} of {total} files ({reason}). "
          "Fix: free the --out folder, then re-run.")
    if landed:
        try:
            record_landed(args.out, args.spec, landed, stale, path)
        except MANIFEST_ERRORS as err:
            print(f"FAILED: the landed files are not in the manifest ({type(err).__name__}: {err}). "
                  "Fix: re-run with --force once the --out folder is free.")
    print(f"fill_remaining={left}\nexit=3")
    return 3


def cmd_build(args):
    from plan_fields import version_of

    refusal = build_inputs_refusal(args)
    if refusal:
        print(refusal)
        return 2
    state = {}
    ready = render_command(args, args.date, state)
    if ready is None:
        return 2
    caps, spec, core, skeleton, index = ready
    path = manifest_path(args.spec, spec)
    missing = typed_build.version_errors(spec, path) if REFUSE_MISSING_VERSION else []
    if missing:
        refuse_errors(missing, "version", typed_build.VERSION_FIX)
        return 2
    docs, load_errors, figures = load_all_bodies(args.spec, args.bodies_dir, core, index, spec)
    (known, unrecorded), granted = marker_record(path), granted_table(path)
    lines, rows = lint_bodies(index, docs, load_errors, known=known, granted=granted, unrecorded=unrecorded,
                              spec=state.get("typed", spec))
    if lines:
        refuse_errors(lines, "bodies lint", "correct the bodies files, then re-run this command.")
        return 2
    files, left = apply_bodies(skeleton, docs, args.templates)
    files, writeback_notes, writeback_findings = sp.sprint_writeback(files, core["abbrev"])
    unfilled = open_slots.slot_errors(open_slots.open_slots(skeleton, files, args.templates, spec))
    if unfilled:
        refuse_errors(unfilled, "open slot", "write a body for the slot, or type the field that fills it.")
        return 2
    if left:
        files = partial_status(files)
    if is_meta(spec):
        root = f"Meta-{core['abbrev']}"
        if Path(args.out).resolve().name == root:
            print(f"REFUSED: --out {args.out} already ends in {root}, and the build adds that folder. "
                  "Fix: pass its parent folder.")
            return 2
        args.out = str(Path(args.out) / root)
        refusal = build_inputs_refusal(args)
        if refusal:
            print(refusal)
            return 2
        skeleton, files = (meta_tree(tree, core["abbrev"], version_of(spec) == 2) for tree in (skeleton, files))
    over = sp.path_cap_lines(list(files), args.out, caps)
    if over:
        print("\n".join(over))
        return 2
    guard = [] if args.force else guard_refusal(args.out, path, skeleton)
    if guard:
        print("\n".join(guard))
        return 2
    files = typed_build.with_logs(files, state, args.out, args.date)
    stale = stale_files(path, skeleton, args.out)
    # A Sprint Signoff has no doc id. Only the close knows its open names.
    leaked = {rel: names for rel, t in skeleton.items() if doc_id(rel) and not open_slots.of_version_2(rel, spec)
              and (names := sp.unmasked_braces(t))}
    size = size_record(spec, render_config(args))
    unrecorded_values = typed_build.record_changes(state, args.bodies_dir)
    if unrecorded_values:
        refuse_errors(unrecorded_values, "record", "free the file, then re-run this command.")
        return 2
    landed = []
    try:
        write_built(files, args.out, landed)
        write_manifest(args.out, args.spec, files, stale, path, known_markers(known, index, docs),
                       grandfather_record(known, granted, index, docs, unrecorded), size,
                       typed_build.place_to_keep(args.out, spec, sp.config_root(args.config)))
    except OSError as exc:
        return write_failure(args, exc, landed, len(files), stale, left, path)
    print(f"built {len(files)} files to {args.out}; fill_remaining={left}; surviving_placeholders="
          f"{sum(len(v) for v in leaked.values())}")
    for rel, names in leaked.items():
        print(f"SURVIVING: {rel}: {', '.join(names)}")
    for rel in stale:
        print(f"STALE: {rel}")
    notes = ignored_report(docs, index) + unasked_report(docs, index, known, granted=granted, unrecorded=unrecorded)
    if version_of(spec) == 1:
        print(f"NOTE: {typed_build.VERSION_1}")
    for line in notes + added_report(rows, path) + writeback_notes + writeback_findings:
        print(line)
    gates = run_chain(args, files, core["abbrev"])
    print_gates(gates, len(files))
    for line in delta_lines(args.out, files, figures):
        print(line)
    try:
        write_manifest(args.out, args.spec, None, None, path)  # the estimates gate rewrote task files after the first manifest
    except MANIFEST_ERRORS as exc:
        print(f"REFUSED: the manifest rewrite failed ({type(exc).__name__}: {exc}). Fix: free the --out folder, then re-run.")
        print(f"fill_remaining={left}\nexit=3")
        return 3
    code = 1 if left or leaked or writeback_findings or any(status == "finding" for _n, status, _f, _d in gates) else 0
    print(f"fill_remaining={left}\nexit={code}")
    return code


def main(argv=None):
    ap = argparse.ArgumentParser(description="List a plan's body keys, lint its bodies files, and build it.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    k = sub.add_parser("keys", help="print every document's markers and headings")
    k.add_argument("--spec", required=True)
    k.add_argument("--session", help="print only one session's documents, such as S01-01, or PLAN for the plan documents")
    k.add_argument("--templates", default=str(sp.DEFAULT_TEMPLATES))
    k.add_argument("--config", help="the project config: its plan_names block sets the name caps and its project is the root "
                   "(default: the config found upward from the spec file)")
    s = sub.add_parser("lint", help="check the bodies files against the rendered skeleton")
    s.add_argument("--spec", required=True)
    s.add_argument("--bodies-dir", required=True)
    s.add_argument("--session", help="limit the check to one session, such as S01-01")
    s.add_argument("--templates", default=str(sp.DEFAULT_TEMPLATES))
    s.add_argument("--config", help="the project config: its plan_names block sets the name caps and its project is the root "
                   "(default: the config found upward from the spec file)")
    b = sub.add_parser("build", help="write the tree with its bodies, and the sha256 manifest")
    b.add_argument("--spec", required=True)
    b.add_argument("--bodies-dir", required=True)
    b.add_argument("--out", required=True)
    b.add_argument("--config", required=True,
                   help="the project config: its plan_names block sets the name caps and its project is the root")
    b.add_argument("--date", help="YYYY-MM-DD for every date placeholder (default: the spec's created)")
    b.add_argument("--force", action="store_true", help="overwrite files that differ from the manifest")
    b.add_argument("--skip-index", action="store_true", help="do not run generate_plans_index.py --write")
    b.add_argument("--templates", default=str(sp.DEFAULT_TEMPLATES))
    a = sub.add_parser("add-sessions", help="render only the named sessions into an existing built plan, "
                       "and print the plan rows to add")
    a.add_argument("--spec", required=True)
    a.add_argument("--bodies-dir", required=True)
    a.add_argument("--out", required=True)
    a.add_argument("--config", required=True,
                   help="the project config: its plan_names block sets the name caps and its project is the root")
    a.add_argument("--session", dest="sessions", action="append", required=True,
                   help="a session to add, such as S01-02; repeat the flag for more")
    a.add_argument("--date", help="YYYY-MM-DD for every date placeholder (default: the spec's created)")
    a.add_argument("--skip-index", action="store_true", help="do not run generate_plans_index.py --write")
    a.add_argument("--templates", default=str(sp.DEFAULT_TEMPLATES))
    r = sub.add_parser("register", help="register a plan before its build: folders, Design Document, stub, manifest")
    r.add_argument("--plan-name", required=True, help="the plan folder name, such as OrchardLedger")
    r.add_argument("--abbrev", required=True, help="the plan abbreviation, such as QZX")
    r.add_argument("--design", required=True, help="the design source file to copy")
    r.add_argument("--chain", required=True, help="the chain id that the plan-mode line names")
    r.add_argument("--config", required=True, help="the project config: it names the plans folder")
    r.add_argument("--date", help="YYYY-MM-DD for the copy line and the stub (default: today)")
    r.add_argument("--skip-index", action="store_true", help="do not run generate_plans_index.py --write")
    r.add_argument("--plan-mode-file", action="store_true",
                   help="the design source is a plan-mode file: its first non-blank line must be the fixed line")
    # The source flags of the requirements copy fill one list of (kind, path) pairs, in the order given.
    for kind, text in (("request", "the request as the person typed it; `-` reads standard input"),
                       ("design", "a file with requirements that is not the --design file"),
                       ("item", "a backlog item that the plan resolves")):
        r.add_argument(f"--{kind}-file", dest="sources", action="append", type=lambda path, kind=kind: (kind, path),
                       metavar="FILE", help=f"a source of the requirements copy: {text}; repeatable")
    r.add_argument("--design-is-request", dest="sources", action="append_const", const=("design", None),
                   help="a source of the requirements copy: the --design file, because the person wrote it")
    r.add_argument("--folder", action="append", metavar="DIR",
                   help="a folder the work will change, existing or not: the requirements copy records its repository; repeatable")
    r.add_argument("--supersede", action="store_true",
                   help="rename the requirements copy of an unfinished attempt with another text, and write a new one")
    args = ap.parse_args(argv)
    # Imported here, because those modules import this one.
    from plan_add_sessions import cmd_add_sessions
    from plan_register import cmd_register

    return {"keys": cmd_keys, "lint": cmd_lint, "build": cmd_build, "add-sessions": cmd_add_sessions,
            "register": cmd_register}[args.cmd](args)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # marker names hold non-ASCII text
    sys.exit(main())
