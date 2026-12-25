---
description: Cross-task coordination flags continued — a Key Finding that names another session's file is re-filed as a flag, a flag that tells a task to produce something is a write-set delta reconciled against the Output line and write-target row, an ordering flag is written against the pinned command it sequences, a flag's stated mechanism is tested against its count and tagged CONTESTED when the counts do not reproduce it, the orchestrator alone numbers every flag, and a runner's name correction is applied to the plan and the pending briefs before the next dispatch. Split out of read-confirm-act-protocol.md §1.3 when that file neared the Read-tool token gate. Part 2 of 2. Part 1 of 2 is read-confirm-act-protocol.md.
consult-when: Authoring or reconciling a cross-session flag — read X's pinned command before writing "X before Y", count a flag's produce-verbs against the `Output:` line and write-target row, re-file a Key Finding that names another session's file as a coordination flag, test a flag's stated mechanism against its count before propagating it, tagging a failing mechanism `CONTESTED`, let only the orchestrator number flags, checking id uniqueness before propagation, and apply a runner's `NAME CORRECTION:` bullet before the next dispatch; carries six `§1.3` subsections of `read-confirm-act-protocol.md`
---

# READ-CONFIRM-ACT Protocol, Part 2 — Flag Authoring Surfaces

**Purpose:** Six §1.3 subsections of [read-confirm-act-protocol.md](read-confirm-act-protocol.md), held here because that file is near the Read-tool token gate. §1.1-§1.6 stay on that anchor, which keeps the original filename. The first five extend §1.3's "Authoring the Flag (Spec Delta, Not Observation)" test to a surface the earlier text did not name: a finding recorded in the wrong table, a write-set, a step order, an explanation that rides beside a measurement, and a flag id allocated by two writers. The sixth covers a corrected name, which later tasks of the same session need before any flag could reach them.

---

## A Key Finding That Names Another Session's File Is a Flag

> [!constraint] The test is who owns the file and who must act, not how important the observation sounds
> The test for a coordination flag is not "does this sound important" and not "did the runner write the word flagging". It is this: does the observation name a file or task that a different session owns, and must that session act on it? If yes, it is a flag. It belongs in the `Cross-Task Coordination Flags` table, because that table is the only thing closeout propagates. A bullet left in `Key Findings` never leaves Recovery.

Two shapes hide a flag:

- **A Key Finding with a downstream owner in it.** "X is incompatible with Y; reconciling Y is a separate rework" names Y's owner. Move it to the flags table with a consumer and a recommended action at the moment it is written, not at closeout.
- **A code comment that names other files.** "Those readers are not compatible with this layout; reconciling them is a separate rework" is a flag written into a medium no closeout reads. Keep the comment for the reader of the code. Write the flag row for the session that owns the readers.

**Example.** A session built an index generator. Its first task's runner recorded in Key Findings that the new 9-column layout does not match another script's current row shape, and that reconciling the other script was out of scope: "flagging it since it blocks any future integration of the two". The generator's source carried the same statement as a comment: the other readers locate the table by a section heading the generated files do not emit, so they are not compatible with the layout at all. The closeout propagated six flags to the next session. This was not one of them. The next session's runner rediscovered the missing heading while making a parser width-agnostic and fixed it unscoped. The orchestrator then found two more scripts with the same defect and routed the class mid-session. The rework happened as a surprise inside a task that had budgeted for something else.

> [!constraint] Re-file the observation in the table the closeout reads
> WRONG — the observation stays where the runner put it:
> ```
> Key Findings:
> - [<task-a>] The new 9-column layout does not match <script>'s row shape. Reconciling it
>   is out of scope — flagging it since it blocks any future integration.
> (closeout propagates the flags table; this bullet never leaves Recovery)
> ```
> CORRECT — the same observation, in the table the closeout reads:
> ```
> | Flag # | Source Task | Downstream Consumer | Observation | Recommended Action |
> | 7 | <task-a> | <task-b> (owns <script>) | Generated files carry no "<heading>" heading and use a 9-column layout; <script>'s reader requires the heading and reads legacy positions. | Splice the heading before parsing and read positions relatively — same fix as <parser>; verify against a header-cells fixture. |
> ```

