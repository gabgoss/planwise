# Handler: /planwise run — Answer Step

**Purpose:** Answer the parked gates and review the assumed decisions that an unattended plan chain or auto run left in the decision ledger of its plan. Read this file when the arguments of `/planwise run` hold `--answer`. Do not read `handlers/run.md` then: this step runs no session.

`--answer` takes one optional value: a plan name, a run id, a chain id or the path of a ledger file. The value goes to `--plan` of the ledger script. With no value, the step covers every ledger that holds an open gate or a decision that nobody has reviewed. With any other flag of `run` beside `--answer`, change nothing and print one line: `--answer stands alone: /planwise run --answer [<plan name | run id | chain id | ledger path>]`.

- A **gate** is a question that only the user can settle. The work that depends on it waits.
- A **decision** is a question that the run settled by its recommendation. The user can keep it or overturn it.

`scripts/plan_decisions.py` does every read and write of a ledger. Never edit a ledger by hand. The step commits nothing.

---

## Config Gate

1. Resolve `config.yaml`: a) `planwise/config.yaml`; b) `*/config.yaml` one level down from the project root.
2. Extract `plugin_root`, `project.planwise_root`, `project.plans_dir` and `project.backlog_dir`. All directory paths resolve as `{planwise_root}/{dir_name}`.
3. When no file is found, say so, tell the user to run `/planwise init`, and stop. Never initialise a project from this step, because a project with no config holds no ledger.
4. When the file is malformed, fail loud with the error and stop.

---

## Steps

### Step 1: List the Records

```bash
python -B {plugin_root}/scripts/plan_decisions.py --config {planwise_root}/config.yaml list --json [--plan <value>]
```

Each entry under `questions` is one record. It holds the keys of `references/question-dialog.md` heading "The Question Payload", and also `plan`, `ledger`, `id`, `kind`, `status`, `gate_class`, `effect`, `used_by`, `based_on`, `blocks`, `dependents`, `answer` and `applied`. The id of a record, such as `D3`, counts within its own plan only. Print each line of `notes`. A gate with the status `rejected` and with `applied` set still holds its work. The list shows it as an entry or names it in a note, never both. Name each one, and say that the plan needs a change before `withdraw` releases it. Two groups need this command, and it asks nothing about any other record:

- **Open:** a gate with the status `open`, and a decision with the status `assumed` or `stale`.
- **Not applied:** a record with the status `answered`, `overturned` or `rejected`, and with `applied` `null`. An earlier command stored that answer. Ask nothing about it: Step 4 treats it with the answers of this command.

**A ledger of another project.** When the value is the path of a ledger file, `list` can switch to the project of that file. The later commands work in this project, and could answer a plan of the same name here. So run the command once more with the plan name in place of the path. The plan name is the file name without `.json`. Compare the values of `ledger` and the paths under `unreadable` in the two outputs, never with the path that the user typed: that one can go through a link, or name an older copy.

- **They are the same.** The ledger belongs to this project. Go on with the plan name as the value.
- **They differ.** The ledger belongs to another project. Ask nothing and change nothing. Name the folder under the key `checkout` of the first output. When that output has no entry, name the folder of the ledger file. Tell the user to type the command in that project, and end.

Take each row of this table that fits, from the first to the last:

| Result | Do |
|---|---|
| exit 1 | Print the refusal and stop |
| exit 2, and a path under `unreadable` that is no `.json` file | A whole ledger folder cannot be read, and the script then refuses every answer for every plan. Ask nothing and change nothing. Name each such folder with its reason, and end here |
| exit 2 | A copy of a ledger cannot be read. Name each path and reason under `unreadable`, and say that the list is not complete. The file name of the path is the name of the plan. The script refuses every write to that plan, so leave it out: ask nothing about it and change nothing for it |
| two values of `ledger` for one `plan`, or a note that the copies of a ledger `have diverged` | Two checkouts hold copies that differ, and the script refuses every write to them. Name both paths, and leave the plan out in the same way |
| a record of one of the two groups is left | Go on |
| none is left | End here. Say that nothing waits for an answer only when no plan was left out. When the user says that a run or a chain still waits, and neither an entry nor a note shows a rejected gate that holds work, its ledger can be lost: name `references/auto-run.md` heading "A Lost Ledger" |

