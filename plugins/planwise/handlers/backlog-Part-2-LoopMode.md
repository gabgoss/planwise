# Handler: /planwise backlog — Loop Mode (Part 2)

This file is Part 2 of `handlers/backlog.md`. Read it when loop mode is active or the `--loop-resume` argument is present. It holds the full loop contract. The handler carries only short hooks that point here by heading.

---

## Purpose

**Purpose:** Triage the backlog one item per session. Each session closes one item, prints a marker line, and ends its turn. The plugin's hooks module watches for that marker, compacts the session, and re-enters `/planwise backlog --loop-resume <run-id>` with no keystroke.

Without the module the marker line prints and nothing else happens; continue by hand with `/planwise backlog --loop-resume <run-id>`.

The module also answers the plan-mode dialogs of every loop iteration it re-entered in a run started with `--plan-exit`. In an older run file with no `plan_exit` key, it answers only for a next queued item with disposition `plan`. See § Route C in a loop run.

The loop runs only in the interactive REPL. A non-interactive run ends after its first item.

A loop session is an unattended feedback context, as `references/feedback-submission.md` gate 2 defines it. A feedback draft or post in a loop session asks no question. With `feedback.enabled: true`, a report posts behind the privacy gate `prepare-post`, through the engine's unattended post path.

---

## Run state

All loop state lives in one file per run: `{backlog_dir}/Backlog-Runs/{YYYYMMDD-HHMMSS}.json`. The run id is the file stem. The file is named by the run's start date and time and is never overwritten.

Only `scripts/backlog_loop.py` writes it. The handler never edits the file by hand. This mirrors the run-state convention in `handlers/harvest.md` Step 7: no config key, no template edit, no manifest row.

`Backlog-Runs/` holds `.json` files only. Every backlog reader lists `*.md` files at the top level of `{backlog_dir}`, so the folder is never read as an item.

The queue is frozen at `--init`. A follow-up item filed by Phase 7 during the loop is reported in the end summary and never joins the queue.

Call the script as follows. Every subcommand prints short human lines, then one final single-line JSON object that the handler reads.

```bash
python {plugin_root}/scripts/backlog_loop.py --config {planwise_root}/config.yaml --next --run {run-id}
```

---

## Eligibility

| Item state at `--init` | In the loop set? | Reason recorded |
|---|---|---|
| Selectable, `refined: false`, or refined with a failing shape gate, inside the refine cap or named by `--mode specific` | Yes, disposition `refine` | none |
| Selectable, with every question under `## Open Questions` answered, whatever the refine cap, and not covered by the recorded-check row | Yes, disposition `refine` | none |
| Selectable, provisional route A or B, `refined: true` or past the refine cap | Yes, disposition `run` | none |
| Selectable, `refined: false`, route C by the conservative default (`LARGE_SCOPE` false), past the refine cap, and `--init` ran without `--plan-exit` | No, listed as excluded | `needs refine` |
| Selectable, route C with `LARGE_SCOPE` false, past the refine cap, and `--init` ran with `--plan-exit` | Yes, disposition `plan` | none |
| Selectable, route C by a strong signal (`LARGE_SCOPE` true), or `refined: true` with a passing shape gate and route C | No, listed as excluded | `plans deferred in loop mode` |
| Selectable, status PLANNING (a ready plan names it in **Resolves:**) | No, listed as excluded. A queued item that turns PLANNING is skipped at `--next` | `owned by a plan (status PLANNING)` |
| Selectable, marked `needs_plan: true` in its frontmatter | No, listed as excluded | `marked for a planning session` |
| Selectable, an item file that gives no body: a missing file, no frontmatter block, or not UTF-8 | No, listed as excluded. A queued item whose file loses its body is skipped at `--next` | `unreadable item file` |
| Selectable, a decomposed parent (`refined: false`, with a numbered `## Resolution` step that names each sub-item) whose every blocking row is COMPLETE or CLOSED, with no question under `## Open Questions` | Yes, disposition `close` (§ Prove and close). A queued parent whose last sub-item closes during the run gets it at `--next`. A `placement` verdict does not hold it, because it builds nothing. A pending `# user-run:` check does not hold it either. The question rows still apply | none |
| Selectable, built, with a recorded result for every `# user-run:` check and no other `### Q` block (the recorded-check row) | Yes, disposition `close` (§ Prove and close). A `placement` verdict does not hold it, because it is built | none |
| Selectable, built, with a `### Q{n}. User check` block that has no answer yet for a `# user-run:` check | No, listed as excluded | `built, waiting for your check` |
| Selectable, still carrying a legacy `## Loop Decision Needed` section | No, listed as excluded | `decision pending` |
| Selectable, with the scoped-rule verdict `placement` (a new file that needs a placement decision and that its `placement_approved` list omits; see the verdict table in `handlers/backlog.md` step 7) | No, listed as excluded | `placement` |
| Selectable, with an unanswered question under `## Open Questions` | No, listed as excluded | `open questions unanswered` |
| Blocked by an open dependency. `--init` adds every open blocker up the chain, named or not and inside a filter or not, and each of them can queue | Yes, behind its blockers, with the disposition its own state gives | none. A `note: added blocker` line names each added one. `--mode specific` also adds a `note:` line when a blocker was named after the item |
| Blocked by an open dependency, and a blocker cannot queue: on hold, excluded by another row, in a `blocks:` cycle, or not in the backlog index | No | `blocked by <id> (<reason>)` in `--mode specific`. Modes `all` and `n` list the item, with each blocker and its reason, under `Waiting (a blocker is not in this run):` in the `--init` report. An item that only the `--n` limit passes over gets no line |
| Held (`BLOCKED`) or closed | No | held: `on hold (status BLOCKED)`. Closed: not selectable |

