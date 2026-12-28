# Handler: /planwise doctor

**Purpose:** Report `.claude/rules/**` that are over-scoped to plan/backlog/lessons paths (an injection-budget risk for DELEGATED task-runners), flag backlog/lesson captures whose substance is only an external or transient pointer (a capture-durability risk), audit the plans index for drift against a fresh render of each plan's Master Plan, audit the backlog index for archival drift (closed items whose file is not under `Archive/`), audit the lessons index for "Next available ID" counter drift (a lesson authored outside capture mode leaves the counter stale and the next capture reuses an ID), probe whether upstream feedback can actually post (`feedback.enabled`, `gh` on PATH, `gh` authenticated) rather than silently drafting, report whether this session has the Task checklist tools (`TaskCreate` and siblings) and name the opt-in when it does not, audit the two always-on style rules (each rule's `style:` switch, installed copy, duplicate copies and token cost), always scan the plans/backlog/lessons bookkeeping indexes against the same Read-tool caps regardless of Token Saver, always run the Consumer Read-Gate Scan (the project's `.claude/` files and active-plan files at Warn or Critical, with the backlog item that names each) and the Consumer Section-Citation Check (dangling `§` citations in the project's own rules), always run the Estimate Drift stage (each in-progress plan's derived token figures against the figures they roll up from), and — when Token Saver is on — audit the measured overheads for staleness, scan the active plan's files against the Read-tool gates, and flag the fixed read-limit constants for harness drift. Read-only — mutates nothing (drift reconciliation is offered only on explicit consent).

**Base references** (`markdown-conventions.md`, `callout-conventions.md`, `agent-orchestration.md`, `do-the-hard-things.md`, `native-tool-use.md`, `feedback-drafting.md`) are linked from SKILL.md, not loaded by it. Read one only when a step below cites it.

**Invocation examples:**
```
/planwise doctor
```

This handler spans **three files**, split by topic because the combined text exceeds the Read-tool page cap. Each Stage/Step keeps its own identifier wherever it lands, so an existing `Stage N` or `Step N` reference still names exactly one section — only the filename that holds it changes.

| Part | File | Stages / Steps | Topic |
|---|---|---|---|
| 1 (this file) | `doctor.md` | Preflight, Steps 1-3, Stages 8-13 | Version-state gate, over-scope linter, stale-rule/agent-mirror sweeps, and the plans/backlog/lessons index drift audits (Stages 11-13: the script prints each, this file keeps the consented writer offers) |
| 2 | [`doctor-Part-2-RecoveryFeedbackAndOperationalAudits.md`](doctor-Part-2-RecoveryFeedbackAndOperationalAudits.md) | Stages 14-23 | Upgrade recovery-leftover sweep, settings-grant sweep, thrifty-sonic env var sweep, task-tools advisory, style-rule audit (Stage 23), and the writers for Stages 14b and 17b. The script prints Stages 16, 17 and 19-22 (feedback probes, backlog body-status audit, the three index-shape audits), and Part 2 keeps their consented writer offers |
| 3 | [`doctor-Part-3-TokenSaverAndBookkeepingReadGates.md`](doctor-Part-3-TokenSaverAndBookkeepingReadGates.md) | Steps 4-8, Stages 24-29 | Token Saver overhead/read-gate/read-constant audits (Steps 4-6, performed in this handler), then the capture self-containment scan (Step 7), bookkeeping index read-gate scan (Step 8), Stage 24 Consumer Read-Gate Scan, Stage 25 Consumer Section-Citation Check, Stage 26 Lesson Resolution Keys, Stage 27 Backlog Item Shape, Stage 28 Estimate Drift and Stage 29 Lesson Scripts, which the script prints |

`/planwise doctor` reads all three files in sequence — this file first, then Part 2, then Part 3 — to produce one continuous report.

---

## Config Gate

1. Resolve config.yaml: a) `planwise/config.yaml`; b) `*/config.yaml` one level down from project root. Resolution is exactly these two locations, checked from the invocation directory, and is never inferred from a path string. A `config.yaml` anywhere else belongs to another project and is never read.
2. If found → continue. Extract `plugin_root`, `project.planwise_root`, `project.plans_dir`, `project.backlog_dir`, `project.lessons_dir` (absent → skip Stage 13), `project.feedback_dir` (absent → default `Feedback/Feedback-Drafts`), `project.index_files`, and the `context:` Token Saver keys (`token_saver`, `token_saver_runner_overhead`, `token_saver_orchestrator_overhead`, `token_saver_session_target`, `token_saver_overhead_measured_on`, `token_saver_context_breakdown`) plus the pinned `plugin_version`.
3. If NOT found: this install is **not initialized**. Recommend `/planwise init` and **STOP** — `doctor` is read-only and never initializes on the user's behalf. (This is the same "not initialized" outcome the Preflight version-state gate reports; do not auto-init.)