**Auto Mode** cannot infer an answer. Run the command once more with `--open` in place of `--json`, print its lines and end, per the "Answer decisions and gates" row of `references/auto-mode-policy.md`. Never start this command from an unattended turn.

### Step 2: Ask Each Open Gate

Read `references/question-dialog.md`. It holds the rules of the briefing, the dialog, the options and the stored text. This step and the next ones state only their own values.

Print one Question Briefing Block per plan, before the first question on that plan. Its first line is `PLAN: {plan}`, and its facts are `Ledger: {ledger}`. Take "What This Is About" from the `## Vision` of the Master Plan, and "Already Decided" from the entries with the status `assumed` or `confirmed`. The question id is `{id}`. When the plan has no Master Plan yet, take the sentences from the `context` of the first record.

<!-- AUTO-MODE: critical -->
Ask one `AskUserQuestion` per gate with the status `open`, with these values. A gate with no `choices` opens no dialog: ask it in plain text with the same values, as the reference says:

| Field | Value |
|---|---|
| `header` | `{id} {plan}` |
| context sentences of `question` | `Plan {plan}, gate {id} ({gate_class}).` Then `Waiting: {what waits}.` Name at most three, then the count of the others |
| extra option | `Reject`, when the gate has two choices or fewer and none of them refuses it. With more choices, the question says that the user can type `reject` |
| `Reject` `description` | `The plan does without it. The work that waits needs a change of the plan.` |
| `Skip this question` `description` | `The gate stays open, and its work keeps waiting.` |

**What waits** comes from `dependents`. An id `{session id}-END` reads `the close of session {session id}`, never the raw form, and a session whose tasks and end id all stand in the list is named once. When the list is empty, name the entries of `blocks` in its place, and write `nothing` only when both are empty.

Record the answer before you ask the next question. Add `--letter {letter}` when the answer gives a letter:

```bash
python -B {plugin_root}/scripts/plan_decisions.py --config {planwise_root}/config.yaml answer --plan {plan} --id {id} --text-file {scratch_file} [--letter {letter}]
```

An answer that refuses the act takes `--reject` in place of `--letter`: a click on `Reject`, a choice that refuses a declared gate by its `Allowed Answers`, and typed words that start with `reject`. So does each other choice that leaves the waiting work without the act that it needs, such as "do not allow it", also when no Orchestration declares the gate. A choice that says how the work goes on without the act, such as "use the free tier", keeps its `--letter`. The stored text is what the user clicked and typed.

For a skipped gate, run no command: it stays open. A reply that only postpones, such as "later", is a skip too, because `--letter` would release the waiting work. Name the gate in the report of Step 6 as still open.

The script refuses the texts that heading "What a Script Refuses" of the reference lists. It also refuses a gate that is answered, rejected or withdrawn, and a letter that names no choice of the record.

On exit 2 of `answer`, a copy of the ledger cannot be read. Print the message, and say that this answer was not stored. From then on, leave the plan out: ask nothing more about it, and change nothing for it. This holds in Step 3 and Step 5 too.

### Step 3: Review the Assumed Decisions

Print every record with `status` `assumed` in one table with the columns plan, id, question, choice and effect. With no such record, go to Step 4.

<!-- AUTO-MODE: critical -->
Then ask one `AskUserQuestion` over the whole table, with the header `Decisions` and three options:

| Option | Do |
|---|---|
| `Keep all` | Confirm every decision of the table, except one that the notes of the user change |
| `Change some` | The user names the ids. When no id came with the click, ask for them in plain text. Confirm every other decision of the table first. Then ask one dialog for each named one |
| `Skip` | Record nothing. The decisions stay unreviewed |

Confirm several decisions of one plan with one call. The text file holds the words of the user:

```bash
python -B {plugin_root}/scripts/plan_decisions.py --config {planwise_root}/config.yaml answer --plan {plan} --keep {ids, comma-separated} --text-file {scratch_file}
```