**The orchestrator applies the same test.** A runner's Key Findings are a hypothesis about where each observation belongs. Before the next dispatch, re-file any bullet that names another session's file or task as a row in the `Cross-Task Coordination Flags` table. The test applies to every Recovery Key Finding and every runner status-block `KEY_FINDINGS` bullet. A related failure is a repair artifact produced and never routed. This one is the finding-side version: the observation is correct and recorded, and it still never reaches the session that must act.

## A Produce-Flag Is a Write-Set Delta

> [!constraint] The preflight reads a task's behaviour surfaces. A flag that makes the task produce something lands on its write surfaces
> The contradiction check in the Flag-Reconciliation Preflight reads steps, criteria and pins. It skips the task's write surfaces: the `**Output:**` line, the orchestration's write-target row and the sprint plan's write-set. A flag that says "file an item" is invisible to the first set and contradicts the second.

**Example.** A task was scaffolded with an `Output:` line naming one new backlog item "if the memo earned it", and the orchestration's write-target row said the same. Over the next two days three upstream closeouts each routed a flag into the task file reading "Backlog item to file". The orchestration's own flag summary said "Two backlog items for task 3". The preflight ran as written. None of the flags contradicted a step: step 3 says "file the Phase-2 item", and filing two more items does not contradict it. The contradiction sat in the `Output:` line, the write-target table and the sprint write-set, none of which the checklist names. The orchestrator noticed after task 2. A runner dispatched on the literal `Output:` line would have filed one item and left two flags landed as nothing, or filed three items outside its declared write-set. The layer's write-target intersection table would have been wrong either way.

> [!constraint] Add the write-set to the reconciliation targets
> WRONG — reconcile flags against steps, criteria and pins, and accept the `Output:` line as scaffolded:
> ```
> Flag (upstream 1):  "Backlog item to file: <gap A>"
> Flag (upstream 2):  "Backlog item to file: <gap B>"
> Task Output line:   "... one new item (if the memo earned it) ..."
> Step 3:             "If the memo recommends any promotion: file <item> ..."
> Preflight: no step contradicted -> PASS -> dispatch on the one-item Output line
> ```
> CORRECT — add the write-set to the reconciliation targets:
> ```
> For each routed flag: does it name an artifact the task must WRITE?
>   yes -> compare against Output line + orchestration write-target row + sprint write-set
>          mismatch -> structural finding, Option A / Option B, before CONFIRM
>   no  -> the existing step / criterion / pin check applies
> ```

- **The write-set is a contract surface.** The layer intersection table is computed from the `Output:` lines. A flag that adds an output silently changes a table the orchestrator already verified as empty.
- **"File an item" is a spec delta even when no step forbids it.** The spec-delta test applies to the write-set too.
- **Count the produce-verbs across the routed flags before CONFIRM.** Use `Grep` over the task file's Pre-Known section for `item to file|file a|write a|create`, and compare the count with the `Output:` line's artifact count. A mismatch is the finding. A match is one line of evidence in the preflight's Change Log row.

**Applies to** any DELEGATED session whose task files received flags from a closeout after their scaffold date, where the flag's verb is "file", "write", "create" or "append". It also applies to sprint plans whose write-set table was written before the carried-forward flags that feed the same tasks. The write-target intersection check (Reviewer Check 083 in `scaffolding-hygiene-Part-2-DerivationAndParallelism.md` §17) re-reads the flags routed after the table was written.

## An Ordering Flag Reads the Pinned Command First

> [!constraint] An ordering flag is a claim about two steps' dependencies. Read the pinned command before writing "X before Y"
> "Before staging" asserts that the earlier step does not depend on staging. The author wrote the flag from the intent and did not open the pinned command to see what it consumed.

**Example.** An upstream session closed with a flag to a downstream task: no compiler has ever checked the 40 helper files, so run the task's optional type-check step FIRST, before staging, so a helper-layer type error surfaces as its own finding rather than inside the validate gate's output. The downstream task's type-check step, already scaffolded, pinned its command against the **staged** copy: `tsc --noEmit -p <staged-lab>/plugin/tsconfig.json`. That path exists only after the staging step runs. The flag and the step could not both hold. The receiving orchestrator caught it at READ and surfaced it as a structural finding with an Option A / Option B gate. The user chose a redefinition: stage, then type-check, then validate, then checker. That met the flag's intent without touching the pinned command. The redefinition went into the task file as a binding spec delta and into Recovery's scope-expansion table with its approval reference.