> [!gate] Config Malformed → diagnose FIRST, then FAIL LOUD
> If `config.yaml` is present but malformed, DO NOT auto-init — and do NOT stop before diagnosing. Run the Step 1 command below against the **currently-executing** plugin's own `scripts/` path (not the unreadable config's `plugin_root:`): the script resolves its own root from its file location and never parses `config.yaml` to dispatch, so it still runs and prints a `Config parse check` block that names the offending key and the fix when the cause is a recognised one. Pass that block through verbatim.
> Then FAIL LOUD: "config.yaml parse error at {path}: {error}. The Config parse check above names the offending key — fix the reported line, then re-run /planwise doctor." STOP.

`{project_root}` is the absolute path of the project root (the directory containing `{planwise_root}/`).

---

## Workflow

### Preflight: Plugin version-state gate

Before any diagnostics, `--doctor` emits an **always-on** version-state gate (independent of Token Saver) — the cheap "is this install even in a sane state to be doctored?" check that precedes everything else. It is read-only: it only *recommends* `init`/`upgrade`; those commands remain the only writers (they bump the `plugin_version` pin and, at the same commit point, repoint `plugin_root`). The same `init_project.py --doctor` invocation shown in Step 1 prints the gate verdict **first**, then either stops or proceeds:

| Gate state | Condition | doctor output | Action |
|------------|-----------|---------------|--------|
| Not initialized | no `config.yaml` resolved | `! Not initialized …` | Recommend `/planwise init` and **STOP** — no diagnostics run |
| Version drift | pinned `plugin_version` ≠ installed plugin (absent / `0.0.0` counts as drift) | `! Version drift — pinned {X} != installed {Y}` | Recommend `/planwise upgrade`, showing both versions, and **STOP** |
| `plugin_root` dangling | pinned == installed, but the configured `plugin_root:` points at a directory that no longer exists | `! plugin_root dangling — {path} does not exist` | Recommend `/planwise upgrade` (repoints `plugin_root` even though the version pin is already current) and **STOP** |
| `plugin_root` version mismatch | pinned == installed, but the configured `plugin_root:` directory's own `.claude-plugin/plugin.json` version ≠ pinned | `! plugin_root version mismatch — {path} is {X}, pinned is {Y}` | Recommend `/planwise upgrade` and **STOP** |
| Up to date | pinned == installed, and the configured `plugin_root:` (when present) resolves to a directory whose own version matches | `plugin version {X} — up to date` | Proceed with the over-scope linter (and the Token-Saver audit when enabled) |

The pinned version is read from `config.yaml` (`plugin_version:`; absent → `0.0.0`); the installed version via `read_plugin_version(plugin_root)` from `.claude-plugin/plugin.json` — always the LIVE currently-executing plugin, never the configured `plugin_root:` value, so this comparison alone is immune to a stale `plugin_root:`. The two `plugin_root` checks below it catch a DIFFERENT residual defect: a version pin that already looks current (a legacy upgrade bumped it without repointing the root, or the cache directory the config still names was later reaped) while the separate `plugin_root:` key every other handler resolves scripts through is still wrong. The gate stops on any non-`up to date` gate state, so **everything below (over-scope lint, Token-Saver audit) runs only when the full gate — version pin AND `plugin_root` — is healthy.**

