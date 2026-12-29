---
description: The Lessons Learned index's generated contract — column layout, hub/overflow/Archive-shard membership and budgets, the changelog and promotion-log file contracts, status meanings, naming, the Pointer Fields definition, the promotion-target definition, the Resolution Matrix, the `enforced-by:` answer, the title cap, and the one-writer rule. Every consumer of the generated index defers here.
consult-when: Reading or changing the generated lessons index — column layout, hub/overflow/Archive shards, counter, status meanings, Pointer Fields, one-writer rule — or deciding a lesson's promotion-target, origin (Resolution Matrix) or enforced-by answer
---

# Lessons Schema

The lessons index (`{lessons_dir}/00-Index-LessonsLearned.md`) is a regenerated build artifact. Lesson-file frontmatter is the single source of truth; nothing is ever hand-edited into the index. This reference documents what `scripts/generate_lessons_index.py` actually produces, read from the shipped script rather than from any decision record — a rule authored from a decision table asserts what the decision said, not what shipped.

## Index Format

The generated hub, every overflow leaf, and every Archive shard render the same 10-column table:

```
| ID | Title | Category | Severity | Language | Technology | Domain | Source | Status | File |
```

The header block sits above the table with no `## Master Table` heading — a generated hub carries no such heading at all:

```
Generated: {YYYY-MM-DD}
**Next available ID:** LL-{NNN}

```

The counter is `max(derived_next, the counter value already on disk)`, where `derived_next` comes from the id-scan the generator itself performs. The on-disk value is read only as a floor, never as a source of which ids are known, which makes the counter forward-only: retiring the highest-numbered lesson file lowers `derived_next`, but the next `--write` still floors at the value already shipped, so the counter itself never moves backward. A `--check` run reports an on-disk counter below the derived value as `stale-counter` drift, and one above it as a `counter_ahead` anomaly (an id may have been retired) — never as a healing target. The generator is the counter's only writer.

Two fixed footer pointers close every generated file:

```
[Changelog](00-Changelog-LessonsLearned.md)
[Promotion Log](00-PromotionLog-LessonsLearned.md)
```

Both filenames are derived from the hub's own configured name, never hardcoded — a project with a custom `index_files.lessons` gets footer pointers that agree with it. **The generator never writes either file.** It renders the two links and stops.

The `File` cell is `[NNN](relative path)`, computed from the directory of the generated file the row is rendered into. The same lesson file therefore renders a different relative path depending on which generated file holds the row — a hub row's path is relative to the lessons directory, an Archive-shard row's path is relative to its `Archive/` subdirectory.

## Hub, Overflow Leaves and Archive Shards

Hub membership is decided by frontmatter `status:` alone — `documented` or `orphaned` — **never** by which directory a file sits in. A lesson whose directory disagrees with its status (a hub-status lesson filed under `Archive/`, or a non-hub-status lesson left at top level) is reported as a `location-anomaly` and still routed by its status.

Every other status shards to an Archive century file by `(id - 1) // 100`, zero-indexed: ids 1-100 to one shard, 101-200 to the next, and so on.

| Family | Filename shape | Budget |
|---|---|---|
| Hub | `00-Index-LessonsLearned.md` | 12,500 tokens |
| Hub overflow leaf | `00-Index-LessonsLearned-{min}-{max}.md` (zero-padded ids) | 12,500 tokens, same family as the hub |
| Archive shard | `Archive/Index-LessonsLearned-{min}-{max}.md` | 22,000 tokens |

The hub-family budget is `HUB_TOKEN_BUDGET`; the Archive-shard budget is `READ_TOKEN_WARN`. Both are measured the same way: `_shipped_bytes` counts UTF-8 bytes plus one byte per line (the CRLF worst case), and that byte count is converted to tokens at `MEASUREMENT_BASIS` — `read_limits.estimate_tokens` at its default ratio, `DEFAULT_BYTES_PER_TOKEN = 2.6` bytes/token. Every file entry in a `--json` report carries its own `budget` and `page_cap_ratio`.

