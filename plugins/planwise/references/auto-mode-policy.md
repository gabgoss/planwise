---
description: Auto Mode policy — how any handler behaves when AskUserQuestion cannot be answered
consult-when: A handler can't get an AskUserQuestion answer, or an unattended run settles or parks a question — taxonomy, real user gates, inference defaults
---

# Auto Mode Policy

**Summary lives in** [skill-authoring.md](skill-authoring.md) **§4b** — the summary there is complete for authoring skills. This file is the full reference: taxonomy, gate-behavior matrix, inference defaults, and worked examples, needed when implementing handler gate behavior.

**Purpose:** Define how skill handlers behave when invoked non-interactively ("Auto Mode"),
where `AskUserQuestion` cannot be answered by a user.

## § Auto Mode Context

Auto Mode is a harness-level execution flag that signals the skill is running unattended —
for example, when a handler is invoked as a subroutine by another handler, or when the user
invokes a skill with `--auto` in a scripted context. An auto run of `/planwise run`
(`--auto-run`) is Auto Mode plus session chaining: every convenience default below applies,
and a critical question stops the run, unless § Real User Gates settles or parks it (see [auto-run.md](auto-run.md)). An unattended plan chain of
`/planwise plan` is Auto Mode plus stage chaining: every convenience default below applies, its
plan-chain rows included, and a critical question stops the chain under the same exception (see [plan-chain.md](plan-chain.md)). In Auto Mode, `AskUserQuestion` calls
that are classified as **convenience** questions MUST be answered by inference (no prompt
issued). Questions classified as **critical** MUST emit a `[!gate] User Decision Required`
block and still attempt `AskUserQuestion`; if the harness auto-denies the question, the
handler fails loud with the gate text and instructs the user to re-issue the command with
the required argument inline.

Skill authors MUST classify every `AskUserQuestion` call site in their handler as either
critical or convenience. This classification is enforced at plan-review time via
`<!-- AUTO-MODE: critical -->` and `<!-- AUTO-MODE: convenience -->` inline comments.

## § Critical vs Convenience Taxonomy

| Classification | Definition | Examples |
|---------------|------------|---------|
| **Critical** | Agent CANNOT safely infer a correct answer. Wrong inference causes data loss, incorrect plan structure, or destructive action. User MUST decide. | Plan name, abbreviation (when collision possible), vision/objective, sprint count, sprint purpose, scaffolding source mapping, destructive action confirmation (revert/delete) |
| **Convenience** | Agent CAN safely infer a correct answer from project context. Wrong inference causes cosmetic inconvenience, not data loss. | Install scope, directory names, review approach, lesson capture acknowledgment, recovery resume confirmation |

## § Real User Gates

A **real user gate** is a question that only the user can settle. An unattended plan chain or auto run parks such a question in the decision ledger of the plan, and settles every other question itself. This section applies while `context.auto_run_decisions` in `config.yaml` reads `recommend`. While the key reads `stop`, a critical question stops the run.

A question is a gate only when it fits a class of this table:

| Gate class | Why only the user can settle the question |
|------------|-------------------------------------------|
| `money` | The answer spends money or paid quota that the plan did not already approve. |
| `person-act` | Only a person can do the act, such as a login, a live interactive session or `/code-review ultra`. |
| `person-fact` | Only the user holds the fact, and no file, command or search shows it. |
| `permission` | The question is about a refused tool call, a credential, or a permission or settings grant. |
| `irreversible` | The answer deletes or overwrites user data, publishes outside the project, or breaks an interface that outside users depend on, and the plan did not already authorize it. |
| `accept-failure` | The answer waives or changes a requirement or success criterion that the user approved, or accepts a FAIL verdict. |

Three rules complete the list:

- **A declared gate.** A row of a `## User-Action Gate` table in an Orchestration is always a gate, because the author of the plan declared it. Its record takes the class that fits the act, or `person-act` when no other class fits.
- **Scope, architecture and invariants.** A question on one of these is no gate by itself. The run settles it, unless a class of the table fits.
- **A refused tool call.** Its class is always `permission`. A run never assumes an answer to it and never grants itself a permission. The question names the allow rule that the user must add, because an answer grants no permission.