The gate block can end with one advisory line, `~ Advisory: running copy is not the project's marketplace install`, under any gate state. It appears when the running plugin copy is not the install that applies to this project, for example a synced copy or a `--plugin-dir` development tree. Doctor reads the install record offline through `scripts/install_check.py`, with the config directory taken from `CLAUDE_CONFIG_DIR` (default `~/.claude`), and never refreshes the marketplace. The advisory never stops the run and changes no gate state and no exit code. Pass it through verbatim with the gate block.

The `Config parse check` block that follows the gate has one advisory besides the parse result. When `config.yaml` parses but a `project` path key (`planwise_root`, `plans_dir`, `backlog_dir` or `feedback_dir`) is absent, null, empty or not a string, the block lists each such key and recommends `/planwise upgrade`. The config loader silently uses a default folder for a missing key, so nothing else in the report would show the gap. The advisory never stops the run and changes no state. `lessons_dir` is not listed, because an absent `lessons_dir` is a valid opt-out. `archive_dir` is not listed, because it derives from `backlog_dir`. Pass the block through verbatim like any other printed stage.

### Step 1: Run the over-scope linter

The script prints the numbered stages except Stage 18, which you perform. Steps 2–3 here and Steps 4–6 in Part 3 are the handler's to perform. Pass each printed stage through, and add only the consented writer offers the stage names.

```bash
python "{plugin_root}/scripts/init_project.py" --doctor --project-root "{project_root}"
```

If `python` is not found, try `python3`. When `$ARGUMENTS` contains `--verbose`, append `--verbose` to the command.

> [!constraint] Read-Only — Never Mutates
> `--doctor` runs the version-state gate followed by `lint_rule_overscope()` standalone (no `--upgrade`, no `--migrate`). It only READS `config.yaml`, `.claude-plugin/plugin.json`, and `.claude/rules/**`, then prints a report; it writes nothing and changes no files. It exits 0 in every state — version drift and flagged rules are reported, not failed.

The linter flags any `.claude/rules/**` file whose `paths:` target plan/backlog/lessons directories (e.g., `planwise/Plans/**`) rather than code paths. For each flagged rule it reports the path, byte size, line count, approximate token cost (bytes ÷ the conservative bytes-per-token ratio), and the matched glob.

A project-owned rule that is plan-scoped on purpose can say so with a one-line frontmatter key, for example `overscope-ack: needed while plans are authored`. The key holds the reason. An empty value, or a value that spans several lines, does not count as an acknowledgement. An acknowledged rule leaves the row list and appears in one footer line. Plugin-managed rules are scoped to `.claude/**` and never need the key, so do not add it to one. The key changes no injection: the total budget and the injection families below still count an acknowledged rule, because it still loads.

### Step 2: Present the report verbatim

Pass the script's stdout through to the user unchanged. It follows this shape:

```
Rule over-scope report ({project_root})

Over-scoped rules (injection-budget risk):
  ! .claude/rules/{...}.md
      paths:         {matched plan/backlog/lessons glob}
      size:          {N} lines (~{X}K tokens)
      re-scope hint: narrow paths: to the code dirs this rule actually governs,
                     or load it on demand (handler / references) instead of installing it path-scoped

{N} acknowledged plan-scoped rule(s), ~{X} tokens — listed by /planwise doctor --verbose
    - {path} ({N} lines, ~{X} tokens; matches {glob})        (only with --verbose)
        reason: {the overscope-ack text}

Total flagged injection budget: ~{X}K tokens across {N} rule(s)

Injection families (rules co-injected by a single path match; ceiling ~{C} tokens):
  ! {glob}
      rules: {N}   size: {L} lines (~{X}K tokens)   OVER CEILING
  ~ {glob}
      rules: {N}   size: {L} lines (~{X}K tokens)   within ceiling
```

If no rules are flagged, the script prints `No overscoped rules found.` — report that the project's rule surface is healthy, and no injection-family block is printed.