An overflow leaf exists only when the hub-family content will not fit one file under budget; each leaf carries a continuation backlink to the others in the same family. Every generated file's non-table content — the footer pointers, a `## Shards` directory line, a header cell, a continuation backlink — is compared as a whole against a fresh render on `--check`; a mismatch there (with no row-level cause) reports as `stale-wrapper`.

## Changelog Contract

`00-Changelog-LessonsLearned.md` opens with a backlink to the hub (`[← 00-Index-LessonsLearned.md](00-Index-LessonsLearned.md)`), then `## Entry N` sections newest-first. Numbers are stable and ascend from the oldest entry, so the headings descend top to bottom and a number never changes once assigned. Cite an entry by its date or heading text. An archive part, when the current file grows past its budget, is linked both ways. The current entry replaces the previous value:

> **"Replace the previous value — do not preserve it. History belongs in a changelog file, not in this line."**

The generator's own footer-pointer contract governs this file's *name*, not its *content* — the generator emits the `[Changelog](...)` link and never creates, bootstraps, or writes to the changelog file itself. (This differs from the backlog generator's `--write` path, which bootstraps a missing changelog with a one-line header the first time; the lessons generator's `_cmd_write_lessons` has no equivalent step.) The changelog exists on disk because the installer seeds it (`copy_seed_files` / `_seed_lessons_index`) and because curate/promote-batch workflows append entries to it with `lessons_changelog.py`. `lessons_changelog.py --append` is the guarded writer for a new entry — it assigns the next `## Entry N` (never renumbering an existing one) and refuses text outside any `## Entry` section, naming the file and line; `--split` re-packs a file that has grown over budget into the archive part and, past its own cap, `-Part-NN` continuations, with byte-exact backups.

## Promotion-Log Contract

The promotion log is **five files**, not one. Lessons 201 and above append to the hub-side file; 1-200 split by century, and the first century splits further because it runs too large for one file:

| File | Lesson ids |
|---|---|
| `Archive/PromotionLog-LessonsLearned-001-050.md` | 1-50 |
| `Archive/PromotionLog-LessonsLearned-051-075.md` | 51-75 |
| `Archive/PromotionLog-LessonsLearned-076-100.md` | 76-100 |
| `Archive/PromotionLog-LessonsLearned-101-200.md` | 101-200 |
| `00-PromotionLog-LessonsLearned.md` | 201 and above |

The append target is a pure function of the lesson id alone. Each file opens with a backlink to the hub; the hub-side file additionally lists the two-way links to every Archive part. The table is 4 columns (`Date | Lesson ID | Artifact Created | File`), and an append deduplicates by the `(lesson id, artifact)` pair, both sides whitespace-trimmed before the comparison. `promotion_log.py` is the guarded writer, invoked as:

```
python {plugin_root}/scripts/promotion_log.py --config {planwise_root}/config.yaml --lesson LL-{NNN} --artifact "…" --file "…"
```

It routes through `migrate_lessons_support.log_destination`, refuses a duplicate `(lesson, artifact)` tuple and a malformed cell, and preserves the target file's own line endings. A missing Archive century file whose hub-side sibling exists is created on first use, with the hub's `Parts:` listing updated to name it. An append into an existing century file also repairs a stale or missing hub listing in the same backed-up write. That append reads the hub to check its `Parts:` listing, so a hub that cannot be read (for example, not valid UTF-8) refuses the append with REFUSED and writes nothing, the same as century-file creation and a duplicate-row repair do. Only the hub-side file itself missing is refused, naming the command that creates it.

`parse_lessons.py --pointer-check` reads the log back against the lessons. Clause (a): every lesson whose status is `applied`, `rule` or `promoted` and whose `applied-as:` holds a landed value, which is neither `null` nor only a `PENDING:BB-{NNN}` marker, has at least one row in the file `log_destination` names for its id. Presence is checked per lesson, not per `(lesson, artifact)` pair, because a landed value can name a file that was later renamed or split. Clause (b): no lesson carries a `rule-as:` frontmatter key that its file did not carry at the base revision. A body line that starts with `rule-as:` does not count on either side. The base is `HEAD` unless `--base REV` names another, and a file moved to `Archive/` since the base keeps its key. Each finding prints as `LL-{NNN}`, a tab, `no-log-row` or `adds-rule-as`, a tab and the lesson path, followed by one `Pointer check:` summary line. Exit 0 means clean. Exit 1 means a finding, or a lesson or log file that cannot be read. Exit 3 means a clause did not run, because the hub-side log file is missing, the lessons folder is not in a git work tree or holds no tracked file at the base, or the base names no commit.

