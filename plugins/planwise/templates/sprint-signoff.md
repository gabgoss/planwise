# Sprint Signoff Template

Use this template when closing out a sprint as `{Abbrev}-S{XX}-Sprint-Signoff.md` placed in the sprint folder (same level as `{Abbrev}-S{XX}-Sprint-Plan.md`). For a plan whose spec version is 1, leave out the `from` comments and quote the exit criteria by hand.

---

```markdown
# Sprint Signoff — {Abbrev}-S{XX}: {Sprint Name}

**Sprint ID:** {Abbrev}-S{XX}
**Sprint Name:** {Sprint Name}
**Signoff Date:** {YYYY-MM-DD}
**Signoff Agent:** {agent or user name}
**Status:** NOT STARTED
**Review:** not reviewed
<!-- from: links -->
**Sprint Plan:** [{file name}]({path})
<!-- /from: links -->

---

## Sprint Objective <!-- REQUIRED when: spec version is 2 -->

<!-- from: objective -->
{verbatim quote of Sprint Plan Objective section}
<!-- /from: objective -->

---

## Sessions Completed <!-- REQUIRED when: spec version is 2 -->

<!-- from: sessions -->
| Session ID | Name | Verdict | Notes |
|------------|------|---------|-------|
| {Abbrev}-S{XX}-01 | [{Session-01 Name}]({path}) | not run | {1-line note} |
| {Abbrev}-S{XX}-02 | [{Session-02 Name}]({path}) | not run | {1-line note} |
<!-- /from: sessions -->

---

## EI Exit Criteria (verbatim quote) <!-- REQUIRED when: spec version is 2 -->

> [!constraint] Verbatim EI Exit Criteria <!-- REQUIRED when: spec version is 1 -->
> Quote each exit criterion verbatim from this sprint's Execution Input file. NO paraphrasing. See `references/exit-criteria-fidelity.md` §16.3 for the binding rule.

<!-- from: criteria -->
```
{verbatim block of EI exit criteria, e.g.:
- [ ] All schema migrations applied
- [ ] {row_count} records inserted into `{table}`
- [ ] Round-trip test passes for {ipc-transport} channel}
```
<!-- /from: criteria -->

---

## Mechanical Anchor Checks <!-- REQUIRED when: spec version is 2 -->

For each exit criterion, document the mechanical anchor (grep / SQL / file presence) that verifies it. One row per check of a criterion. Re-run BLI-cited anchors at signoff time even if previously checked (per `references/exit-criteria-fidelity.md` §16.3).

> [!constraint] A deliverable-count criterion anchors on the Sprint Plan table, never on a copied total <!-- REQUIRED -->
> A criterion reading "all {N} deliverables landed" carries a number copied from somewhere else. Its anchor MUST resolve that number against the Sprint Plan's own `## Deliverables` table. Anchoring it on another copy of {N} confirms the copy, not the work.
>
> WRONG — the anchor names a second copy: `11 items in the Orchestration checklist`.
> CORRECT — the anchor counts the source rows, then checks each one: `count the rows of {Abbrev}-S{XX}-Sprint-Plan.md ## Deliverables (must equal its stated Total), then verify each row's artifact`.
>
> When a criterion states a decomposition ("{a} edits + {b} creates"), verify the classes sum to the table's total before recording PASS. A decomposition that does not sum means two artifacts are counting different sets.
>
> The `verified-absent` class is the usual cause of a mismatch. Read the Sprint Plan's stated ledger treatment for that class. Never infer it. See `references/exit-criteria-fidelity.md` §16.10.5.