The order matters. An overturned decision marks each decision that rests on it `stale`, and a `--keep` that ran after it would confirm a decision whose base is gone.

The dialog of a named decision has these values, and the `answer --id` command of Step 2 records it:

| Field | Value |
|---|---|
| `header` | `{id} {plan}` |
| context sentences of `question` | `Plan {plan}, decision {id}, taken by the run.` Then `Effect: {effect}.` |
| `Skip this question` `description` | `The decision stays as the run took it, and stays unreviewed.` |

The letter of the recommendation confirms the decision. Every other stored answer overturns it, and so do typed words with no letter. When the typed words plainly accept the recommendation, pass its letter too. Words that only postpone, such as "later", are a skip: record nothing.

**A condition beside the recommendation.** No turn reads the words of a confirmed decision, so a condition in them would be lost. When the notes or the typed words change or limit the recommendation, store them without `--letter`: that overturns the decision, and the work reads the words. Notes that change nothing keep the letter. With such notes on `Keep all`, first confirm the decisions that the notes do not touch, and then record each touched one in this way. When you cannot tell which decisions the notes mean, ask in plain text.

After an overturn, the script can print a line with `keeps its status`. It names each record that rests on the overturned decision and does not turn `stale`, such as a gate, or a decision that took effect already. No step asks it again, so name it in the report of Step 6.

### Step 4: Apply or Hand Over the Answers

This step and Step 6 cover each plan that got an answer in this command, and each plan with a record of the group "Not applied". With no such plan, go to Step 5.

**Find the runs and the chains** of these plans:

```bash
python -B {plugin_root}/scripts/auto_run.py --config {planwise_root}/config.yaml --status
python -B {plugin_root}/scripts/plan_chain.py --config {planwise_root}/config.yaml --status
```

Each line names an id, its phase or stage, and its plan. The two lists cover this checkout and the main checkout. They leave out a run that a chain started in a worktree, so follow the chain there:

1. For each run and each chain of the plan, run `--status --run <id>` of its script with the config that listed the id. Do it also for a chain line with `plan None`, because only this call prints its plan name. Take its phase or stage, the lines `Checkout:` and `state file:`, and the key `record.checkout` of the JSON line. A list can show the phase of an older copy of the state file.
2. When a `Checkout:` line or the `ledger` of the plan names another checkout than the project root of this session, run both list commands again with the `config.yaml` of that checkout. Treat each new id by item 1. Count each id once, with the config that listed it first.

A chain at stage `done` counts through its run. When no list holds that run, the chain has ended.

**A state file that cannot be read.** A list of this step then prints `<id>: unreadable: <message>` and still exits 0, and `--status --run <id>` exits 2. When two copies of one state file contradict each other, the lists look normal, and `--status --run <id>` exits 1. So every exit code of that call other than 0 takes this rule. The one exception is a chain whose JSON line holds `ledger_error`: its state file was read, and Step 1 treats its ledger. The file can belong to a live run of any plan of this command, in any checkout. So no plan of this command takes the third state of this step. Change no file, file no item, run no `apply` and resume nothing. The answers stay stored. Name the file and the message, and tell the user to repair the file and then to type the same command again. With copies that contradict each other, the message names both files: tell the user to remove the wrong one.

**The checkout that holds the work.** This step and Step 6 find it by one rule, for each plan:

| The plan has | The checkout that holds the work |
|---|---|
| a run or a chain, open or ended | the folder on the line `Checkout:` of item 1. With several, take the open one, or else the newest |
| neither | the project root that holds the `ledger` |

Three states of a worktree decide where you go on. Test them before any write, on the run or the chain that gave the folder:

- **The worktree is gone.** `record.checkout` holds a path, and the `Checkout:` line names another folder. The line then falls back to the checkout of the state file, where finished sessions can read as open. Ask the user in plain text whether the branch of the worktree `{record.checkout}` is merged into that checkout. On any other answer than a yes, change no file for this plan and resume nothing. A later `/planwise run --answer` finds the answers again.
  - **Held paths.** No merge brings them, because a run never commits the held work of a `session end` gate. `list` does not print them, so read the key `held_paths` of each gate in the `ledger` file. When a gate of the plan that is not withdrawn has such paths, name them in the question, and ask also whether they were copied to that checkout. Go on only with a yes to both.
  - **After the yes, test it.** The plan does not come with a merge when git ignores the planwise folder. Take each session whose `outcome` under `record.sessions` reads `COMPLETE`, and look it up in the Master Plan of that checkout. A chain has no such key: when its `record.plan` is not `null`, look for that file there. When a session is not complete there, or the Master Plan is missing, the plan did not come with the merge. Say so, change no file for this plan and resume nothing. Otherwise go on with that checkout.
- **The worktree stands, and a run or a chain of the plan is open.** The folder on the line `Checkout:` holds the work, because the scripts refuse every other checkout. Ask nothing about a merge. Step 6 may resume there.
- **The worktree stands, and no run and no chain of the plan is open.** This step then changes files itself. Ask only when it has a file to change, and when `{checkout}` is neither the project root of this session nor the main checkout. Ask the user once for the plan, in plain text and before any write. Say that the work of the plan lies in the worktree `{checkout}`. Ask whether its branch is merged, and whether the main checkout already has the merge. A row under `record.history` with the event `land` and a detail that starts with `landed:` means that the run pushed the branch to the remote. With such a row, say so in the question.
  - **It is not merged.** The worktree holds the work.
  - **It is merged, and the main checkout has it.** First compare the Master Plan and each Recovery file of the plan in the two folders. When each one in the main checkout shows at least the progress of the one in the worktree, the main checkout holds the work. When one shows less or is missing, the plan did not come with the merge, as with a planwise folder that git ignores. Say so, and the worktree holds the work.
  - **It is merged, and the main checkout does not have it.** Change no file for this plan. Tell the user to update the main checkout first, and then to type `/planwise run --answer {plan}` again. With no clear answer, change no file for this plan either.

`{checkout}` in a command is the folder of this rule. When it is another folder than the project root of this session, change only the plan files under it, and read `{planwise_root}` in every command of this step for that plan as `{checkout}/{planwise_root}`.

| State of the plan | Who applies the answer |
|---|---|
| an auto run in phase `run`, `backlog` or `stopped` | the next turn of that run. Change no task file here |
| a chain before its hand-off, live or stopped | the next design, author or fix turn of that chain. Change no plan file here |
| neither, or both have ended | this step, now |

**A stored answer that allows nothing.** In the third state, first read the words of each gate of the group "Not applied" with the status `answered`. Words such as "later" postpone the gate, and a choice such as "do not allow it" refuses the act. For both, write no `RATIFIED` and change no task file. Take these acts in place of the items below:

- **Park it again.** Copy these keys of the record from the `ledger` file into a new record file: `question`, `choices`, `recommended`, `reason`, `evidence`, `effect`, `gate_class`, `blocks`, `held_paths`, `based_on`, `used_by` and `source`. Its `context` is the old text first, and then the words of the user. Then run this command:

  ```bash
  python -B {plugin_root}/scripts/plan_decisions.py --config {planwise_root}/config.yaml park --plan {plan} --record-file {scratch_file}
  ```

- **Apply the old record.** Run the command of item 3 directly after it, with the new id as the place. A later command then never parks the gate twice.
- **Ask the new gate.** Ask it by Step 2, and treat its answer by the items below. After a skip it stays open, and its work waits.

When the plan no longer holds a block of the record, name the block `plan` in place of its `blocks` and leave `held_paths` out. When `park` refuses for another reason, print the refusal. When it says that `context.auto_run_decisions` reads `stop`, no gate can be parked: ask the user in plain text how the plan changes, and name that change in the report. The old record stays unapplied.

A confirmed decision needs no further act. In the third state, apply each answered and each rejected gate in this order. Change the files of the checkout that holds the work:

1. Write the answer where the work reads it:
   - **A gate that an Orchestration declares.** The `context` of its record starts with the gate id. Write the words of the user, word for word, into its rows of the Recovery `## User-Action Gate` table. Then set the `Status` cell of the gate's row by the `Allowed Answers` cell of the Orchestration row: `RATIFIED` when the answer allows the work, `REJECTED` when it refuses the gate. A record with the status `rejected` always gives `REJECTED`. The row stays `OPEN` while another record of the same gate is open, unless one of them is rejected.
   - **Any other gate.** Write the answer, word for word, into a Change Log row that names the gate id and the act. The row goes into the Recovery file of the session that waits: take that session from the ids of `blocks`, or else of `dependents`, or else from the `source` of the record in the `ledger` file. An answer such as "done, I logged in" changes no task text, and the row is then its only place. When the answer changes a task, write it into the text of that task too. After a rejection, that is each task that waits for the gate, and the text says that the task must not do the refused act.
2. When the answer changes what the plan must do and the plan has a requirements copy, add the question and the answer to that copy. The text file holds the `question` of the record on one line, and the words of the user on the lines directly after it. `{copy}` is the path on the `**Requirements:**` line of the Master Plan, resolved from the folder of that file. For a Meta plan, whose line reads `none`, it is `{planwise_root}/{plans_dir}/Plan-Build/{PlanName}/{Abbrev}-Requirements.md` when that file exists, and `{PlanName}` is the first folder below `{plans_dir}`. With neither, the plan has no copy:

   ```bash
   python -B {plugin_root}/scripts/release_review.py add-request --config {planwise_root}/config.yaml --copy "{copy}" --request-file {scratch_file}
   ```

   It refuses with `holds a finished review of the plan, so nothing can be added` when the review of the plan is done. Say then that the requirements copy did not change, and that `references/release-review.md` heading "A Finished Review" says how to run a review again, and go on. On any other refusal, print it, run no `apply`, and leave the record unapplied.

3. Mark the record. `--where` names each changed file, a Recovery file included, and the script refuses an empty one. A rejected gate keeps the status `rejected` and keeps holding its work. Never run this command before the text is written:

   ```bash
   python -B {plugin_root}/scripts/plan_decisions.py --config {planwise_root}/config.yaml apply --plan {plan} --id {id} --where "{the changed files}"
   ```

When the plan is not built, no file takes the answer yet. Leave the record as it is and say so.

#### An Overturned Decision

An overturn can touch work that is already done. Take it from the key `affected` of each entry with the status `overturned` and with `applied` `null`, also when an earlier command recorded the answer:

```bash
python -B {plugin_root}/scripts/plan_decisions.py --config {planwise_root}/config.yaml list --plan {plan} --json
```

The script computes the three groups at that moment, from the plan folder of every checkout. So never take them from an older print, or from the files of one checkout. With a run or a chain that is not ended, print the three groups and each folder under `affected_unread`, and change nothing: the next turn treats them. **File no item then.** The session boundary of a run counts every new item against the candidates of its session, and an item from this step would stop the run.

**A folder that the script could not read.** When `affected_unread` is not empty, finished work can read as not started. Name each folder with its reason. Change no file for this decision, file no item, and leave the record unapplied. Tell the user to repair the folder, and then to type `/planwise run --answer {plan}`: Step 1 finds the record again.

In the third state, with an empty `affected_unread`, treat each group here. When a line of `notes` starts with `warning: used_by of {id}`, the decision names work that stands in no group. Ask the user in plain text which tasks rest on it, and add each one to its group. When the user cannot say, change nothing for this decision, and leave the record unapplied.

**An open session of any run.** Finished work needs a new item. The boundary of a session counts each new item of its backlog, whatever plan it belongs to, and a foreign one stops its run with `candidate-count-mismatch`. So when the group `complete` is not empty, look at the runs first. Run `auto_run.py --status` with the config of the checkout that takes the item, and `--status --run <id>` for each run of any plan that is not in phase `done`. Count only a run whose `Checkout:` line names that checkout, because a boundary reads only the backlog of its own checkout.

A run in phase `stopped` can be abandoned. When it has an open session, name the run, and ask the user in plain text whether it will be resumed. When the user says that it will not, it does not count. Say then that a later resume of it can stop on `candidate-count-mismatch`.