```
python {plugin_root}/scripts/parse_lessons.py --config {planwise_root}/config.yaml --pointer-check
```

> [!binding] The append-target function is `migrate_lessons_support.log_destination`; `promotion_log.py` is its writer
> `generate_lessons_index.py` still computes only the hub-side filename (`_promotion_log_filename`, `00-PromotionLog-{X}{suffix}`) and, exactly like the changelog, never writes to any promotion-log file — confirmed directly in `_cmd_write_lessons`, which stages no promotion-log content. The generator's footer-pointer contract governs the file's *name*, never its *content*. The century-boundary routing this contract describes lives in `migrate_lessons_support.log_destination(lesson_id, naming)`, a pure function of the id alone; `promotion_log.py` is the one script that calls it to append a row.

## Status Definitions

The value list is declared in `config.yaml` as `lesson_statuses:` (beside the backlog `statuses:`); this table defines what each value means.

| Status | Meaning |
|--------|---------|
| `documented` | Captured; not yet owned by any backlog item. |
| `promoted` | Fully captured into actionable backlog item(s); archived; awaiting landing; the backlog item is the live owner. **archived ≠ landed.** |
| `applied` | Lesson applied to improve a process or pattern |
| `rule` | Lesson promoted to a `.claude/` artifact |
| `orphaned` | Content was fully captured into an owning item that has since closed without landing it, and no live item currently owns it. Work-surfacing: resurfaces ahead of `documented` in the next promotion pass. |
| `superseded` | Replaced by a newer lesson that its `superseded-by:` key names. Routed to an Archive shard, never the hub. Only a `documented` or `orphaned` lesson takes it. A `promoted`, `applied` or `rule` lesson keeps its status. |
| `discarded` | The owning backlog item closed with the decision not to land the lesson. The state is final. Routed to an Archive shard, never the hub. Only a `documented`, `promoted` or `orphaned` lesson takes it. `promoted-to:` names the item that records the decision. |

`applied` and `rule` are the two terminal ("landed") statuses; they differ only in *what kind* of artifact absorbed the lesson, never in which pointer field records it — see Pointer Fields below, where `applied-as:` is the single artifact pointer for both. `discarded` is final but not landed, so it takes no `applied-as:` value and no promotion-log row.

## Quick Reference

Adapted from the seed for the generated shape — the `Create new lesson` row no longer names a fixed ID, since the counter is now generated, and the template lives in a sibling file rather than "below":

| Action | How |
|--------|-----|
| Find lessons by tag | `/planwise lessons python regex` |
| Find by domain | `/planwise lessons myproject` |
| Find by category | `/planwise lessons anti-pattern` |
| List all lessons | `/planwise lessons` (no arguments) |
| Create new lesson | Use `templates/lesson.md`; the next ID is the hub's generated `**Next available ID:**` line |

## Naming Convention

**Format:** `LL-{NNN}-{Domain}-{Name}.md`

| Component | Description | Example |
|-----------|-------------|---------|
| `LL` | Lessons Learned prefix | LL |
| `{NNN}` | Global sequence number (zero-padded to 3 digits) | 001, 023 |
| `{Domain}` | Abbreviation from config.yaml (`abbreviations` + `lesson_abbreviations`) | DOC, TOOL |
| `{Name}` | PascalCase descriptive name | QueryFilterTranslation |

## Archive