Classify each question in this order:

1. Read [do-the-hard-things.md](do-the-hard-things.md).
2. Write the options and one recommendation by its motto. A question that came with no recommendation gets one in this step. Two options that are close make no gate.
3. Test the question against the table and the three rules.
4. Split a question that mixes a gate part with a part the run can settle. Each part becomes a record of its own.
5. Settle a part that is no gate: take the recommendation, and record it with `scripts/plan_decisions.py assume`. Park a gate with `scripts/plan_decisions.py park`, and name the tasks or sessions that wait for the answer.

Only the turn that drives the chain or the run calls `scripts/plan_decisions.py`. No subagent and no workflow agent calls the script. Such an agent returns its question, and that turn records it.

## § Critical Question Behavior

When a call site is classified as **critical**:

1. Emit a `[!gate] User Decision Required` block immediately before the `AskUserQuestion` call:

   ```markdown
   > [!gate] User Decision Required
   > Auto Mode cannot infer this value. Manual input required.
   > Re-issue the command with the answer inline, or run interactively.
   > Question: {question text}
   ```

2. Call `AskUserQuestion` as normal.

3. If the harness auto-denies the question (Auto Mode blocks it):
   - Print the gate text to output.
   - FAIL LOUD: "Auto Mode: critical question '{question summary}' could not be answered.
     Re-issue `/planwise {handler}` with argument `{arg}={value}` inline."
   - STOP — do not proceed past the gate.