The rows of `record.history` alone say whether `record.current.session` is open. An `enter` row whose detail starts with `<session id> attempt ` or `<session id> resume attempt ` opens it. A `boundary` row whose detail starts with `<session id> COMPLETE `, `<session id> INCOMPLETE ` or `<session id> PARKED ` closes it. The session is open when an opening row follows its last closing row, or when it has an opening row and no closing row. No other row closes it, such as a `CHECKPOINT` or a stop. Do not read its `outcome` or the stop reason for this, because both can miss an open session.

With one open session that counts, only the item has to wait. Treat the groups `not_started` and `in_progress` now, by the table of this heading. Leave the group `complete`, the requirements copy, the item and `apply` for a later command, so the record stays unapplied. Then name the run and this reason, and tell the user to type `/planwise run --answer {plan}` after that session has closed.

The later command finds texts that hold the answer already. In each group, skip a task whose text holds the decision id with the words of the user: write nothing twice, and set no row back. Such a task of the group `complete` was built on the answer, so the item does not name it. When no other task of that group is left, file no item. The id alone proves nothing, because the run can have written it with the old choice.

Change the files of the checkout that holds the work, by the rule of this step:

| Key of `affected` | Treatment |
|---|---|
| `not_started` | Write the decision with its id and the words of the user into the text of each task that it changes |
| `in_progress` | The same. Then set the row of the task in the Recovery table `## Step Completion Status` to `PENDING`, so that the next run dispatches it again, also when an output is on disk |
| `complete` | Revert nothing. File one item for the decision, whatever the number of tasks is |

An overturn can change what the plan must do. When it does and the plan has a requirements copy, run the `add-request` command of item 2 of the third state now, before the filing. Its text file has the same form: the `question` of the decision, and then the words of the user. After a refusal other than the one on a finished review, file no item either.

File the item through `references/backlog-creation-process.md` heading "Filing path". The item goes into the backlog of the same checkout. The user is present, so the questions of that path go to the user. That path uses the label as a file name and as the name of an agent, and two plans can each have a decision `D3`. So run it once per plan, one plan after the other, each with its own new hand-over folder. The candidate block has these values:

```
- label: decision-overturned-{id}
  class: bug
  claim: The user overturned decision {id} of plan {plan}: "{the words of the user, on one line}"
  paths: {the output files of the affected complete tasks}
  acceptance: {what those files must do under the answer of the user}
  source: {ledger}
```

Run `apply` last, and once for each decision. Its `--where` names the changed files and the id of the filed item. With three empty groups, it says that no task rests on the decision. When the preflight retired the candidate, it names the covering item or the commit from the fact sheet.

**A candidate that reads `DUPLICATE`.** Read the covering item before `apply`, because `apply` ends the answer. When the item does not state the answer of the user, add one line under its `## Notes`, with the date, the plan, the decision id and the words of the user. That item is then a changed file of this command.

On an overturned record, `applied` says what an `affected` value of `null` means. With a place and a time in `applied`, the answer took effect already: do nothing. With `applied` `null`, no checkout gives a plan that is built and can be read: change nothing, and leave the record unapplied.

### Step 5: Ask the Stale Decisions

Run the command of Step 1 again. Each decision whose `status` is now `stale` rested on a decision that the user changed. Ask one dialog for each one, with the values of Step 3 and two changes: append no ` (Recommended)` to any label, and let the context sentences name the decision that changed. That is each id under `based_on` whose record reads `overturned` or `stale`. Treat each answer as Step 4 says. Repeat this step while the list shows a `stale` decision that you did not ask about in this command.

A skipped one stays `stale`. The next turn of the run or the chain decides it again.

### Step 6: Report and Resume

Print one line per record of this command: the plan, the id, and one word of `answered`, `kept`, `overturned`, `rejected` or `skipped`. A record of the group "Not applied" gets a line too, with its status and the word `earlier`. For an answered gate that is applied, or that an open run or chain takes, say that its work can go on: `dependents` keeps its ids after the answer, so never print them as work that still waits. Then name each file that this command changed, with its full path: the ledger, and in the third state of Step 4 also the task files, the Recovery files, the requirements copy, each filed item with its index, and each covering item with a new note. An open run or chain commits the ledger when the ledger lies in the checkout that holds the work. In every other case the user commits these files.