Queue order is highest score first, then item id, and an unblocked `plan` item comes after every other item. Mode `specific` judges the named items and the blockers it adds, lists only the named items, keeps the user's order and drops an ineligible id with a warning line. In every mode a blocker moves ahead of the item that waits for it, and every other item keeps its place. Mode `n` takes the first N of that order. It takes an item together with its blockers, or it passes the item over.

A queued item that waits for a blocker runs only when every blocker is closed at its turn. Otherwise `--next` skips it with the note `blocker-open`, records the open blockers, and leaves the item untouched for a later run.

An unrefined blocker whose refine step returns `REFINED` is built and verified in its own turn, so an item behind it runs in the same loop run once that blocker closes `COMPLETE`. A refine step that closes the blocker releases it too. After any other refine result the blocker stays open, and no item behind it is built in this run.

One kind of blocked item is designed ahead of its blockers instead. It was queued as `refine`. It reads `refined: false` and has no numbered `## Resolution` step. Every open blocker up its chain passes the shape gate, and this run worked none of them. `--next` pops it with disposition `refine` and lists those blockers as `unlanded_blockers`. A blocker that this run refined and did not go on to work counts. A numbered `## Resolution` is already a design, so a decomposed parent behind its sub-items is still skipped. A blocked item is never popped as `run`.

An item that runs behind its blocker works on the blocker's changes in the same working tree, before anyone reviewed them. Items in a `blocks:` cycle are never queued.

Refining is opt-in. `--init --refine-max N` (default 0) queues up to N unrefined items for the refine step, highest score first. The cap goes to unblocked items first, and an item that waits for a blocker takes a slot only from what is left. `--mode specific` refines every named unrefined item. One exception sits outside the cap: an item whose questions are all answered is always queued as `refine`, so the answers are folded into `## Resolution` before anything runs it. An item whose only questions are recorded user checks is queued as `close` instead.

A `# user-run:` line inside the `## Verification` fence never excludes an item by itself. While no block asks for the check, the item is queued by its own state, and § Hold for a user check applies after the build.

An open question is unanswered while its `Answer:` line is empty. It is answered once an `Answer:` line with text follows its `### Q` heading.

An item is excluded with the first reason that holds, in this order: `owned by a plan (status PLANNING)`, `marked for a planning session`, `unreadable item file`, `decision pending`, `built, waiting for your check`, `placement`, then the others. The report prints the action that clears each reason, once, under `To clear an exclusion:`. For `decision pending`, fold the legacy sections with `backlog_questions.py --fold`, then answer each question. For `built, waiting for your check`, run the check that the `User check` question names, then record the result with `/planwise backlog --answer <id>`. For `placement`, confirm the destination in an interactive `/planwise backlog <id>` run, or record it with `update_backlog.py --id <id> --approve-placement PATH`. `score_backlog.py --route --id <id>` lists the path. Either approval writes `placement_approved`. Under Auto Mode that run asks nothing and approves nothing: it escalates the item to Route C. An answer under `## Open Questions` does not clear `placement`, and a loop-decision question there still needs its own answer. These checks only read the item.

`--init --dry-run` prints the same report and writes no run file.

An empty queue is an error. `--init` exits 1, prints a JSON line with an `error` key and the `excluded` list, and writes no run file. A dry run with an empty queue also exits 1. Tell the user and continue as a normal single-item run with Q1 not asked.

`--status` alone is the status subcommand. Combined with `--init`, `--status` is a status filter for the queue.

---

## Per-iteration contract

Each session handles exactly one item. The numbered steps run in order.

1. Phase 1 FETCH. On `--loop-resume`, skip the two drift audits. They ran once at init. `generate_backlog_index.py --check` and `parse_backlog.py` still run.
2. Phase 2. On a fresh run, ask the three questions and run `--init`. On `--loop-resume`, ask nothing. Both paths then run `--next --run {run-id}` and read its JSON line.
3. `--next` exits 3 when the current item died mid-work. Follow the Resume model section below.
4. `{"next": null, ...}` means the queue is empty. Run `--boundary` and finish at Phase 9.
5. Set only the popped item IN_PROGRESS, regenerate the index, then run `--mark --phase selected --run {run-id} --id {item-id}`.

   5a. When `--next` reported disposition `refine`, run § Refine step before Phase 3. An item with disposition `run` skips it. A refine result of `REFINED` continues to Phase 3 in the same iteration, with no stop for design approval, unless § Refine step skips it for an open blocker or a failed check. Every other refine result ends the iteration through the Phase 6 table. When `--next` reported disposition `close`, run § Prove and close instead of Phases 3 to 5.

   5b. In an auto run, read the held paths of the plan before the first edit for the item. They hold work that waits for the user, and no commit takes them. `auto_run.py --status` names the plan of the run in phase `backlog`. When it lists several such runs, `--status --run <run-id>` shows the `loop_run` of each one. Run `plan_decisions.py list --plan <its Master Plan> --json`. With an empty list `questions`, no path is held. Otherwise read each file that the key `ledger` of a question names, and take the key `held_paths` of each gate with the status `open`, `rejected` or `answered`. A path of an `answered` gate counts only while `git status` lists it, because its session has not committed it yet. A held folder covers each file in it.

   When the fix of the item needs a held path, or already lies in one, take the default Skip with the note `halted-mid-item`, so the item stays open. Do the same when the ledger cannot be read. When the need shows up later, first undo every edit that this iteration made for the item, in each file, and nothing else in those files. Remove a file that the iteration created. Never use a git command for that. A half fix would otherwise enter the next commit. The item file and the backlog index are no part of the fix, so they stay.

   Name the held paths in each prompt that the item dispatches, as files that the agent must not edit. Before the item closes, compare the files that the agent changed with the list. When a held file is among them, undo every edit in the same way, and take the same Skip.