> [!constraint] State the order against the dependency, and keep the intent
> WRONG — order stated from intent, dependency unread:
> ```
> flag: "run the type-check gate FIRST, before staging"
> step 6 (already scaffolded): tsc -p <staged-lab>/plugin/tsconfig.json
>        ^ produced by step 2 (stage), so the flag cannot be executed as written
> ```
> CORRECT — order stated against the dependency, intent kept:
> ```
> flag: "run the type-check gate immediately after staging and before validate, so a
>        helper-layer type error surfaces as its own finding; step 6's pinned path is
>        produced by step 2"
> ```

- **Before writing "run X before Y", read X's pinned command and ask what Y produces.** If X consumes anything Y creates, the flag needs another shape. Either "run X immediately after Y and before Z" (the intent, restated against the real dependency), or "run X against the source tree's copy of the config" (a different command, which the flag must then pin).
- **State the intent beside the order.** "So a helper-layer type error surfaces as its own finding" let the receiver resolve the contradiction without guessing. An order with no reason leaves the receiver choosing between two literal readings.
- **The receiver's remedy is a spec delta, not a quiet reorder.** A contradiction between a binding flag and a task step is a Phase-1 structural finding. Surface it, get the choice, write the resolved order into the task file with the approval reference, and let the runner execute one unambiguous sequence.

**Applies to** authoring a cross-session flag that sequences a downstream task's steps, and to the receiver's preflight: a flag that contradicts an Execution Step's pinned command is a structural finding for the CONFIRM block, not a reorder to apply silently. It covers any "do X first" instruction where X's command carries a path, port or artifact that a later step creates.

## A Flag's Stated Mechanism Is Tested Against Its Count

> [!constraint] A flag carries the measurement. It does not carry the runner's "because" as fact
> A flag has two parts that travel together and have different standing. The **measurement** (a count, a timing, a file list) is a recorded observation. The receiver re-measures it for staleness and never re-argues it. The **mechanism** is the runner's explanation of why the measurement came out that way. It is an inference, and a downstream gate may overturn it. The routing-time test is mechanical: would the stated mechanism produce the stated count?

**Example.** A runner measured two candidate natural keys on every file in a data set. Both showed 0 duplicates. Its Recovery then explained the result: "the source already splits a traded player into separate per-team rows, so the narrower key is unique". That mechanism predicts duplicates on the narrower key, because the split rows would collide. The measured 0 says the opposite. The orchestrator copied the sentence into the next task's flag block. A later task noticed the contradiction while pasting the counts, marked the sentence contested, and decided from the numbers. Nothing shipped wrong, only because the second reader compared the prose with the count.

- **Run the test at routing time, before the flag is written.** State the count the mechanism predicts, then compare it with the measured count. A match lets the sentence travel. A mismatch means the sentence does not travel as fact.
- **Name the decision and its decider.** A flag says what is decided and who decides it. The runner's "because" is not a decision.
- **Tag a failing mechanism `CONTESTED`, inline, and keep the sender's sentence verbatim.** The sender's text stays per §1.4.E of [read-confirm-act-protocol.md](read-confirm-act-protocol.md), and the correction sits beside it. No new column, callout or schema is involved:

```
**CONTESTED** — {stated mechanism, verbatim}. Counts: {pointer to the measurement}. Decision: {what is decided} — {decider}.
```

> [!constraint] Absence of signal supports two opposite designs. Apply the mechanism test before choosing one
> A zero-occurrence reading is compatible with "the guard needs strengthening" and with "the guard's site is unreachable". The two readings imply opposite designs. The mechanism test separates them.
>
> WRONG — read the 0 as support for a mitigation at the silent site:
> ```
> measurement: guard log occurrences during the failure = 0
> inference:   the guard never fired, so a new hook at this site will catch the failure
> flag:        "orchestrator-validated: recommend the hook at this site"
> ```
> CORRECT — ask what a reachable site would have produced:
> ```
> measurement: guard log occurrences during the failure = 0
> fact:        the guard is the first statement at the call site and logs unconditionally
> test:        a reachable site predicts more than 0 lines. The measured 0 contradicts that.
> conclusion:  the site was never re-entered. A hook at this site inherits the unreachability.
> flag:        measurement carried as a record. The hook recommendation is CONTESTED, and the
>              gated design task resolves reachability first.
> ```

