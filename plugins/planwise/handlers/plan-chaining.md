# Handler: /planwise plan — Plan Chain

**Loaded by:** [`handlers/plan.md`](plan.md) Step 0, only when `context.plan_auto_run` is true or the argument is `--auto-resume <chain id>`. This is a mode file of `handlers/plan.md`, not a Part. A plan with `context.plan_auto_run` false never reads it.

**Purpose:** Carry one `/planwise plan` call from the design through the authoring sprints, an optional review and one fix pass, into the auto run. Each section below is one turn. The hooks module compacts and starts the next turn from the marker that ends the current one.

Read [`references/plan-chain.md`](../references/plan-chain.md) with this file. It holds the definitions, the dispositions, the script interface, the state file, the marker line, the stage machine and the stop literals. This file cites them by heading and never restates them.

## Table of Contents

- [Rules of Every Chain Turn](#rules-of-every-chain-turn)
- [Start Turn](#start-turn)
- [Design Turn](#design-turn)
- [Author Turn](#author-turn)
- [Final Boundary](#final-boundary)
- [Fix Turn](#fix-turn)
- [Close Without a Chain](#close-without-a-chain)
- [Stops](#stops)

---

## Rules of Every Chain Turn

1. **The script owns the state.** `scripts/plan_chain.py` is the only writer of the chain state file. The handler never edits, creates or deletes the state file. It changes the chain only through `--init`, `--boundary`, `--stop` and `--resume`.
2. **The marker is the last line of your final message.** Copy the script's line that starts `PLANWISE PLAN CHAIN:`, or `PLANWISE AUTO RUN:` at the hand-off, verbatim, as `references/plan-chain.md` heading "Marker Line" says. The tool output is not enough, because the hooks module reads your message. Never compose or paraphrase the line, and write nothing after it. Above it, copy each line that the script prints about a parked or rejected gate, an assumed decision or an answer, and its `Answer:` and `Ledger:` lines. One stage is one turn: once a script call prints a marker, do no work of the next stage.
3. **No question waits for an answer.** A question with a documented default takes it from the Inference Defaults table of `references/auto-mode-policy.md`. Every other question is settled, is parked or stops the chain, as heading "Settle or Park" below says.
4. **One command.** Call the script as `python -B {plugin_root}/scripts/plan_chain.py [--config PATH] <one action> [flags]`, with the actions and flags of `references/plan-chain.md` heading "Script Interface". Exit 2 means a file that the script cannot read. When its JSON line holds `ledger_error` and the chain is at a live stage, that file is the decision ledger: stop the chain with reason `other`, as heading "Stops" says. In every other case, print the error line and the path it names, and end the turn.
5. **The chain has its go-ahead.** `context.plan_auto_run: true` is the person's choice to let a new chain run without a stop for approval. A re-entry with `--auto-resume` continues a chain the person started, so it needs no new go-ahead. Claude Code may put its own note beside the prompt, or after a tool call: write a short draft plan in a review file, and change nothing until the person says to start. Its wait does not apply to a chain turn, except in the design turn of an attended chain, where the person approves the design. The review file itself is welcome: heading "Design Turn" says how the chain uses it. A question still follows rule 3.

On re-entry with `--auto-resume <chain id>`, run `plan_chain.py --status --run <chain id>` first. Its `stage` line names the section to run: `design` runs "Design Turn", `author` runs "Author Turn", `review` runs `/planwise review --chain <state file path>`, the form the hooks module passes, or with the chain id in place of the path when the path holds whitespace or a quote, `fix` runs "Fix Turn" and `close` runs "Close Without a Chain". At stage `stopped`, run `plan_chain.py --resume --run <chain id>`: it moves the chain back to the stage it stopped from and prints that stage's marker. End the turn on the marker, and the next turn runs that stage. A chain at stage `done` takes no turn: print the status lines and end the turn. The status also prints the `Decisions:` line, each open or rejected gate, each decision that nobody reviewed, and each new answer. Heading "New Answers" below covers a new answer and a rejected gate.

**The folder of the work.** A chain can enter its worktree after `--init`. The line `Checkout:` of `--status --run` names the project folder that holds the work.

- **At stage `stopped`,** `--resume` exits 1 with `work-in-other-checkout` in every other checkout. Follow `references/auto-run.md` heading "The Checkout of a Run", and repeat `--resume` in the named folder.
- **At another live stage,** read the line before you run the section. When this session stands in no linked worktree and the line names another folder, follow the same heading first. Then run `--status --run` again there.
- **A `--boundary`** in the wrong checkout gets the same refusal. Follow the same heading, and repeat the boundary in the named folder.

Never add `--here` to a command by yourself. It is for a person who has merged the branch of the worktree.

### Settle or Park

A question with a documented default takes that default and gets no record. The line `Decisions: recommend` or `Decisions: stop` that `--status --run` prints decides every other question. Read the value there, never in `config.yaml`. With `Decisions: recommend`, classify the question in this order:

1. Read `references/do-the-hard-things.md`.
2. Write the options and one recommendation by its motto.
3. Test the question against the closed list of `references/auto-mode-policy.md` heading "Real User Gates".
4. Split a question that mixes a gate with a part that the chain can settle. Each part gets a record of its own.
5. Settle a part that is no gate: record it with `plan_decisions.py assume`, and act on the recommendation. Park a gate with `plan_decisions.py park`, and name the work that waits in `blocks`. Then go on with the rest of the plan.

With `Decisions: stop`, every question with no documented default stops the chain, as heading "Stops" below says.

Call the ledger script as `python -B {plugin_root}/scripts/plan_decisions.py <subcommand> --plan <plan name> [flags]`. `references/auto-run.md` heading "Decision Records" holds the record file. In a chain, `source.run` is the chain id, and `source.where` is the stage, such as `author`. Exit 1 is a refusal, and nothing was written. When the message names a fault of the record, repair it and run the command once more. On a second refusal, or on one that names no fault of the record, stop the chain with reason `other` and the message as `--detail`. No question goes on without its record. Exit 2 means that the ledger cannot be read, so its gates are unknown: stop the chain with reason `other`.

- **Who writes.** Only the chain turn writes a record. A `plan-author`, a workflow agent or a reviewer returns its question.
- **What a gate blocks.** Use `plan` while the plan has no session ids yet. After that, use session ids and task ids, the direct ones only. Never use `session end`, because no session runs in a chain.
- **One record for each question.** Before a new record, read `plan_decisions.py list --plan <plan name>`. A question that has a record gets no second one, unless that record is `withdrawn`, or a step below tells you to replace it. A question that the user rejected is never asked again, also when its record is `withdrawn`.
- **A refused tool call.** A chain never settles it. When a task of the plan needs the call, park it with the class `permission`, that task and `refused_tool_call` set to true. A call that the current stage itself needs is a stop, as heading "Stops" says.
- **An attended chain** follows the same order, with one exception. In its design turn the person is present, so ask a gate question there and do not park it.
- **A gate that names nothing.** After the build, a boundary exits 1 with `gate-names-no-task` when a parked gate names no task and no session of the plan. The boundary did not count, and the script printed no marker. For each open gate that it names, first park the question again with ids of the plan, or with the block `plan` when its work left the plan, and then retire the old gate with `plan_decisions.py withdraw`. The work is then held at every moment. Treat a rejected one as heading "New Answers" says. Then run the same boundary again.
- **The ids of a review.** A gate can get its answer before the review turn ends. Run `plan_decisions.py list --plan <plan name>` directly before the review boundary, and pass with `--parked` only the ids that are still open or rejected. When the boundary still refuses an id of `--parked`, run `list` again and repeat the boundary without that id. The verdict stays, because the next turn reads the answer: the fix turn after `findings`, and the first entry of the auto run after `clean`.
- **A lost ledger.** `gate-not-in-ledger` means that the chain waits for a gate which no ledger holds. Never go on without it. `--resume` prints it at stage `stopped`, and the fix boundary can print it at a live stage. At a live stage, first stop the chain with reason `other` and the line of the refusal as `--detail`, so that the chain does not end silently. Print the refusal and the ids, above the marker when there is one, and end the turn, because only a person can put the ledger file back or ask the question again.

### New Answers

`--status --run` prints one block such as `New answer: D3 (gate, answered)` for each answer that no turn applied. The lines that start with `  | ` are the words of the user. It also prints one line that starts with `Rejected gate` for each gate that the user rejected. The design, author and fix turns treat every block and every such line first.

A rejected gate has both: the block `New answer: D4 (gate, rejected)` and its line. Treat the two as one, by the list on the `Rejected gate` line. Run no `apply` for it, because its `withdraw` ends the block and the line.

**An answer that arrives during the turn.** Run `plan_decisions.py list --plan <plan name>` directly before each boundary of a design, author or fix turn. A line that starts with `answer of` and ends with `not applied:` marks an answer that no turn applied. Treat each one first, and then run the boundary.

**A reply that postpones a gate or refuses it.** The ledger can read `answered`, a status that holds nothing, for a reply that allows nothing:

- **It postpones.** Words such as "later" are no answer. Park the gate again: a new record with the same `blocks`, whose `context` holds the words of the user. Then run `apply` for the old record, with the new id as the place. The row of a declared gate stays `OPEN`. With `Decisions: stop`, the script takes no new record, so stop the chain with reason `critical-question`.
- **It refuses.** A choice such as "do not allow it" refuses the act. The Allowed Answers cell of the Orchestration row says which answers refuse a declared gate. Take the steps of the next list, and change the plan as item 2 of the list after it says, also when no row declares the gate.

**A `New answer` block.** Apply every other answer, and a refusal, in this order:

1. Write the answer where the work reads it: into the design, the spec or the bodies, never into a built file. An answer that changes what the plan must do also goes into the requirements copy, by item 4 of the [Requirements Capture Step](plan.md#requirements-capture-step). Before `register` ran, pass it as a source instead, as heading "The Requirements Source" says.
2. When the bodies declare the gate under `## User-Action Gate`, set the Status cell of its row in the Recovery body. Write `RATIFIED` when the answer allows the work, and `REJECTED` when it refuses the gate, by the Allowed Answers cell of the Orchestration row. The row keeps the words of the user, word for word. After `REJECTED`, also change the plan as item 2 of the next list says.
3. Run `plan_decisions.py apply --plan <plan name> --id D3 --where "<that place>"`. Never run it before the text is written.
4. An overturned decision can make other decisions `stale`. `plan_decisions.py list --plan <plan name>` names them. Decide each one again with a new `assume` whose `based_on` names it, and then retire the old one with `plan_decisions.py withdraw --plan <plan name> --id D1 --reason "<why>"`. With `Decisions: stop`, the script takes no new decision, so stop the chain with reason `critical-question`.

**A `Rejected gate` line.** The gate holds its work until the plan changes, so change the plan in this order:

1. Read the words of the user with `plan_decisions.py list --plan <plan name>`.
2. Change the design, the spec or the bodies, never a built file, so that nothing needs the rejected act. Work that cannot go on without the act leaves the plan. A row that declares the gate under `## User-Action Gate` leaves the bodies too, because nothing waits for it. A row that stays reads `REJECTED`, and it stops the session that reaches it. Words that change what the plan must do also go into the requirements copy, as for a new answer.
3. Run `plan_decisions.py withdraw --plan <plan name> --id D4 --reason "<that change>"`. Never run it before the change is written.
4. When a requirement leaves the plan, name it in your final message, above the marker.

When the plan is built already, run `lint` and `build` again before the boundary. A review turn applies no answer and does nothing for a rejected gate. The fix turn does both. When no fix turn follows, the auto run prints the answer again at its first entry, and it holds the work of the rejected gate.

---

## Start Turn

Step 0 of `handlers/plan.md` sends a chain start here. Ask nothing in this turn.

1. **Classify the input** by the rule of `handlers/plan.md` Step 0. An argument that names an existing file is `design-file`. Inline text with a markdown heading line, or over 200 words, is `design-text`. Any other text is `prompt`. A plan name, a single token with no spaces, never reaches this turn: Step 0 sends it straight to Step 1.
2. **Pick the mode.** The mode is `unattended` when the session started with no person present, such as under `claude --bg`. Otherwise it is `attended`.
3. **Enter the worktree first when unattended.** When the mode is `unattended`, run `python -B {plugin_root}/scripts/worktree_seed.py`. When it prints `not a linked git worktree`, call `EnterWorktree` before `--init`, and run the script there again. Add `--project-root <folder>` when the project sits in a subfolder of the worktree. The script copies the main checkout's uncommitted planwise folder and rules when the worktree lacks them. The state file and the plan then share the worktree's `{plans_dir}` and commit together.
4. **Derive the plan name and the abbreviation** from the input, by the "Plan name (plan.md Step 0, plan chain)" row of references/auto-mode-policy.md. Check the abbreviation against the plans index, as Step 2 of Part 2 does. When it is taken, derive another free one. `{bodies_dir}` is `{planwise_root}/{plans_dir}/Plan-Build/{PlanName}`. When that folder already exists, derive another plan name, because its files belong to another plan or chain. Print both on one line.
5. **Run `plan_chain.py --init --input <class> --mode <mode> --plan-name <name> --abbrev <ABBREV>`.** The state file then records the two values of step 4, and no later turn derives them again. Print its lines.
6. **Save the request.** `Write` the typed text, as item 1 of the [Requirements Capture Step](plan.md#requirements-capture-step) defines it, to `{bodies_dir}/{chain id}-request.md`. Leave out the command name and its flags. Save it once, and never write over an existing file. The design turn can follow a compaction, and only this file still holds the exact text. For the input class `design-file`, save the argument as typed, with the path, also when the person typed nothing else. Never skip this item. With `context.release_review` set to `off`, the file serves the design turn alone, because `register` then makes no requirements copy.
7. **End the turn.** Its last line is the marker with stage `design`.

On exit 1 of either script, print the error line and end the turn. That refusal writes no state. The one exception is the `not a linked git worktree` line of the first run in step 3.

**A refused tool call.** Park nothing in this turn. Go on when the start does not need the call. Before `--init`, name the call and end the turn. After it, run `plan_chain.py --stop --run <chain id> --reason other --detail <the refused call>`, and end the turn on the marker the stop printed. Without that stop, the hooks module starts the design turn. When the stop is refused too, end the turn with no marker. The hooks module can then still start the design turn, and the paragraph on the typed request under heading "Design Turn" covers a request that no file holds. After a refused save of item 6 and a stop that ran, tell the person to start the chain again with the same request, because no file holds it.

---

## Design Turn

The design turn writes the design source, registers the plan, and ends on the design boundary. Run `plan_chain.py --status --run <chain id>` first, and act on its `registration:` line:

- `registration: done`: an earlier design turn already ran `register`. Skip the branches and item 1 below, and run item 2 with the `plan` and `design` paths the line prints.
- `registration: not run`: take exactly one branch.
- `registration: unknown`: the state file records no plan name or abbreviation. Derive both as Start Turn step 4 does, by the "Plan name (plan.md Step 0, plan chain)" and "Abbreviation" rows of references/auto-mode-policy.md, and use them in item 1. When the line `plan name:` of the status already gives a name, keep it and derive only the abbreviation. Add `--plan-name <plan name>` to the boundary of item 2 and to a stop of this turn. Then take exactly one branch.
- `registration: incomplete` or `registration: foreign`: the plan folder holds part of a registration, or one whose chain line names another chain, so `register` would refuse. Stop the chain with reason `other` and the line as its detail, as heading "Stops" says.

**The typed request.** With `registration: not run` or `unknown`, make sure that this turn has the exact words of the person before it takes a branch. Never design from a request that you remember only in part. Take the first line that applies:

1. A review file of this chain waits, as "When the design already waits in a review file" below says. Go on with it, because its design already follows the request. When no request file exists, say so in the final message.
2. A `{chain id}-request.md` stands in a folder of `{planwise_root}/{plans_dir}/Plan-Build/`, in the checkout that holds the chain state. Read it, and go on.
3. This conversation still holds the typed text word for word. Save it there now, as item 6 of the Start Turn says, and go on. When the save is refused, go on too, and give `register` the text with `--request-file -`.
4. In every other case, stop the chain with reason `other`, as heading "Stops" says, and tell the person to start a new chain with the same request.

**Branch 1: a bare prompt, with plan mode offered.** The session offers plan mode when its tool list holds `EnterPlanMode`. A tool name in the deferred-tools list counts as present.

1. When the mode is `unattended` and the working directory is not a git worktree, call `EnterWorktree` before the first write, and run `worktree_seed.py` as Start Turn step 3 says. The chain's state file stays in the main checkout then, so give every later `plan_chain.py --run` the state path of the last marker line. When the second run of the script exits 1, stop the chain with reason `other` and its line as the detail. The Start Turn normally did this already.
2. Call `EnterPlanMode`. Explore and design with foreground agents.
3. Write the plan-mode file. Its first line is the chain line `plan_build.py register` requires: it says `/planwise plan` continues when the session leaves plan mode, and it names the chain id.
4. Call `ExitPlanMode`. In an unattended chain the hooks module answers its dialog and the one of `EnterPlanMode`. Where the built-in guard `cc-plugin-sec-default` loads, it answers neither. In an attended chain the person answers it.

**When the host shows plans in a sidebar.** `EnterPlanMode` then returns an error, such as "Plans open in a sidebar here, without plan mode", and a note names a review file for the plan. The sidebar and the chain share that file:

1. Do not call `EnterPlanMode` again, and do not call `ExitPlanMode`.
2. Explore, then write the design to the review file the note names. Its first line is the chain line of item 3 above. Give the design the content that the author turn needs, even where the note asks for a short plan. The person can read it in the sidebar. When no note names a file, write the design as Branch 3 does.
3. In an unattended chain, go on in the same turn: the file is the design source of the `register` step below. The note's wait for the person does not apply, as rule 5 of heading "Rules of Every Chain Turn" says.
4. In an attended chain, end the turn and let the person comment in the sidebar. This turn end has no marker, the one exception to rule 2. Name the review file's path, and say that `/planwise plan --auto-resume <chain id>` approves the design and continues the chain. That command takes the place of the plan-mode dialog. A message that says to start counts as the same go-ahead: run `plan_chain.py --status --run <chain id>` first, then go on with the `register` step below.

**When the design already waits in a review file.** On a re-entry with `registration: not run`, search `~/.claude/plans` for a `plan-for-review.md` whose first line names this chain id. When one exists, never write a new design over it. Read it again, because the person may have changed it, and go on with the `register` step below. The re-entry is the go-ahead.

**Branch 2: a design given.** The input class is `design-file` or `design-text`. Do not enter plan mode. For `design-text`, write the inline text to a scratch file outside `{plans_dir}`, under the chain line of Branch 1. A `design-file` is the design source as is.

**Branch 3: a bare prompt, with plan mode not offered.** The tool list holds no `EnterPlanMode`, as in a session started with `permissions.denyInsteadOfPrompting` set. Do item 1 of Branch 1 first when its condition holds. Explore and design with foreground agents, then write the design to a scratch file outside `{plans_dir}`, under the chain line of Branch 1.

**Questions of the design.** Treat each open question of the design as heading "Settle or Park" says, in every branch. Write each settled decision with its D id into the design. Park a gate with the block `plan`, because no session id exists yet, and name in the design the work that waits for it. Give that work sessions of its own, so that the rest of the plan can run. Only when no part of the design holds under every answer, stop the chain with reason `parked-gates`, as heading "Stops" says.

Then, in every branch:

1. Run `plan_build.py register` with the plan name and the abbreviation the state file records, or the two derived above, and the design source, in the form `python -B "{plugin_root}/scripts/plan_build.py" register --help` prints. It creates the plan folder and the bodies folder, writes `{Abbrev}-Design-Document.md` with its `> Source:` line, a stub Master Plan with `**Status:** PLANNING`, the build manifest, and the plans-index row. Name every source of the requirements copy in the same call, as heading "The Requirements Source" below says. This is the third timing of the [Design Document Step](plan.md#design-document-step): the step writes no copy of its own in a chain.
2. Run `plan_chain.py --boundary --run <chain id> --stage design --plan <Master Plan> --design <Design Document>`.
3. End the turn on its marker, with stage `author`.

### The Requirements Source

`register` freezes the request in `{bodies_dir}/{Abbrev}-Requirements.md` before its other files, and the stub Master Plan names the copy. Item 1 of the [Requirements Capture Step](plan.md#requirements-capture-step) defines the sources. Pass all of them in the one call, with one `--folder` for each folder the design changes:

| Source | Flag of `register` |
|---|---|
| The request file that the Start Turn saved, in the checkout that holds the chain state, unless it holds only the path of a `design-file` | `--request-file {bodies_dir}/{chain id}-request.md` |
| What the person typed after the Start Turn, such as a comment on the design, and each sentence that the person changed or added in the review file | `--request-file -`, with the heredoc of item 2 |
| The `--design` file, for input class `design-file`, unless it is a plan-mode file or another design that a session wrote | `--design-is-request` |
| Each other file that the request names as the design or the requirements | `--design-file {path}` |
| Each backlog item that the plan will list in `**Resolves:**` | `--item-file {path}` |

The review file is a design that the session wrote, so `register` refuses it as a source. Compare it with the text that you wrote. When that text is no longer in your context, say in the turn's final message that edits of the file are not in the copy.

With no source, pass no source flag, no `--folder` and no `--supersede`. The stub then reads `**Requirements:** none`, and the review of the plan records a skip.

A line that starts `REFUSED: the requirements capture refused` never stops the chain, except when a lock stays or another plan holds the name. The copy is never deleted or edited:

- **A source cannot be used.** Correct a wrong path. Otherwise leave that source out, run `register` again with the others, and name the dropped source in the turn's final message.
- **The copy is of an unfinished attempt.** Never rename the plan, because the chain state fixes its name. Run `register` again with `--supersede`, by the "Unfinished capture (plan.md capture)" row of references/auto-mode-policy.md. The old copy stays under another name.
- **Another command holds the copy.** On `another command works on` or `could not lock`, repeat the same `register` call twice at most. The sources are good, so drop none. A lock that stays stops the chain with reason `other`, as heading "Stops" says. Name the saved request file in the final message. `register` wrote nothing, so the resumed design turn runs it again.
- **Another plan holds the name.** The line says `belongs to another plan` or `beside the spec of a plan that was never built`. The Start Turn takes a free bodies folder, so its check was missed, or another chain took the name since. Never pass `--supersede`, because the script refuses it here, and never register without the sources, because the plan would then drop the request. Stop the chain with reason `other`, as heading "Stops" says. Name the saved request file and the design source in the final message, so that the person can start a new chain from them.

When no source is left, or when the line still refuses for another reason that is neither a lock nor a taken name, run `register` with no source flag, no `--folder` and no `--supersede`. Print the refusal in the turn's final message.

---

## Author Turn

Each author turn authors one sprint of the plan. Run `--status --run <chain id>` first. Its sprint records name the sprints already authored, and the next sprint is the lowest one not recorded.

1. **First sprint only.** Run [Step 1](plan-Part-2-GatherAndGenerate.md#step-1-gather-information) and [Step 2](plan-Part-2-GatherAndGenerate.md#step-2-validate) from the Design Document and ask nothing. Bind the plan name and the abbreviation from the Master Plan path the chain state records, which `--status` prints: the plan name is the folder `register` created, and the abbreviation is the `{Abbrev}` of `{Abbrev}-Master-Plan.md`. Never derive them again. Bind the vision and the sprint and session breakdown from the Design Document. Then write the spec into `{bodies_dir}`, which is `{planwise_root}/{plans_dir}/Plan-Build/{PlanName}/`, the folder `register` created. Run `keys`, write the plan bodies file and the PlanNotes file, as [Steps 4-7](plan-Part-2-GatherAndGenerate.md#steps-4-7-generate-files) direct. The spec now holds the session ids and the task ids. For each open gate that the design turn parked with the block `plan`, first park the question again with the ids that wait for it, and then retire the old gate with `plan_decisions.py withdraw`. Keep the block `plan` only for a gate that holds the whole plan.
2. **Every sprint.** Author the session bodies of this sprint by the route of the size gate of Steps 4-7. On a later sprint, run `keys` again for its `plan_size` line, and print the `Planned:` line only when the route changes. An open question takes the disposition of heading "Stops" below. Write the settled or parked question with its D id under `## Decisions` of the PlanNotes file, reset `## Open Questions` to `none`, and dispatch the `plan-author` that returned it again. For a parked question, say there that the task body names the gate, and that it states what the task does with each answer.
3. **Not the last sprint.** Run `plan_chain.py --boundary --run <chain id> --stage author --sprint <n>`, and end the turn on its marker.
4. **The last sprint.** Run the whole-plan `lint`, then `build`, then Steps 8b and 8c of Part 4, then Steps 8d, 8e, [9](plan-Part-3-VerifyConfirmAndReview.md#step-9-output-confirmation), 9a and 9b of Part 3. Step 9's confirmation block belongs in this turn's final message, as heading "Final Boundary" says. Then go to heading "Final Boundary". Never run [Step 10](plan-Part-3-VerifyConfirmAndReview.md#step-10-plan-review-gate) in a chain turn.

When `mcp__planwise__build_plan` refuses a call for want of an allow rule, run the same action through its Bash form, the `python -B "{plugin_root}/scripts/plan_build.py"` command of Steps 4-7, exactly as written there.

---

## Final Boundary

The final boundary closes the last author turn.

1. **Check the four facts** the last-sprint boundary checks, by the list under `references/plan-chain.md` heading "Stage Machine". Repair a failed fact by the route of Steps 4-7, and rebuild.
2. **Commit in a worktree.** When the chain runs in a git worktree, commit the plan folder, `{bodies_dir}`, the chain state file `{plans_dir}/Plan-Chains/<chain id>.json` and, when it exists in this checkout, the decision ledger `{plans_dir}/Plan-Decisions/<plan name>.json` by path, with one `git commit -m <message> -- <paths>`, and push the branch. The auto run starts from that commit.
3. **Run the last-sprint boundary:** `plan_chain.py --boundary --run <chain id> --stage author --sprint <n> --last-sprint --lint-exit <code>`. Add `--prompts-denied` only when the session's tool list holds no `EnterPlanMode`.
4. **Print the confirmation block.** Except on exit 1 with stage `stopped`, open the turn's final message with the whole Step 9 confirmation block, its `**Authoring:**` line included. Read that line's figures from the notes file again. No later turn prints the block, so a final message without it loses the authoring record.
5. **Take the branch the script printed.** The turn ends on the script's last line in every branch:
   - **Stage `review`.** The next turn runs `/planwise review --chain <state file path>`. The hooks module passes the state file path, or the chain id when the path holds whitespace or a quote. The review turn takes its approach by the "Review approach (plan-Part-3-VerifyConfirmAndReview.md Step 10, plan chain)" row of references/auto-mode-policy.md.
   - **Stage `close`.** The next turn runs heading "Close Without a Chain".
   - **The hand-off.** The script printed the auto-run marker as its last line. After the confirmation block, print the script's lines and end the turn. Do the same on exit 1 with an `Auto run <id> is started` line, at any boundary that hands off.
   - **Exit 1 with stage `stopped`.** A last-sprint check failed and the script recorded `build-failed`, or the hand-off failed and it recorded `parked-gates` or `other`. End the turn on the marker the stop printed.

---

## Fix Turn

The review recorded verdict `findings`, or the chain stopped on `parked-gates` after a review and a person answered or rejected a gate. The chain applies one fix pass, by the "Review fix pass (review.md --chain, plan chain)" row of references/auto-mode-policy.md.

1. Read the review report the review turn wrote. Apply each finding to the bodies files or the spec, never to a built file. Leave each finding that the review parked, whose D id stands beside it. With verdict `clean`, apply only the new answers and the rejected gates, by heading "New Answers".
2. Run `lint` and `build` again, as Steps 4-7 direct, until the Master Plan reads `READY_TO_EXECUTE` again. On verdict `findings` the review skipped item 1 of its Post-Report Actions, so the rebuild finds no review edit in the built Master Plan to refuse. On verdict `clean` the review wrote its status line there. When no new answer and no rejected gate changed the design, the spec or a body, skip the rebuild. Otherwise, when the build refuses with a `CHANGED:` line for the Master Plan alone, run it again with `--force`.
3. When the chain runs in a git worktree, commit and push the changed paths, the decision ledger included, as heading "Final Boundary" does.
4. Run `plan_chain.py --boundary --run <chain id> --stage fix`. Add `--prompts-denied` by the rule of heading "Final Boundary". The plan then runs unreviewed after its fix, and the chain state records that.
5. End the turn on the script's last line: the auto-run marker, or the marker of a stop.

A finding that only the user can settle is not fixed here. The review turn parked it, or it recorded verdict `needs-user` with `Decisions: stop`.

---

## Close Without a Chain

Stage `close` means the chain runs no review and no auto run.

1. Run [Step 10](plan-Part-3-VerifyConfirmAndReview.md#step-10-plan-review-gate) of Part 3 as written, with its `context.skip_review` branch.
2. Run `plan_chain.py --boundary --run <chain id> --stage close`. It sets stage `done` and prints no marker.

---

## Stops

Each stop of an unattended chain has one row, by `references/plan-chain.md` heading "Dispositions". A critical site is a stop. A convenience site takes its default. A decision site is settled or parked, and the chain goes on.

| Event | Site | Disposition |
|---|---|---|
| Build exit 2 or 3, or gate findings left after 3 repair rounds | critical | Run `plan_chain.py --stop --run <chain id> --reason build-failed --detail <one line>`. End the turn on the marker the stop printed. |
| `build_plan` refuses for want of an allow rule | convenience | Run the build through its Bash form, as heading "Author Turn" says. |
| Open question with a documented default | convenience | Take the default by the "Open question with a documented default (plan authoring, plan chain)" row of references/auto-mode-policy.md. Record it under `## Decisions` in PlanNotes. |
| Any other open question, with `Decisions: recommend` | decision | Settle it or park it, as heading "Settle or Park" says. |
| Any other open question, with `Decisions: stop` | critical | Run `plan_chain.py --stop --run <chain id> --reason critical-question --detail <the question in one line>`. End the turn on the marker the stop printed. |
| A refused tool call with no other route, which the current stage needs | critical | Run `plan_chain.py --stop --run <chain id> --reason other --detail <the refused call and the allow rule it needs>`. End the turn on the marker the stop printed. When the script itself is refused, do not try it again: name the call and the resume command in the final message, and end the turn with no marker. |
| A refused tool call with no other route, which only a task of the plan needs | decision | Park it, as heading "Settle or Park" says. With `Decisions: stop`, stop as for a call that the current stage needs. |
| A parked gate leaves nothing of the current stage to do | critical | Run `plan_chain.py --stop --run <chain id> --reason parked-gates --parked <D ids> --detail <one line>`. End the turn on the marker the stop printed. |
| The requirements copy of another plan stands under this plan's name, or a lock on the copy stays | critical | Run `plan_chain.py --stop --run <chain id> --reason other --detail <the refusal line of register>`. End the turn on the marker the stop printed. |
| `plan_decisions.py` refuses a record a second time or for no fault of the record, or the decision ledger cannot be read | critical | Run `plan_chain.py --stop --run <chain id> --reason other --detail <the message of the script>`. End the turn on the marker the stop printed. |
| Session BLOCKED or PARTIAL after one re-dispatch, for a cause other than a question | critical | Run `plan_chain.py --stop --run <chain id> --reason other --detail <the session and its status>`. End the turn on the marker the stop printed. |
| Review finding that needs a decision, with `Decisions: recommend` | decision | The review turn settles it for the fix pass, or parks it and passes its id with `--parked`, as heading "Settle or Park" says. |
| Review finding that needs a user decision, with `Decisions: stop` | critical | The review turn records verdict `needs-user`, and the script records `review-needs-user`. End the turn on the marker the stop printed. |
| Each open session of the built plan waits for a gate | critical | The script records `parked-gates` at the hand-off. End the turn on the marker the stop printed. |
| `auto_run.py --init` refuses the hand-off for another cause | critical | The script records `other` with the child's message. End the turn on the marker the stop printed. |

An older chain can record no plan name. Add `--plan-name <plan name>` to its stop then, so that the script finds the ledger. A `--parked` id is refused without it.

Every stop prints its resume command, `/planwise plan --auto-resume <chain id>`. The person resumes the chain after the cause is fixed. A chain that stopped on `parked-gates` resumes once one of its gates is answered or rejected, and `--resume` refuses while each one is still open. When the person answers with words that change what the plan must do, add them to the requirements copy first, by item 4 of the [Requirements Capture Step](plan.md#requirements-capture-step).