**An answer that stays unapplied.** Step 4 can leave an answered or rejected gate, or an overturned decision, unapplied for any of its reasons. A normal `/planwise run` can miss such an answer, and build an open task on the old choice. So for each one that no turn of an open run or chain takes, tell the user to start no session of that plan before the answer is applied. Name its open tasks: the entries of `dependents` for a gate, and the groups `not_started` and `in_progress` for a decision.

**A rejected gate.** In a chain before its hand-off, the next turn changes the plan, so the resume of this step covers it. In every other case the gate keeps holding its work, also after `apply`. Name what it holds in the words of Step 2, say that the plan needs a change, and give the user the acts. First change the task files, and the gate's row when an Orchestration declares the gate. For a run that is not ended, check whether an entry of `record.gates` in the JSON line of `--status --run <id>` has its id, its question and its blocks. With no such entry, look for one with its question and its blocks under another id: the ledger was lost, and the question was asked again. When that entry has no `at`, or one that is not earlier than the `at` of this gate in the ledger file, a `withdraw` now leads to the refusal `gate-not-in-ledger`. A live run records the gate at its next entry or boundary, so then tell the user to wait for it. For a stopped run, `/planwise run --auto-resume <run id>` must then run once before the command. In every other case, no wait is needed. Last, run this command:

```bash
python -B {plugin_root}/scripts/plan_decisions.py --config {planwise_root}/config.yaml withdraw --plan {plan} --id {id} --reason "<what changed>"
```

**The resume.** A live run needs none: it takes the answers at its next entry and before each dispatch. For each run or chain that Step 4 found in phase or stage `stopped`, `--status --run <id>` prints the stop reason. A stop on `parked-gates` can end now when its plan has an answered gate that is not applied. For a chain, a rejected gate counts too.

Resume it from this session only when all three conditions hold:

- Step 4 could read every state file, and of its plans exactly one run or chain stopped on `parked-gates` and can go on now
- its worktree is not gone, or the user confirmed the merge in Step 4 and the plan came with it
- this session is interactive

Then do three acts in this order. The whole report stands before them, because the next turn starts directly after the marker line:

1. **Say it.** Say that the work goes on in this session with no person asked. When the checkout that holds the work is another folder than the project root of this session, name that folder.
2. **Enter it.** When it is another folder, enter it now, as `references/auto-run.md` heading "The Checkout of a Run" says. That heading holds for a chain too. When this session cannot enter it, run no resume: print the resume command and the folder to type it in, and end the turn.
3. **Resume it.** Run the command of its script. `<state path>` is the path on the line `state file:` of its status:

   ```bash
   python -B {plugin_root}/scripts/auto_run.py --config {checkout}/{planwise_root}/config.yaml --resume --run <state path>
   python -B {plugin_root}/scripts/plan_chain.py --config {checkout}/{planwise_root}/config.yaml --resume --run <state path>
   ```

On exit 0, end the turn. Its last line is the marker line that the script printed, copied verbatim. On a refusal, print its lines and the folder in which this session now works, and end the turn. The refusal `gate-not-in-ledger` means that no copy of the ledger holds a gate that the run or the chain recorded: name `references/auto-run.md` heading "A Lost Ledger" too. Never add `--here` to the command: it is for a person who has merged the branch of the worktree.

In every other case of a stopped run or chain with a state file that can be read, print the resume command and run nothing: `/planwise run --auto-resume <run id>` or `/planwise plan --auto-resume <chain id>`. When the checkout that holds the work is another folder, name it as the folder to type the command in. Three cases need one more line:

- **The worktree is gone, and Step 4 did not go on with the plan.** Say first that the branch of the worktree must be merged into the folder of the `Checkout:` line. The plan and each held path must stand there too.
- **The user says that the branch is merged, and wants to go on in the main checkout.** `references/auto-run.md` heading "The Checkout of a Run" says how, with `--here`. Name that heading, and never run that call yourself.
- **The stop has another reason, or no gate of it is answered.** Print the reason, or the gates that still hold the work, beside the command. The cause can still stand, so never resume here.