**Exception:** outward-facing posts with a complete fallback degrade to the fallback rather than fail loud — see [Auto Mode — A Deliberate, Documented Deviation](feedback-submission-Part-3-FailureBodySpecAndPrivacy.md#auto-mode--a-deliberate-documented-deviation) in the feedback submission engine.

**Exception:** in an unattended plan chain or auto run, § Real User Gates settles or parks the question while `context.auto_run_decisions` reads `recommend`.

<!-- AUTO-MODE: critical -->

## § Convenience Question Behavior

When a call site is classified as **convenience**:

1. Do NOT call `AskUserQuestion`.
2. Apply the inferred default (see § Inference Defaults below).
3. Log the inference:

   ```
   Auto-Mode inference: {variable}={inferred_value}  (reason: {brief rationale})
   ```

4. Continue without waiting for user input.

<!-- AUTO-MODE: convenience -->

## § Inline Tagging Convention

Every `AskUserQuestion` call site in a handler MUST be tagged with one of:

```markdown
<!-- AUTO-MODE: critical -->
```

or

```markdown
<!-- AUTO-MODE: convenience -->
```

Place the comment on the line immediately BEFORE the `AskUserQuestion` call, or on the
call line itself. A `<!-- Default: … -->` comment may sit between the marker and the call —
that is the house style, and the compliance check allows for it.

> [!pitfall] Keep the marker, the `Default:` comment and the question together
> The marker, the optional `<!-- Default: … -->` comment and the question line form one
> unit of at most three lines. The compliance check looks at the question's own line and
> the two lines above it. **Problem:** A paragraph inserted between the marker and the question pushes
> the marker to the third line up, and the check then reports the question as untagged.
> **Solution:** New prose goes above the marker, never inside the unit.
>
> WRONG — a mode paragraph inserted after the two comments. The marker is now three lines
> above the question:
> ```markdown
> <!-- AUTO-MODE: convenience -->
> <!-- Default: per references/auto-mode-policy.md ... -->
> **In loop mode:** ask nothing.
> Use `AskUserQuestion`: "Create backlog item from this candidate?"
> ```
> CORRECT — the new paragraph first, then the intact unit:
> ```markdown
> **In loop mode:** ask nothing.
>
> <!-- AUTO-MODE: convenience -->
> <!-- Default: per references/auto-mode-policy.md ... -->
> Use `AskUserQuestion`: "Create backlog item from this candidate?"
> ```
> After any edit near a tagged site, run the check below before and after the edit and
> compare the two outputs. A line that appears only in the second output is the regression.

This placement lets a reviewer agent check compliance mechanically. In plugin development,
the plugin repo's test `tests/test_auto_mode_call_sites.py` runs the check over `handlers/*.md`. It reports
every `AskUserQuestion` mention whose own line, and the two lines above it,
carry no AUTO-MODE marker, unless its closed list classifies that line.

**Reading the result.** Each unmarked line is a **candidate**, not a confirmed violation.
Disposition every one of them as either:

- a **call site** — an instruction to issue the question. Tag it. This is a defect.
- a **non-call mention** — a cross-reference to a gate specified elsewhere, a negation
  ("no `AskUserQuestion` is issued"), a retrospective reference ("the `AskUserQuestion`
  turn"), or a WRONG/CORRECT exemplar. Leave it untagged. It is not a call site.

The check deliberately does not try to separate those two classes itself. No lexical
discriminator exists: `via` introduces a real call at one site and a prose aside at
another, so any verb-based filter that suppressed the asides would also suppress real
call sites. A compliance gate must fail toward over-reporting — a false positive costs one
judgement, a false negative ships an untagged gate.

> [!constraint] Prove the check discriminates before trusting a clean run
> Run it against two fixtures — one where every site is tagged, one identical except that
> a single site's marker is removed — and require the two runs to **differ**. A gate only
> ever run against the live tree has never been shown to discriminate, and an empty result
> from such a gate is not evidence of compliance.
>
> The check this replaced used a one-line context window and a line-wise filter. It could
> not suppress a tagged site, so it returned its hits whether or not the tree was clean:
> against a fully-tagged fixture it reported every site in the file.

## § Worked Example

```markdown
### Step 1: Gather Information

<!-- AUTO-MODE: critical -->
Use `AskUserQuestion` to collect:
**Question 1:** What is the name of your plan? (e.g., "UserAuthentication")

<!-- AUTO-MODE: critical -->
**Abbreviation:** What is the 2-4 character abbreviation?

<!-- AUTO-MODE: critical -->
**Vision:** Briefly describe the plan vision (1-2 sentences).

<!-- AUTO-MODE: convenience -->
Use `AskUserQuestion` to collect:
**Question 2 (Step 10):** Plan review approach?
- Auto-review (Recommended)
- Review manually first
- Skip to /planwise run
```

When Auto Mode is active:
- Questions tagged `critical` emit `[!gate]` and attempt `AskUserQuestion` (fail loud if denied).
- Questions tagged `convenience` log inference and proceed:
  "Auto-Mode inference: review_approach=auto-review (reason: recommended option)"

## § Inference Defaults

This table is the single source for every convenience default. A row that names no handler
applies wherever that variable is inferred. A row that names a handler and phase applies to
that call site only.

Two rules follow, and a handler must satisfy both:

1. **Never re-define a default that has a row here.** Cite the row from the call site.
2. **Never leave a default stated only in a handler comment.** Add the row. Otherwise a
   consumer reading this table sees no default while a consumer reading the handler sees
   one, which is the drift rule 1 exists to prevent.

| Variable | Inference Rule |
|----------|----------------|
| Project name | Current git repo name (from `git rev-parse --show-toplevel \| xargs basename`), or `cwd` basename. Strip trailing `-`, `_`, `.git` suffix. |
| Install scope | `project` |
| Planwise root | `planwise` |
| Plans directory | `Plans` |
| Backlog directory | `Backlog` |
| Lessons directory | `LessonsLearned` |
| Abbreviation | Derive from plan name: collect initial capitals of each word, pad or truncate to 2-4 chars. If collision detected in plans index, ESCALATE TO CRITICAL (cannot infer safely). |
| Review approach (plan-Part-3-VerifyConfirmAndReview.md Step 10 Q1) | `auto-review in this session` (recommended option) |
| Review context (plan-Part-3-VerifyConfirmAndReview.md Step 10 Q2) | `this session` (unless plan context exceeds heuristic: >3 sprints or >10 task files → `new session`) |
| Lessons capture acknowledgment | `No` — skip the capture prompt and proceed without confirmation. The user can invoke `/planwise lessons capture` separately. |
| Session-script capture (lessons.md Capture Mode Step 1a) | Applies in Auto Mode and in every backlog loop run. `lessons.auto_capture_scripts` `true` or absent: classify every reusable-shaped row from a scratch folder of this session REUSABLE and capture it without asking, classify the rest THROWAWAY, and log one inference line per row. A row whose `Attached` column names a lesson is never captured, `LL-NNN (changed)` included: skip it, and name a changed one in the summary. After a `BAD RECORD:` line, or an `UNREADABLE:` line with the path of a lesson file or folder, an empty `Attached` cell is no proof: capture nothing, and name the lesson and the reusable-shaped rows in the summary. A scratch folder of this session is the session scratchpad, or a `lessons.script_dirs` entry that holds `{session}`. An entry without `{session}` can hold the files of other sessions, so its rows are listed in the summary and not captured. A row that only `--project-root` found is a file of the project tree and is never captured unattended: it stays in the tree with the session's work. A row with the `secret` flag is never reusable-shaped, and a script that you see holds a credential is not captured either: name it in the summary. `false`: capture nothing and paste the table into the summary. This row never files a backlog item: the backlog follow-up rows decide that at their own site. |
| Triage route confirmation (backlog.md Phase 4) | Accept the Phase-3 recommended route (`DIRECT_FIX` / `TASK_LIST` / `SESSION_PLANNING`) (in loop mode: the recommended route, A or B; C only for an item queued with disposition `plan`) |
| Follow-up candidate filing (backlog-Part-5-CloseAndFollowUp.md Phase 7) | `skip all` — this site never files a backlog item unattended. The user invokes `/planwise backlog` explicitly to surface candidates. The auto run of `/planwise run` files its own candidates at its own site, the "Candidate filing" row below. That row does not apply here. |
| Loop opt-in (backlog.md Phase 2 Q1) | `No` — a single-item session. Looping is an interactive feature. |
| Loop mode / count (backlog.md Phase 2 Q2) | Not reached, because Q1 defaults to `No`. |
| Lessons capture (backlog-Part-5-CloseAndFollowUp.md Phase 8, loop mode) | Decide without asking. File a lesson when the iteration surfaced one, and record its id with `backlog_loop.py --mark --lessons`. Otherwise write `No lesson this iteration.` This row replaces the `No` default of "Lessons capture acknowledgment" inside a loop run. |
| Phase 5 approval (backlog.md Phase 5, loop mode) | Every gate passes: mark `COMPLETE`. A gate fails: documented skip, with nothing reverted and the changes left in the working tree. |
| Phase 3 conflict or failed premise (backlog.md Phase 3, loop mode) | A failed existence-premise probe or a scoped-rule verdict `placement`: documented skip, which writes one `### Q{n}.` block under the item's `## Open Questions`, restores the item's pre-loop status and records `SKIPPED` with `user_input_needed`. A scoped-rule verdict `inject` proceeds with the rules injected. A `gate_scope:` finding proceeds: the gate is rewritten over the item's own files, or its folder reading is marked printed, and each rewrite is named in `Reason:`. A finding on an empty reading with no positive control proceeds too: add its control beside the gate and name it in `Reason:`. A finding of the gate run proceeds as well: the gate is fixed, its `pre-edit:` value and control are recorded, and the rewrite is named in `Reason:`. Acceptance criteria already met: unattended close, which writes the proof record under `## Resolution` and records `COMPLETE`. |
| Route C or fix-agent `BLOCKED` (backlog.md Phase 4, loop mode) | Documented skip. A Route C re-assessment also writes `needs_plan: true` into the item (`--needs-plan`), marking it for a planning session. A loop run never dispatches a planner to author a session plan. An item with disposition `plan` is designed in plan mode and implemented in the session (backlog-Part-2-LoopMode.md § Route C in a loop run). |
| Refine step (backlog-Part-2-LoopMode.md § Refine step, loop mode) | Run the three dispatches; a QUESTIONS design is written into the item's ## Open Questions and the item is skipped with --note; a REFINED design continues to Phase 3 in the same iteration and is built and verified with no stop for design approval; nothing is asked |
| Follow-up candidate filing (backlog-Part-5-CloseAndFollowUp.md Phase 7, loop mode) | File none. Print each candidate in the iteration summary. |
| Held-item notice (backlog.md Phase 2, loop mode) | Not reached. The loop queue never holds a `BLOCKED` item. |
| Answer open questions (`backlog.md --answer`, Part 3) | Critical. Auto Mode lists the unanswered questions and asks nothing. No answer is inferred. |
| Answer decisions and gates (`run --answer`, run-answers.md) | Critical. Auto Mode lists the parked gates and the assumed decisions and asks nothing. No answer is inferred, no record changes and no run is resumed. |
| Refine mode question round-trip (backlog-Part-4-Refine.md, `--refine`) | Ask nothing. A `QUESTIONS` design is written into the item per the unattended branch of `references/backlog-creation-process.md` § 5, and the item stays `refined: false`. |
| Refine mode ALREADY_MET close (backlog-Part-4-Refine.md, `--refine`) | Close without asking, as the loop's unattended close does: run `update_backlog.py --status=COMPLETE` and regenerate the index. |
| Phase 3 refine offer (backlog.md Phase 3 step 2) | Route on the current text. Ask nothing and refine nothing. The user runs `/planwise backlog --refine {id}` to refine the item. |
| Reciprocal-edge migration questions (upgrade.md Step 2.3b) | Answer nothing. Write no answers file and run Step 2.4 without `--migration-answers`. An edge direction cannot be inferred safely. The migrator refuses only the unanswered family and writes nothing for it, and the chat summary names that family as action required. |
| Stale mirror prune question (upgrade handler, orphaned agent mirrors banner) | Do not prune. Deleting files is never inferred. The `REMOVABLE` rows stay in place and the banner keeps listing them. |
| Plan status anomaly question (upgrade handler, Plans anomalies) | Keep the status as is. The inference is logged and the anomaly stays reported. |
| Feedback drafts level (upgrade.md Step 1.6) | `notify`, written by the writer only into an existing `feedback:` block that lacks the key. The inference is logged. |
| Feedback drafts posting opt-in (upgrade.md Step 1.6) | `feedback.enabled` is inferred as `true` when the key is absent: the run passes `--feedback-enabled`, and the inference is logged. An explicit `false` stays `false`, no flag is passed, and the next interactive upgrade asks the posting question again. |
| Plan build tool allow rule (`mcp__planwise__build_plan`, init.md Step 1 question 11, and every `--auto-from` init) | `No`. Ask nothing and pass no `--allow-build-plan` flag. The settings file gets no `allow` entry. The inference is logged. |
| Feedback drafts level (init.md Step 1, and every `--auto-from` init) | `notify`, the template value. No `--feedback-drafts` flag is passed. The inference is logged, and `init_project.py` prints the value it read back on its `Feedback keys:` line. |
| Feedback drafts posting opt-in (init.md Step 1, and every `--auto-from` init) | `true`, the template value. `feedback.enabled` is inferred as `true`, so no flag is passed, and `init_project.py` prints the value it read back. |
| Feedback post (feedback-submission.md, unattended context) | Asks no question and posts only behind `prepare-post`: it posts without a question when feedback.enabled is true and prepare-post prints clean. A block, a missing gh or failed auth keeps the draft and exits 0. |
| Transfer file delete question (upgrade-Part-3 Step 4.1 case C) | Skip. A transfer file may hold the only copy of a customization, so an unattended run never deletes one. Delete only on an explicit yes. |
| Upgrade leftover prune question (upgrade-Part-3 Step 4.3, and doctor-Part-2 Stage 14b) | Skip every class. Deleting files is never inferred, and each class is asked on its own. Nothing under an unconfirmed class is touched. |
| Settings grant normalization question (upgrade-Part-3 Step 4.4) | Report only. Print the report and the target value, and change no settings file. Rewriting `additionalDirectories` changes the user's file-access grants. |
| GitHub CLI install question (upgrade-Part-3 Step 4.5) | No. Install nothing. An unattended run never invokes a package manager. |
| Task-tools env var question (upgrade-Part-3 Step 4.6) | Add the key when it is absent. Adding it removes nothing and sets the value the init writer sets for every new project. Any value already present stays. |
| Thrifty-sonic env var question (upgrade-Part-3 Step 4.7) | Add the key for a file classed `missing`. Report only for a file classed `wrong value` or `invalid JSON`. Adding an absent key to `env` removes nothing and sets the value the init writer sets for every new project. Replacing a value the user set is not additive, so it needs a yes. |
| Feedback directory creation question (doctor-Part-2 Stage 17b) | Skip. Leave the directory absent and repeat the Stage 17 remedy line. |
| Ready to proceed (run.md Step 1.3, auto run) | Ask nothing. Exit 0 of `auto_run.py --enter` is the approval. A Step 1.2a structural finding still stops the run, unless § Real User Gates settles or parks it. |
| BLOCKED task (run.md Step 3.4, auto run) | For a task that a failure blocks: continue. Record a candidate for the task, then dispatch the tasks that do not depend on it. The session closes with outcome `INCOMPLETE`. The same holds for a task that a question blocks while `context.auto_run_decisions` reads `stop`. While the key reads `recommend`, the question goes through the section Real User Gates. |
| Session checkpoint (run.md Step 3.5, auto run) | Close the session with outcome `CHECKPOINT` and write the Recovery `## Session Boundary Note`. The run resumes the same session, files nothing and counts no attempt. |
| Candidate filing (run.md Phase 4, the closeout step between Step 4.2 and Step 4.3, auto run) | File every candidate of the session once, through the filing path of `references/backlog-creation-process.md` with its unattended branch. `auto_run.py --admit` checks the item caps first. A candidate that carries an open question is filed with `refined: false`. |
| Backlog-phase candidate filing (backlog-Part-5-CloseAndFollowUp.md Phase 7, loop mode in an auto run) | File none. Record each candidate with `auto_run.py --loop-candidate`, which writes it to the run state. |
| HALT question (backlog-Part-2-LoopMode.md, the HALT question, auto run) | Skip, the default. The halted item stays open and the auto run continues. |
| Exact request text (plan.md capture) | When the person's typed words are gone from the context and no file holds them, ask nothing. Capture the backlog items and files that remain, and say in the final message that the typed text is missing. Do the same for a session's design file that the person may have changed, when the session's own text to compare with is gone: say that edits of the file are not in the copy. Never rebuild the text from memory. Bind `{requirements}` to `none` only when no source is left. The release review of the plan then records a skip. |
| Unfinished capture (plan.md capture) | Replace it, with nothing asked: run the capture again with `--supersede`. In a plan chain, pass the flag to `plan_build.py register`, also in an attended chain. The old copy stays under another name, so nothing is lost. When the copy stands beside the spec of a plan that was never built, never pass `--supersede`, because the script refuses it. Outside a chain, choose another plan name, and that copy and its spec stay as they are. The state of a chain fixes the name, so a plan chain stops, by `handlers/plan-chaining.md` heading "The Requirements Source". |
| Plan name (plan.md Step 0, plan chain) | Derive the name from the input: the design's title, or the subject of the prompt. Ask nothing. The abbreviation follows the "Abbreviation" row. On a collision, take another free abbreviation, because no chain exists yet that could stop. |
| Open question with a documented default (plan authoring, plan chain) | Take the documented default, and record it under `## Decisions` in PlanNotes. While `context.auto_run_decisions` reads `recommend`, every other question is settled or parked, as § Real User Gates says. While it reads `stop`, such a question stops the chain with `critical-question`. |
| Review approach (plan-Part-3-VerifyConfirmAndReview.md Step 10, plan chain) | Ask nothing. With `context.skip_review` false, the chain moves to stage `review` and the next turn runs `/planwise review --chain <state file path>`. The hooks module passes the state file path, or the chain id when the path holds whitespace or a quote. With `context.skip_review` true, the chain skips the review, also for a plan with 2 or more sprints, and starts the auto run. This row replaces the Step 10 Q1 and Q2 rows inside a chain. |
| Review fix pass (review.md `--chain`, plan chain) | Apply the review's findings once with no approval question, rebuild, and record the fix with the fix boundary. The chain then starts the auto run with no second review. While `context.auto_run_decisions` reads `recommend`, a finding that only the user can settle is parked with the tasks it touches, and the chain goes on with `--parked`. While it reads `stop`, such a finding records the verdict `needs-user`, which stops the chain with `review-needs-user`. |

The only questions a loop run asks after setup are Q1, Q2, Q3 (in `specific` mode) and the HALT question for an item that died mid-work.