> [!constraint] Every anchor is dry-run against the pre-change tree before it ships <!-- REQUIRED -->
> An anchor written from the expected landed state has never been shown to discriminate. Run each one against the **pre-change** tree at scaffold close and record the value it returned in the Pre-Change column.
>
> **An anchor that PASSES pre-change is a scaffold-time failure, not a warning.** It returns the same verdict on an untouched tree as on a finished one, so nothing the sprint does or fails to do can move it. Rewrite it — raise the threshold past the measured baseline, or narrow the pattern to what the work introduces. Do not ship it with a caveat.
>
> The recorded pre-change value doubles as the Before baseline. An anchor asserting a delta ("unchanged vs Before", "Before + 1") without one cannot be computed, and a runner then reports the absolute number and calls it PASS.
>
> A preservation anchor, where `pre == post` is the intended outcome, is exempt — write `invariant: {N}` in the Pre-Change cell instead of a bare value. See `references/gate-pre-edit-baseline.md` §10.

> [!constraint] Each anchor accepts every terminal outcome its owning task can produce <!-- REQUIRED -->
> Enumerate the owning task's terminal branches from its Execution Steps, then check that this anchor accepts all of them. Carry the count in the Branches column as `{accepted}/{task}`.
>
> The two numbers MUST match. An anchor accepting fewer fails a correct execution, and the runner must halt or manufacture an outcome the anchor will take. Zero-hit, nothing-to-do, and already-resolved branches are the ones most often dropped, and they are frequently the expected outcome.
>
> Never harden a set-membership claim into an equality of counts — a correct superset then fails a gate whose actual claim it satisfied. See `references/gate-anchor-outcome-set.md` §10.7.

> [!constraint] New behaviour anchors on a production caller, never on a definition <!-- REQUIRED -->
> For a criterion that lands a new function, optional parameter, CLI flag, config key, event subscription or guarded branch, the Mechanical Anchor is a call-site search over production paths that names the activating argument or the registration, and the Result cell quotes the site as `{file}:{line}`. A definition search, a unit test that supplies the argument itself, and documentation of the flag all measure presence and stay green on code production never reaches; a criterion whose only anchor is one of those is not PASS. See `references/verify-caller-before-complete.md`.

> [!constraint] Each anchor names the phase that produces its subject, and a stale anchor is widened <!-- REQUIRED -->
> A subject that a closeout step creates does not exist at verdict time, so its anchor cannot pass. Tag it `closeout (post-verdict)` in the Phase column, name the step after which it re-runs, and record that result. A closeout anchor with no post-verdict re-run is a defect. When an anchor pattern is stale against a committed artifact, widen the pattern. Never edit the artifact to match it. See `references/gate-anchor-outcome-set.md` §10.7.1-§10.7.2.

Before recording any Result, check each anchor's command against the four traps in `references/gate-command-semantics.md` §10.8: `grep -c` counts matching **lines** rather than matches, `-B1`/`-A1` emit the match line itself, a set-membership claim must not become a count equality, and every path MUST resolve from the folder that its own row names.

<!-- from: anchors -->
| # | Exit Criterion (verbatim) | Mechanical Anchor | Folder | Expect | Phase | Pre-Change | Branches | Result |
|---|---------------------------|-------------------|--------|--------|-------|-----------|----------|--------|
| 1 | {Criterion 1 verbatim} | `grep -c "{pattern}" {file}` | `{folder}` | ≥ 1 | task | 0 | 2/2 | not run |
| 2 | {Criterion 2 verbatim} | `SELECT COUNT(*) FROM {table} WHERE …` | `{folder}` | ≥ {N} | review | {measured} | {a}/{b} | not run |
| 3 | {Criterion 3 verbatim} | File exists: `{path}` | `{folder}` | present | closeout (post-verdict) | absent | 1/1 | not run |
<!-- /from: anchors -->

**Folder** — the folder in which the anchor runs.
**Expect** — the value or the exit code that meets the criterion.
**Phase** — the phase that produces the anchor's subject: `task`, `review` or `closeout`. A `closeout` anchor cannot pass at verdict time. Write it as `closeout (post-verdict)`, name the step after which it re-runs, and record that result.
**Pre-Change** — the value the anchor returned against the pre-change tree, or `invariant: {N}` for a preservation anchor. A value that already satisfies the anchor's expectation is a failure to fix, not a result to record.
**Branches** — `{outcomes this anchor accepts}/{terminal branches the owning task defines}`. The two MUST be equal.

