# Handler: /planwise lessons

**Purpose:** Search, list, promote, and capture lessons learned.

**Invocation examples:**
```
/planwise lessons
/planwise lessons python regex
/planwise lessons promote LL-003
/planwise lessons capture
```

---

## Config Gate (Auto-Init Fallback)

1. Resolve config.yaml: a) `planwise/config.yaml`; b) `*/config.yaml` one level down from project root. Resolution is exactly these two locations, checked from the invocation directory, and is never inferred from a path string. A `config.yaml` anywhere else belongs to another project and is never read.
2. If found → continue (extract `plugin_root`, `project.planwise_root`, `project.plans_dir`, `project.lessons_dir`, `project.index_files.lessons`).
3. If NOT found: announce, resolve `{plugin_root}` from handler location, invoke `init_project.py` with `--auto-from "lessons"`, RE-RESOLVE, fail loud if still missing.

> [!gate] Config Malformed → FAIL LOUD
> If `config.yaml` is present but malformed, DO NOT auto-init. FAIL LOUD: "config.yaml parse error at {path}: {error}. Fix or delete the file before running /planwise lessons." STOP.

All directory paths resolve as `{planwise_root}/{dir_name}`.

---

## Required References

Before proceeding, read these reference files from `{plugin_root}/references/`:

**Base references** (`markdown-conventions.md`, `callout-conventions.md`, `agent-orchestration.md`, `do-the-hard-things.md`, `native-tool-use.md`, `feedback-drafting.md`) are linked from SKILL.md, not loaded by it. Read one only when a step below cites it.

**Conditional references:**
- If running curate mode: Read `references/lessons-curate-workflow.md`
- If running promote-batch mode: Read `references/lessons-promote-batch-workflow-Part-1-ResolveAndGroup.md` and `references/lessons-promote-batch-workflow-Part-2-DraftAndWrite.md`
- If a task creates or modifies agents: Read `references/agent-authoring.md`
- If a task creates or modifies skills: Read `references/skill-authoring.md`
- If a task creates or modifies rules: Read `references/rule-authoring.md`

---

## Routing

| Input | Mode | Action |
|-------|------|--------|
| No arguments | **list** | Display lessons index table |
| `<terms>` (not `promote`, `promote-batch`, `capture`, or `curate`) | **search** | Search by keyword across lesson files |
| `curate [--phase=categorize|promote|both]` | **curate** | Run the two-phase curation workflow (see references/lessons-curate-workflow.md) |
| `promote-batch [--category=X | LL-NNN,LL-NNN | --all-documented] [--dry-run]` | **batch** | Draft promotion BB items bundling related documented lessons (see references/lessons-promote-batch-workflow-Part-1-ResolveAndGroup.md) |
| `promote <lesson-id>` | **promote** | Promote a lesson to a Claude Code artifact |
| `capture` | **capture** | Create a new lesson mid-session |

Parse `$1` to determine the mode. If `$1` is `curate`, enter curate mode and parse `$2` for an optional `--phase=categorize|promote|both` flag (default `both`). If `$1` is `promote-batch`, enter batch mode and parse the remaining arguments for scope (one of `--category=X`, comma-separated LL IDs, or `--all-documented`) plus an optional `--dry-run` flag. If `$1` is `promote`, parse `$2` as the lesson ID (single-lesson mode — preserved verbatim from the pre-batch handler). If `$1` is `capture`, enter capture mode. If `$1` is absent, enter list mode. Otherwise, treat all arguments as search terms.

---

## Lessons-Index Write Convention

The lessons index is generated from lesson frontmatter — never hand-edited. Every mode below that touches a lesson file runs the generator afterward:

```bash
python {plugin_root}/scripts/generate_lessons_index.py --config {planwise_root}/config.yaml --write
```

> [!gate] Exit 2, class `legacy-shape` → the index has not been migrated
> If the command refuses with exit 2 and names class `legacy-shape`, this project's lessons index is still the legacy hand-written shape. Print the generator's error line to the user verbatim. Say the index has not been migrated to the generated format. Never hand-edit the index. Never run `--replace-legacy` without the user — it drops the hand-written sections, including the Rule Promotion Log. STOP.