A lesson is moved to `Archive/` when **fully captured** — either single-promote (→ `applied`/`rule`) or promote-batch (→ `promoted`). A `discarded` lesson moves there too. Archived lessons remain searchable via `/lessons <terms>` (search globs recurse into `Archive/`). A lesson's `Scripts/LL-{NNN}/` folder does not move with the lesson. Its paths are relative to `{lessons_dir}`, so they stay valid from either directory.

**Location:** `{lessons-dir}/Archive/`

## Pointer Fields — Authoritative Definition

Four frontmatter fields answer four different questions. This table is the single source of truth for their meaning; every other document that mentions them defers here rather than restating the semantics.

| Field | Answers | Value form | Written when |
|-------|---------|-----------|--------------|
| `promoted-to:` | **Who owns the work?** | Backlog item id(s) — `BB-{NNN}`, listing every owner when a lesson decomposed across several items | At capture-archive, when the lesson becomes owned |
| `applied-as:` | **Where did it land?** | Path(s) to the artifact(s) actually created — a scalar, or a YAML list when a lesson landed in several files | At landing, replacing `null` or a `PENDING:BB-{NNN}` marker |
| `superseded-by:` | **What replaced this lesson?** | One lesson id — `LL-{NNN}` | When a newer lesson replaces it |
| `scripts:` | **What session artifacts does this lesson carry?** | YAML list of paths relative to `{lessons_dir}` — `Scripts/LL-{NNN}/{name}`; unlike `applied-as:`, never project-root-relative | At capture, by the attach writer; removed at landing by the detach writer |

`applied-as:` is the artifact pointer for **both** terminal statuses (`rule` and `applied`) — the `status:` field, not a second pointer key, records which kind of landing it was.

A replaced lesson takes one of two routes. A `documented` or `orphaned` lesson takes the `superseded` status, which keeps it out of the hub, and names its replacement in `superseded-by:`. A `promoted`, `applied` or `rule` lesson keeps its status and gains only the pointer.

The index shows the pointer after the status (`rule, superseded by LL-{NNN}`), or alone when the status is `superseded`. `--check` reports `superseded-dangling` for a pointer that names no lesson file, and for a `superseded` lesson with no pointer. It reports `superseded-cycle` for pointers that lead back to a lesson already on the path. Neither one stops `--write`.

> [!constraint] `rule-as:` is deprecated — read it, never write it
> An older scheme inverted these two fields: `applied-as:` held the owning backlog item and a separate `rule-as:` held the artifact. That scheme is superseded. Tooling MUST still **read** `rule-as:` so pre-existing lessons keep resolving, but MUST NOT **write** it, and MUST NOT treat its presence as an error.
>
> Migrating a legacy lesson is a **value remap between two keys, not a key rename**: the artifact path moves from `rule-as:` into `applied-as:`, and whatever `applied-as:` previously held (an owning backlog item) moves into `promoted-to:`, normalised to id form, since a stored path to a backlog item breaks as soon as that item is archived. Preserve a list-valued pointer as a YAML list; do not flatten it to a delimited string.
>
> WRONG — relabel one key and call it migrated:
> ```yaml
> status: rule
> applied-as: {backlog-dir}/BB-{NNN}-{SB}-{Domain}-{Topic}.md   # still the OWNER, now under the artifact key
> ```
> CORRECT — remap the values, then drop the legacy key:
> ```yaml
> status: rule
> applied-as: references/{artifact}.md §{N}                      # the artifact
> promoted-to: BB-{NNN}                                          # the owner
> ```

## Promotion Target — Authoritative Definition

`promotion-target:` names the kind of artifact the lesson's fix becomes. This table is the single source of truth for the values. The `Lands as` column gives the terminal status the lesson takes when its fix lands, and Status Definitions defines both statuses.

| Value | The fix becomes | Lands as |
|-------|-----------------|----------|
| `rule` | A convention a model reads: a rule file, or a reference document the project treats as its rule surface | `rule` |
| `code` | A change to a file the project executes: source, script, test, lint rule or hook. Never a comment alone | `applied` |
| `claude-md` | Durable project-wide guidance in `CLAUDE.md` | `rule` |
| `agent` | A delegatable role definition | `rule` |
| `skill` | A reusable multi-step procedure | `rule` |
| `settings` | A permission or config entry in a settings file | `applied` |

