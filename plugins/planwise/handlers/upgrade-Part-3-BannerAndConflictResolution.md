# Handler: /planwise upgrade — Part 3: Banner Rendering and Conflict Resolution

**Part 3 of [upgrade.md](upgrade.md).** Part 1 carries the Config Gate and Steps 1-2.4 of the Workflow, and is the file `/planwise upgrade` dispatches to; this part carries Step 3 (Render the banner) through Step 4.7 (Thrifty-sonic env var offer) — the banner the upgrade script emits, and every conflict-resolution and post-upgrade offer step that follows it. [`upgrade-Part-2-RecoveryAndReference.md`](upgrade-Part-2-RecoveryAndReference.md) (Part 2) carries the scenario table this file's Step 4 dispositions point back to, and the recovery procedures for a run — or the Config Gate — that cannot complete. Split at this section boundary so each part stays within one Read-tool page.

## Table of Contents

- [Step 3 — Render the banner](#step-3--render-the-banner)
- [Step 4 — Resolve conflicts](#step-4--resolve-conflicts)
- [Step 4.1 — Assisted relocation](#step-41--assisted-relocation)
- [Step 4.2 — Opt-in upstream GitHub issue](#step-42--opt-in-upstream-github-issue)
- [Step 4.3 — Interactive per-class cleanup offer](#step-43--interactive-per-class-cleanup-offer)
- [Step 4.4 — Settings-grant normalization offer](#step-44--settings-grant-normalization-offer)
- [Step 4.5 — GitHub CLI availability offer](#step-45--github-cli-availability-offer)
- [Step 4.6 — Task-tools env var offer](#step-46--task-tools-env-var-offer)
- [Step 4.7 — Thrifty-sonic env var offer](#step-47--thrifty-sonic-env-var-offer)

---

### Step 3 — Render the banner

The script emits a structured report. Pass it through verbatim. Its shape:

```
Plugin upgrade: {from} -> {to}
Upgrade pair: {from}-to-{to} (resolved once for this run — matches --upgrade-pair; verdict cache {present|absent}: {planwise_root}/upgrade-conflicts/{from}-to-{to}/verdicts.json)
Comparator verdicts: {returned}/{diverged} (late: {n} resumed, {m} recorded after the writer ran; failed: {k} — inline primitive used)

Config keys added:    {N}  ({list, or "(none)"})

Feedback drafting: ON — Claude may now save local feedback drafts under {planwise_root}/{feedback_dir}/
  posting follows feedback.enabled: an interactive run asks first, and Auto Mode, backlog loop and harvest runs post once a privacy check passes
  feedback.drafts: {value} ({answered|default, no answer given}); feedback.enabled: {true (set this run)|unchanged}
  turn it off: set feedback.drafts: off in {planwise_root}/config.yaml, or run
    python "{plugin_root}/scripts/feedback_drafts.py" disable-drafts --config "{planwise_root}/config.yaml"
  — or, when the value is off:
Feedback drafting: OFF — Claude will not save local feedback drafts under {planwise_root}/{feedback_dir}/
  posting follows feedback.enabled: an interactive run asks first, and Auto Mode, backlog loop and harvest runs post once a privacy check passes
  feedback.drafts: off ({answered|default, no answer given}); feedback.enabled: {true (set this run)|unchanged}
  turn it on: set feedback.drafts: notify (or quiet) in {planwise_root}/config.yaml
(one of the two entries, neither when the old config had feedback.drafts;
in a linked worktree, line 1 ends ` in the main checkout ({folder})`)

Lessons scaffolding backfilled:           ({omitted entirely when every artifact already exists})
  + {planwise_root}/{lessons_dir}/00-Index-LessonsLearned.md
  + {planwise_root}/{lessons_dir}/00-Changelog-LessonsLearned.md
  + {planwise_root}/{lessons_dir}/00-PromotionLog-LessonsLearned.md
  + {planwise_root}/{lessons_dir}/00-Categorization-By-Domain.md
  …

Backlog index migration:                                   (silent — nothing prints — when the index is already generated and within budget)
  migrated: {index} -> generated hub + {N} shard(s)
    changelog:              {path} + {N-1} part(s) ({N} entries, {N} bytes; each file ≤ {budget} tokens; every footer byte accounted for)
    frontmatter backfilled: {N} item file(s) ({M} had a partial block)
    blocks: edges written:  {N}
    blocks: edges dropped by answer: {N} ({a->b}, …)   (omitted when N == 0; an interrupted run's journaled drop prints as `dropped by an interrupted run's answer: {N} (…)`)
    answers not applied:    {each answer with its reason}   (omitted when every answer applied)
    dependency notes moved: {N} bullet(s) into {N} item file(s)
    feature-cell prose moved: {N} unit(s)
    parked ambiguous units:  {N} ({B} bytes) — see {ledger}   (omitted when N == 0)
    reconciled cells:       {N} ({index-wins|frontmatter-wins}) — {id}.{key}: {frontmatter} -> {index}; …
    ledger:                 {path}
    backups:                {planwise_root}/upgrade-backups/{from}-to-{to}/backlog/ ({N} file(s), listed in DISPOSITIONS.md)
    git tree was dirty:     {yes|no|unknown} (informational — the backup above is the restore point)
    generator --check:      {clean|clean apart from item findings}
    fix by hand: {finding}                                  (one line per finding inside an item file; no line when there is none)
  — or, on a hand-authored index the script refuses to touch:
Backlog index migration: REFUSED (index and item files left untouched)
  reason: {the migrator's own refusal text, verbatim}
  fix:    {the migrator's fix, verbatim}
  — or, on an index the script cannot classify as either hand-authored or generated:
Backlog index migration: {index} is not a hand-authored or generated index — left untouched
  detail: {each line of the classifier's reason, one `detail:` line per line}
  — or, on an already-generated index whose changelog grew past the per-file budget:
Backlog changelog: re-split into {N} part(s), each ≤ {budget} tokens; backups: {planwise_root}/upgrade-backups/{from}-to-{to}/backlog/

Lessons index migration:                                   (silent — nothing prints — when the index is already generated)
  migrated: {index} -> generated hub + {N} shard(s)
    changelog:               {path} + {N-1} part(s) ({N} entries)
    promotion log:           {N} row(s) into {N} file(s)
    frontmatter backfilled:  {N} lesson file(s)
    titles quoted:           {N} lesson file(s)
    reconciled status cells: {N} ({index-wins|frontmatter-wins})
    index notes appended:    {N} unit(s) into {N} lesson file(s), {N} already present
    prose sections:          {N} dropped (seed text), {N} relocated
    companion:               regenerated (; hand prose in {path} when a hand-written companion was renamed)
    ledger:                  {path}
    backups:                 {planwise_root}/upgrade-backups/{from}-to-{to}/lessons/ ({N} file(s), listed in DISPOSITIONS.md)
    git tree was dirty:      {yes|no|unknown} (informational — the backup above is the restore point)
    generator --check:       {clean|clean apart from location anomalies|not clean}
    move by hand:            {lesson file} (status={status}) -> {into Archive/|to the top level}   (one line per location anomaly; the generator never moves a file)
  — or, on an already-generated index whose changelog grew past the per-file budget (state `changelog_split`):
Lessons changelog: re-split into {N} part(s) (main file under {READ_TOKEN_WARN} tokens, each archive part under {READ_PAGE_CAP_TOKENS}; a file holding one larger entry keeps it whole); backups: {planwise_root}/upgrade-backups/{from}-to-{to}/lessons
  — or, when the changelog's entry numbers also do not strictly descend from the newest entry to the oldest (state `changelog_split`):
Lessons changelog: renumbered {N} entries by position (the oldest is Entry 1) and re-split into {N} part(s) (main file under {READ_TOKEN_WARN} tokens, each archive part under {READ_PAGE_CAP_TOKENS}; a file holding one larger entry keeps it whole); backups: {planwise_root}/upgrade-backups/{from}-to-{to}/lessons
  — or, when those numbers are the only defect and every file is within budget (state `changelog_split`):
Lessons changelog: renumbered {N} entries by position (the oldest is Entry 1) across {N} file(s); backups: {planwise_root}/upgrade-backups/{from}-to-{to}/lessons
  — or, on a hand-authored index the script refuses to touch:
Lessons index migration: REFUSED (index and lesson files left untouched)
  reason: {the migrator's own refusal text, verbatim}
  fix:    {the migrator's fix, verbatim}
  — or, on an index the script cannot classify as either hand-authored or generated:
Lessons index migration: {index} is not a hand-authored or generated index -- left untouched
  detail: {each line of the classifier's reason, one `detail:` line per line}
  — or, on a backup failure before any write:
Lessons index migration: BACKUP FAILED -- no write was attempted
  {detail}
  fix:    {the exact edit the refusal names}
  — or, on a write failure that rolled every touched file back:
Lessons index migration: WRITE FAILED
  {detail}
  backups: {path} ({note on kept vs. numbered-sibling backups})
  fix:    {the exact edit the refusal names}
  — or, on an unexpected exception the routine caught rather than raised:
Lessons index migration: ERROR (nothing else in this run depends on it)
  {detail}

Plans index migration:                                     (silent — nothing prints — when the index is already generated or absent)
  migrated: {index} -> generated from the Master Plans ({N} row(s))
    index notes appended:    {N} item(s) into {N} Master Plan(s), {N} already present
    unattributed notes:      {N} (kept verbatim in the ledger)
    uncarried index lines:   {N} (listed verbatim in the ledger)
    status changes:          {N} (the Master Plan's Status line won)
    rows:                    PRE {N}, mapped {N}, POST {N}, added {N}
    unresolved rows:         {N} (listed in the ledger; the generator dropped them)
    ledger:                  {plans_dir}/00-Plans-Migration-Ledger.md
    backups:                 {planwise_root}/upgrade-backups/{from}-to-{to}/plans/ ({N} file(s) this run, listed in DISPOSITIONS.md)
    git tree was dirty:      {yes|no|unknown} (informational -- the backup above is the restore point)
    generator --check:       {clean|clean apart from tree anomalies|not clean}
  — or, on a hand-authored index the script refuses to touch:
Plans index migration: REFUSED (index and Master Plans left untouched)
  reason: {the migrator's own refusal text, verbatim}
  fix:    {the migrator's fix, verbatim}
  — or, on an index the script cannot classify as either hand-authored or generated:
Plans index migration: {index} is not a hand-authored or generated index -- left untouched
  detail: {each line of the classifier's reason, one `detail:` line per line}
  — or, on a backup failure before any write:
Plans index migration: BACKUP FAILED -- no write was attempted
  {detail}
  fix:    {the exact edit the refusal names}
  — or, on a write failure that rolled every touched file back:
Plans index migration: WRITE FAILED
  {detail}
  backups: {path} ({note on kept vs. numbered-sibling backups})
  fix:    {the exact edit the refusal names}
  — or, on an unexpected exception the routine caught rather than raised:
Plans index migration: ERROR (nothing else in this run depends on it)
  {detail}
  — or, on a generated index whose --check reports anomalies:
Plans index: generated; --check reports {N} anomaly(ies)
  unknown-status: {Path}{Master Plan file}
    Status line: {the raw Status line}
    reduced to:  {token}  (not in plan_statuses)
    map line:    {Path}: {STATUS}
  fix: python "{plugin_root}/scripts/flip_plan_status.py" --config "{planwise_root}/config.yaml" {map file}   (one line "{Path}: {STATUS}" per Master Plan)
  — or, on an anomaly the writer would refuse (a multi-word value, a Path two Master Plans claim, a linked folder), no map line and no `fix:` line:
  unknown-status: {Path}{Master Plan file}
    Status line: {the raw Status line}
    reduced to:  {token}  (not in plan_statuses)
    hand-fix:    {why the writer refuses}; edit the **Status:** line by hand to one plan status
  — or, on a Master Plan with no Status line:
  missing-status: {Path}{Master Plan file}
    Status line: none (the Master Plan has no **Status:** line)
    hand-fix:    add a **Status:** line to that Master Plan (flip_plan_status.py refuses a plan with none)

Lessons index: generated; --check reports {N} finding(s)   (a finding the heal could not fix; the line before it reads `healed {N} drift finding(s) (backups: {path})` when a heal ran)
  [{kind}] {lesson id}: {detail}

Refreshed: {N}
  ({M} were stale subsets or earlier shipped bodies, auto-adopted shipped)   ({sub-line omitted when M == 0; pre-change copies live under {planwise_root}/upgrade-backups/<from>-to-<to>/})
  + {file}
  …
Unchanged: {N} (installed body already matches shipped)
Untracked preserved: {N}
  = {file}
  …

Customizations transferred before adoption: {N}   ({section omitted when 0; each entry is also counted under Refreshed above})
  ~ {file}
      moved to: {transfer path under {planwise_root}/upgrade-transfers/<from>-to-<to>/}
  …
  Review each transferred file and re-home it (project-local rule, re-scope, or upstream the change).

Conflicts (preserved in place — action required): {N}   (conservative handoff mode, a transfer/backup/adoption write failed, or the file could not be analyzed — never adopted without evidence, a verified transfer, and a pre-image backup)
  ! {file}
      reason:      installed body diverged and was not auto-adopted (conservative handoff mode, a transfer/backup/adoption write failed, or the file could not be analyzed)
      sidecar:     {sidecar path}
      remediation: diff the sidecar against the installed file, merge manually, then delete the .new
  See {planwise_root}/upgrade-conflicts/<from>-to-<to>/INDEX.md for the full conflict list.

De-scoped rules removed: {N} (now handler-loaded; untouched, a high-confidence stale subset, an earlier shipped body, or — under `customization_handoff: report+relocate`, and only when `paths:` also matches the resolved default or the preserve opt-out is disabled — a genuine customization already transferred to `upgrade-transfers/` first; pre-change copy under upgrade-backups/)
  - {file}
  …
De-scoped rules preserved (action required): {N} (headless-inconclusive, paths: customised with the preserve opt-out enabled, the file could not be analyzed, or — under conservative handoff modes, or a failed transfer/backup — a genuine customization not yet moved)
  ! {file}
      reason: reorg-inconclusive, paths: customised with the preserve opt-out enabled, could not be analyzed (structural comparison unavailable — no evidence to act on), customised but `customization_handoff` is `report`/`report+issue` (or absent), or a transfer/backup write failed
      action: re-home as a project-local rule, OR re-scope paths: to the code dirs it governs, OR upstream the change

Recovery artifacts:
  {path} ({N} file(s)) — {class}: {class description}
  …   ("  None found." when no surface has any content — report-what-exists, never assumes all four surfaces exist)
  Nothing above is loaded as a rule or needed for planwise to run — keeping or deleting is housekeeping only.   (printed only when at least one surface exists)

Orphaned agent mirrors: {N}   (printed only when the sweep found at least one mirror, counting any it moved this run; also printed on the "Already up to date" exit)
  REMOVABLE  {path}  — {reason}
  PRESERVE   {path}  — {reason}
  TRANSFERRED  {path}  — moved to {transfer_path}   (printed only under `customization_handoff: report+relocate`)
  remove the REMOVABLE set with: /planwise doctor --prune-stale   (printed only when at least one row is REMOVABLE)

Over-scope advisory: {N} rule(s) still scoped to plan/backlog paths (~{X}K injected per task-runner)
  run `/planwise doctor` for the full report

Plugin version pinned: {to}
Plugin root repointed: {live_plugin_root}

Upgrade complete.
```

The `Comparator verdicts:` line is rendered by the handler from the Step 2.2 counts and the Step 2.3 late-verdict count, because the script cannot see the fan-out. Count each file named in a writer output line (stdout or stderr) containing `ignoring cached verdict` or `falling back to the inline primitive` as failed, not returned, because the writer discarded its verdict. Append the word `degraded` to it when `returned < diverged`. Omit the line when Step 2.2 did not run.

> [!practice] The index migration blocks are a pass-through, never a handler procedure
> Pass the `Backlog index migration:` (or `Backlog changelog:`), `Lessons index migration:` (or `Lessons changelog:`) and `Plans index migration:` blocks through verbatim, exactly as the script's own banner prints them — the handler names no repair step of its own. Step 2.3b asked the answerable questions before the writer ran, so a refusal that still prints is one only a hand edit settles (a non-UTF-8 file, an id on two files). On `refused`, report the `fix:` line as printed, and name the refusal as action required in the chat summary.
>
> The `({index-wins|frontmatter-wins})` token on a `reconciled` line is the reconcile mode. The default is `index-wins`. `--backlog-reconcile` and `--lessons-reconcile` are CLI-only overrides of `init_project.py --upgrade`, and this handler never passes them.

> [!practice] Recovery-artifact disposition classes
> `action-required` — unresolved conflict sidecars. `review-then-discard` — transferred customizations awaiting re-homing. `safe-to-discard` — pre-change backups, once you are satisfied with the upgrade. `inert` — a consumed verdict cache. Step 4.3 offers per-class cleanup for `safe-to-discard` and `inert` only; `action-required` and `review-then-discard` are reported here but resolved through Step 4 / Step 4.1 / Step 4.2. A `review-then-discard` file from an earlier version pair is resolved through Step 4.1 case C.

> [!practice] Interactive elaboration — home hints (when `verdicts.json` exists)
> Raw stdout has no `home_hints` access (handler-side cache only). When `verdicts.json` exists, append to the
> **chat summary** one line per "transferred"/"preserved" file that has a hint: `! {file} ({K} unique block(s)
> — suggested home: {localize|upstream|either})`, then point at Step 4.1 (already transferred → promote to an
> active rule; still preserved → retry the relocation by hand) or Step 4.2 (upstream). For EVERY `verdicts.json` entry whose `relocated_blocks` is non-empty, whatever its disposition, add one line: `{file}: {disposition}; {block} now in {sibling}`. Skip that line for a file the writer rejected (see the `Comparator verdicts:` rule above). List by name each file the primitive dispositioned because its comparator was late or failed, or because the writer rejected its verdict, and point at `late-verdicts.md` for a verdict recorded after the writer ran. No `verdicts.json`
> (headless, or fan-out declined) → no hints to append; the writer still auto-transferred regardless.

Then summarise in the chat with this template:

```
Plugin upgrade: {from} -> {to}

Config keys added:       {N}        ({list, or "(none)"})
Lessons backfilled:      {N}        (categorization file / index seed — gates lessons curate; "(none)" when both present)
Backlog index:           {migrated | changelog re-split | refused | unrecognized | backup failed | write failed | error | already generated}   ({fix} surfaced from the banner above when refused, unrecognized, backup failed, or write failed)
Lessons index:           {migrated | changelog re-split | refused | unrecognized | backup failed | write failed | error | already generated}   ({fix} surfaced from the banner above when refused, unrecognized, backup failed, or write failed)
Plans index:             {migrated | refused | unrecognized | backup failed | write failed | error | already generated}   ({fix} surfaced from the banner above when refused, unrecognized, backup failed, or write failed)
Artifacts refreshed:     {N}
Artifacts unchanged:     {N}        (installed body already matched shipped)
Untracked preserved:     {N}        ({list of files outside the manifest allowlist})
Customizations transferred: {N}     (moved to {planwise_root}/upgrade-transfers/ before shipped was adopted — see Step 4.1)
Agent mirrors transferred: {N}      (orphaned .claude/agents/ mirrors moved to {planwise_root}/upgrade-transfers/ under `report+relocate` — see Step 4.1 case A; "(none)" when no TRANSFERRED row printed)
Conflicts:               {N}        (preserved in place — conservative handoff mode, transfer/backup/adoption failed, or not analyzed; see Step 4 if > 0)
De-scoped removed:       {N}        (now handler-loaded; untouched, or customised and transferred first under `report+relocate`)
De-scoped preserved:     {N}        (conservative handoff mode, reorg-inconclusive, or a failed transfer/backup — action required, re-home not delete)
Over-scope advisory:     {N}        (rules still plan/backlog-scoped — run `/planwise doctor`)

Plugin version pinned:   {to}
Plugin root repointed:   {live_plugin_root}
Recovery artifacts:      {N} dir(s) across {M} version pair(s) — run /planwise doctor for disposition

Upgrade complete.
```

If customizations-transferred > 0, list each transferred file and its target path, and point the user at Step 4.1 to promote it into an active rule or Step 4.2 to propose upstreaming it — the file is already safe (moved before the shipped body was adopted); this is a "when convenient" follow-up, not a blocker. Run Step 4.1 case C in every upgrade that reaches this summary, since the `Recovery artifacts:` line counts an earlier pair's transfer files and case A never lists them. If conflicts > 0, append the conflict list verbatim from the script's stdout and direct the user to Step 4 (or Step 4.1 if they want to complete a relocation the automated transfer couldn't). If de-scoped-preserved > 0, surface the re-home notice for each (the action choices: project-local rule / re-scope `paths:` / upstream). If the over-scope advisory is > 0, point the user at `/planwise doctor`.

If the banner holds an `Orphaned agent mirrors:` block with at least one `REMOVABLE` row, first run the read-only `/planwise doctor` report. Collect every `REMOVABLE` row it shows, the stale de-scoped rules as well as the orphaned agent mirrors, because `/planwise doctor --prune-stale` deletes the whole `REMOVABLE` set in one pass. Then call `AskUserQuestion` <!-- AUTO-MODE: convenience --> once: "Remove these {N} stale item(s) with `/planwise doctor --prune-stale`?" List every `REMOVABLE` path with its kind, and never list a `PRESERVE` row as removable. On a yes, run the command in Stage 8b (`--prune-stale`) of [`doctor.md`](doctor.md), with the same `{planwise_root}`. Report each `PRESERVE` row with its reason and leave it in place. A `PRESERVE` row means the writer did not move it: `customization_handoff` is `report` or `report+issue` (or absent), or a transfer, backup or removal failed. Name the re-home action for each one. The user can set `upgrade.customization_handoff: report+relocate` and re-run `/planwise upgrade` to move it to `upgrade-transfers/`, or re-home it by hand as a project-named agent file under `.claude/agents/`. For each `TRANSFERRED` row, count it under `Agent mirrors transferred:`, list its path and its `moved to` target, and point at Step 4.1 case A. In Auto Mode, follow the "Stale mirror prune question" row of `references/auto-mode-policy.md` § Inference Defaults, and log the inference.

#### Style rule announcement and reconcile lines

The script prints two kinds of style-rule output. Pass both through verbatim.

**Announcement.** The script prints six lines once, in the run that adds the `style:` block to `config.yaml`. They print after the over-scope advisory and before `Plugin version pinned`. A run that finds the block already present prints none.

```
Style rules: planwise now installs two global rules, on by default.
  plain-language.md      about {N1} tokens per session
  plain-presentation.md  about {N2} tokens per session
Together they add about {N1+N2} tokens to every session, subagents included.
To turn one off, set it to off under `style:` in {planwise_root}/config.yaml, then run /planwise upgrade.
Keys: style.plain_language, style.plain_presentation
```

The token figures come from the shipped file sizes, and a missing file prints `unknown`. The notice states the default only. The reconcile lines state what happened in this project.

**Reconcile and sync lines.** Each reads `Style rule {filename}: {disposition} — {detail}`. They print on every upgrade run where a switch and a copy disagree, including a run that reports "Already up to date". On that exit they print before the "Already up to date" line. The cross-scope sync lines print on both exits too.

Nine dispositions print, as the table lists. `unchanged` prints nothing. `skipped` prints nothing, with one exception: it prints when its detail names same-name copies that still load although the switch is off.

| Disposition | Meaning |
|---|---|
| `installed` | The switch is on and no copy existed. The script wrote the shipped file. |
| `customized` | The switch is on and the managed copy holds edits. The reconcile writes nothing. |
| `duplicate` | The switch is on, but a same-name copy exists elsewhere. The detail names its path. |
| `removed` | The switch is off and the copy matched the shipped file. The script deleted it after a backup. |
| `preserved` | The switch is off and the copy holds edits, or its backup failed. The script kept it. |
| `synced` | The script overwrote one scope's copy to match the other, after a backup. |
| `conflict` | Both managed copies hold different edits. Nothing was overwritten. |
| `symlink` | The copy is a symlink. The script never writes or deletes through a symlink, and the detail names its path. |
| `failed` | One file raised an error. The detail names it, and the other rules still run. |

A rule whose managed copy exists in both scopes is written only by the cross-scope sync, never by the version-change refresh. The sync covers two paths only: `~/.claude/rules/planwise/{filename}` and `<project>/.claude/rules/planwise/{filename}`. It never reads or writes a same-name copy anywhere else, and the row detail names such a copy. The sync keeps the edited copy, and otherwise the shipped file. It ignores line endings and a leading BOM when it compares copies. It never writes `config.yaml`. It reports conflicting edits and never overwrites them.

Each backup lands under `{planwise_root}/upgrade-backups/{from}-to-{to}/`. The script never overwrites an earlier backup. A second backup of a different version of the same file carries a numeric suffix such as `.1`. To find one, use Glob on that directory, then Read the file.

**Plans anomalies.** Handle a `Plans index: generated; --check reports {N} anomaly(ies)` block here. Each anomaly in it ends in a `map line:` or a `hand-fix:` line.

- An anomaly with a `hand-fix:` line (a `missing-status` anomaly, a multi-word value, or a Path the writer refuses): tell the user to fix the `**Status:**` line by hand, and ask nothing.
- An anomaly with a `map line:`: call `AskUserQuestion` <!-- AUTO-MODE: convenience --> once for that anomaly. Name the Master Plan, the raw token, and up to three valid `plan_statuses` values closest to it, plus "Keep as is". The user's own text answer may name any other valid status. In Auto Mode, follow the "Plan status anomaly question" row of `references/auto-mode-policy.md` § Inference Defaults, and log the inference.
- On a status choice for one or more anomalies, write one `{Path}: {STATUS}` line per choice to a temporary file outside the project. Use the `Path` from the `map line:`. Run the writer once on that file:

```bash
python "{plugin_root}/scripts/flip_plan_status.py" --config "{planwise_root}/config.yaml" "{map_file}"
```

The writer exits 1 and writes nothing for a Path it refuses: a multi-word value, a Path with conflicting duplicate lines, a link, or a file that changed since the writer read it. The writer still writes every other Path in the map when it refuses some. Report each refusal with its reason, and name it as action required in the chat summary. When the writer reports any change, regenerate the index even if it exited 1. It prints this command in that case:

```bash
python "{plugin_root}/scripts/generate_plans_index.py" --config "{planwise_root}/config.yaml" --write
```

**Lessons findings.** A `Lessons index: generated; --check reports {N} finding(s)` block has no writer. Pass its `[{kind}]` lines through verbatim and name them as action required in the chat summary.

---

### Step 4 — Resolve conflicts

> [!practice] Resolve, Don't Sidestep
> Prefer fully resolving a divergence through the documented flow (relocation, adoption, or upstream issue) over leaving a sidecar note for later — a deferred resolution must name the constraint that forced deferral. See [do-the-hard-things.md](../references/do-the-hard-things.md).

For each conflict in `{planwise_root}/upgrade-conflicts/<from>-to-<to>/` (files preserved in place: conservative handoff mode — `upgrade.customization_handoff` is `report`/`report+issue` — or a transfer/backup/adoption write failed, or the verdict was the degraded not-analyzed stand-in — see upgrade.md Step 2.4, item 8):

1. The user diffs `<destination>.md` against `<destination>.md.new`
2. If the changes are acceptable → overwrite the installed file with the sidecar content (or merge selectively) → delete the `.new` file
3. If the user wants to keep their local edits → run the Step 4.1 case B relocation (the customization was never moved for this file) instead of merging in place

The `upgrade-conflicts/` directory and its `INDEX.md` can be cleaned up once all sidecars are resolved. See Step 4.3 for the aggregated view of this and every other recovery-artifact surface — the consumed verdict cache in this same directory is offered for cleanup there (`inert`), but the sidecars and any `issue-drafts/` stay `action-required` and must be resolved above first.

---

### Step 4.1 — Assisted relocation

Under `upgrade.customization_handoff: report+relocate`, upgrade.md's Step 2.4 writer already performs an automated transfer for the customization-bearing majority: it writes the full installed body to `{planwise_root}/upgrade-transfers/{from}-to-{to}/{filename}` as a **dormant preservation document** (outside `.claude/rules/` — never loaded as a rule; see the file's own provenance header) before adopting the shipped body. Three cases land here. Cases A and B are interactive-only. Case C prints its verdicts in every run and takes its confirms only in an interactive session:

**A. File is listed under "Customizations transferred before adoption", or is a `TRANSFERRED` row of the `Orphaned agent mirrors:` block** — the transfer already succeeded; offer to promote the dormant transfer file into an active, `paths:`-scoped project rule:

1. `AskUserQuestion` (`<!-- AUTO-MODE: critical -->` — destructive/structural; never inferred): "Promote the transferred customization for `{filename}` into an active project rule at `.claude/rules/{project_name}/{filename}`?" If declined → leave it as the dormant preservation doc under `upgrade-transfers/` (already safely on disk; nothing else to do).
2. On confirm, `AskUserQuestion` for the code-path glob the new rule should scope to (`paths:`). **Default when the user skips:** write `paths: # TODO scope` plus an advisory comment (`# TODO: scope this rule to the code dirs it governs — do NOT use plan/backlog/lessons globs`).
3. **Copy, strip, scope.** Read the transfer file and extract ONLY the original transferred body: drop everything above it — the provenance frontmatter block (`source_filename:` … `classification:`), the `# Transferred customization: {filename}` heading, the "review and re-home" boilerplate paragraph, and the `---` separator line that precedes the body. What remains must be exactly the original installed file content (which may open with its own `---` frontmatter — that one STAYS; it is the rule's real frontmatter, not the wrapper's).
4. Apply `update_frontmatter(content, paths_value)` to the stripped body so the promoted file carries a real `paths:` line, and **Write** the result to `.claude/rules/{project_name}/{filename}`. The promoted file must be a clean, valid, `paths:`-scoped rule — no provenance keys, no wrapper heading, no doubled frontmatter fences. (If the transferred body is an **agent** file, its frontmatter is agent-shaped. A transferred orphaned agent mirror is one. Tell the user the re-home target is a project-named agent file under `.claude/agents/`, with its `name:` changed so it does not collide with the shipped agent, or keep it dormant under `upgrade-transfers/`. They may also adapt it into rule form. Do not blind-promote it.)
5. The transfer file itself stays in place as the preservation record; tell the user it can be deleted once they are satisfied with the promoted rule. Step 4.3 lists this surface (`review-then-discard`) alongside every other recovery-artifact class for visibility, but never offers it for deletion there — a genuine customization needs this human read before it is discarded, so the delete stays a manual step here. A transfer file that this step leaves in place is reviewed again by case C on every later upgrade.

**B. File is listed under "Conflicts (preserved in place — action required)"** — the customization was never moved; secure it FIRST, then resolve the conflict through the existing sidecar mechanism. The installed location is **kind-aware**: rules live at `.claude/rules/planwise/{filename}`, agents at `.claude/agents/{filename}` — never assume the rules path for an agent.

1. `AskUserQuestion` (`<!-- AUTO-MODE: critical -->`): "Relocate the customization in `{filename}` to a project-owned copy at `.claude/rules/{project_name}/{filename}`?" If declined → leave preserved-in-place (diff/merge the `.new` sidecar per Step 4 instead).
2. On confirm, `AskUserQuestion` for the `paths:` glob (same default as case A when skipped).
3. **Secure the customization:** Read the preserved installed body (from its kind-aware installed path) and Write it to `.claude/rules/{project_name}/{filename}` via `update_frontmatter(content, paths_value)`. Read the new copy back and confirm it contains the customization before touching anything else — this copy is the pre-image that makes the next step safe. (For an agent body, same caveat as case A step 4.)
4. **Adopt shipped via the sidecar** — the already-documented Step 4 resolution action, not a new write surface: move the `.new` sidecar content over the installed file at its kind-aware path (overwrite installed with sidecar, then delete the `.new`). Do this **only after** step 3's copy is verified — nothing is ever overwritten without a confirmed surviving copy (the relocated project-owned file; the writer's `upgrade-backups/` pre-image, when one was made, is a second recovery path). Never simply delete the installed file: the shipped body must land in the freed slot, or the install is left missing a managed artifact.

**C. A transfer file sits under an earlier version pair's folder** — a file under `{planwise_root}/upgrade-transfers/{pair}/` where `{pair}` is not this run's `{from}-to-{to}`. The banner lists only this run's transfers, so case A never reaches an earlier pair's file. Without this case, nothing ever tells the user that a later release now ships the content.

1. Run the read-only review. Pass this run's pair so case A keeps its own files:
   ```bash
   python "{plugin_root}/scripts/init_project.py" --project-root "{project_root}" --root "{planwise_root}" --review-transfers --upgrade-pair "{from}-to-{to}"
   ```
   The script prints a JSON array with one row per file. A `[]` result means no earlier transfer exists, so skip the rest of case C. The script strips the provenance wrapper and compares the preserved body with the **current** shipped file: `agents/{filename}` for an agent transfer, `references/{filename}` otherwise. It uses the same structural comparison as Step 2.4, so it needs no agent and gives the same verdict in a headless run.
2. Print one line per file in the chat summary, whatever the status: `{pair}/{filename}: {status} — {detail}`. A file the user keeps is then a recorded decision and not silence.
3. Act on each file by its `status`:

   | `status` | Meaning | Action |
   |---|---|---|
   | `now-upstream` | The shipped file or an earlier release holds the body | If `source` is `shipped-history`, skip the Grep and ask: "Delete the transfer file `{path}`? It holds an earlier shipped body with no edits." Otherwise Grep each `recorded_unique_blocks` title in the compared file (`{plugin_root}/agents/{filename}` for an agent, else `{plugin_root}/references/{filename}`). Quote the matching headings. Then `AskUserQuestion` per file: "Delete the transfer file `{path}`? The shipped file now carries its content." |
   | `still-unique` | Part of the preserved body is not in the shipped file | List every entry in `unique_blocks`. Mark each entry that is also in `unique_blocks_titled_in_shipped` as "title exists upstream — likely revised, read the shipped section". Then offer the case A promotion for this file, or keep it. Never offer plain deletion. |
   | `no-counterpart` | The shipped file no longer exists | Report the file and its `recorded_unique_blocks`. Keep it. Never offer deletion. |
   | `not-a-transfer` or `unreadable` | The file lacks the wrapper, or the script could not read it | Report the path. Keep it. Never offer deletion. |

   The delete confirm is `<!-- AUTO-MODE: convenience -->`. Its inferred default is the "Transfer file delete question" row of `references/auto-mode-policy.md` § Inference Defaults. Delete only on an explicit yes, and print each removed path. The promotion offer follows case A, including its `<!-- AUTO-MODE: critical -->` gate.

   On the card path, the card lists these files under `Earlier-pair transfers`, and the run's offer list carries the delete confirm as `transfer-delete:{path}` offers. When the user accepts one, the apply command carries `--pair {pair}`.

   > [!constraint] A title match is a hint, never a SUBSET verdict
   > The comparison calls a block unique when its content is not inside the shipped file. A block whose title still exists upstream was usually revised there, so it stays `still-unique`. Only the script's `now-upstream` status makes a file deletable. Do not upgrade a `still-unique` file to deletable because its titles match.

The handler's write surface in all three cases stays within its documented boundary — `verdicts.json`, `.claude/rules/{project_name}/**` promotion copies, issue-draft files, the Step 4 sidecar-over-installed conflict resolution, and the confirmed deletion of one `now-upstream` transfer file under `upgrade-transfers/`. The `--upgrade` script remains the only automated mutator of the managed tree; everything here is an explicit, per-file, user-confirmed interactive action.

---

### Step 4.2 — Opt-in upstream GitHub issue

For any customization — whether already transferred to `{planwise_root}/upgrade-transfers/{from}-to-{to}/` (upgrade.md Step 2.4) or still preserved in place under a Step 4 conflict — that the human confirms `upstream`, submit the issue **through the shared submission engine**: `references/feedback-submission.md` owns the invocation — its gate chain, draft-first render, explicit `-R` target repo, and fallback posture. Do NOT write a `gh` call here: a locally improvised invocation resolves its target from the consumer's own git remote and files planwise issues in the consumer's own project. Gated by **ALL** of:

- `upgrade.github_issue: true` (config key — read via `get_upgrade_config()`) — an **additional** precondition owned by this step, layered on top of the engine's own gates and never a substitute for them, **AND**
- interactive confirm (`AskUserQuestion`, `<!-- AUTO-MODE: critical -->`), **AND**
- the engine's own gate chain (`references/feedback-submission.md`), whose gate 3 is the `gh`-on-PATH check this step used to restate.

If **any** gate fails (flag off, declined, non-interactive, or `gh` absent) → write an issue-body **draft file** to `upgrade-conflicts/{from}-to-{to}/issue-drafts/{filename}.md` instead of calling out. Never automatic; never blocks the upgrade.

Issue body (project-agnostic template):

```markdown
## Diverged artifact
- File: `{filename}`  ({kind})
- Verdict: HAS_UNIQUE  (confidence: {confidence}, source: {inline|agent})
- Installed-only content: {installed_only_chars} chars across {N} unique block(s)

## Unique blocks (installed-only)
{for each label in unique_blocks: - {label}}

## Sample tokens
{unique_sample_tokens}

## Suggested disposition
Preserved in place during a `1.0.x` → `1.0.y` planwise upgrade; home hint =
`upstream` (a generic improvement, not project-specific). Consider folding it
into the shipped artifact so future consumers benefit.
```

---

### Step 4.3 — Interactive per-class cleanup offer

Runs after the Step 3 banner has reported which `Recovery artifacts:` surfaces currently exist. For **each surface class that exists** — one confirm per disposition class, never one per file, since a per-file prompt loop is exactly the UX this aggregation exists to replace:

| Class | Surface(s) | Offered for deletion here? |
|---|---|---|
| `action-required` | `{planwise_root}/upgrade-conflicts/*/` (unresolved `.new` sidecars); `{planwise_root}/upgrade-conflicts/*/issue-drafts/` | Never — resolve the sidecars via Step 4, the issue drafts via Step 4.2 |
| `review-then-discard` | `{planwise_root}/upgrade-transfers/*/` | Never in bulk — a genuine customization needs a human read before it is discarded. Step 4.1 case A promotes this run's files. Step 4.1 case C reviews an earlier pair's files and offers deletion one file at a time |
| `safe-to-discard` | `{planwise_root}/upgrade-backups/*/` excluding the `backlog/`, `lessons/` and `plans/` subfolders (refresh pre-images) | Yes |
| `review-then-discard` | `{planwise_root}/upgrade-backups/*/{backlog,lessons,plans}/` (index-migration pre-images) | Never — they are the only restore point for the files the migration rewrote. Show the banner text below, and leave them |
| `inert` | `{planwise_root}/upgrade-conflicts/*/verdicts.json.consumed`; `{planwise_root}/upgrade-conflicts/*/verdicts.json` (a live cache this banner finds after the cache retirement, which no later run can consume) | Yes |

For each of the two deletable classes that has at least one match:

1. `AskUserQuestion` (`<!-- AUTO-MODE: convenience -->` — a plain confirm-to-delete, not structural; the inferred default is the "Upgrade leftover prune question" row of `references/auto-mode-policy.md` § Inference Defaults): "Delete the {N} `{class}` recovery artifact(s) at `{path}`?" — state the class's plain-language reason inline (`safe-to-discard`: "pre-change backups, once you are satisfied with the upgrade"; `inert`: "a consumed or unconsumable verdict cache").
2. On confirm → run the prune writer with the classes the user confirmed, and print its output. On decline, or when no interactive answer is available → skip that class; nothing under it is touched.

```bash
python "{plugin_root}/scripts/init_project.py" --project-root "{project_root}" --root "{planwise_root}" --prune-upgrade-leftovers --prune-classes {confirmed classes, comma-separated}
```

Never remove a file in these backup classes by hand. The writer holds links and unreadable entries without following them. It removes `DISPOSITIONS.md` and empty directories only when nothing recoverable remains. It logs every removal to `PRUNED-LEFTOVERS.md`.

On the card path, the run's offer list carries these confirms as `prune:safe-to-discard` and `prune:inert`, and the Step 3 orphaned-mirror confirm as `prune-stale`. When the user accepts `prune:safe-to-discard`, the apply command carries `--pair {pair}`, and the sweep excludes this run's own pair. The same list carries the Step 3 plans status flip as `flip-status:{directory}={guess}` offers.

The two backup classes print these banner lines. Show the `review-then-discard` line to the user verbatim, and never offer that surface for deletion here:

```
  {planwise_root}/upgrade-backups/*/ excluding the backlog/, lessons/ and plans/ subfolders ({n} file(s)) — safe-to-discard: pre-change backups, once you are satisfied with the upgrade
  {planwise_root}/upgrade-backups/*/{backlog,lessons,plans}/ ({n} pre-image(s)) — review-then-discard: index-migration pre-images, counting any link or unreadable entry that may hide one: the only restore point for the files the migration rewrote; review against the migration ledger first
```

`action-required` and `review-then-discard` are listed alongside the two deletable classes so the offer gives a complete picture, but deletion never covers them — see the table above for where each is actually resolved. The default across every class, every run, is **skip-all**: deletion is opt-in and per-class, never assumed.

---

### Step 4.4 — Settings-grant normalization offer

After a successful upgrade, read the project's `.claude/settings.json` (and `.claude/settings.local.json`, if present) for `permissions.additionalDirectories` entries that fall in the plugin-cache path family (the plugin-family root and any of its version-pinned children). Consumer settings files are DATA, never a ship-boundary artifact — this step READS and OFFERS, it never silently rewrites.

> [!practice] Target shape — cross-referenced, not restated
> Grant the plugin-family root once, version-agnostic, never a version-pinned leaf. This doctrine is already landed prose — see `handlers/init-fallback.md`'s grant step ("Apply parent-aware, normalized dedup before modifying `additionalDirectories`") and `handlers/init.md`, which references the same grant. This step is the upgrade-time audit/offer sequel to that init-time writer, not a second, differently-worded copy of its rule.

> [!hazard] A stale grant misdirects reads long before it dangles
> A version-pinned grant does not simply stop working. While the pinned directory still exists, it makes the OLD version's tree the naturally-accessible one. A session that compares an installed artifact against "the shipped reference" can therefore read the superseded copy and never notice. The content it gets is plausible and outdated, which is harder to catch than an outright failure — the comparison has to be redone once someone spots it.
>
> The dangling failure arrives later, and separately. The plugin cache manager marks a superseded version with an `.orphaned_at` file rather than deleting it at once. When the reaper collects that directory, the grant points at nothing and the project loses plugin-file access entirely. That detonates days after the upgrade that caused it, far from any signal connecting the two.
>
> Both harms share one remedy, which is why this step classifies live pins and dangling pins alike rather than only the broken ones. The family root covers every version, survives every upgrade, and needs no refresh.

Classify every matching entry:

| Class | Shape | Offered action |
|---|---|---|
| `version-agnostic parent` | Entry already equals (or covers) the plugin-family root | None — already the correct target shape |
| `version-pinned live` | Entry names a version-pinned child directory that still exists on disk | Offer normalization to the parent grant |
| `version-pinned dangling or orphan-marked` | Entry names a version-pinned child directory that no longer exists on disk, or exists but is superseded by the currently-pinned version | Offer normalization to the parent grant, naming the dangling/orphaned path |

The **report always renders**, regardless of consent — every matching entry and its class is printed even when the user declines to act. The **write happens only on explicit interactive approval**: `AskUserQuestion` (`<!-- AUTO-MODE: convenience -->`), the inferred default is the "Settings grant normalization question" row of `references/auto-mode-policy.md` § Inference Defaults. On confirm, apply the same parent-aware, normalized dedup the init-time writer uses — prune the superseded version-pinned entries, append the family root — then read the file back to confirm the write landed. On decline, or when no interactive answer is available, print the report and leave every settings file untouched.

A report that only names the problem leaves an unattended run with nowhere to go, so the report carries its own remedy. After the entry list, print the exact `additionalDirectories` value the settings file should hold — the family root, with the pinned entries dropped:

```json
"permissions": {
  "additionalDirectories": [
    "{plugin_family_root}"
  ]
}
```

Preserve every entry outside the plugin-cache path family in that snippet. Only the pinned children are replaced, never a user's unrelated grant. This is what makes the headless path complete: it reports, it shows the target state, and it changes nothing.

When no `additionalDirectories` entry falls in the plugin-cache path family at all (a pre-parent-aware-writer install, or the family root is already the only entry present), report "No plugin-cache grants found needing normalization." and skip the offer — there is nothing to act on.

---

### Step 4.5 — GitHub CLI availability offer

After a successful upgrade, resolve the GitHub CLI by the order [init.md](init.md) Step 9.5 specifies (PATH first, then the known install locations). If it resolves, probe the auth state with `"{gh_path}" auth status` and report the installed-but-unauthenticated case exactly as [init.md](init.md) Step 9.5 specifies — one line, no question, never blocking. On exit 0, skip this step silently; there is nothing to offer.

If it does not resolve, offer the install exactly as [init.md](init.md) Step 9.5 specifies. That step owns the platform command table, the one-command-only failure posture, the unauthenticated-case report line, and the post-install `gh auth login` / `feedback.enabled` instruction; this step invokes it and does not restate or re-derive any of it. `AskUserQuestion` (`<!-- AUTO-MODE: convenience -->`), the inferred default is the "GitHub CLI install question" row of `references/auto-mode-policy.md` § Inference Defaults.

> [!practice] Why the offer runs at upgrade time and not only at init
> The two steps reach disjoint populations. Every install that predates this offer has already run its `init` and will never run it again, so an init-only placement leaves those consumers permanently unaware that `/planwise feedback` has been drafting locally rather than posting — the engine's fallback is silent by design ([`references/feedback-submission.md`](../references/feedback-submission.md)), so nothing else would ever tell them.

A declined offer is not remembered — `gh` may be declined once and wanted later — but the question is asked only when `gh` is genuinely absent, so an install already in place is never re-prompted. A failed or declined install NEVER blocks the upgrade.

---

### Step 4.6 — Task-tools env var offer

After a successful upgrade, read the project's `.claude/settings.json` (and `.claude/settings.local.json`, if present) `env` block for `CLAUDE_CODE_ENABLE_TODO_TOOLS`. Consumer settings files are DATA, never a ship-boundary artifact — this step READS and OFFERS, exactly like Step 4.4, and it never silently rewrites.

If the key is already present (any value), report "Task tools: opted in — CLAUDE_CODE_ENABLE_TODO_TOOLS already set." and skip the offer — there is nothing to act on.

If the key is absent, report:

```
Task tools: not opted in — CLAUDE_CODE_ENABLE_TODO_TOOLS is absent from {settings_path}.
Without it, Claude Code omits TaskCreate/TaskUpdate/TaskGet/TaskList (Ctrl+T) on
Opus 4.8, Sonnet 5, Fable 5, Mythos 5 and newer models, and /planwise run falls
back to Recovery-only tracking (Track A).
```

The **report always renders**, regardless of consent. **Recommend turning it on.** `AskUserQuestion` (`<!-- AUTO-MODE: convenience -->`) — "Turn on the to-do list tools by adding `CLAUDE_CODE_ENABLE_TODO_TOOLS: "1"` to {settings_path}'s env block? Yes (Recommended) / No". List Yes first. The inferred default is the "Task-tools env var question" row of `references/auto-mode-policy.md` § Inference Defaults, which adds an absent key. On Yes or that default, merge the key into the existing `env` object — preserve every other key, never overwrite an unrelated env var — write, then read the file back to confirm the write landed, and note that a **new session** is required for the tools to appear (the current session's tool list is fixed at startup). On decline, print the report and leave every settings file untouched.

> [!practice] Why this offer runs at upgrade time and not only at init
> `scripts/init_project.py::configure_settings()` writes `CLAUDE_CODE_ENABLE_TODO_TOOLS` unconditionally for every new project, same as Agent Teams. But every install that predates that write has already run its `init` and will never run it again, so an init-only placement leaves those consumers permanently dependent on noticing `handlers/doctor-Part-2-RecoveryFeedbackAndOperationalAudits.md` Stage 18's advisory and hand-editing their settings file. This step reaches that population — the same reasoning Step 4.5 already states for the GitHub CLI offer.

---

### Step 4.7 — Thrifty-sonic env var offer

After a successful upgrade, read BOTH `~/.claude/settings.json` (the user-global file) and the project's `.claude/settings.json` for `env.CLAUDE_CODE_THRIFTY_SONIC`. The variable belongs in both files whatever the install scope, because it is a session-behavior toggle meant to apply everywhere. Consumer settings files are DATA, never a ship-boundary artifact — this step READS and OFFERS, and it never rewrites without approval. It never reads or writes `.claude/settings.local.json`.

Classify each of the two files:

| Class | Shape | Offered action |
|---|---|---|
| `correct` | `env.CLAUDE_CODE_THRIFTY_SONIC` equals `"false"` | none — report it |
| `missing` | the key, the `env` block, or the file is absent | offer to add it |
| `wrong value` | the key holds anything other than `"false"` | offer to correct it, naming the value replaced |
| `invalid JSON` | the file does not parse | report it, leave the file untouched, name the fix |

The **report always renders**: one line per file naming its path and class, even when the user declines. When both files are `correct`, print "Thrifty-sonic env var: set in both settings files." and skip the offer.

The **write happens only on approval**: `AskUserQuestion` (`<!-- AUTO-MODE: convenience -->`) — "Set `CLAUDE_CODE_THRIFTY_SONIC: "false"` in {the files that are missing or wrong}?" The inferred default is the "Thrifty-sonic env var question" row of `references/auto-mode-policy.md` § Inference Defaults. It adds the key to a `missing` file and nothing else, because only that write is additive. A `wrong value` file replaces a value the user set, so it waits for a yes. On approval, merge the key into each file's existing `env` object independently. Preserve every other key, and create the `env` block or the file when absent. Then read each file back to confirm the write landed. Use the `Read` and `Edit` tools, or `Write` for an absent file. A new session is required for the variable to take effect, so say so after a write. On decline, leave both files untouched.

> [!practice] Why this offer runs at upgrade time and not only at init
> `scripts/init_project.py::configure_thrifty_sonic()` writes the variable to both files for every new project. Every install that predates that write has already run its `init` and never will again, so an init-only placement leaves those consumers unprovisioned. Steps 4.5 and 4.6 state the same reasoning for their offers. The read-only drift report is `handlers/doctor-Part-2-RecoveryFeedbackAndOperationalAudits.md` Stage 15b, and its remedy points back to this step.

---

*Cross-reference: [upgrade.md](upgrade.md) (Part 1 — Config Gate and Steps 1-2.4), [upgrade-Part-2-RecoveryAndReference.md](upgrade-Part-2-RecoveryAndReference.md) (Part 2 — Conflict Resolution Reference and Recovery), [init.md](init.md), [references/feedback-submission.md](../references/feedback-submission.md), [references/do-the-hard-things.md](../references/do-the-hard-things.md).*