The families block groups the same flagged rules above by matched glob: every rule sharing a glob targets the same plan/backlog/lessons subtree, so a single path read under that subtree co-injects the whole family's tokens in one context window — the family total, not any one rule's own size, is the number that matters for overflow risk. A family is marked `OVER CEILING` when its total exceeds the configurable `context.token_saver_injection_ceiling` (default 40000 tokens); the config key is read once, so lowering it on a broad-rule-surface install tightens the warning without editing the linter.

### Step 3: Explain the why (only when rules were flagged)

Briefly note: a rule scoped to `planwise/Plans/**` is injected into EVERY context that reads a plan brief — including a DELEGATED `task-runner` subagent, whose 200K window can overflow ("Prompt is too long") when the flagged surface is large. The fix is to re-scope the rule's `paths:` to the code directories it actually governs, or to load it on demand (handler / `references/`) rather than installing it path-scoped. The Model-Floor Bridge (see [`references/agent-orchestration-delegated-Part-2-DispatchMechanicsAndReturns.md §1.19`](../references/agent-orchestration-delegated-Part-2-DispatchMechanicsAndReturns.md)) is the temporary dispatch safety-net that keeps declared-Sonnet runners alive until the flagged surface is brought down.

Nothing here is automatic — the linter only converts an invisible cost into a visible, actionable one. But the visibility is worth acting on: measured up to ~56,000 tokens per affected session on average, and up to ~96,000 tokens in a single turn, on a broad-rule-surface install.

---

> [!note] What `(post-boundary)` means in this handler
> The *boundary* is a **version-migration boundary**. A stage labelled
> `(post-boundary)` is a permanent, always-on diagnostic that catches what a
> version-gated one-shot migration never reached or can no longer reach —
> `sweep_stale_descoped_rules()` walks the leftovers `migrate_installed_rules()`
> missed once its version gate was spent, and `sweep_orphaned_agent_mirrors()`
> is "a permanent, always-on diagnostic rather than a version-boundary-gated
> one-shot" because the mirror behavior it cleans up after was dropped outright.
> Stages 8, 10, 14 and 15 carry the label on that basis.
>
> **The label does not mean "implemented in a script."** Stage 9 runs
> `lint_installed_divergence()` and carries no label, because ongoing divergence
> has no spent migration behind it. Do not re-derive the label from which stages
> happen to be script-backed, and do not apply it to a stage — an environment
> probe, a presence check — whose subject is the current state of the machine
> rather than the residue of a version change.

### Stage 8: Stale de-scoped rule sweep (post-boundary)

> [!constraint] Read-Only — bare doctor only recommends
> Stage 8 runs `sweep_stale_descoped_rules()` standalone. It READS
> `.claude/rules/**` and the plugin's shipped `references/`, then prints a
> report. It writes nothing and deletes nothing. The one-shot de-scope migration
> in `/planwise upgrade` is spent for any install already past the de-scope
> boundary; this sweep is the only mechanism that surfaces the leftover
> rules. To actually remove them, the user opts in with the separate writer
> `/planwise doctor --prune-stale` (Stage 8b below).

Always-on (independent of Token Saver). The sweep classifies every still-installed
de-scoped rule under `.claude/rules/planwise/` against its shipped `references/`
copy and recommends one of:

- **REMOVABLE** (`~`) — identical to, or a stale subset of, the now-grown shipped
  reference, or a match of an earlier shipped body in the rule-history manifest.
  The canonical rule is handler-loaded from `references/`; the installed copy is
  dead always-on weight. A subset only qualifies as REMOVABLE
  when its structural verdict carries an empty `notes` field — a subset where
  the matcher tolerated any installed-only content reports PRESERVE instead, so
  a genuine short customization is never silently deleted. *Remove with `/planwise doctor --prune-stale`.*
- **PRESERVE** (`!`) — the installed copy has genuine unique content (a real
  customization), or could not be proven stale. *Re-home to
  `.claude/rules/<project>/<name>.md`; do NOT delete.*