**Applies to** the orchestrator routing a runner's Recovery into a flag block, to the receiver's Phase-1 preflight (which already re-derives the conclusion per §1.4.D), and to any closeout that copies a runner's explanation into a propagated flag.

## The Orchestrator Numbers Every Flag

> [!constraint] One writer fills the flags table, and one allocator numbers it
> The orchestrator is the only writer of the `Cross-Task Coordination Flags` table and the only allocator of `Flag #`. The next id is the highest id already in that section plus 1, carried rows included. An id is never reused. A task-runner in either dispatch mode returns a flag as a `FLAG:` bullet with no id and never writes a flag row.

**Example.** A delegated session dispatched five tasks in sequence. The Recovery table already held flags 1 to 12, carried from the prior sprint. The final runner surfaced two flags and wrote them as 13 and 14, because its instructions told a sequential runner to update Recovery. At closeout the orchestrator enumerated the session's own flags and allocated 13 to 18 from the same base. The table then held two rows numbered 13 and two numbered 14, describing four different observations. Both writers followed their instructions. A closeout count of 8 rows where 6 were expected exposed the collision. Closeout propagates flags into sibling plans, so an unnoticed duplicate would have spread.

> [!constraint] The runner describes the flag, and the orchestrator numbers it
> WRONG — two writers each take the next free number:
> ```
> table holds:   flags 1 to 12
> runner:        appends rows 13 and 14 itself
> orchestrator:  allocates 13 to 18 at closeout from the same base of 12
> result:        two rows numbered 13, two numbered 14
> ```
> CORRECT — the runner describes, and the orchestrator numbers at surface time:
> ```
> runner returns:  KEY_FINDINGS: - FLAG: <owner> must <action> (no id)
> orchestrator:    adds rows 13 and 14 (highest id 12, plus 1)
> closeout:        allocates 15 to 18 (highest id 14, plus 1)
> ```

**Check uniqueness inside the section.** Run this over the Recovery file before closeout propagates anything:

```
awk -F'|' '/^## /{f=($0 ~ /^## Cross-Task Coordination Flags/)} f && $2 ~ /^ *F?[0-9]+ *$/ {gsub(/[ F]/,"",$2); print $2}' {recovery} | sort | uniq -d
```

The command strips an optional `F` prefix and prints each duplicated id. It prints nothing when every id is unique. The same pipeline ending in `wc -l` prints the table's row count, and a zero count means the check could not see the table.

Dry run on two scratch Recovery files. The first held flag rows F12, F13, F14, F13, F14 beside Step Completion rows 1, 2 and 13. It printed 13 and 14. The second held flag rows 1, 2 and 13 beside the same Step Completion rows and a Scope-Expansion row numbered 1. It printed nothing, and the `wc -l` form printed 3.

**Scope the check to the section.** Both whole-file forms fail. A whole-file match on `| F{n} |` ids sees 0 rows on a template-form file, which uses bare ids, so it passes vacuously. A whole-file match on bare ids also counts the Step Completion and Scope-Expansion rows, so it false-fails on a clean file.

**Applies to** the orchestrator allocating a flag id at surface time, to the closeout step that propagates flags, and to a task-runner instruction that touches the flags table in sequential or parallel dispatch.

## A Name Correction Is Applied Before the Next Dispatch

A runner that builds another name than an `assumption` row of the plan's `## Contract Keys` register returns `NAME CORRECTION: {old} -> {new} | {evidence}`. One bullet can hold several corrections, separated by `; `. The later tasks still hold the old name, and no flag reaches them.

**When to apply it.** Apply each correction after the task returns, or after the whole batch returns. Do it before the acceptance gates, because the brief's own After block names the old name, and before the next dispatch. Two other cases take the same steps, and you write their Key Findings bullet yourself:

- **A task you execute yourself.** That is every task in DIRECT mode, and a main-session task in DELEGATED mode. Section 3 of `agents/task-runner.md` states when evidence outranks a guessed name.
- **A new name approved through a `BRIEF COLLISION`.** The approval stands in place of step 1.