6. Phase 3 RESOLVE. Re-run `score_backlog.py --route --id {item-id}` and note any divergence from `route_at_init` in `Reason:`.
7. Phase 4 ACT. Ask nothing. Take the recommended route when it is A or B. A Route C result is a documented skip (see § No questions after setup), except for an item with disposition `plan`, which follows § Route C in a loop run. Run `--mark --phase acting --run {run-id} --id {item-id}` before the Route A or B dispatch.
8. Phase 5 VERIFY. Run `--mark --phase verifying --run {run-id} --id {item-id}` before the gates. Ask nothing. After the gates, run the `build_commands.verify` list (§ Verification is in scope). Apply the Phase 5 default in § No questions after setup.
9. Phase 6 CLOSE. Map the outcome and run `--mark --outcome`:

   | Phase 5 or Phase 4 result | Outcome |
   |---|---|
   | Every gate passed or every criterion already met, and `pending_checks` is not empty | `AWAITING_CHECK` (§ Hold for a user check). This row comes before each `COMPLETE` row |
   | Every gate passed, or task list done | `COMPLETE`, with no `--resolution-file`; a worked item is never an unattended close |
   | Every acceptance criterion already met (Phase 3 step 5) | `COMPLETE`, with `--resolution-file` (§ Unattended close); Phases 4 and 5 are skipped for the item |
   | A decision is needed, a gate failed, or a `## Resolution` step is one only the user can run | `SKIPPED`, with `--decision` |
   | Phase 3 open-blocker gate names a blocker | `SKIPPED`, with `--note "blocker-open: {ids}"` |
   | Disposition `close`, or the Phase 3 ready-to-close gate fires | § Prove and close: `COMPLETE` with `--resolution-file`, `AWAITING_CHECK`, or `SKIPPED` with `--decision` |
   | Route C re-assessed in Phase 4, for an item without disposition `plan` | `SKIPPED`, with `--needs-plan` and `--decision` |
   | Halted item skipped at the HALT question | `SKIPPED`, with `--note halted-mid-item` |
   | Refine step returned `QUESTIONS` (§ Refine step) | `SKIPPED`, with `--note "open questions"` |
   | Refine step returned `REFINED` | Not an outcome. The iteration continues at Phase 3, and the rows above map the result |
   | Refine step returned `DECOMPOSE` | `SKIPPED`, with `--note "decomposed: {ids}"` |
   | Refine step returned `NEEDS_PLAN` | `SKIPPED`, with `--note "needs plan"` |
   | Refine step returned `ALREADY_MET` | `COMPLETE`, with `--note "already met"` |
   | An answered question chose close (§ Refine step) | `CLOSED`, with `--note "closed by answer"` |
   | Refine step ended on an agent `BLOCKED` or `PARTIAL` | `SKIPPED`, with `--note "refine blocked: {agent}: {reason}"` |

   A `SKIPPED` outcome restores the item's pre-loop status. When the script prints `Restored`, regenerate the backlog index.
10. Phases 7 and 8 run every iteration, for the one item of the session. Both ask nothing.
11. Phase 9 LOOP BOUNDARY. Run `--boundary` and end the turn on the marker.

---

## Refine step

**Purpose:** Turn an unrefined item into one the loop can run. The step runs when `--next` reported disposition `refine`, before Phase 3. An item with `disposition: run` skips this section. A `REFINED` design continues to Phase 3 in the same iteration. The loop builds and verifies it with no stop for design approval, because starting the loop run is the approval.

The refine step asks nothing. A `QUESTIONS` design is written into the item. In loop mode the question round-trip of `references/backlog-creation-process.md` does not run.

Use this hand-over directory for the item's fact sheet and design file:

```
{backlog_dir}/Backlog-Runs/{run-id}-refine/{item-id}/
```

Before the first dispatch, read the item's `## Open Questions`. When an answered `### Q` block proposed CLOSED and its `Answer:` chooses close, the user has decided. Read the answer as a close only when it states the close plainly, such as `Answer: close` or the option the block named as the close. A hedged or conditional answer keeps the item open. For a close, dispatch no agent and take the `Answered close` row below. An answer that keeps the item open takes the normal dispatches.

Make three dispatches, in the foreground and one at a time. `references/backlog-creation-process.md` § 3 and § 4 carry each spawn-prompt shape. Do not restate the shapes here.

1. Dispatch `planwise:backlog-preflight` once, in `refine` mode, with the item id. Read the `DISPOSITIONS` field of its status block.
2. For a `HOLDS` sheet, dispatch `planwise:backlog-planner` under the name `planner-{item-id}`. Read the `DESIGN` field of its status block. An `ALREADY_MET` sheet skips the planner and goes straight to the author.
3. Run the gate check of `references/backlog-creation-process.md` § 8 on a `REFINED` or `DECOMPOSE` design. Then dispatch `planwise:backlog-author` once, in `refine` mode, with the sheet and the design file. It edits the item in place and reports `ITEMS_REWRITTEN`, `ITEMS_ALREADY_MET` and `ITEMS_RETIRED`. After it returns, with or without a status block, run the post-author index check, `generate_backlog_index.py --config {planwise_root}/config.yaml --check`, then `--write` on exit 1, per `references/backlog-creation-process.md` § 7 Constraints.

When the `--next` JSON line carries `unlanded_blockers`, pass that list to the preflight and planner dispatches, per `references/backlog-creation-process.md` § 4. Such an item is only designed, and the loop builds nothing while a blocker is open. On a `REFINED` design, run `--mark --refined REFINED`, then `--mark --outcome SKIPPED --note "blocker-open: {ids}"`, and regenerate the index. On an `ALREADY_MET` sheet or a `DECOMPOSE` design, dispatch no author. Run `--mark --outcome SKIPPED --note "blocker-open: {ids}"`, and record no refine outcome. The item stays eligible once its blockers close.

An item that still holds a legacy `## Loop Decision Needed` section never reaches the refine step. `--init` excludes it as `decision pending`, and `--mode specific` drops it with a warning. Fold its question into `## Open Questions` with `backlog_questions.py --fold`, then answer it with `/planwise backlog --answer`.