- **RELOCATE** (`~`) — a `<…>-<de-scoped-name>.md` file matching the old
  prefix-rename workaround fingerprint. *Migrate to `.claude/rules/<project>/<name>.md`.*

Print verbatim:

```
planwise doctor — stale de-scoped rule sweep (post-boundary)

Stale de-scoped rules still installed under .claude/rules/planwise/:
  ~ {filename}.md   REMOVABLE
      size:    {N} lines (~{X} tokens)
      reason:  {untouched leftover | stale subset of grown shipped reference | matched an earlier shipped body}
      action:  remove with /planwise doctor --prune-stale
  ! {filename}.md   PRESERVE
      size:    {N} lines (~{X} tokens)
      reason:  genuine customization (unique content)
      action:  re-home to .claude/rules/<project>/<name>.md — do NOT delete
  ~ {prefix}-{filename}.md   RELOCATE (prefix-rename fingerprint)
      size:    {N} lines (~{X} tokens)
      reason:  prefix-rename hack fingerprint of a de-scoped rule
      action:  migrate to .claude/rules/<project>/<name>.md

Total REMOVABLE always-on budget: ~{X} tokens across {N} rule(s).
```

If the sweep returns nothing: `No stale de-scoped rules found — install is past the boundary and clean.`

### Stage 8b: `--prune-stale` (opt-in writer)

When `$ARGUMENTS` contains `--prune-stale`, this is one of the three doctor paths
that mutate (the others are `--prune-upgrade-leftovers`, Stage 14b, and
`--create-feedback-dir`, Stage 17b). Run the writer:

```bash
python "{plugin_root}/scripts/init_project.py" --prune-stale --project-root "{project_root}" --root "{planwise_root}"
```

It deletes REMOVABLE-marked artifacts from BOTH sweeps in the same pass — the
Stage 8 de-scoped rules and the Stage 10 orphaned `.claude/agents/*.md`
mirrors (below) — one opt-in writer, two artifact kinds, sharing the same
backup folder, log, and version gate. It never touches a **PRESERVE**
(customized, or not provably stale) or **RELOCATE** one — a customized agent
mirror is left in place exactly like a customized rule. It writes
`{planwise_root}/upgrade-backups/prune-{YYYY-MM-DD}/PRUNED.md` listing every
removed and preserved rule or agent mirror, with its kind and reason. If a
`prune-{YYYY-MM-DD}/` folder already exists (a second run the same day), the
run gets its own `prune-{YYYY-MM-DD}-2/`, `-3/`, ... folder instead — an
earlier run's log and backups are never overwritten. Every deleted file
(rule or agent mirror) is first copied as a pre-image into that same run's
prune folder alongside `PRUNED.md`, so a prune is recoverable; a file whose
deletion fails after a successful backup is reported `REMOVE_FAILED` (left
in place) and its orphan backup copy is removed. Pass the script's stdout
through and point the user at the `PRUNED.md` audit log.

---

### Stage 9: Installed rule divergence lint

> [!constraint] Read-Only — bare doctor only recommends
> Stage 9 runs `lint_installed_divergence()` standalone. It READS the
> still-installed set (`INSTALLED_RULES`) under `.claude/rules/planwise/`,
> plus the plugin's shipped `references/` copies, then prints a report. It
> writes nothing and deletes nothing — there is no opt-in writer for this
> stage.

