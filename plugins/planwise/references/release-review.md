---
description: Release review of a finished plan — when the run handler's closeout runs it, the packet, the blind reviewer's dispatch, the report check with its exit codes, the Summary line, the filing of the gaps, and the auto-run rules
consult-when: The last open session of a plan closes under `/planwise run`, or a stopped release review resumes — build the packet, dispatch the reviewer, check its report, write the Summary line and file the gaps
---

# Release Review

**Purpose:** Hold the procedure of Step 4.2.1 of `handlers/run.md`. An agent that never saw the plan compares the original requirements with the finished change. The Summary gets its counts, and each gap becomes a backlog candidate. The step runs once per plan, so read this file only at that close.

The review changes no status. Step 4.3 of the run handler chooses `--master-status` as if this review did not exist, whatever the verdicts are.

---

## When the Review Runs

Read the Recovery `## Step Completion Status` table and the resolver output of Step 4.1. Take the first row that fits:

| State | Action |
|---|---|
| An auto run closes the session INCOMPLETE or CHECKPOINT | No review and no Summary line. The run enters this session again, and its COMPLETE close comes back here |
| An auto run closes the session PARKED | No review and no Summary line. The run enters this session again after the answer, and its COMPLETE close comes back here |
| The first resolver line is `NEXT:` with a command, or `NEXT_UNSCAFFOLDED:` | No review and no Summary line |
| `NEXT: none`, and a `Coverage:` line ends `nothing resolved.` | The path was wrong. Run the resolver again with the right `--orchestration` path |
| `NEXT: none`, and an `Unfinished earlier:` line | No review yet. The Summary line reads `waits for {the labels}`. The resolver prints no such line when the last of those sessions closes, and that session runs the review |
| `NEXT: none`, in any other form | This is the last open session. Run the review, also when a user-action gate keeps the plan from COMPLETE, and in a normal run also when a task does not read COMPLETE. No later session closes this plan, so the review would never run. The Summary line then also says `not finished: {task ids}` |

A review that does not run is never silent. The Summary line then reads `skipped: {reason}`.

---

## Procedure

In an auto run, read the heading "In an Auto Run" first. `{plan folder}` holds the Master Plan.

**No other change until `check` is done.** `check` compares the change again and refuses a packet that no longer holds it. So write no file outside the planwise folder between the `packet:` line and exit 0 of `check`: no fix, no formatter, no code review, no generated file. Planwise files do not count, and neither does a commit of the same content. The requirements copy is the one exception: an `add-request` in that time makes `check` exit 4.

1. **Finish the code review first.** When Gate 1 of Step 4.5 applies to this session, run its `/code-review` with its fixes now, before `packet`, so that the reviewed change holds them. Run the tests of the fixed files again, and log the code review in the Change Log. Step 4.5 then finds it done. Skip this item when the last `RELEASE REVIEW:` row of the Change Log reads `packet`: the code review ran before that packet, and a fix would outdate it.
2. **Find where to start.** Read the Recovery Change Log rows that start `RELEASE REVIEW:`. The last one decides:
   - No such row: start at item 3.
   - `packet {folder}`: the session stopped during the review. Go to item 5 with that folder, and to item 4 when `check` says that the reviewer wrote no report. That refusal is not the first exit 1 of item 6, because no reviewer has answered yet.
   - `done`, and the row says `not finished:` with a task that reads COMPLETE now: this is a new close, because the report still calls that work missing. Rename a finished `{Abbrev}-Release-Review.md` in the plan folder to `{Abbrev}-Release-Review.{date}.md`, with a number after the date when that name is taken. Never delete it. Item 1 has run for this close, so go on at item 3.
   - `done`, in any other form: this step is finished. When Step 4.1 wrote the Summary anew, write its line again from this row and the report. Go to Step 4.2a.
3. **Build the packet.** When the plan folder already holds a `{Abbrev}-Release-Review.md` with no `**Counts:**` line and no `skipped:` line, this review did not write it, and no review can be filed over it. Build no packet then. The Summary line reads `skipped: {path} is no skip record`. Then go to item 7. Otherwise run:
   ```bash
   python -B "{plugin_root}/scripts/release_review.py" packet --config "{planwise_root}/config.yaml" --plan "{plan folder}"
   ```
   - **Exit 0.** Add the Change Log row `RELEASE REVIEW: packet {folder}`, with the folder of the `packet:` line. Copy each `note:`, `base guessed:`, `repo skipped:`, `not copied:` and `no text diff:` line into Recovery Issues. When the copy records no base for a repository that exists by now, the script fills it in. A `base guessed:` line says that it had to guess the start. Its reason says which side is wrong: earlier work is missing, or older files count as the plan's work.
   - **Exit 3.** The review is skipped. The Summary line reads `skipped: {reason}`, and the last line says whether the script recorded it: `record:`, `record failed:` or `record kept:`. Copy the last two, and each line that exit 0 names for a copy, into Recovery Issues. When the reason names a finished review, follow the heading "A Finished Review" instead. Otherwise go to item 7.
   - **Exit 2, or any other code.** Correct the argument that the `error:` line names, and run the call once more. After a second failure, the Summary line reads `skipped: packet exited {code}: {its last line}`. Then go to item 7.
