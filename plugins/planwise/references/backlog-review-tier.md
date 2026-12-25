---
description: The backlog review tier: how Phase 5 VERIFY computes the /code-review tier of a Route A or Route B diff with review_tier.py, runs the review in the main session, and settles each finding with review_findings.py in interactive and loop mode
consult-when: Running Phase 5 VERIFY of /planwise backlog on a Route A or Route B change, or wiring a new caller that runs /code-review on a diff
---

# Backlog Review Tier

**Purpose:** Phase 5 VERIFY reviews the code of a fix before the item closes. This reference owns the procedure. It never restates the tier thresholds or the finding cap, because the scripts hold them.
**Loaded by:** `handlers/backlog.md` Phase 5, after Route A step 3 and before Route B step 3.

---

## 1. Procedure

> [!constraint] Run the review in the main session only
> `/code-review` starts its own reviewer agents, and a subagent cannot start agents. A fix-agent therefore never runs the review. The main session runs it after the fix-agent or the task list returns.

1. Compute the tier from the route's changed paths:

   ```bash
   python -B {plugin_root}/scripts/review_tier.py --config {config_path} --repo . {changed paths} --judged deleted-symbol --judged return-shape
   ```

   Pass `--judged deleted-symbol` only when the session judges that the diff deletes or renames a public symbol. Pass `--judged return-shape` only when it judges that the diff changes a return shape. Pass neither flag otherwise. The script prints four lines. The first is `tier: none|low|medium|high`.

2. Read the tier.
   - Tier `none` means the diff holds no code file. Run the existing gates only. Skip the review.
   - Any other tier means run `/code-review {tier}` in the main session. Then settle its findings by section 2.

3. The thresholds live in the script. Read them with `review_tier.py --help`. Never copy them into a handler or a reference.

4. Which files count as code comes from built-in suffixes and from the `review_tier.code_globs` list in `config.yaml`. Add a glob there to make a project's own file kind count.

> [!constraint] Never pass `max` or `ultra` to `/code-review`
> Those levels are the costliest reviews. They need an explicit request from the user. The script never prints them, and no handler or agent path passes them.

---

## 2. Settling findings

A computed rule decides what happens to each finding. No step asks which findings to fix.

1. Confirm each finding. Re-read the lines it cites. A finding that those lines do not support is `refuted`.
2. Decide whether each other finding is clear. A finding is clear when the session can name each file and the one edit there that fixes it. Any other finding is `unclear`.
3. Write the findings file to a scratch path outside the backlog folder. Use one line for each step, so a finding with two steps repeats its number:

   ```text
   1. {path} -- {edit}
   2. {path} -- {edit}
   2. {path} -- {edit}
   3. unclear -- {why}
   4. refuted -- {reason}
   ```

   A `{path}` names one file. It holds a folder separator or ends in an extension. Write a root file with no extension as `./{name}`. Put backticks around a path that holds a space, a comma or a semicolon. Write one line for each file, never a glob or a folder.

4. Settle the file:

   ```bash
   python -B {plugin_root}/scripts/review_findings.py --config {config_path} {findings file}
   ```

   Loop mode adds `--round {n}`, the round number counted from 1.

   Exit 2 means the step did not run. Fix what the error names and run it again. Never settle the findings by hand.

5. Act on each list the script prints:

| Line | Action |
|------|--------|
| `fix:` | The fix-agent (Route A) or the main session (Route B) applies the edits, and the gates run again |
| `file:` | Not fixed here. Section 3 or section 4 says who files them |
| `design:` | Not fixed here. They need a design before they are filed |
| `refuted:` | Report each one with its reason, and change nothing |

The cap on the `fix` steps is `ROUTE_B_MAX_STEPS` in `scripts/score_backlog.py`, the step cap of a session-sized fix. Never copy its value into a handler or a reference.

### Filing a finding

A `file` or `design` finding is filed by the filing path of [`references/backlog-creation-process.md`](backlog-creation-process.md), heading "Filing path". Write one candidate block for each finding, and name the reviewed item as its source. The preflight retires a finding that an open item already covers, as `DUPLICATE`.