No other value is valid, with one exception. A lesson with `origin: planwise` has no artifact target in the project, because the fix belongs to the plugin. It carries `promotion-target: []`, the one spelling of "n/a". An absent key and an empty value are not that spelling. `[]` on any other origin is not valid. A reference document is a `rule` target, not a value of its own.

A `code` lesson names its provenance, which is the file that needs the fix, and its regression test.

More than one value marks a split candidate. A `rule` target with a named check is one target plus an `enforced-by:` answer, not two targets.

The target follows from the Resolution Matrix, never from the lesson's markup. A callout or a code block in the lesson body does not decide it.

## Resolution Matrix

Ask the rows in order, and the first row that matches decides. `origin:` records the matched row.

| Origin | Ask | Resolution | Usual target |
|--------|-----|------------|--------------|
| `planwise` | Did a planwise handler, script, reference or template fail? | Report it with `/planwise feedback`, and keep the local lesson | n/a: the fix belongs to the plugin |
| `owned-tool` | Did a tool the project owns and maintains fail, such as a script, hook or CLI it ships? | Fix that tool, as code with a regression test | `code` |
| `foreign-tool` | Did a third-party tool, CLI or service the project does not own fail? | Report it upstream where a channel exists. Add a hook or guard when the trigger is matchable, otherwise a hazard callout | `code` for a hook or guard, otherwise `rule` |
| `model-call` | Did the model choose a wrong tool call, command or step while every tool worked as documented? | A hook when the command shape is matchable, otherwise a rule or `CLAUDE.md` guidance | `code` for a hook, otherwise `rule` or `claude-md` |
| `own-rules` | Did the project's own rule, reference, `CLAUDE.md`, agent or skill give wrong or conflicting guidance? | Edit the rule that is wrong. Never add a rule to settle a conflict | the target of the wrong artifact: `rule`, `claude-md`, `agent` or `skill` |
| `own-code` | Did the project's own application code fail? | Fix the code, as code with a test | `code` |
| `other` | Did none of the earlier rows match? | Write a rule, with an `enforced-by: none:` answer and its reason | `rule` |

A trigger or command shape is matchable when a hook can recognise the failing call from its tool name and arguments.

A lesson whose origin is `planwise` is reported with `/planwise feedback`, with no ownership test, and the local lesson is kept. The feedback flow applies its own consent gates before it posts anything.

A `model-call` failure with no matchable command shape promotes to `rule` or `claude-md`, never to memory.

An `own-rules` lesson edits the rule that is wrong, and never adds a rule to settle a conflict.

## Enforcement Answer

What fires when this failure recurs? `enforced-by:` records the answer. Every lesson answers, whatever its target.

```yaml
enforced-by: "<kind>: <what>"
enforced-by: "none: <one-line reason>"
```

Write the value in double quotes. The value holds a colon followed by a space, and a strict YAML loader rejects that colon in an unquoted value. A reader that rejects the line drops the whole frontmatter block. A reader of the answer strips one pair of surrounding quotes, so the quoted and unquoted forms carry the same answer. Any writer that copies the answer into another file writes it quoted too.

| Kind | The answer names |
|------|------------------|
| `hook` | The hook file, and the tool call it blocks or warns on |
| `test` | The test file and test name that fail on the wrong form |
| `lint` | The lint rule, and the configuration that enables it |
| `script` | The script, and the invocation that exits non-zero on the wrong form |

The kind list is `lesson_check_kinds:` in `config.yaml`. This table defines the four shipped kinds. A project may add a kind to that list when it enforces lessons with a check the four do not name. When the key is absent, the config loader supplies the four shipped kinds.

A `code` lesson's answer names its regression test.

A `none:` reason states what a check would have to observe, and why nothing can observe it.

WRONG — the reason says only that no check exists:
```yaml
enforced-by: "none: no check"
```
CORRECT — the reason names what a check would observe, and why nothing can:
```yaml
enforced-by: "none: a check would have to judge whether a summary fits its change, and no script can make that judgement"
```