4. **Dispatch the reviewer** in the foreground, as the heading "The Reviewer's Prompt" says. The host can still run the dispatch in the background. Then wait for its return before item 5.
5. **Check the report** directly after each return, whatever the status block says and before any other work.
   ```bash
   python -B "{plugin_root}/scripts/release_review.py" check --config "{planwise_root}/config.yaml" --plan "{plan folder}" --packet "{packet folder}" --source "{orchestration path} {Abbrev}-S{XX}-{YY}"
   ```
   - **Exit 0.** The report is in the plan folder. Go to item 7.
   - **Exit 1.** The reviewer can correct the report. Go to item 6.
   - **Exit 4.** No change of the report helps, so never send the line to the reviewer. Follow the heading "Exit 4 of the Check".
   - **Exit 2, or any other code.** As in item 3, with `check` in the text of the Summary line. When the line says that the folder is not a packet folder after a stop, the packet is gone. Read the heading "A Finished Review", and when it does not apply, treat the line as an exit 4 that asks for a new packet.
6. **Allow one second round per packet.** First read the heading "A Refusal by the Host", because such a refusal gets no second round. Send the `refused:` lines to the reviewer with `SendMessage`, in the form of the heading "The Reviewer's Prompt", and wait for its return. When it cannot be reached, dispatch a new reviewer with the prompt and the `refused:` lines below it. Then run item 5 again. A second exit 1 ends the review: the Summary line reads `skipped: the review was refused: {the text after the first refused:}`, all `refused:` lines go into Recovery Issues, and no candidate comes from that report. Then go to item 7. Never write or correct `review.md` yourself.
7. **Write the Summary line** under `## Success Criteria Status`, below the table, in the form of `templates/summary-template.md`: the `counts:` line, the report's path, the plan's own count and the `candidates:` line. The plan's own count is the number of rows of that table that read Met, and the number of all its rows. A skipped review has its line already, the `skipped:` text of the item or heading that sent you here, so only the list below applies to it. Append what applies:
   - `not reviewed: {repos}`, for each repository of a `repo skipped:` line.
   - `search incomplete: {repos}`, for each `note:` line of `packet` that says so. A changed repository below that one can be missing from the review.
   - `start guessed: {repos}`, for each repository of a `base guessed:` line. Its earlier work is not reviewed, or older work counts as the plan's, as the line says.
   - `added after the start: {n} of {m} requirements ({numbers})`, the line of `check` as printed. Someone added these requirements after the plan started, and no script can prove who. The line lets the person check that they asked for them. Without that line, append nothing. The reviewer is not told, because it judges the change and not the origin of a requirement.
   - `not finished: {task ids}`, for each task that does not read COMPLETE.
   - `uncommitted at the start: {labels}`. The first session of the plan logged these notes, so run `Grep` for `note: .*(the plan's work|uncommitted changes)` over every `*-Recovery.md` of the plan. The review counts those changes as the plan's work.

   After a skip, go to item 9. In an auto run, first append the candidate that rule 4 of the heading "In an Auto Run" asks for, if any.
8. **File the candidates** in a normal run. Pass the printed blocks to the filing path of [backlog-creation-process.md](backlog-creation-process.md), heading "Filing path". A block whose claim ends `(not reviewed in {repo})` is filed like the others. Run no `auto_run.py --admit`, and write no candidates file. In an interactive run, a planner question goes to the user by that file's heading "The QUESTIONS round-trip". Under Auto Mode, take its unattended branch. After a resume, the preflight returns an item that the earlier turn filed as DUPLICATE. Add the filed ids to the Summary line. After a repeated review, also name in that line an item that an earlier review of this plan filed and whose requirement reads DONE now, so that the person can close it.
9. **Close the review.** Add the Change Log row `RELEASE REVIEW: done, {the counts, or the skip reason}; {each part that item 7 appended}`. A later close of this session writes a new Summary, and item 2 then reads the row.

**A change after `check`.** When a file outside the planwise folder still changes before the session ends, such as a fix from Gate 2 of Step 4.5, append `changed after the review: {files}` to the Summary line. The report does not cover that change.