A `design` finding is designed in one of two ways:

- The main session may design it in plan mode. Do this only when the session's plan dialogs are answered for it, so no dialog waits for a person. Wait for the preflight to return `HOLDS` for the finding. After plan mode, write `{handover_dir}/{label}-design.md` for that candidate. The file holds the block of [`agents/backlog-planner.md`](../agents/backlog-planner.md), heading "4. WRITE", and it replaces the planner dispatch for that finding. Then pin the file, because the author files nothing from a design with no pin. Do not change the file after the pin:
  ```bash
  python {plugin_root}/scripts/snapshot_hashes.py take --label planner-return --out "{handover_dir}/{label}-design.pin.json" "{handover_dir}/{label}-design.md"
  ```
- Otherwise a `backlog-planner` dispatch designs it.

---

## 3. Interactive mode

No question asks which findings to fix. Fix the `fix` findings and run the gates again. Each `file` and `design` finding becomes a Phase 7 follow-up candidate, and Phase 7 asks its own "Create backlog item from this candidate?" question for it. Print the result of every finding before the Approve or Revert question.

Phase 7 files nothing under Auto Mode. Name each `file` and `design` finding it did not file, with its path and edit, in the closing summary.

## 4. Loop mode

A loop session asks nothing. The rule is in `handlers/backlog-Part-2-LoopMode.md` § No questions after setup.

A loop item gets a bounded number of review rounds. Round 1 is the first `/code-review` run. `review_tier.max_reviews` in `config.yaml` sets the most rounds.

1. Settle the round's findings by section 2, with `--round {n}`.
2. Fix the `fix:` findings and re-run the item's verification. A failing verification is a documented skip whose evidence names the finding and the failing command. A failing `build_commands.verify` command follows its own row of `handlers/backlog-Part-2-LoopMode.md` § No questions after setup.
3. Run the next round, with its tier computed again by section 1 step 1, only when the line reads `review_again: yes`.

When `review_again` reads `no` and `fix:` names a finding, `max_reviews` ended the review. Still fix and verify those findings. The iteration summary names them as not reviewed again.

Each `file` and `design` finding is a Phase 7 follow-up candidate. The "Phase 7 follow-up candidates" row of `handlers/backlog-Part-2-LoopMode.md` § No questions after setup handles it. A finding that repeats one from an earlier round is the same candidate, so print and record it once.

---

## 5. Output of the scripts

Each script prints one line for each key.

### The tier script

`review_tier.py` prints these four lines:

| Line | Meaning |
|------|---------|
| `tier:` | `none`, `low`, `medium` or `high` |
| `code_files:` | the count of code files in the diff |
| `code_lines:` | the changed code lines, added plus deleted |
| `escalators:` | the escalators that fired, or `none` |

Exit 0 means the tier printed. Exit 2 means a usage error, a git error or an unreadable config. Treat exit 2 as an unrun gate and report it. Never read it as tier `none`.

### The finding script

`review_findings.py` prints these nine lines, then one JSON line with the same keys:

| Line | Meaning |
|------|---------|
| `cap:` | the most step lines that one review round fixes |
| `findings:` | the count of finding numbers in the file |
| `clear_steps:` | the step lines of the findings that are neither unclear nor refuted |
| `fix:` | the findings to fix now, or `none` |
| `file:` | the findings to file, or `none` |
| `design:` | the findings that need a design, or `none` |
| `refuted:` | the findings the cited lines do not support, or `none` |
| `max_reviews:` | the most review rounds of a loop item, 3 when the key is absent or invalid |
| `review_again:` | `yes` when `--round` is below `max_reviews` and `fix:` names a finding, else `no` |

Exit 0 means the findings are settled. Exit 2 means one of these:

- a missing or unreadable findings file
- an unreadable `--config` file
- a `--round` that is not a whole number of 1 or more
- a line in none of the three forms, or a `{path}` that does not name one file
- a `refuted` number with another line