The changelog file (`{lessons_dir}/00-Changelog-LessonsLearned.md`) receives a dated entry naming what changed, in the same edit as the lesson-file write. Its current-value line follows **"Replace the previous value — do not preserve it. History belongs in a changelog file, not in this line."** History belongs in the changelog file, never in the index. The Rule Promotion Log lives in its own files (see [Stage 7: Log](#stage-7-log)), not in the index.

Pointer-field semantics (`applied-as:`, `promoted-to:`, `superseded-by:`, and the deprecated `rule-as:`) are defined once, in [`references/lessons-schema.md`](../references/lessons-schema.md) § Pointer Fields — Authoritative Definition, and are not restated here.

This binds every mode below that writes a lesson file — Curate, Batch-Promote, Promote, and Capture — and is stated here once rather than restated per mode.

### Index shape gate

> [!gate] Run first in Curate, Batch-Promote, Promote and Capture, before any write: run `index_shape_preflight.py` as [`index-shape-gate.md`](../references/index-shape-gate.md) directs <!-- AUTO-MODE: critical -->

---

## List Mode (no arguments)

Read `{lessons_dir}/{lessons_index}` (the hub) and display its table. The hub is generated from lesson frontmatter — see [Lessons-Index Write Convention](#lessons-index-write-convention) — and stays under the Read-tool page cap by construction; the rest of the population lives in its overflow leaves and the Archive shards named in its `## Shards` directory line — see [`references/lessons-schema.md`](../references/lessons-schema.md) § Hub, Overflow Leaves and Archive Shards. To confirm the hub is current against lesson frontmatter, run `python {plugin_root}/scripts/generate_lessons_index.py --config {planwise_root}/config.yaml --check`.

If the file does not exist:

```
Lessons index not found at {lessons_dir}/{lessons_index}.
Run `/planwise init` to create the index, or check your config.yaml.
```

---

## Search Mode (`/planwise lessons <terms>`)

For each search term in `$ARGUMENTS`:

1. Use Grep to search YAML frontmatter in `{lessons_dir}/LL-*.md`:
   ```
   pattern: {term}
   path: {lessons_dir}
   glob: **/LL-*.md
   output_mode: files_with_matches
   ```
2. Intersect results across all search terms — files must match ALL terms (AND logic)
3. For each matching file, read the frontmatter and first line of each `## ` section

### Output Format

Present results as a table:

```
| ID | Title | Category | Severity | File |
|----|-------|----------|----------|------|
| LL-001 | Example Lesson Title | process | medium | [LL-001]({lessons_dir}/LL-001-DOC-ExampleTopic.md) |
```

After the table, include a 1-line summary of each lesson's key insight.

### No Results

If no lessons match, respond with:
- "No lessons found matching: {terms}"
- Suggest checking valid taxonomy values: `category` (anti-pattern, pattern, process), `domain` (from config.yaml abbreviations)
- Link to the index: `{lessons_dir}/{lessons_index}`

---

## Curate Mode (`/planwise lessons curate [--phase=categorize|promote|both]`)

**Purpose:** Keep the generated companion (`{lessons_dir}/00-Categorization-By-Domain.md`, regenerated by `generate_lessons_index.py --companion --write` from lesson frontmatter) in sync with the master index and track lessons promoted to permanent artifacts. Does NOT author new `LL-*` files. Run the [Index shape gate](#index-shape-gate) first.

### Pre-condition Gate

Verify `{lessons_dir}/00-Categorization-By-Domain.md` exists. If it does not, error:

```
Categorisation file not found at {path}. Run /planwise init to create it, or run `generate_lessons_index.py --config {config_path} --companion --write` to generate it from config.yaml.
```

Halt without modifying any files.

### Workflow

Curate runs two phases against the lesson set. **Phase 1** diffs the master index against the companion (`--companion --check --json`), reads uncategorised `LL-*` files in full, tags each lesson's frontmatter — the `domain:` bucket discriminator per `references/lessons-curate-workflow.md` §3.4, and its `origin:`, `promotion-target:` and `enforced-by:` keys, set by asking the Resolution Matrix and the check question defined in `references/lessons-schema.md` — and regenerates the companion; a lesson whose fix spans more than one target type is flagged as a split candidate. **Phase 2** finds `status: promoted`, lands each lesson whose content is verified present in its destination artifact (per lesson, by content, never per item by status) — reconciling `applied-as` and flipping status to `rule`/`applied` with a Rule Promotion Log row — and also heals any `documented` lesson that turns out to be fully owned by a backlog item forward to `promoted`. Optional file moves to `Archive/` require explicit user approval.

See `references/lessons-curate-workflow.md` for the binding step-by-step protocol (bucket selection algorithm, reporting format, anomaly detection, and constraint set).

### Argument Parsing

Parse `$2` for the `--phase=` flag:

| Value | Behaviour |
|-------|-----------|
| `--phase=categorize` | Run Phase 1 only |
| `--phase=promote` | Run Phase 2 only |
| `--phase=both` (default) | Run both phases sequentially |

If `$2` is absent or not a recognised `--phase=` value, default to `both`.

### Output

Chat report only (markdown summary with Phase 1 / Phase 2 / Anomalies sections per the reference doc's §6). The authoritative write scope — which files each phase writes, and what it writes to them — is the Write column of [`references/lessons-curate-workflow.md`](../references/lessons-curate-workflow.md) §1. It is deliberately not restated here: a restated list is a cache with no invalidation, and it drifts the moment either phase gains a write. Note that Phase 1 writes lesson frontmatter (`promotion-target:`, per §3.6) and Phase 2 writes lesson status/`applied-as`/`promoted-to:` — read the table rather than assuming lesson files are read-only. No new `LL-*` files are created (§7, Do Not Author Lessons).

Any phase that writes lesson frontmatter runs the generator afterward — see [Lessons-Index Write Convention](#lessons-index-write-convention).

---

## Batch-Promote Mode (`/planwise lessons promote-batch <scope> [--dry-run]`)

**Purpose:** Draft promotion **backlog items (BBs)** that bundle related `documented` lessons into self-contained promotion artifacts. Each BB plans the work of authoring one or more rules, checks, code fixes, or settings entries; rule creation happens later at BB execution time via `/planwise backlog`. This mode is the batched, deferred complement to the single-lesson `promote` mode below — the two are not duplicates. Run the [Index shape gate](#index-shape-gate) first.

### Pre-condition Gates

Both gates are binding. Halt without modifying any files if either fails.

**Gate 1 — Categorisation file must exist.** Verify `{lessons_dir}/00-Categorization-By-Domain.md` exists. If it does not, error with the same message used by Curate Mode:

```
Categorisation file not found at {path}. Run /planwise init to create it, or copy {plugin_root}/templates/categorization-by-domain.md and populate it from config.yaml.
```

**Gate 2 — the generated index must be current, and categorisation must be up to date.** Run:

```bash
python {plugin_root}/scripts/generate_lessons_index.py --config {planwise_root}/config.yaml --check --json
```

Read the JSON result's `drift` and `anomalies` lists. The gate passes on exit 0, or on exit 1 where every listed finding is a class `--write` never heals — `counter_ahead` (the on-disk counter sits above the true next id), `location-anomaly` (a lesson's directory disagrees with its status; the generator never moves a file), `superseded-dangling` or `superseded-cycle` (a `superseded-by:` pointer a person fixes) — per [`references/index-drift-audit.md`](../references/index-drift-audit.md) § Lessons — `generate_lessons_index.py --check`; any other finding is healable drift: tell the user to run `--write` (see [Lessons-Index Write Convention](#lessons-index-write-convention)), then re-run Gate 2.

A listed finding of class `legacy-shape` is never healable drift — plain `--write` refuses on it too (exit 2). Follow the [Lessons-Index Write Convention](#lessons-index-write-convention)'s refusal branch instead: print the line verbatim, say the index has not been migrated, and STOP.

See [`references/lessons-schema.md`](../references/lessons-schema.md) § The One-Writer Rule for what each exit code means generically. This gate also covers the categorisation-file companion: run `python {plugin_root}/scripts/generate_lessons_index.py --config {planwise_root}/config.yaml --companion --check --json` and read its `drift` list. A `missing-row` finding (with no `legacy-shape` present) means a lesson the index carries has no row in `{lessons_dir}/00-Categorization-By-Domain.md` yet — error with:

```
Lessons missing from categorisation file: {list of LL IDs}. Run /planwise lessons curate --phase=categorize first.
```

A `legacy-shape` finding means the companion has not been migrated to the generated shape — follow [`references/lessons-curate-workflow.md`](../references/lessons-curate-workflow.md) §7's legacy line instead, never diff it by hand.

### Workflow

The four-phase workflow (Resolve scope / Group lessons / Draft BBs / Write files) is specified in [references/lessons-promote-batch-workflow-Part-1-ResolveAndGroup.md](../references/lessons-promote-batch-workflow-Part-1-ResolveAndGroup.md) (Phases 1-2) and [references/lessons-promote-batch-workflow-Part-2-DraftAndWrite.md](../references/lessons-promote-batch-workflow-Part-2-DraftAndWrite.md) (Phases 3-4, BB structure spec, self-containment grep, decomposition mechanics, constraints). Do NOT duplicate Phase 1-4 content here — read the reference doc when entering batch mode.

### Argument Parsing

Parse the arguments after `promote-batch` for one scope argument and an optional `--dry-run` flag:

| Argument form | Resolves to |
|---------------|-------------|
| `--category=X` (X is a top-level `bucket.id` or sub-bucket id from `config.yaml: categorization`) | All `documented` lessons currently listed under that bucket or sub-bucket. Sub-buckets are first-class scope targets. |
| `LL-NNN,LL-NNN,...` (comma-separated) | Exactly those lessons |
| `--all-documented` | Every `documented` lesson across all buckets — likely produces multiple BBs |
| (no scope argument) | Prompt the user via `AskUserQuestion`; do NOT assume `--all-documented` | <!-- AUTO-MODE: critical -->

The `--dry-run` flag is orthogonal to scope. When present, the workflow short-circuits after Phase 2 — Phase 1 lesson-body reads STILL happen (full-body reads are required for grouping decisions), but Phases 3 and 4 are skipped. The grouping plan is reported to chat without writing any BB files.

### Output

New backlog-item files, the regenerated backlog index, and — at capture — modified lesson files. The authoritative write scope is the Write column of [Part-1 §1](../references/lessons-promote-batch-workflow-Part-1-ResolveAndGroup.md#1-inputs-and-outputs), with the capture-time lesson writes specified in [Part-2 §6.5](../references/lessons-promote-batch-workflow-Part-2-DraftAndWrite.md#65-capture-the-in-scope-lessons-archive-on-capture). As with Curate Mode above, it is deliberately not restated here. Under `--dry-run` the workflow short-circuits after Phase 2 and writes nothing.

Writes that touch a lesson file are followed by the generator — see [Lessons-Index Write Convention](#lessons-index-write-convention).

The single-lesson `promote <id>` mode below is preserved verbatim. Batch promotion is a parallel path, not a replacement.

---

## Promote Mode (`/planwise lessons promote <lesson-id>`)

**Purpose:** Promote a lesson to a Claude Code artifact (rule, skill, hook, or agent). Run the [Index shape gate](#index-shape-gate) first.

The promotion flows through these stages:

```
Locate → Read → Confirm → Generate → Update → Archive → Log
```

### Stage 1: Locate

Find the lesson file by ID:
```
Glob: {lessons_dir}/**/LL-{id}*
```

This searches both the working directory and Archive in one pass.

If not found, use a broad search to list all available lessons:
```
Glob: {lessons_dir}/**/LL-*
```

List all lesson IDs found and ask the user to confirm the correct one.

### Stage 2: Read

Read the lesson content and its `origin:`, `promotion-target:` and `enforced-by:` keys. When a key is missing, ask the Resolution Matrix and the check question in `references/lessons-schema.md`, and set the key. Then pick the artifact type from the table:

| Resolution | Artifact Type | Generated Location |
|------------|---------------|-------------------|
| A check a hook can run (`enforced-by: hook: …`) | Hook | `.claude/hooks/{name}.sh` |
| A convention with no possible check (`enforced-by: none: …`) | Rule | `.claude/rules/{name}.md` |
| Reusable workflow with steps | Skill | `.claude/skills/{name}/SKILL.md` |
| Delegatable role with constraints | Agent | `.claude/agents/{name}.md` |

Prefer the Hook row whenever the matrix names a matchable command shape. Any other lesson whose check is a test, a lint rule or a script, or whose target is `code`, `claude-md` or `settings`, has no generated artifact in this mode: route it through `/planwise lessons promote-batch`, which drafts a backlog item with a check deliverable.

### Stage 3: Confirm (REQUIRED — never skip) <!-- AUTO-MODE: critical -->

A lesson that carries `scripts:` can land only when each script has a place or is dropped. A script has a place when it, or the file that replaces it, exists at its destination, or when the artifact that Stage 4 writes replaces it. Name each script with its place in the prompt. For a script with no place, ask in the same prompt whether to drop that script: Stage 5 then deletes its only copy. When the user does not drop it, stop the promotion here and report it: nothing is written, and the lesson keeps its status and its folder.

Present to the user:
- Lesson ID and title
- Proposed artifact type (Rule, Skill, Hook, Agent)
- Proposed artifact name (kebab-case)
- Proposed file path
- Brief rationale for the classification
- The matched Resolution Matrix row, with the `origin:` value
- The `enforced-by:` answer, with the reason of a `none:` answer
- **On approval, the lesson file will also be moved to `{lessons_dir}/Archive/`** (Stage 6). Approving this prompt covers the artifact generation, the frontmatter flip, the archive move, and the Rule Promotion Log row.

Wait for user approval before proceeding.

**If rejected:** Ask if they want a different artifact type, or abort. The lesson remains in its current status.

### Stage 4: Generate

Create the artifact file at the approved location:

| Artifact Type | Location |
|---------------|----------|
| Rule | `.claude/rules/{name}.md` |
| Skill | `.claude/skills/{name}/SKILL.md` |
| Hook | `.claude/hooks/{name}.sh` |
| Agent | `.claude/agents/{name}.md` |

Check if the file already exists before writing. If it exists, ask the user to rename or merge. <!-- AUTO-MODE: critical -->

**Hook registration (BINDING for a Hook):** Register the hook in the project's `.claude/settings.json`, under `hooks`, for the event and the tool matcher the lesson names: one entry with a `matcher` and a `"type": "command"` hook whose `command` runs the generated script. Run the hook once against the lesson's failing example and confirm it fires. Run it once against the corrected example and confirm it stays silent. Show both results to the user. A hook that is written and never registered never runs. The settings write may prompt for permission. If it is denied, record the registration as owed and stop.

**Self-containment verification (BINDING — do not skip):** After writing the artifact, run the grep from [`references/artifact-self-containment.md` §4](../references/artifact-self-containment.md#4-mechanical-verification) against the produced file. The artifact body MUST inline every WRONG/CORRECT example, recipe, and verification command from the source lesson — no `see LL-NNN` / `per BB-NNN` cross-references in the rule body, agent definition, skill body, or hook script.

```bash
grep -rnE '(LL-[0-9]{3}|BB-[0-9]{3})' {generated-artifact-path}
# MUST return zero matches.
```

If grep returns matches, revise the artifact to inline the cited content and re-run the grep. Do NOT proceed to Stage 5 (Update Frontmatter) until the grep returns zero. The `applied-as:` and Rule Promotion Log entries written in Stage 5 and Stage 7 ARE permitted to carry the `LL-NNN` reference — those are bookkeeping artifacts whose purpose is traceability.

**Native-tool promotion check (BINDING — do not skip):** Also check the artifact body for any instruction that tells an agent to run a shell command against files. If a native tool (`Read`/`Grep`/`Glob`/`Edit`) covers the same act, repoint the instruction to name the native tool call instead. A command counts as flagged only when it sits in command position — the thing an agent is told to run now, or a shell shape a template hands future agents to copy — not when the same word appears in ordinary prose or inside a legitimate pipeline. Exempt any command whose input is not a file tree (git output, a database, an interpreter, or the filesystem itself: `git`, `python`, `psql`, `yq`, `wc -l`, `mkdir`, `mv`) and any build/test/lint invocation — those are correct shell and must never be flagged.

```bash
grep -nE '\b(grep|cat|sed -n|find|cd)\b' {generated-artifact-path}
# Inspect each hit in context: repoint it to the equivalent native tool call unless it
# falls in an exempt class above, or the word appears in prose rather than as a command
# an agent is told to run.
```

If a hit needs repointing, edit the artifact before proceeding to Stage 5.

The artifact write itself may prompt for permission; if denied, record what was written and stop rather than retrying the write.

### Stage 5: Update Frontmatter

For a lesson that carries `scripts:`, check the files before the edit. Each script that the user did not drop, or the file that replaces it, exists now at its place of Stage 3. When one is missing, stop here and report it with the path of the new artifact: the lesson keeps its status and its folder.

Edit the lesson file's YAML frontmatter:

| Field | Value |
|-------|-------|
| `status` | `rule` (for a rule, skill or agent) or `applied` (for a hook) |
| `applied-as` | Path to generated artifact (relative to project root) |
| `promoted-date` | ISO date: YYYY-MM-DD |
| `origin` | The value Stage 2 set, when the lesson lacked the key |
| `enforced-by` | The value Stage 2 set, when the lesson lacked the key, written double-quoted as `templates/lesson.md` shows |

For a lesson that carries `scripts:`, then run `python "{plugin_root}/scripts/lesson_scripts.py" --config "{planwise_root}/config.yaml" --lesson LL-{NNN} --detach`. It deletes the whole folder, dropped scripts included, and removes the `scripts:` entries. The landed artifact is now the canonical copy.

### Stage 6: Archive

Move the promoted lesson to the Archive folder to keep the working directory clean.

1. Create Archive directory if it does not exist:
   ```bash
   mkdir -p "{lessons_dir}/Archive"
   ```

2. Move the lesson file:
   ```bash
   mv "{lessons_dir}/LL-{NNN}-{Domain}-{Name}.md" "{lessons_dir}/Archive/"
   ```

3. Run the generator; the File column follows the file — no hand-edited link.

Skip if the file is already in `Archive/`.

A `Scripts/LL-{NNN}/` folder does not move. Its paths are relative to `{lessons_dir}` and stay valid.

### Stage 7: Log

Append a row to the promotion-log file for the lesson's id with:

```
python {plugin_root}/scripts/promotion_log.py --config {planwise_root}/config.yaml --lesson LL-{NNN} --artifact "…" --file "…"
```

The script resolves the append target — which of the five files — as a pure function of the lesson id (see [`references/lessons-schema.md`](../references/lessons-schema.md) § Promotion-Log Contract for the id ranges and file list), refuses a duplicate `(lesson, artifact)` tuple, and prints the regenerate command. A missing Archive century file is created on first use when its hub-side sibling exists; only a missing hub-side file is refused, naming the command that creates it — never hand-create either file.

If the writer exits 1 with a `REFUSED:` line because the index is still hand-authored, print the line verbatim, say the index has not been migrated, and STOP. The [Index shape gate](#index-shape-gate) should have caught this, so run it.

The lesson's `Status` cell in the generated index follows from Stage 5's frontmatter flip the next time the generator runs — run it. No separate header bump: the generator writes its own `Generated:` line.

Then check that every landed lesson has its log row and that no lesson gained a deprecated `rule-as:` key:

```
python {plugin_root}/scripts/parse_lessons.py --config {planwise_root}/config.yaml --pointer-check
```

Read its finding lines on exit 1 and on exit 3. A finding for the lesson this promotion landed stops the run: name each such line to the user. Name a finding for any other lesson as pre-existing, and go on. On exit 1 with no finding line, the check could not read a lesson or log file: name its `Error:` line and stop. On exit 3, also print the not-run line. [`references/lessons-schema.md`](../references/lessons-schema.md) § Promotion-Log Contract defines the output and the exit codes.

### Promotion Error Handling

| Failure | Recovery |
|---------|----------|
| Lesson file not found | Check `{lessons_dir}/LL-{NNN}*` then `{lessons_dir}/Archive/LL-{NNN}*`. Use Glob `{lessons_dir}/**/LL-*` to list all. |
| Ambiguous artifact type | Present options to user and let them choose |
| Artifact file path conflict | Check if file exists; ask user to rename or merge |
| Lesson frontmatter edit fails | Use Edit tool manually on the YAML frontmatter block |
| Index update fails | Append the row with `python {plugin_root}/scripts/promotion_log.py --config {planwise_root}/config.yaml --lesson LL-{NNN} --artifact "…" --file "…"` (see [`references/lessons-schema.md`](../references/lessons-schema.md) § Promotion-Log Contract); re-run the generator once the lesson file itself is correct |

---

## Capture Mode (`/planwise lessons capture`)

Capture a lesson during an active session while context is fresh. Run the [Index shape gate](#index-shape-gate) before Step 4 writes anything.

### Step 1: Identify

From the current session context, determine:
- What went wrong or what was learned
- Domain (infer from files being worked on, or ask user)
- Technology and language involved
- Severity assessment (high/medium/low)

Read domain abbreviations from `config.yaml` (`abbreviations` and `lesson_abbreviations` sections) to present valid domain options.

### Step 1a: Session scripts

Enumerate the script files this session wrote before drafting anything:

```bash
python "{plugin_root}/scripts/session_scripts.py" --config "{planwise_root}/config.yaml" --session "{session id}" --scratchpad "{session scratchpad}" --project-root "{project root}"
```

`{session scratchpad}` is the `Scratchpad directory:` line of the environment block. `{session id}` is the current session id, as the skill's Argument Forwarding table shows it. The `--config` flag adds the folders of `lessons.script_dirs`, and `--session` fills the `{session}` part of an entry. Add a second `--project-root` for a nested repository this session wrote in. `MISSING:` means nothing was written there; continue. `REFUSED` with no table means that the script could not read the config: fix it and run the command again. `BAD RECORD:`, or `UNREADABLE:` with the path of a lesson file or folder, means that a captured script may show no lesson: repair the lesson and run the command again. An unattended run captures nothing then, and names the lesson and the reusable-shaped scripts in the summary. Skip a row whose `Attached` column holds only a lesson id: an earlier pass captured it. `LL-NNN (changed)` marks a script that LL-NNN was captured from and that changed since. An unattended run skips such a row too, and names it in the summary. In a session with the user, present it with the other rows: a kept one becomes a new lesson. Skip a file that the session made as a deliverable, such as an output of a task or of a backlog item: it stays in the project. Never capture a script while it holds a credential, because the attached copy is committed. The `secret` flag marks the common forms only, so read each script before you attach it. Present the other rows and classify each one:

| Class | Meaning | Action |
|---|---|---|
| THROWAWAY | a probe, a one-off check, a fixture builder | leave it where it is; no lesson |
| REUSABLE | solves a job this project will meet again | capture a lesson with the script attached |
| FEATURE-CANDIDATE | could become a shipped feature | capture a lesson with the script attached and say so in `## Session Script` |

<!-- AUTO-MODE: convenience -->
<!-- Default: per references/auto-mode-policy.md § Inference Defaults, row "Session-script capture (lessons.md Capture Mode Step 1a)". -->
Ask: "Which of these scripts are worth keeping? (THROWAWAY / REUSABLE / FEATURE-CANDIDATE per row)". For each kept row, run Steps 2-4 once with the draft pre-seeded: `category: pattern`, `promotion-target: [code]`, and a `## Session Script` section filled from the row (purpose, exact invocation, the flagged hardcoded inputs, the classification, the investigation ask). Leave `scripts:` out of the draft: the attach command of Step 4 writes it. Set `origin:` and `enforced-by:` as Step 2 directs. The `Reusable-shaped` column is a hint for the draft, never the decision. In Auto Mode and in a backlog loop the policy row decides the capture: ask neither this question nor the Step 3 question for a script lesson, and go from Step 2 to Step 4.

### Step 2: Draft

> [!important] Inline the content the capture depends on
> When a lesson's value rests on specific content — the block it will later promote, the evidence behind the finding, an exact spec, the failing command and its output — **paste that content into the lesson verbatim**. A pointer (a session reference, a scratch file, a path) is welcome *alongside* the inlined content for context or provenance, but it must NOT be the *sole* carrier of the substance: the lesson must stay promotable and usable if that source becomes unavailable.
> - **Inline:** the verbatim WRONG/CORRECT example, the failing command + its output, the exact before/after, the spec to promote.
> - **Reference-only is acceptable** for: large, stable in-repo files that will still exist later AND are not the unique carrier of the lesson's substance.
> - **Durability test:** "If this session's scratch and the originating repo vanished tomorrow, could someone promote this lesson from the file alone?" If no, inline more.
>
> This is a different concern from shipped-artifact self-containment (`references/artifact-self-containment.md`, which strips internal identifiers out of a promoted artifact) — here the goal is that the lesson itself carries its own substance so it survives to be promoted.

> [!tip] Prefer single-purpose lessons, and ask the Resolution Matrix first
> Building on the inlining principle above — once the substance is pasted in, keep each lesson's promotion scope to **one target type** (`rule`, `code`, `claude-md`, `agent`, `skill`, or `settings`). Pick the type by asking the Resolution Matrix in `references/lessons-schema.md`: whose artifact failed? Record the matched row as `origin:`. Then answer its check question, "What fires when this failure recurs?", as `enforced-by:`. Never pick the type from the lesson's markup: a lesson that shows code examples and a `MUST`/`NEVER` callout can take any target. When a single insight genuinely spans multiple target types, capture **2+ small, cross-linked lessons** instead of one coarse lesson — inlined, single-purpose lessons are easier to promote cleanly than one that tries to cover several targets at once.

Create a candidate lesson with pre-filled YAML frontmatter:

```yaml
---
id: LL-{next-available}   # derived in Step 4, never read from the index counter
title: {auto-generated from context}
date: {today}
source: {current session reference}
category: {inferred: anti-pattern | pattern | process}
severity: {inferred: low | medium | high}
language: [{inferred}]
technology: [{inferred}]
domain: [{inferred domain abbreviation}]
status: documented
applied-as: null
promotion-target: [rule|code|claude-md|agent|skill|settings]   # one or more target types; multi-value = coarse / split-candidate
origin: {planwise | owned-tool | foreign-tool | model-call | own-rules | own-code | other}   # the matched Resolution Matrix row
enforced-by: "{kind}: {what fires when this failure recurs}"                                # or "none: {one-line reason}"; quoted, because the value holds a colon; kinds are lesson_check_kinds in config.yaml
# promoted-to:                                                  # owning backlog item id(s), e.g. BB-{NNN}; set at capture-archive
# scripts:                                                      # Scripts/LL-{NNN}/{name}; set by lesson_scripts.py --attach for a script lesson
---
```

### Step 3: Approve

Present the draft to the user:
- Show pre-filled frontmatter and draft Context/Lesson/Applies To sections
- **Self-containment check:** confirm the draft inlines every block, example, or command output the lesson depends on — a reference may add context, but the substance required to promote it later is pasted in, not only linked. (Apply the durability test in Step 2.)
- **Resolution check:** show the matched Resolution Matrix row, the `origin:` value and the `enforced-by:` answer. Show the reason of a `none:` answer, so the user can reject it.
- Ask: "Capture this lesson? (approve / edit / skip / approve + report upstream)" <!-- AUTO-MODE: critical -->
  - **approve + report upstream:** writes the local lesson first, same as plain approve (Step 4, unchanged — the consumer keeps their own record regardless), then passes the draft to `references/feedback-submission.md` to submit it upstream. Recommend this option, and list it first, when the draft's `origin:` is `planwise`: the Resolution Matrix sends every planwise lesson upstream. Surface this option prominently when the draft's `technology:`/`domain:` frontmatter carries a planwise-ish token, but it is ALWAYS selectable — a non-match never hides it, and no heuristic decides on the user's behalf.

### Step 4: Write

If approved:

> [!gate] Derive the next ID — never read it from the generated counter
> The hub's `**Next available ID:**` line is `max(derived + 1, the counter already on disk)` — a forward-only floor, never a source of which ids are known — and its only writer is the generator, run in step 5 below. Derive the true value directly instead:
>
> ```bash
> python "{plugin_root}/scripts/parse_lessons.py" --config "{planwise_root}/config.yaml" --next-id
> ```
>
> It prints `LL-{NNN}` computed from the union of the working lessons directory, `Archive/`, and the index; the stated counter is not an input. The union also reads the lessons folders of the other linked worktrees. The printed id may therefore exceed this tree's counter line. The command then writes a `Note:` line to stderr that names this tree's own next id. Compare that id, not the printed one, with the counter line, because the linked-worktree gap is not drift. If this tree's own value differs from the counter line, report the gap rather than silently correcting it — some lesson was authored off this path, and its categorisation entry may carry its own gap. `/planwise doctor` Stage 13 surfaces this drift on its next run.

1. Take `{NNN}` from the `--next-id` command above; take the lesson file template from `templates/lesson.md`
2. Determine `{Domain}` from the first value in the `domain:` field
3. **Assert `{NNN}` is unused, in BOTH directories, immediately before writing.** Glob `{lessons_dir}/LL-{NNN}-*.md` and `{lessons_dir}/Archive/LL-{NNN}-*.md`. This Glob covers the current tree only. A hit means a concurrent session claimed the ID between derivation and write. FAIL LOUD and STOP — never overwrite, and never silently pick the next free number, because the draft's frontmatter `id:` and any cross-reference already written into the body still name `{NNN}`:
   ```
   Lesson ID collision: LL-{NNN} already exists at {path}.
   The draft was not written. Re-run `/planwise lessons capture` to re-derive the ID.
   ```
4. Write file: `{lessons_dir}/LL-{NNN}-{Domain}-{Name}.md`
5. Run the generator (`python {plugin_root}/scripts/generate_lessons_index.py --config {planwise_root}/config.yaml --write`); append the changelog entry with `python {plugin_root}/scripts/lessons_changelog.py --config {planwise_root}/config.yaml --append "…"` (see [Lessons-Index Write Convention](#lessons-index-write-convention)). The generator refuses a legacy index with exit 2 `legacy-shape`. The changelog writer refuses it with exit 1 and a `REFUSED:` line, not exit 2. The companion (`00-Categorization-By-Domain.md`) regenerates separately, with `--companion --write`, when the lesson's `domain:` changes a bucket's membership. Two files that still end up claiming one id despite step 3's check make `--write` refuse (exit 2, `duplicate-id`) rather than pick one — it names both.
6. For a script lesson: attach the file, then prove the agreement:
   ```bash
   python "{plugin_root}/scripts/lesson_scripts.py" --config "{planwise_root}/config.yaml" --lesson LL-{NNN} --attach "{source path}"
   python "{plugin_root}/scripts/lesson_scripts.py" --config "{planwise_root}/config.yaml" --check --lesson LL-{NNN}
   ```
   `--attach` copies the file and writes the lesson's `scripts:` list. `--check` must exit 0. A `REFUSED:` line means the write did not happen: fix the cause and re-run; never copy the file or edit the list by hand. When the attach stays refused, undo this capture: delete the lesson file that this step wrote, do item 5 again, and name the script in the summary as not captured.

### Step 5: Skip

If skipped, discard the draft. No file is written.

---

## Lesson Status Lifecycle

Lessons graduate through a branching set of seven statuses. The value list is declared once, as `lesson_statuses:` in `config.yaml` beside the backlog `statuses:` (declarative — the workflows below match the literals as written; the template's comment records the decision):

```
                  ┌─ single-lesson promote / already-landed ──────────────────────┐
                  │                                                                ▼
   documented ────┤                                                          applied | rule
                  │                                                                ▲
                  └─ promote-batch (fully captured into backlog item[s]) ─→ promoted ┘
                         (archive-on-capture)                    (curate --phase=promote:
                                                                  content verified present → land)

   promoted ─→ orphaned    (owner closed without landing this content)
   orphaned ─→ promoted    (re-bundled into a new owning item)

   documented | orphaned ─→ superseded    (a newer lesson replaces it; user-directed)

   documented | promoted | orphaned ─→ discarded    (its owner closed with the decision not to land it; final)
```

- `documented → applied | rule` directly: single-lesson promote, or a lesson already landed at capture time (capture and landing simultaneous; never enters `promoted`).
- `documented → promoted`: promote-batch, when every fragment is owned by a drafted backlog item (archive-on-capture).
- `promoted → applied | rule`: curate `--phase=promote`, when its content is verified present in the destination artifact (landing).
- `promoted → orphaned`: the owning backlog item closed without this content ever landing, and no other live item owns it.
- `orphaned → promoted`: re-bundled into a new owning backlog item.
- `documented | promoted | orphaned → discarded`: the owning backlog item closed with the decision not to land the lesson. The state is final. Set it with `scripts/flip_lesson_status.py`.
- `documented | orphaned → superseded`: a newer lesson replaces it, and the user directs the change. Follow [the supersede procedure](../references/lessons-curate-workflow.md#46-supersede-a-lesson-user-directed).

| Status | Meaning |
|--------|---------|
| `documented` | Captured; not yet owned by any backlog item. |
| `promoted` | Fully captured into actionable backlog item(s); archived; awaiting landing; the backlog item is the live owner. **archived ≠ landed.** |
| `orphaned` | Owner closed without landing this content; no live owner. Work-surfacing: resurfaces ahead of `documented` in the next promotion pass. |
| `applied` | Lesson has been manually applied in practice (proven useful) |
| `rule` | Lesson promoted to a Claude Code artifact |
| `superseded` | Replaced by a newer lesson that its `superseded-by:` key names. |
| `discarded` | Owner closed with the decision not to land it. Final and archived, so no promotion pass takes it up again. `promoted-to:` names the item that records the decision. |

The fifth status, `orphaned`, covers content that was fully captured into an owning backlog item, but where that item closed without the content ever landing and no other live item owns it. `orphaned` is a work-surfacing state, not a resting one — it sorts ahead of `documented` in the next batch-promotion scope resolution rather than hiding inside `documented`. Pair it with an `owner-anomaly:` frontmatter key carrying the evidence: which owner closed, what grep proved the content absent, and the date.

### Promotion Criteria

Promote a lesson when ANY of these apply:
- Severity is `high`
- Lesson recurs 2+ times across different sessions or domains
- Lesson addresses a class of problems (not just one instance)

---

## Search Tips

- Search is case-insensitive against YAML frontmatter
- Multiple terms narrow results (AND logic)
- Common searches: `/planwise lessons python`, `/planwise lessons anti-pattern`, `/planwise lessons high`