Then map the result to the loop action:

| Planner or preflight result | Loop action |
|---|---|
| `REFINED` | `--mark --refined REFINED`. Regenerate the index. Run the checks on a new design below this table. Then continue to Phase 3 in the same iteration, with no stop for design approval. The item now carries `refined: true` and takes the route Phase 3 gives it. A Route C result is the documented skip with `--needs-plan`. An item with `unlanded_blockers` takes the paragraph above this table instead |
| `QUESTIONS` | `--mark --refined QUESTIONS`. Run `--mark --outcome SKIPPED --note "open questions"`. Regenerate the index. Continue to Phase 7 |
| `ALREADY_MET` | Apply § Hold for a user check before the author dispatch. To hold the item, dispatch no author, run `--mark --refined ALREADY_MET`, then the hold's two calls. Otherwise the author writes the close record. Tell it to leave each `User check` block as it is, because a removed answer reopens the check. Run `update_backlog.py --status=COMPLETE`, then regenerate the index. Run `--mark --refined ALREADY_MET`, then `--mark --outcome=COMPLETE --note "already met"` |
| `DECOMPOSE` | The author files the sub-items with `blocks: [{parent}]` and adds each ordered dependent's id to its prerequisite sibling's `blocks:`. Run `--mark --refined DECOMPOSE --sub-items {ids}`, then `--mark --outcome SKIPPED --note "decomposed: {ids}"`. Regenerate the index |
| `NEEDS_PLAN` | The author writes `needs_plan: true`. Run `--mark --refined NEEDS_PLAN`, then `--mark --outcome SKIPPED --note "needs plan"`. Regenerate the index |
| `RESOLVED` or `DUPLICATE` (refine path) | The author writes one `### Q` block that proposes CLOSED, with the evidence. Run `--mark --refined QUESTIONS`, then skip as for `QUESTIONS`. The loop never sets CLOSED unattended |
| Answered close (the user's answer chose close) | Run `update_backlog.py --status=CLOSED`, then regenerate the index. Run `--mark --outcome CLOSED --note "closed by answer"`. Record no refine outcome. The answered `### Q` block is the close record, so pass no `--resolution-file`. The close follows the user's written answer, so it is not an unattended close |
| `PREMISE_FAILS` (refine path) | The author writes one `### Q` block that states the absent target and the options re-target, retire and keep. Run `--mark --refined QUESTIONS`, then `--mark --outcome SKIPPED --note "open questions"`. Regenerate the index |
| Any of the three agents returns `BLOCKED` or `PARTIAL` | Resume the same agent once, naming the missing piece. A design-pin line in the author's `ISSUES` takes `references/backlog-creation-process.md` § 5 in place of that resume. On a second `BLOCKED` or `PARTIAL`, record no refine outcome. Run `--mark --outcome SKIPPED --note "refine blocked: {agent}: {reason}"`. The item stays `refined: false` and is eligible on the next run |
| `--next` reported `disposition: run` | No refine step. Continue at Phase 3. The item carries no `refine` record, and the end summary's `Refine` column shows `-` |

**Checks on a new design.** `--init` never saw a design written this iteration, so check it before Phase 3, and again on a Retry. A `# user-run:` line inside the item's `## Verification` fence is no reason to skip: build the item, then apply § Hold for a user check. A `## Resolution` step that only the user can run is a documented skip, as that section says. A `shape gate: FAIL` line from `score_backlog.py --route --id {item-id}` means the design cannot run as written: run `--mark --outcome SKIPPED --note "refined; shape gate failed"`. After either skip, regenerate the index and continue to Phase 7.

A refine skip uses `--note`, never `--decision`. The two skips of § Hold for a user check are documented skips and do use `--decision`. The `QUESTIONS` skip needs no `## Loop Decision Needed` section, because the question already sits in the item's `## Open Questions`.

---

## Prove and close

**Purpose:** Close a decomposed parent whose sub-items are all closed, or a built item whose user checks all carry a recorded answer. The loop builds nothing for either one. It proves the item's own acceptance criteria, because closed sub-items and a recorded check do not prove them.

Read the item's `## Open Questions` first, because a Retry can reach this section with a question in the item. For an answered question, run § Refine step instead, which reads the answer. An answered `### Q{n}. User check` block is the exception. When every such answer states a pass, the answers prove the checks: leave the blocks as they are and continue with step 1. When one reports a failure, run § Refine step in the same iteration, as § Hold for a user check says. For an unanswered question of any kind, run `--mark --outcome SKIPPED --note "open questions"`.

1. Dispatch `planwise:backlog-preflight` once, in `refine` mode, with the item id and the hand-over directory of § Refine step. When it returns `BLOCKED` or `PARTIAL`, take that row of the § Refine step table.
2. Decide on the `CRITERIA` lines of its fact sheet, never on `DISPOSITION`. Match them against the item's `## Acceptance Criteria`. A criterion is proved only when its line reads `MET` with a command and an output excerpt, or when a recorded pass of a user check proves it. A criterion with no line is unproved. A criterion that only a pending user check can prove waits for the hold, and step 4 does not apply to it.
3. **Every criterion is proved or waits for a pending check:** apply § Hold for a user check. With no pending check, write the record from those lines and run the three calls of § Unattended close. Run no `--mark --phase acting` or `--mark --phase verifying` first, because either one makes the run file record a fix instead of an unattended close.
4. **A criterion is `UNMET` or unproved, or the item has no criterion:** take the documented skip (§ Documented skip). The question names the criterion, or says that the item has none. The options are (A) refine the item, which a later run then builds, and (B) close it as CLOSED. End the question with: leave the answer empty to keep the item open. The evidence quotes the criterion's line.

Dispatch no planner and no author, and record no refine outcome. After either result, continue to Phase 7.

While the answer is empty, `--init` leaves the item out. Any answer queues it as `refine` in a later run, so keeping it open is never offered as an option. The `Answered close` row of § Refine step then carries out a close answer.

---

## Route C in a loop run

**Purpose:** Design and implement a small Route C item inside the loop, with no plan dialog left for a person. Starting a loop run is the approval. The user approves every such plan when they answer Yes to Q1, and no later question or per-item flag exists.

Run this section only when all five conditions hold:

1. `--next` reported disposition `plan`.
2. Phase 3 still routes the item to C with `LARGE_SCOPE` false. An A or B result takes that route instead.
3. The session's tool list holds `mcp__planwise__build_plan` or `mcp__planwise__draft_feedback`. A name in the deferred-tools list counts as present.
4. This iteration was entered with `--loop-resume`. The first iteration of a fresh run is never armed. In an auto run the hooks module starts the first iteration too, so a `plan` item first in the queue is armed.
5. The session's tool list holds `EnterPlanMode`. A session started with `permissions.denyInsteadOfPrompting` set offers no plan-mode tools. A name in the deferred-tools list counts as present.

When condition 3, 4 or 5 fails, run `--mark --outcome SKIPPED --note "plan route not armed"`, regenerate the index and continue to Phase 7. The item is left as it was and stays eligible for a later run. When condition 2 fails because `LARGE_SCOPE` is true, take the documented skip with `--needs-plan`.

The handler cannot see whether a re-entry was armed. When it was not, the dialog renders and the loop waits for you.

Steps:

1. Run `--mark --phase acting`, then summarize the item's context.
2. Call `EnterPlanMode`. A local session usually shows no dialog here. The hooks module answers one that appears.
3. Explore and design in this session, and dispatch no agent. Write the plan-mode plan file. Do not end the turn: a finished turn disarms the module. A dispatch can launch in the background, and then `references/agent-orchestration-delegated-Part-4-DeliveryLivenessAndRemediation.md` §1.30.2 says to end the turn, so the two rules cannot both hold.
4. Call `ExitPlanMode`. The module answers it without a mode change, so the session returns to the mode it had before plan mode.
5. Implement the plan in this session, as Route B does. Then run Phase 5 with the loop's defaults.
6. If a dialog is declined, or either call returns an error, take the documented skip with `--needs-plan`.

Limits:

- **Early access.** The hooks surface may change between Claude Code releases without notice. If it does, the plan dialog renders and waits for a person.
- **Few measurements.** Each behavior rests on single runs. Entering plan mode this way is the less measured half.
- **Managed installs.** With managed settings, or under a Team or Enterprise login, Claude Code loads its guard `cc-plugin-sec-default` and skips the hook that answers. The dialog then renders and waits for a person. A loop started with `permissions.denyInsteadOfPrompting` skips the item instead.
- **Only approver.** Inside a loop run the module is the only approver, and its answer replaces yours. It answers in every iteration it re-entered itself in a run whose file holds `plan_exit: true`, read from the run file at the marker. A message you type, or send by Remote Control, in that iteration hands both plan dialogs back to you. In an older run file with no such key, it answers only for a next queued item with disposition `plan`. If that item is skipped for an open blocker or another reason, the item taken instead in the same turn is still covered. A missing or unreadable run file means it answers nothing. It also answers the next message after `/planwise plan --plan-mode`, but only when that message starts within 5 minutes. Any message sent in that time is covered, whatever it says. It never answers for a subagent.
- **Off your machine.** A cloud or SSH session is not tested.
- **Permission prompts.** The module answers plan dialogs only. A loop started in `auto` returns to `auto` when auto mode is still available. A loop started in manual mode returns to manual and asks before each edit and command that no allow rule covers.

A resume you type by hand is not armed until the module next re-enters the loop. A Route C item in that first iteration shows the dialog, and you answer it.

---

## No questions after setup

Q1, Q2, Q3 and the HALT question are the only questions in loop mode. Every other decision point either takes the default in the table below or becomes a documented skip. The handler still takes every action it can. It stops asking and acts.

| Decision point | Loop-mode behavior |
|---|---|
| Phase 2 `--init` report (added blockers, dropped or waiting items) | Print it and run `--next`. Ask nothing: `--init` chose the set and the order |
| Phase 2 held-item notice | Not reached. The queue never holds a `BLOCKED` item |
| Phase 3 premise probe fails | Documented skip |
| Phase 3 scoped-rule verdict `inject` or `none` | Proceed. An `inject` verdict carries the listed rules into the fix-agent prompt |
| Phase 3 scoped-rule verdict `placement` | Documented skip. The evidence names the destination, the rule or content tree, and an interactive `/planwise backlog <id>` run as the way to approve the path |
| Phase 3 `gate_scope:` finding | Proceed. Before Route B, rewrite the named gate over the item's own files, or mark its folder reading as printed. For an empty reading with no positive control, add its control beside the gate. For a finding of the gate run, fix the gate and record its `pre-edit:` value and control. Name each rewrite in `Reason:` and in the close record |
| Phase 3 acceptance criteria already met | Unattended close (§ Unattended close): every criterion's proving command is run, the record is written under `## Resolution`, and the item is closed `COMPLETE`; the refine step closes an item whose preflight proved every criterion MET the same way, with the close record under `## Resolution` |
| Phase 3 conditional check resolves to close | Documented skip. The evidence is the item's `Conditional:` lines. Never an unattended close: a resolved conditional is not a met criterion |
| Disposition `close`, or the Phase 3 ready-to-close gate | § Prove and close: an unattended close when every criterion is proved MET, else a documented skip that names the criterion |
| Refine step returns `QUESTIONS` | Written into `## Open Questions`; skip with the short note; no `--decision` |
| Refine step returns `REFINED` | Continue to Phase 3 in the same iteration; no skip note and no `--decision`. There is no stop for design approval. An item with `unlanded_blockers` is skipped as `blocker-open` (§ Refine step) |
| Phase 4 route | Take the recommended route when it is A or B. A `plan` item that still routes to C follows § Route C in a loop run. Any other Route C result is a documented skip that also writes `needs_plan: true` (`--needs-plan`) |
| Route A fix-agent returns `BLOCKED` | Documented skip. The evidence is the agent's blocker |
| Route A fix-agent returns neither status, or `PARTIAL` | Follow `handlers/backlog.md` Route A, **Result handling**. With no landed edit it is a documented skip whose evidence is the return's last line |
| Phase 4 a `## Resolution` step only the user can run | Documented skip before the build. The question names the step (§ Hold for a user check) |
| Phase 5 gates pass | Mark `COMPLETE`. While a user check is pending, hold the item instead (§ Hold for a user check) |
| Phase 5 a gate fails | Documented skip. Revert nothing. The changes stay in the working tree, and the evidence names the failing gate and the changed files |
| Phase 5 a `build_commands.verify` command fails, or a command under `Deferred:` fails or does not finish | Fix it once. Route A returns the command's output to the same fix-agent. Route B fixes it in the main session. A second failure is a documented skip whose evidence names the command. After `PARTIAL` or a return with neither status, the main session fixes it |
| Phase 5 `/code-review` findings | Fix, verify and review again while `review_again: yes`, by `references/backlog-review-tier.md` heading "4. Loop mode", then close |
| Phase 7 session scripts | Capture by the "Session-script capture" row of `references/auto-mode-policy.md`. Ask nothing and file nothing. Print each script candidate, and never pass one to `auto_run.py --loop-candidate` |
| Phase 7 follow-up candidates | File none. Print each candidate in the iteration summary. In an auto run, also record each candidate with `auto_run.py --loop-candidate`, and still file none. Start the claim of a refused tool call with `Refused tool call:` |
| Phase 8 lessons | Auto-capture (see § Phase 8 in loop mode) |
| A feedback draft or post | Ask nothing. With `feedback.enabled: true`, post behind `prepare-post` through the engine's unattended post path. Otherwise keep the draft. A block or a failure keeps the draft and the iteration continues |

### Documented skip

A documented skip ends the iteration with the item handed back and the reason on the page. Run one call:

```bash
python {plugin_root}/scripts/backlog_loop.py --config {planwise_root}/config.yaml --mark --outcome SKIPPED --run {run-id} --id {item-id} --decision "{question, options and evidence}"
```

The script does three things:

- It writes one `### Q{n}. Loop decision (run {run-id})` block under the item's `## Open Questions` section, in the block shape below.
- It restores the item's pre-loop status when the loop had set it IN_PROGRESS.
- It records the outcome `SKIPPED` and the flag `user_input_needed` in the run file. The end summary lists every flagged item.

Write the `--decision` text in this shape, at most 1,200 characters (the script refuses a longer text with exit 1 and writes nothing):

```
Question: {the one question that would have been asked}
Options: (A) {first} (B) {second}
Evidence: {at most 3 lines, each naming its source}
```

A route re-assessment to Route C starts the text with `LOOP: re-assessed to Route C` and adds `--needs-plan`.

The script writes the block in this shape:

```markdown
## Open Questions

### Q{n}. Loop decision (run {run-id})
<!-- loop-decision run={run-id} -->
{the --decision text}

Answer:
```

`{n}` is one more than the highest `### Q` number in the section. A section that reads `None.` or is blank has that content replaced. When the item has no `## Open Questions` section, the script inserts one before `## Related`, else before the footer's thematic break, else at the end. A repeated call in the same run writes nothing. A refine skip uses `--note`, never `--decision`.

Answer with `/planwise backlog --answer {item-id}`, or write text after the block's `Answer:` line. An item with an unanswered block is excluded at `--init`.

`--decision` refuses each of these inputs with exit 1:

- a text over 1,200 characters, or an empty text
- a heading line: `#`, `##` or `###` followed by a space, a tab or the end of the line
- an unclosed code fence
- the legacy end-marker string `<!-- loop-decision-end -->`
- outside a fence, a thematic-break line (`---`, `***` or `___`)
- outside a fence, an `Answer:` line, filled or empty

It also refuses, with exit 1, when the item file itself leaves a code fence or its frontmatter block open. On any `--decision` refusal, skip the item with `--mark --outcome SKIPPED --note "{short reason}"`, so the run continues.

A person who opens a code fence in an answer must close it, because an unclosed fence hides every later section.

Regenerate the backlog index after the call. Then continue to Phase 7.

### Unattended close

Phase 3 step 5 or § Prove and close found every acceptance criterion already met. The loop closes the item without asking. Write the record to a scratch file in this shape:

```markdown
Closed {YYYY-MM-DD}: every acceptance criterion was already met.

1. {criterion} -- MET -- `{command}` -> {output excerpt}
2. {criterion} -- MET -- `{command}` -> {output excerpt}
```

Every criterion gets one line with the command that proved it and an excerpt of that command's output. A criterion with no runnable proof is not met, and the item is not closed this way. The one exception is a criterion that a user check proves: its line quotes the check and the recorded pass instead of a command. Apply § Hold for a user check before the first call. A held item gets no record and none of these calls. Then run, in this order:

```bash
python {plugin_root}/scripts/update_backlog.py --config {planwise_root}/config.yaml --id {item-id} --status=COMPLETE --resolution-file {scratch}/{item-id}-resolution.md
python {plugin_root}/scripts/generate_backlog_index.py --config {planwise_root}/config.yaml --write
python {plugin_root}/scripts/backlog_loop.py --config {planwise_root}/config.yaml --mark --outcome=COMPLETE --run {run-id} --id {item-id} --resolution-file {scratch}/{item-id}-resolution.md
```

The first call flips the status, moves the file to the archive and appends the record under `## Resolution`. The third records the unattended close in the run file; its own append is a no-op because the section now holds the record, and the script says so. When the item already carries a `## Resolution` section, the first call appends a dated `### Closed {date}` block holding the record below the section's text, and the third call finds that same record and writes nothing. The end summary lists unattended closes under `Closed unattended`. The script takes that label from the run file, not from the flag: an item this run marked `acting` or `verifying` was fixed, so `--resolution-file` on it appends the record but never counts it as an unattended close. The item is now closed, so skip Phases 4 and 5 for it: regenerate the backlog index, then continue to Phase 7, exactly as after a documented skip. Nothing is committed; the user reviews the archive move and the record in the working tree.

### Hold for a user check

A `# user-run:` line inside the item's `## Verification` fence is a check only the user can run. It does not stop the build. The loop never runs the line and never reports it as passed. The item closes only on a pass that the user recorded. Take these steps before every `COMPLETE`, whether the loop built the item or found it already met:

1. Read `pending_checks` from the JSON of the item's last `--mark --phase` call. When the item's text changed after that call, repeat the call with the same phase and read the new list.
2. Read the `Answer:` line of each answered `### Q{n}. User check` block whose `Check:` text is still a `# user-run:` line of the item. Ignore a block for a check that was reworded or removed. The script counts any text there as a recorded result, so only this step tells a pass from a failure. An answer is a pass only when it states the pass plainly. Any other answer is a failed check. The item is not done, so run § Refine step in the same iteration. Quote the check and its answer in the preflight and planner prompts. Tell the preflight to record the failed check as one more criterion that reads `UNMET`, so the sheet reads `HOLDS` and the planner designs the fix.
3. When every gate passed and `pending_checks` is not empty, hold the item. Do not run `update_backlog.py --status=COMPLETE`. Run these two calls, then continue to Phase 7:

```bash
python {plugin_root}/scripts/backlog_loop.py --config {planwise_root}/config.yaml --mark --outcome AWAITING_CHECK --run {run-id} --id {item-id}
python {plugin_root}/scripts/generate_backlog_index.py --config {planwise_root}/config.yaml --write
```

The first call writes each check as its own `### Q{n}. User check (run {run-id})` block with an empty `Answer:` line, and leaves the item's status as it is. An item behind it stays blocked. The end summary lists the check under `Built, waiting for your check`.

A failed gate is still a documented skip, never a hold. A criterion that only a pending check can prove is not a failed gate: it waits with the hold. When `--outcome=COMPLETE` exits 1 and names a pending check, follow the message, then hold the item. When the `AWAITING_CHECK` call itself exits 1, follow a message that names a closed item, then run the call again. For any other refusal, run `--mark --outcome SKIPPED --note "{short reason}"`, so the run continues.

When a failed check still meets an `ALREADY_MET` sheet in § Refine step, never close the item. Resume the preflight once and name the missing `UNMET` line. On a second such sheet, take the documented skip, and quote the check and the answer as its evidence.

A numbered `## Resolution` step that only the user can run is different, because the loop cannot finish the build. Read the steps before Phase 4. For such a step, build nothing and take the documented skip. Its question names the step.

### Verification is in scope

Running the build command (`build_commands.default`), the project's test and lint commands, a shipped-tree or workspace sweep the project's rules name, and any command an item's acceptance criteria name is work the loop does. When `build_commands.default` is empty, skip the build run and say so. None of them is a reason to skip an item, and "needs an interactive session" is not a skip reason when the only interactive step would have been running those commands. A commit is not required for `COMPLETE`: the loop commits nothing, and the user commits after reviewing the diff. A command that fails is a failing gate, handled by the Phase 5 row above.

The optional `build_commands.verify` list in `config.yaml` names the project's own extra checks. After the Route A gates or the Route B task list, run each entry from the project root. Record each result with `backlog_loop.py --mark --run {run-id} --id {item-id} --check "{command}" --exit {code}`, which takes no other `--mark` option. A non-zero exit is a failing gate, handled by the `build_commands.verify` row above. An absent or empty list means no extra check.

### Phase 8 in loop mode

Decide without asking whether the iteration surfaced a lesson. A lesson exists when something was non-obvious: a routing signal misled, a fix exposed a related defect, or a gate failed for an unexpected reason. A skipped item with a documented question is not a lesson by itself.

If a lesson surfaced, file it the normal way. Run `parse_lessons.py --next-id`, write the file from `templates/lesson.md`, run the lessons index generator, and append the changelog entry. Then record the ids:

```bash
python {plugin_root}/scripts/backlog_loop.py --config {planwise_root}/config.yaml --mark --run {run-id} --id {item-id} --lessons "LL-NNN"
```

A script lesson that Step 7.1 captured in this iteration joins the `--lessons` value, as a comma-separated list. Run that call also when a script lesson is the only one.

If no lesson surfaced and Step 7.1 captured no script lesson, write the line `No lesson this iteration.` in the iteration summary and ask nothing. The session summary and the end summary name every lesson id filed.

---

## The three questions

Ask these only on an interactive run with no item id argument. Q1 is asked on every such run. There is no opt-in flag.

Ask each question in its own call, and ask the next only after the previous one is answered. Never batch Q1, Q2 and Q3 into one call. Q3 appears only when the answer to Q2 is `specific`.

<!-- AUTO-MODE: convenience -->
<!-- Default: per references/auto-mode-policy.md § Inference Defaults, row "Loop opt-in (backlog.md Phase 2 Q1)". -->
**Q1.** Use `AskUserQuestion`: "Loop through the backlog this run? Each session triages one item, then the plugin's hooks module compacts and re-enters `/planwise backlog`. Looping needs the plugin's hooks module; without it this run ends after the first item and you can continue by hand. Starting the loop approves the designs the refine step writes: they are built and verified without a stop for your review. With the module, starting the loop also approves the in-session plans of Route C items with no large-scope signal: they are designed in plan mode and implemented without a plan dialog. Starting the loop also approves every plan dialog in an iteration the module re-entered, not only the plan of a Route C item."
- Option 1: No, single session (default)
- Option 2: Yes, loop

If the answer is No, run the normal Phase 2 and skip this file.

<!-- AUTO-MODE: convenience -->
<!-- Default: per references/auto-mode-policy.md § Inference Defaults, row "Loop mode / count (backlog.md Phase 2 Q2)". -->
**Q2.** Use `AskUserQuestion`: "Which items should the loop cover?"
- Option 1: All eligible items
- Option 2: Specific items (you pick)
- Option 3: The top N by score (then ask the number)

<!-- AUTO-MODE: critical -->
**Q3.** Ask only in `specific` mode. It is the existing Phase 2 question, "Which items would you like to triage?". The picks become the ordered loop set. Accept a blocked id: `--init` queues its open blockers ahead of it.

Then run `--init` with the answers:

```bash
python {plugin_root}/scripts/backlog_loop.py --config {planwise_root}/config.yaml --init --mode {all|specific|n} [--n {N}] [--items {004,009}] [--no-check] [--refine-max {N}] [--plan-exit]
```

Pass the Phase 1 filters (`--priority`, `--abbrev`, `--status`) through. Pass `--no-check` when the run was started with it. Pass `--refine-max {N}` when the run was started with it, so the cap in § Eligibility is the one the user typed. Pass `--plan-exit` only when the session's tool list holds `mcp__planwise__build_plan` or `mcp__planwise__draft_feedback`, which the hooks module registers. A name in the deferred-tools list counts as present. When neither is listed, or you are unsure, leave the flag out. Print the init report to the user: the queue with each score and provisional route, then the excluded list with reasons, then the action that clears each reason. In mode `specific` the list holds only named items. Ask nothing about the report: `--init` chose the set and the order.

---

## Resume model

The run file is the record. `--next` reads it and decides.

| Death point | Primary signal | Recovery |
|---|---|---|
| After `--init`, before the first `--next` | `current` is null and the queue is full | `--next` works as normal |
| After `--next`, before `--mark --outcome` (phase none, `selected`, `acting` or `verifying`) | `current` is set and `items[current].outcome` is null | HALT. `--next` exits 3 and writes nothing. Report the item and its phase (none means the session died right after the pop), then ask the HALT question below |
| After `--mark --outcome`, before the marker printed | `items[current].outcome` is set and no `boundary` event follows | `--boundary` is idempotent and prints the line |
| Run file missing or unparseable | exit 2 | The loop ends. Say so and continue as a normal single-item run with Q1 not asked |
| A run-file save that failed on every try | exit 4 | Run the same command again, once. On a second exit 4, regenerate the backlog index, stop the loop and report the error. Item files may already hold what the command changed |

<!-- AUTO-MODE: critical -->
**HALT question.** Use `AskUserQuestion`: "Item {item-id} stopped in phase {phase} with no outcome. What now?"
- Skip: mark it `SKIPPED` with the note `halted-mid-item` and continue
- Retry: run Phases 3-9 again on the same item. When the HALT line carries `unlanded_blockers`, first run the Refine step again with that list. When it carries the disposition `close`, run § Prove and close instead of Phases 3 to 5
- Abort: run `--end --run {run-id}` and stop the loop

In an auto run, ask nothing: take the default Skip, with the note `halted-mid-item`, and continue.

The exit codes are 0 ok, 1 usage or config error, 2 run file missing or unparseable, 3 ambiguous resume, 4 run file could not be saved.

---

## Loop end

The loop ends in one of three ways:

- The queue is empty. `--boundary` applies `--end` and prints the cross-run summary table above the marker. The summary groups excluded items by reason, with a `To clear:` line per group, and lists items marked for a planning session and items closed unattended under their own headings. Below the table, `Skipped (by reason):` groups the skipped items by their note, and a `blocker-open` item shows the blockers it waits for. `Warnings at init:` repeats the warning and note lines of `--init`. `Waiting (a blocker is not in this run):` repeats the items that `--init` left out because a blocker was not in the run. `Checks:` prints `{item-id}: {passed}/{run} passed` per item with checks, then each failing command.
- The user chooses Abort at the HALT question. `--end` prints the same summary.
- The run file is missing. Exit 2 ends the loop, as in the Resume model.

A `--next` that skips every remaining item, as no longer selectable or as `blocker-open`, returns `{"next": null, ...}` and leaves the last skipped item as `current`. `--boundary` then ends the run normally.

After `--end` or a final `--boundary`, the run is ended. `--next` and `--mark` refuse an ended run with exit 1 and write nothing. `--end` and `--boundary` stay idempotent.

When `remaining` is 0, write `Loop complete.` above the marker line. The module takes no action on a marker with `remaining=0`.

---

## The marker

`--boundary` prints, in order: the end summary (only when `remaining` is 0), then the marker line, then one final single-line JSON object. The JSON object carries a `marker` field with the same text. The marker line is therefore not the last line of the script's output.

The marker has this shape:

```
BACKLOG LOOP: run=<run-id> done=<item-id> remaining=<N> state=<abs path>
```

Rule: copy `--boundary`'s stdout line that starts `BACKLOG LOOP:` verbatim, or copy the JSON `marker` field. Never compose the line yourself. Never paraphrase it.

Place that line as the last line of the final message. Nothing follows it. No question, no sentence, no closing remark. The hooks module reads the final answer for this line, and a trailing `AskUserQuestion` defers the boundary until the module gives up. When the session posted feedback, a post notice prints before the BACKLOG LOOP: line, and nothing prints after it.

`state` is the absolute run-file path with forward slashes. A second `--boundary` call prints the same line and changes nothing.