---

## Verdict <!-- REQUIRED when: spec version is 2 -->

> [!gate] Sprint Exit Gate <!-- REQUIRED -->
> Verdict reflects the **gate-defining step's status**, not step-count percentage (per `references/gate-exit-verdict-and-smoke-reports.md` §3 "The Gate Is the Gate").

**Verdict:** {PASS \| PARTIAL \| FAIL}

**Rationale:**
- Gate-defining step: {1-line description}
- Step status: {COMPLETE / INCOMPLETE / FAILED}
- All other steps: {N of M COMPLETE} (informational only)

> [!constraint] Verdict Encoding <!-- REQUIRED -->
> WRONG: "Sprint PASSES — 4 of 5 steps COMPLETE (80 %)"
> CORRECT: "Sprint FAILS — round-trip test did not run" / "Sprint PASSES — gate-defining round-trip test PASS; all dependent steps PASS"

---

## Round-Trip Evidence <!-- REQUIRED when: spec version is 2 -->

> [!gate] Round-Trip Evidence Requirement <!-- REQUIRED -->
> If this sprint contains IPC/protocol/codec sessions, ONE of these three evidence forms MUST be present (per `references/gate-runtime-boundary-evidence.md` §1-§2):

- **Form A — In-process integration test:** {test name + result}
- **Form B — Manual smoke step:** {documented commands + observed output}
- **Form C — Round-trip unit test stub:** {stub file path}

If none of A/B/C applies (no IPC/protocol/codec sessions), state "N/A — no IPC/protocol/codec sessions in this sprint."

---

## Sprint Overview Row Encoding <!-- REQUIRED when: spec version is 2 -->

> [!practice] Sprint Overview Row vs Master Plan Status <!-- REQUIRED -->
> The Sprint Overview row state reflects the **exit-gate verdict**, NOT the session-count fraction (per `references/gate-exit-verdict-and-smoke-reports.md` §4). When this signoff records PASS, update the Master Plan's Sprint Overview row Status to COMPLETE. PARTIAL or FAIL retains IN_PROGRESS until remediated.

> [!constraint] Edit One Cell, Never the Whole Row <!-- REQUIRED -->
> Update the `Status` column only, in the existing Master Plan Sprint Overview row for this sprint. Do not restate or alter any other column. The column set is authored per plan, and this signoff does not know it. If the table has no `Status` column, update the column that carries the sprint's verdict.

---

## Sign-off Notes <!-- REQUIRED when: spec version is 2 -->

{Free-form notes: deferred items, follow-ups, lessons-learned candidates.

Copy each deferred-tool fallback deviation from the session Summaries' `Context Notes` into these notes.

If actionable follow-ups exist, encode them as declarative `> [!followup]` blocks so /planwise backlog Phase 7 can auto-surface them at next triage:

> [!followup] Follow-Up Recommendation <!-- OPTIONAL -->
> **Recommendation:** {1-line action}
> **Target file:** {path}
> **Severity:** {high | medium | low}
> **Originating item:** {Sprint ID}
}
```

---

## Naming Convention

**Pattern:** `{Abbrev}-S{XX}-Sprint-Signoff.md`

**Location:** Sprint folder (same level as `{Abbrev}-S{XX}-Sprint-Plan.md`).

**Example:** `PI-S03-Sprint-Signoff.md`

---

## When to Use

- When a sprint completes and the Master Plan Sprint Overview row needs a verdict
- Whenever a sprint contains IPC / protocol / codec sessions (round-trip evidence requirement)
- Whenever exit criteria are quoted and verified mechanically (most multi-sprint scaffolded plans)

For trivial single-sprint plans without exit criteria, the signoff file is optional. For all multi-sprint scaffolded plans, the signoff is REQUIRED per `references/exit-criteria-fidelity.md` §16.3.