---

## Exit 4 of the Check

The `refused:` line names the remedy. Take the row that fits:

| The line says | What to do |
|---|---|
| `is not the one that the packet holds, so build a new packet` | Test each path that the line names by "When a Named File May Be Deleted" below. When every path passes every check, delete exactly those files and run `check` again on the same packet. Otherwise build a new packet |
| `cannot be used, so build a new packet` | Build a new packet |
| `was built for another plan or for other requirements` | Correct a wrong `--plan` or `--packet` and run `check` again. When both were right, build a new packet |
| `so run check again on the same packet` | Run `check` once more on the same packet |
| `is no skip record, so the review is not filed over it` | Read the heading "A Finished Review" |
| `could not write` | Run `check` once more on the same packet |

- **One new packet per closeout.** Each packet costs a review by a new reviewer. Count the `packet` rows of the Recovery Change Log after the last `RELEASE REVIEW: done` row, or all of them when there is no such row: with two of them, build no third. A new packet starts again at item 3, and item 4 dispatches a new reviewer, never a resumed one, because a reviewer stays bound to its first folder.
- **The end.** When the remedy is used up, or the same line comes back after it, the review ends without a report. The Summary line reads `skipped: the review was refused: {the text after refused:}`, the line goes into Recovery Issues, and no candidate comes from that packet. Then go to item 7.

In an auto run, a hook, a background command or a closeout step of the run can create or change a file outside the planwise folder between `packet` and `check`. The first row of the table covers it: only a file that passes every check of the next heading is deleted, and any other one spends the one new packet. When that happens twice, the review ends as above, and the run goes on.

### When a Named File May Be Deleted

The session may delete only a file that it created itself after the packet. It never deletes and never restores a tracked file, a file that existed before the packet, or a file whose origin it cannot prove. `{repo}` is the repository that holds the path, `{path}` is relative to it, and `{base}` is the commit of its `base:` line. Run all five checks for each path:

1. **The session created it, after the packet.** Name the call of this conversation that created the file. It must stand after the `packet` call. Write both into Recovery Issues. A file of a hook, of another session or of an unknown command fails, and so does a call that a compaction or a resume took out of the conversation.
2. **It did not exist at the packet.** Read `{packet folder}/packet.json`. The path stands neither in `files` nor under a `label` of `skipped_repos`.
3. **Git does not track it.** This command exits 1:
   ```bash
   git --literal-pathspecs -C "{repo}" ls-files --error-unmatch -- "{path}"
   ```
4. **The base does not hold it.** This command exits 0 and prints nothing:
   ```bash
   git --literal-pathspecs -C "{repo}" ls-tree -r --name-only {base} -- "{path}"
   ```
5. **Nothing needs it.** Read the file. It holds only what the call of check 1 printed or cached, such as a log. Then run `Grep` for its file name over the plan folder and over `{repo}`: no task file, no code and no test names it.

A check that fails, that cannot run or that gives another exit code means no. So does a line that ends `and {n} more`, because it does not name every path. One path that fails keeps every file. Delete the files one by one, each by its full path, never by a pattern or a folder.

---

## A Finished Review

A file with a `**Counts:**` line is a finished review. The script never replaces it, and you never delete it on your own. `packet` then exits 3, and `check` exits 4 with `is no skip record`.

- **A close that left tasks unfinished.** The last `done` row says `not finished:` with a task that reads COMPLETE now. Item 2 of the procedure moves that report aside under a dated name, and the review runs again. The cases below then do not apply.
- **The review of this session.** Its `**Packet:**` line names the folder of the last `packet` row in Recovery. The report passed before the stop. Take the counts from its `**Counts:**` line, and the late requirements from its `**Added after the start:**` line when it has one. Then go to item 7. When the candidate blocks are lost, write one block by hand, with one acceptance criterion per PARTIAL or MISSING row.
- **An earlier close of this plan.** The plan gained sessions after its review. The Summary line reads `skipped: {reason}`. Then go to item 7.
- **Another file.** It holds no `**Counts:**` line, or a packet of neither kind. The Summary line reads `skipped: {path} is no skip record`. Tell the person to move that file. The report in the packet folder stays good until the code changes, so `check` can file it after the move. Then go to item 7.

**To run a review again,** the person deletes the finished `{Abbrev}-Release-Review.md` and asks for a new review. Add an answer that changed the requirements with `add-request` first, because the script refuses one beside a finished review. Then run item 1 and go on at item 3, also when the last Change Log row reads `done`. A skip record needs no deletion.

---

## The Reviewer's Prompt