Always-on (independent of Token Saver). Generalizes the Stage 8 sweep from
the de-scoped rule set to the still-installed set: each installed rule is
normalized with the same `paths:`-stripping normalization the writer uses
(both sides are read `utf-8-sig`, matching the upgrade writer, so a
BOM'd-but-untouched copy is never falsely flagged), a normalized-identical
pair is skipped before the structural primitive is ever invoked, and each
remaining file is classified as one of:

- **SUBSET** (`~`) — the installed copy's content is fully contained in the
  now-grown shipped reference. Notes-clean: *recommend `/planwise upgrade` —
  it auto-adopts the shipped version.* Notes-flagged (the matcher tolerated
  installed-only content): *recommend `/planwise upgrade` — it transfers the
  flagged content first (or preserves in place, per
  `upgrade.customization_handoff`) before adopting shipped* — upgrade never
  auto-adopts unconditionally over flagged content.
- **HAS_UNIQUE** (`!`) — the installed copy carries genuine unique content (a
  real customization). *Re-home per the "Choosing a Home for a Rule
  Customization" decide callout* — do NOT delete.
- **NOT_ANALYZED** (`?`) — the file diverges but structural comparison was
  unavailable, so no analysis ran. Reported explicitly, never as a confident
  HAS_UNIQUE recommendation — diff it against the shipped copy manually.
- **UNVERIFIABLE** (`?`) — the installed file is unreadable (e.g. not
  UTF-8), or the shipped reference is missing/unreadable (broken or partial
  install). Reported explicitly rather than silently skipped, and it never
  crashes the always-exit-0 doctor run.

Every recommendation above routes the divergence through the documented
resolution flow (`/planwise upgrade`, or the customization-relocation
callout) rather than sidestepping it with a sidecar note — the Upgrade /
doctor application of [do-the-hard-things.md](../references/do-the-hard-things.md)'s
Stage Applications table.

Print verbatim:

```
planwise doctor — installed rule divergence lint

  ~ {path}   SUBSET
      size:    {N} lines (~{X} tokens)
      action:  {the SUBSET recommendation above — notes-clean or notes-flagged}
  ! {path}   HAS_UNIQUE
      size:    {N} lines (~{X} tokens)
      action:  {the HAS_UNIQUE recommendation above}
  ? {path}   {NOT_ANALYZED | UNVERIFIABLE}
      size:    {N} lines (~{X} tokens)
      action:  {the explicit not-analyzed / unverifiable notice}
```

If nothing diverges AND nothing was unverifiable or not-analyzed:
`All installed rules match shipped — no divergence found.` (The
all-clear line never prints over an unverifiable or not-analyzed row.)

---

### Stage 10: Orphaned agent mirror sweep (post-boundary)

> [!constraint] Read-Only — bare doctor only recommends
> Stage 10 runs `sweep_orphaned_agent_mirrors()` standalone. It READS
> `.claude/agents/*.md` and the plugin's shipped `agents/` copies, then
> prints a report. It writes nothing and deletes nothing. Agent files used
> to be mirrored into every install on init/upgrade; that mirroring
> behavior is gone, so every install's existing mirrored copy became an
> orphan the moment it dropped — there is no one-shot migration to gate,
> so this sweep is a permanent, always-on diagnostic rather than a
> version-boundary-gated one-shot. To actually remove an orphan, the user
> opts in with the same writer described in Stage 8b above
> (`/planwise doctor --prune-stale`). A customized mirror (`PRESERVE`) is
> never removed here. `/planwise upgrade` moves it to `upgrade-transfers/`
> under `customization_handoff: report+relocate`.

Always-on (independent of Token Saver). The sweep classifies every installed
agent mirror under `.claude/agents/` against its shipped counterpart
(whole-file identity comparison — an installed agent carries no `paths:`
frontmatter key to normalize away, unlike a rule) and recommends one of:

- **REMOVABLE** (`~`) — untouched (byte-identical to the shipped agent) or a
  stale/reorganized subset of it. *Remove with `/planwise doctor --prune-stale`.*
- **PRESERVE** (`!`) — the installed copy carries genuine unique content (a
  real customization — e.g. a pinned `model:`/`tools:`/`maxTurns:` override
  simply makes the whole file diverge and correctly routes here), a subset
  where the matcher tolerated some installed-only content it could not
  prove was noise, or the file could not be proven stale at all (shipped
  reference missing/unreadable, installed file unreadable, or structural
  comparison degraded/unavailable). *Never a confident recommendation on
  incomplete evidence — do NOT delete. `/planwise upgrade` moves a row whose
  shipped counterpart is readable to `upgrade-transfers/` under
  `customization_handoff: report+relocate`.*

An installed file with no shipped counterpart in `agents/` is skipped
silently (not installed via the plugin, or already not a formerly-mirrored
filename — not a broken install, no finding).

Print verbatim:

```
planwise doctor — orphaned agent mirror sweep

Orphaned agent mirrors still installed under .claude/agents/:
  ~ {filename}.md   REMOVABLE
      size:    {N} lines (~{X} tokens)
      reason:  {untouched shipped agent, orphaned by the dropped mirror | byte-exact copy of a previously shipped body of this agent — stale shipped content, not a customization | stale/reorganized subset of the shipped agent}
      action:  remove with /planwise doctor --prune-stale
  ! {filename}.md   PRESERVE
      size:    {N} lines (~{X} tokens)
      reason:  {genuine customization (unique content) [; shipped body is smaller than the installed copy — a content-relocating refactor makes a stale copy look customized, and no previously shipped body matched | the shipped agent-history manifest is unavailable] | matcher tolerated installed-only content | shipped reference unavailable/unreadable | installed file unreadable — cannot classify}
      action:  keep in place — customization detected, do NOT delete. /planwise upgrade moves it to upgrade-transfers/ under customization_handoff: report+relocate

Total REMOVABLE orphaned agent mirror(s): {N} of {M} found.
```

If the sweep returns nothing: `No orphaned agent mirrors found — install has
none of the formerly mirrored agents left, or they already match shipped.`

---

### Stage 11: Plans Index Drift Audit

The script prints this stage (banner: planwise doctor — plans index drift
audit). Pass it through verbatim. The audit procedure is in
[`references/index-drift-audit.md`](../references/index-drift-audit.md)
(plans binding).

Offer the writer only in these cases:

- **Audit could not run, with `missing-row` records.** Offer
  `reconcile_plans.py --write`, and say that it regenerates the whole file and
  drops every line the render does not produce.
- **Audit incomplete.** Offer no write: regenerating would drop the unparsed
  lines the script listed.
- **Legacy-shaped plans index.** Name `/planwise upgrade` and offer no write.

After a consented `reconcile_plans.py --write`, exit 1 has a different
meaning: the index was written and the tree has an anomaly. Report
`Reconciled {N} row(s).` and the anomaly, not a failed write.

> [!constraint] A status disagreement does not name the side to edit
> A `stale-row` for `status` names a Master Plan value and an index value. It does not say the Master Plan is the side to edit. Offer `reconcile_plans.py --write` (regenerate the index). Never offer an edit to a Master Plan `**Status:**` line to clear drift. When the user asks whether a Master Plan status is stale, run the read-the-writers check in `references/index-drift-audit.md` ("A Disagreeing Pair Is Read Through Its Writers Before Any Source File Is Edited") and present both options with the evidence.

---

### Stage 12: Backlog Index Archival Drift Audit

The script prints this stage (banner: planwise doctor — backlog index archival
drift audit). Pass it through verbatim. The archival state-coupling rationale
lives in [`references/index-drift-audit.md`](../references/index-drift-audit.md)
(backlog binding).

The audit never mutates. It moves files only if the user explicitly consents to
reconcile. The consented `--write` moves each closed item file into `Archive/`
and never writes the index.
After a move, run `generate_backlog_index.py --write` so the index links follow
the moved files.

---

### Stage 13: Lessons Index Counter Drift Audit

The script prints this stage (banner: planwise doctor — lessons index drift
audit). Pass it through verbatim. The drift-class specifics live in
[`references/index-drift-audit.md`](../references/index-drift-audit.md) §
Lessons. The script skips the stage when `config.yaml` declares no
`project.lessons_dir`.

A `legacy-shape` finding means the index is still hand-authored. The
generator exits 2 on it. Print the generator's line verbatim, report the
index as unmigrated, and say "run /planwise upgrade; it migrates the
index". Offer no `--write` and no `--replace-legacy`.

---

**Continued in Part 2** (Stages 14-23) and **Part 3** (Steps 4-8) — see the pointer table above.