The question applies the principle in the section "A Rule Is Not a Control" of [rule-authoring.md](rule-authoring.md): a rule that only a model reads is not a control on the failure it describes.

## Session Scripts

A lesson captured from a session's helper script carries the script under `{lessons_dir}/Scripts/LL-{NNN}/` and lists it in its `scripts:` field. The folder is written by `scripts/lesson_scripts.py --attach`, proven by `--check`, and deleted by `--detach` when the lesson lands (`rule` or `applied`), is superseded, or is discarded (`--detach --discard`). `--attach` and `--detach` edit the `scripts:` field themselves, and nobody edits it by hand. `scripts/reconcile_lessons.py --renumber` gives a lesson a new id, and it moves the folder and rewrites the entries with it. Neither `--detach` nor `--renumber` touches an existing folder while any other lesson file cannot be read: repair that file first. Before a landing deletes the folder, each script, or the file that replaced it, exists at its destination. The folder stays through archive-on-capture. The index generator never reads the folder: discovery is non-recursive and `.md`-only, so a script file never scans as a lesson. `/planwise doctor` runs the check as an advisory stage.

The `captured-scripts:` field is the record of what was captured, and it outlives the stored file. It holds one entry per captured script, `{content digest} {source digest} {name}`:

- **Content digest:** the first 16 hex characters of sha256 over the script's bytes, with each CRLF read as LF.
- **Source digest:** the first 16 hex characters of sha256 over the normalized absolute path that the script came from. No path is stored.
- **Name:** the file name of the script.

`scripts/lesson_scripts.py --attach` is the one writer of `captured-scripts:`. It adds the entry in the same write as the `scripts:` entry, and it refuses a record that holds a line in another form. `--detach` leaves the record, also with `--discard`. Nobody edits it by hand. `--renumber` needs no edit of it, because an entry holds no lesson id. `scripts/capture_record.py` reads the record. `scripts/session_scripts.py` matches each script of a session with the records of all lessons, so a script keeps its lesson after a detach, and an edited one still names it. `--check` compares the record with the stored files too: it reports a line in another form (`bad-record`), a listed file with no entry (`unrecorded-file`) and a listed file whose content no entry of its name holds (`record-mismatch`). When the damage makes the lesson itself unreadable, `--check` prints one `UNREADABLE` line for the lesson instead.

## Title Cap

The rendered `Title` cell is the frontmatter `title:` value, truncated to 120 characters (`TITLE_MAX_LEN`) at a word boundary — the cut lands on the last space at or before the limit, never mid-word, and never inside an escape sequence (truncation happens before pipe-escaping). A run that truncates one or more titles prints one stderr summary line naming the count, never a line per title:

```
N title(s) truncated at 120 characters; see --json "truncated" for ids
```

The truncated ids themselves are always available in `--json`'s `"truncated"` list. The full, untruncated title lives in the lesson body — the index cell is a pointer, not the record.

## The One-Writer Rule

The index is never hand-edited. Edit the lesson file, then run the generator:

```
python {plugin_root}/scripts/generate_lessons_index.py --config {config} --write
```

`--dry-run` (also the default with no mode flag) and `--check` both run the full scan → render → split → measure → compare pipeline and report drift/anomalies without writing anything. A report mode still exits 2 on the refusal cases the table names. Exit codes are shared across every mode:

| Exit | Meaning |
|---|---|
| 0 | Clean — no drift, no anomaly, no refusal |
| 1 | Drift or anomaly found (report modes only) |
| 2 | Refused — `--write` hit a duplicate id, a filename/frontmatter id mismatch, or a legacy-shaped on-disk hub without `--replace-legacy`; a report mode hit a legacy-shaped hub (with `--json` it still prints the report, carrying the `legacy-shape` finding); or any mode hit a missing required frontmatter key or an unshardable row |

`--replace-legacy` allows `--write` to overwrite a legacy-shaped hub (one carrying a `## Master Table` or `## Rule Promotion Log` heading) that would otherwise be refused.