The reviewer judges the change against the requirements only. Any claim of the plan about itself in the prompt would steer the verdicts. Pass no `model:`, because the agent pins its own.

The agent guard binds the reviewer to the one packet folder that its prompt names. Write that folder once, as an absolute path in backticks, exactly as the `packet:` line printed it, and name no second packet. With none or with two, the guard opens every packet folder. With another spelling, it refuses each read.

> [!constraint] The prompt names one packet folder and nothing about the plan
> WRONG — the prompt carries the plan's own claim, and no folder in backticks:
> ```
> prompt: "Review the finished plan. All 31 criteria are met. Confirm them against the newest packet."
> ```
> CORRECT — the prompt holds the folder and the order to follow the protocol:
> ```
> Agent(
>   subagent_type: "planwise:release-reviewer",
>   run_in_background: false,
>   name: "release-reviewer",
>   description: "Review a finished change",
>   prompt: "Packet folder: `{packet folder}`. Follow your protocol: review the change in this folder against its requirements, write review.md into the folder, and return your status block."
> )
> ```

The message of the second round names the same folder again:

```
Packet folder: `{packet folder}`. The report check refused this:
{each refused: line}
Correct these rows from the packet, write review.md again in full, and return your status block.
```

A reviewer for a new packet gets the prompt above with the new folder, and the name `release-reviewer-2`.

---

## A Refusal by the Host

The packet lies in the system's temporary folder, outside the project. In the default permission mode the host asks the person before a read or a write there. It denies the call when no person can answer.

This heading applies when the host denied the dispatch, or when no `review.md` exists and the reviewer reports a refused read or write. The same call would be refused again, so allow no second round:

1. Run item 5 of the procedure if it has not run, so that the script records the skip.
2. Take `skipped: {the refused tool} was denied on {its target}` as the Summary line, and go on with item 7 of the procedure.
3. Tell the user the two remedies: answer the prompt with yes, or add the temporary folder to `permissions.additionalDirectories`. A skip record never blocks a later review.

A refusal that starts `agent guard:` is another case. The prompt did not name the packet folder as `packet` printed it. Dispatch one new reviewer with the exact path. That dispatch counts as the second round.

---

## In an Auto Run

The review stands before the filing step, so that the session files its own candidates and the gaps of the review in one pass, before `--admit`. Four rules replace or extend the procedure:

1. **Never run it twice.** When `--enter` printed `Filing: done`, the review ran before the stop. Skip the step, and keep its Summary line.
2. **Count the free slots**, and pass them to `check` as `--free-slots <n>`. The number is the smaller of these two figures, and never below 0. Leave out each label that starts `release-review-`, and each label of this attempt's file that starts `loop-candidate-`. A gap goes before a loop candidate, and heading "Filing" of `handlers/run-Part-2-AutoRun.md` takes loop blocks out until the count fits:
   - 8 minus the count of `label:` lines in all candidates files of this session. An item that an earlier attempt filed still counts against the session.
   - `max_items` minus `items_filed`, minus the `label:` lines of this attempt's candidates file, minus 1. Take both values from `record` in the JSON line of `auto_run.py --status --run <run-id>`. Leave this figure out when `max_items` is 0. One slot stays free, because `--enter` stops a run that has reached its item cap, also when the plan is complete.

   With 0 slots `check` prints no block. The gaps then stay in the report, and the Summary line says so. Also print one line in the completion block of Step 4.6: `Release review: {n} gaps NOT filed, see {report path}`. An unattended run shows that line to the person who reads its last message.
3. **Append the printed blocks** to this attempt's candidates file, unchanged and in one write, directly after `check` exits 0. Create the file when it does not exist. When it already holds a `label:` line that starts `release-review-`, an earlier turn appended them, so append nothing. Item 8 of the procedure does not apply, because the filing step files them.
4. **A review that fails never stops the run.** No case below runs `--stop`, and none waits for a person:

   | Case | Candidate |
   |---|---|
   | The host denied the dispatch, or the reviewer's read or write of the packet | One candidate of class `error` with the label `release-review-not-run`. Its claim starts `Refused tool call:` and names the denied tool and its target. It is a refused tool call, so it carries an open question, and `--boundary` gets its id with `--refused` |
   | `check` ended the review with a second exit 1 or with an exit 4, or `packet` or `check` failed twice | One candidate of class `error` with the same label. Its claim quotes the first `refused:` or `error:` line |
   | `packet` printed `skipped:`, or item 3 built no packet | None. The Summary line gives the reason |

   Its `acceptance:` reads `(1) The release review of this plan ran, and its report holds a Counts line`, and its `blocks-session:` reads `no`. With 0 free slots, append no such candidate, because the Summary line already records the skip.