**What counts as the old name.** Match whole names only, because `load` is not `load_csv`. A path has three forms: the path itself, its dotted import form and its bare module name. Three kinds of line keep the old name: a line that asserts it is absent, a past Recovery row, and a line that records the correction itself. The last kind is a flag row, its copy in a task file, and the `{new} replaces {old}` line of step 4. Without the old name, a resumed session cannot tell what to replace.

**A blind task.** A blind runner takes no free text, and the agent guard refuses it. Where a step below says to resume the runner, dispatch a fresh runner with a checked prompt instead, as `handlers/run.md` Step 3.4 says. When a task file's `**Blind To:**` names the task that returned the correction, replace the name there and leave out the added line of step 4, because that line tells the earlier task's result.

1. **Check the correction.** The row's Source reads `assumption`. The cited line, or the quoted requirement, fixes the new name. The task's files define the new name, and no other register row holds it. A row that already holds the new name with this evidence is a correction that an interrupted session began, so go on with step 2. When a check fails, resume the runner to restore the planned name, confirm it with `Grep`, add a Change Log row `NAME CORRECTION rejected: {old} -> {new}` with the reason, and stop here.
2. **Correct the register row** in the Master Plan, or in the Part file that holds it. Write the new Literal, and write the Source as `convention: {path}:{line}` or `requirement: "{quote}"`, with each `|` in the quote escaped as `\|`. Leave the Key cell unchanged, because the write-back reads a changed Key as a dropped row.
3. **Correct the plan documents.** Run `python -B "{plugin_root}/scripts/scaffold_plan.py" writeback --dir {plan folder}`, which copies the row to the Sprint Plans. A `NOTE:` that names the corrected row is expected. Exit 1 is a finding to repair. Then replace the old name in the rest of the Master Plan and of every Sprint Plan, such as a Deliverables row or a `## Consumes` command. Never touch a `## Contract Keys` table in that pass. When `{plans_dir}/Plan-Build/{plan folder name}/` holds the plan's bodies files, a session added later, or a forced rebuild, is built from them. So correct them too. Correct the register row first: the `MASTER` body in `{Abbrev}-bodies-plan.md` holds it under `## Contract Keys`, and it takes the new Literal and Source of step 2. Then replace the old name in every bodies file and in the build spec.
4. **Correct this session's files.** Replace the old name in the Orchestration and in every task file of the session, the finished ones included. The step that creates the name also takes the new Source. Add one line to each unfinished task file: `{new} replaces {old} (name correction). A source this task reads may still hold the old name.` That line covers an Execution Input, which stays as extracted. When a task that already returned used the old name, resume its runner to correct its files.
5. **Flag each later session that is scaffolded and not COMPLETE** when its files name the old name. The Observation reads `NAME CORRECTION applied: {old} -> {new}; evidence: {evidence}`, with each `|` in the evidence escaped as `\|`, because closeout refuses a row with an extra cell. Never edit that session's files. Its own orchestrator applies step 4 to them at Step 1.1a, with no Option A / Option B question, because the correction is settled.
6. **Record the correction and prove it.** Add a Change Log row `NAME CORRECTION applied: {old} -> {new}` for each correction, with the evidence and the same escape. Add each file you edited to Files Modified, so the session commit takes it. `Grep` the old name again. The next dispatch waits until no unfinished task file of this session asks for it.

> [!constraint] A corrected name reaches every brief that still holds the old one
> WRONG — the correction stays a finding, and the next task codes against a name that does not exist:
> ```
> task 01 returns:  - NAME CORRECTION: read_xml -> load_xml | pkg/loaders.py:12
> Recovery:         Key Findings gains the bullet
> task 02 brief:    "import read_xml from pkg/loaders.py"   -> ImportError
> ```
> CORRECT — the plan and the pending briefs change first:
> ```
> register row:     `load_xml` | convention: pkg/loaders.py:12
> task 02 brief:    "import load_xml from pkg/loaders.py"
> Change Log:       NAME CORRECTION applied: read_xml -> load_xml, 4 files
> then:             dispatch task 02
> ```

**Applies to** every session whose plan holds a `## Contract Keys` register with a Source column. A plan without that column has no `assumption` row, so its runner returns a `BRIEF COLLISION` instead.
