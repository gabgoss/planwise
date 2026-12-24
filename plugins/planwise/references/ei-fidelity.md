---
description: EI fidelity across scaffolding tiers — source preservation, threshold alignment, UNCONFIRMED caveat enforcement, and one execution of every executable check an EI carries (§1-§4; §5-§11 split to sibling files)
consult-when: Checking EI fidelity across scaffolding tiers — source preservation, thresholds, UNCONFIRMED caveats, and whether each query or command an EI carries was executed once, and how a later decision amends an EI (anchor file)
---

# EI Fidelity (Cross-Tier Preservation)

**Purpose:** Rules for preserving source research content as it traverses the planwise scaffolding tiers — from raw discovery (Tier 1) → consolidated context (Tier 2) → Execution Input (Tier 3) → task files → implementation → tests / lint / signoff.

> [!binding] Scope
> These rules apply to scaffolded plans (those produced via `/planwise plan --scaffold`). Standard execution plans without a Discovery phase have no EI tier and are out of scope. The 8-task scaffolding pipeline (Source Inventory → Tier 2 binning → EI synthesis → Opus design → Sprint Plan → task scaffolding → fidelity review) is the canonical pipeline these rules harden.

## Table of Contents

- [1. EI as Archival — Transform at Task Layer](#1-ei-as-archival--transform-at-task-layer)
- [2. Source Severity Vocabulary Preservation](#2-source-severity-vocabulary-preservation)
- [3. Threshold Alignment with Operational Dispatch Contract](#3-threshold-alignment-with-operational-dispatch-contract)
  - [3.1 Algorithm-Sprint Retention-Band Calibration](#31-algorithm-sprint-retention-band-calibration)
- [4. UNCONFIRMED Caveats — Four-Site Redundant Enforcement](#4-unconfirmed-caveats--four-site-redundant-enforcement)
- [4.5 Hedge Preservation — Compression Must Not Flatten a Qualifier Into a Fact](#45-hedge-preservation--compression-must-not-flatten-a-qualifier-into-a-fact)
- [4.6 Executable Checks — Run Each One Before It Ships in an Execution Input](#46-executable-checks--run-each-one-before-it-ships-in-an-execution-input)
- [4.7 A Later Decision Amends the Execution Input — Note, Re-Point, Re-Stamp](#47-a-later-decision-amends-the-execution-input--note-re-point-re-stamp)

### Segment Index — This File Was Split 4 Ways (2026-08-10)

`ei-fidelity.md` was 934 lines — the plugin's largest reference — and was split into 4 segments along its existing §-boundaries. This file (segment A) keeps the filename and §1-§4. Original §-numbers are preserved verbatim in every segment: a citation like "§9.1" or "§10.2" names the section, not the file — only the FILE changed.

| Segment | §-Range | Content | File |
|---------|---------|---------|------|
| A | §1-§4 (+3.1, 4.5, 4.6, 4.7) | EI-as-archival, severity vocabulary preservation, threshold alignment (+3.1 retention-band calibration), UNCONFIRMED four-site enforcement, hedge preservation, executable-check execution, amendment after a later decision | `ei-fidelity.md` (this file) |
| B | §5-§8 (+7.1, 8.1-8.3) | Cross-tier duplicate preservation, citation propagation to implementation, §-citation discipline, token reconciliation gate, size-band derivation | [ei-citation-and-token-reconciliation.md](ei-citation-and-token-reconciliation.md) |
| C | §9 (+9.1-9.3) | EI completeness — three-axis scope coverage | [ei-completeness.md](ei-completeness.md) |
| D | §10-§12 (+10.1-10.4) | Source-promise integrity (body⇄citation presence, pre-extraction verification, fallback hierarchy, cited-authority currency), verbatim-block behavioral freshness, quoting a design pin with its fallback | [ei-source-promise-integrity.md](ei-source-promise-integrity.md) |

---

## 1. EI as Archival — Transform at Task Layer

> [!constraint] When source vocabulary diverges from the target schema, the rename happens in the TASK FILE, not in the EI
> Apply the *EI-faithful, task-enforced transform* pattern when source research
> vocabulary differs from the final target schema:
>
> 1. **EI layer (archival):** preserve source as-extracted. No renames. Keep all
>    citations intact. The EI is the audit trail.
> 2. **Task file layer (implementation):** apply the transform explicitly.
>    Include:
>    - Rename instruction in Execution Steps
>    - Before/after grep in Success Criteria
>    - Cross-reference to the design decision document
> 3. **Orchestration layer (audit):** flag the transform in a `> [!gate]` or
>    `> [!constraint]` callout so reviewers know the divergence is intentional.
> 4. **Sprint Plan / Master Plan layer:** list the transform in success criteria
>    to propagate enforcement upward.
>
> WRONG — the EI rewrites source naming to match the final target, or a task file
> renames silently without citing the design decision. The first loses the audit
> trail: when a reviewer compares the EI to source, both files agree but neither
> matches the original research vocabulary. The second loses traceability: a
> future maintainer cannot tell whether the rename was a mistake or an
> intentional transform.
>
> CORRECT — EI keeps source-as-extracted; task file declares the transform with
> a verifiable success criterion; Orchestration carries the transform note. The
> EI remains archival, the transform is auditable, and the final artifact is
> correct.

A design decision documented in only one layer is a red flag: it has no redundant enforcement.

---

## 2. Source Severity Vocabulary Preservation

> [!constraint] Severity / status / category tags MUST be preserved exactly as the source uses them
> Force-fitting source vocabulary into a canonical scheme is a silent fidelity
> defect — the EI looks fine but no longer matches the source when an auditor
> diffs them.
>
> WRONG — source files use a project-specific vocabulary (e.g., `{SOURCE_SEVERITY_TAG_A}`,
> `{SOURCE_SEVERITY_TAG_B}`, `{SOURCE_SEVERITY_TAG_C}`); EI rewrites to a
> different canonical scheme (e.g., `BLOCKING / HIGH / MEDIUM / LOW`). The
> mapping is lossy and the EI no longer reflects the source.
>
> CORRECT — quote source tags verbatim. Provide a short source-to-project-
> vocabulary mapping in the EI's header section so unfamiliar readers can
> interpret without losing fidelity.

How to apply:

1. In the EI's Open Questions section and any severity-tagged tables, quote the source tag verbatim.
2. In the EI's header (or a glossary subsection), provide a source-vocabulary-to-project-vocabulary mapping table.
3. In task-file templates, phrase fidelity checkpoints as "preserve source severity tag" or "most-severe tag in source", rather than "find a `{specific tag}` tag." Allow for the possibility that the source uses a different scale.
4. Flag severity-vocabulary mismatches during the inventory task so downstream tasks know to preserve source terms.

**Script:** `scripts/lint_execution_input.py` rule `severity-vocabulary` runs this check. It cannot see a tag written without brackets, and it still counts a tag inside a code fence.

### Reviewer Check 001 — EI Severity Tag Catalog Present

- **Severity / Role / Type:** ERROR | EI Reviewer | NEW
- **What:** Every EI body MUST declare the source severity tag catalog (BLOCKER/ERROR/WARNING/INFO/UNCONFIRMED vocabulary).
- **Detection:** Open each `*-Execution-Input*.md`; grep `^##\s+Severity\s+Vocabulary` heading. If absent AND EI contains `\[(BLOCKER|ERROR|WARNING|INFO|UNCONFIRMED)\]` references → ERROR.
- **Finding template:**
```
[ERROR] EI severity tag catalog missing
File: {EI file path} | Location: EI body — expected Severity Vocabulary section
Issue: EI cites severity-tagged claims but does not declare the catalog
Fix: Append "## Severity Vocabulary" per references/ei-fidelity.md §2 | Confidence: HIGH
```

---

## 3. Threshold Alignment with Operational Dispatch Contract

> [!constraint] Hard-number thresholds in task-file templates MUST match the operational dispatch contract
> When a task-file template contains a hard-number threshold (retention floor,
> fidelity %, line-count ratio), that threshold MUST match the operational
> contract established by:
>
> 1. The **spawn prompt** when the orchestrator dispatches the task
> 2. The **upstream inventory task** that sets measurable baselines
> 3. The **Sprint Plan** success criteria that gate completion
> 4. The **Master Plan** binding enforcement policies
>
> If these sources diverge, the operational contract (what was dispatched
> against) wins over template boilerplate. Template conflicts are lessons to
> refine the template, not excuses to fail the task.
>
> WRONG — fidelity-review task template references "{template_threshold}%
> auto-reject" threshold; operational contract (Source Inventory + Sprint Plan +
> spawn prompt) sets a {operational_floor}% floor. Mechanically applying the
> template bar would auto-reject fidelity-correct work.
>
> CORRECT — fidelity-review task treats the operational contract as
> authoritative; the template's hard number is documented as a future
> template-refinement candidate, not used as a pass/fail gate.

Structural fix for future templates:

- Reference the source-of-truth (e.g., "floor as recorded in `{InventoryTaskOutputPath}`") rather than hard-coding numbers
- State fidelity checkpoints in terms of substance (spot-check items, compression signals) rather than line-count ratios
- Reserve hard numbers for true auto-reject cases

Two different retention percentages in the same task file are a red flag during template authoring.

**Script:** `scripts/lint_execution_input_plan.py` rule `threshold-alignment`, registered through `scripts/lint_execution_input.py`, runs this check. It cannot see a percentage threshold, a figure that names no session, or a session the Sessions table does not list.

### Reviewer Check 002 — EI Threshold Alignment With Operational Dispatch Contracts

- **Severity / Role / Type:** BLOCKER | EI Reviewer | NEW
- **What:** Numerical thresholds in an EI (retention bands, token budgets, `{numeric-threshold}` values) MUST match operational dispatch contracts in companion Sprint Plan / Orchestration.
- **Detection:** Open EI + Sprint Plan + Orchestration; extract numeric values from EI "Threshold" / "Budget" sections; compare against Sprint Plan Sessions table + Orchestration Total Estimated. Deviation >10% → BLOCKER.
- **Finding template:**
```
[BLOCKER] EI threshold misaligned with dispatch contract
File: {EI file path} | Location: EI section {section_name}, value {EI_value}
Issue: EI threshold {EI_value} differs from {plan_file} {plan_value} by >10%
Fix: Reconcile per references/ei-fidelity.md §3 | Confidence: HIGH
```

---

### 3.1 Algorithm-Sprint Retention-Band Calibration

> [!constraint] Algorithm-sprint EIs are calibrated against an algorithm-specific retention band; retention >100% MUST be checked against the legitimate-driver checklist BEFORE it is flagged as bloat
> Retention is (EI tokens + Deferred log tokens) ÷ primary source tokens. Reference
> sources are excluded from the denominator, and their tokens are reported, never
> graded. It is the cross-tier fidelity signal for an Execution Input. The generic
> 80–120% band is sprint-type-agnostic:
>
> | Retention (tokens, EI + Deferred over primary sources) | Verdict |
> |------------------------------|---------|
> | below 0.80 | BLOCKER — investigate as a GAP; content likely lost |
> | 0.80 to below 0.95 | WARNING |
> | 0.95 or more | PASS unless other signals fire |
> | above 1.20 | ADVISORY — likely bloat or duplicated source; investigate |
>
> These four lines grade the ratio above. An EI that copies all of its primary
> sources verbatim reads about 1.00 or more, because its headings and its
> Cross-References table add tokens. The Deferred log holds one line for each piece
> left out, not the content. A large deferral therefore lowers the figure even when
> the log names every piece, and so does content that two sources repeat and the EI
> holds once. Check both before you call a low figure a loss.
>
> Algorithm sprints legitimately exceed 100% retention: preserved formula notes,
> pseudocode, and cross-tier duplicate annotations all add lines without adding
> drift. Applying the generic band alone to an algorithm-sprint EI auto-rejects
> fidelity-correct work.
>
> When a fidelity-review task computes retention >100% for an algorithm sprint,
> it MUST first check the legitimate-driver checklist; bloat is flagged only
> after a non-legitimate driver surfaces. From 115% to 120% is a border zone:
> the EI preamble states an explicit justification.
>
> Legitimate-driver checklist:
>
> | Driver | Adds lines? | Legitimate? |
> |--------|-------------|-------------|
> | Cross-tier duplicate notes (method signatures restated in EI body and in the cross-references section) | YES | YES — preserves verifiability |
> | Algorithm pseudocode | YES | YES — preserves implementation guidance |
> | Duplicate formula tables (one in body, one in tests section) | YES | YES — preserves test-source traceability |
> | Verbose section headers / explanatory prose | YES | Conditional — flag if not domain-justified |
> | Restated count claims (numerical exemplars cited multiple times) | YES | YES — preserves verification anchors |
> | Reworded verbatim source | YES | NO — counts as drift, not legitimate retention |
>
> Sprint-type calibration:
>
> | Sprint type | Expected retention band, EI + Deferred over primary sources |
> |-------------|-------------------------------------------------------------|
> | Schema / harmonization | 80–105% |
> | Algorithm | 95–120% |
> | Integration | 85–110% |
> | Pure discovery | 80–95% (Discovery → EI compresses) |
>
> Each range grades the same ratio as the four lines. Reference sources are outside
> it, so a range describes what a sprint of that type does with its own sources. The
> `retention-threshold` lint grades every sprint type by the four lines, and a type
> range changes none of them. No range therefore starts below the 0.80 blocker line.
>
> WRONG — a fidelity-review task computes 112% retention for an algorithm-sprint
> EI and flags it as bloat because it sits above 100%, without checking what drove
> the extra lines. Those lines are preserved pseudocode and duplicate formula
> tables; the flag auto-rejects fidelity-correct work and burns a remediation
> cycle.
>
> CORRECT — the fidelity-review task reads the Sprint Plan Objective, recognises
> algorithmic / numerical-design work, applies the 95–120% algorithm band, and
> runs the legitimate-driver checklist against the extra lines. Pseudocode and
> duplicate formula tables are legitimate drivers → PASS. Only a non-legitimate
> driver (reworded verbatim source) converts the result to a bloat finding.

**Script:** `scripts/lint_execution_input.py` rule `retention-band-class` runs this check. It cannot see a band declared below Part 1's first `##` heading or in another Part, or an Objective that names the work with other words, and "model" also matches unrelated uses. Rule `retention-threshold` in the same script reads the Part 1 `Retention:` figure against this section's token bands. It does not recompute the figure, so it cannot see whether the figure uses primary source tokens.

#### Reviewer Check 003 — EI Algorithm-Sprint Retention Band Calibration

- **Severity / Role / Type:** BLOCKER | EI Reviewer | NEW
- **What:** Algorithm sprints (Objective declares algorithmic / numerical-design work) MUST apply algorithm-band retention threshold (tighter than generic band).
- **Detection:** Open Sprint Plan Objective; check keywords (`algorithm`, `numerical design`, `model`). Open EI §3.1 retention-band declaration. If Sprint Plan matches keywords AND EI uses generic band → BLOCKER.
- **Finding template:**
```
[BLOCKER] Algorithm-sprint retention band miscalibrated
File: {EI file path} | Location: EI §3.1 retention band
Issue: Sprint Plan declares algorithm work but EI applies generic band
Fix: Apply algorithm-band per references/ei-fidelity.md §3.1 | Confidence: HIGH
```

---

## 4. UNCONFIRMED Caveats — Four-Site Redundant Enforcement

> [!constraint] UNCONFIRMED / UNVERIFIED / "deprecated" / "requires local download" caveats MUST appear in ≥4 reinforcing sites across the EI + task layers
> Single-site mentions of caveated items are easy to overlook during downstream
> implementation. Redundant enforcement is protective: any single layer might be
> misread or dropped, but four together make the caveat auditable and the
> enforcement mechanical.
>
> The four reinforcing sites:
>
> 1. **EI primary section** where the item first appears (e.g., contract / field
>    inventory table) — tag preserved verbatim
> 2. **EI Data Quality Caveats subsection** — restated with downstream
>    enforcement instruction (what to do / not do)
> 3. **Session Orchestration success criterion** — binary pass/fail on the
>    enforcement
> 4. **Task file Required Context or Success Criteria** — specific agent
>    instruction with verification step
>
> WRONG — `{api_field}` UNCONFIRMED appears only in the EI's contract inventory
> table. The Data Quality Caveats subsection does not mention it; no
> Orchestration success criterion enforces exclusion; the task file does not
> point at the caveat. An implementer reading only the contract inventory would
> mistakenly include `{api_field}` in the `{db_table}` DDL.
>
> CORRECT — `{api_field}` UNCONFIRMED appears in:
>
> 1. EI contract inventory table — row marked "UNCONFIRMED — not in API response"
> 2. EI Data Quality Caveats subsection — explicit instruction: "Do not include
>    in `{db_table}` DDL"
> 3. `{session_name}` Orchestration — success criterion: "DDL omits `{api_field}`"
> 4. `{task_name}` task file — Required Context points to the Data Quality
>    Caveats subsection
>
> The redundancy is the reason the caveated item does not leak into final DDL.

How to apply during scaffolding:

- The EI-drafting task should scan the binning bins for verification-status markers and ensure each appears in ≥2 EI sections
- The design task should route each caveated item to a specific session/task so the Orchestration / task-file authors can add the success criterion
- The fidelity-review task should spot-check one UNCONFIRMED item and verify the four-site coverage
- The EI-drafting task places the Data Quality Caveats subsection by measured part size, never by habit in the last part. It adds a claim to an existing caveats subsection that has room. Otherwise it writes one in the part with the most room under the split ceiling. When no one part can take the block, the task splits it, and each later piece is a `###` subsection inside a section of a part with room. Each heading contains `Data Quality Caveats` and names the parts it covers. A numbered section keeps its number on the first piece only, and that piece names where the others sit. The lint rule accepts a caveats subsection in any part.

A source file that says "unverified" while the EI shows the field as normal is a red flag during review: the verification status was dropped.

A source or citation register whose rows carry a verification status (VERIFIED, UNCONFIRMED) belongs under a heading that names it: `Source Register`, `Citation Register`, `Literature Register` or `Reference Register`. Its status labels record where a source stands. They are provenance, not four-site claims. When a task acts on a fact the register holds, restate that fact as a claim outside the table, and it takes the four sites like any other claim.

**Script:** `scripts/lint_execution_input.py` rule `four-site-caveat` runs this check over the four §4 sites. It reads a marker inside a code span or fence, or one followed by a word such as "caveat" or "claim", as a mention. It also reads an UNCONFIRMED table row under a register heading as a provenance label: it keys no site for the row and prints one ADVISORY per register with the row count, which never changes the exit code. Prose under a register heading and every other table keep the BLOCKER path. It cannot see a site that names the item in other words, or whether an Orchestration criterion really enforces the exclusion.

### Reviewer Check 004 — EI UNCONFIRMED Four-Site Enforcement

- **Severity / Role / Type:** BLOCKER | EI Reviewer | NEW
- **What:** Every UNCONFIRMED claim MUST appear at all four §4 sites: (a) the EI primary section where the item first appears, (b) the EI Data Quality Caveats subsection, (c) a Session Orchestration success criterion, (d) a task file's Required Context or Success Criteria. The callout that carries it is `> [!constraint]` (NOT `> [!practice]`). A table row under a `Source Register`, `Citation Register`, `Literature Register` or `Reference Register` heading is a provenance label, not a claim, and is exempt.
- **Detection:** Grep EI for `UNCONFIRMED`. Skip a table row under a register heading. For each other occurrence, verify presence at all four sites: the EI primary section, the EI Data Quality Caveats subsection, an Orchestration success criterion, and a task file's Required Context or Success Criteria. If `> [!practice]` callout used → BLOCKER. If missing from any site → BLOCKER.
- **Finding template:**
```
[BLOCKER] UNCONFIRMED claim missing four-site enforcement
File: {EI file path} | Location: claim "{quoted_claim_text}"
Issue: Flagged UNCONFIRMED but absent from {missing_site_name}
Fix: Replicate per references/ei-fidelity.md §4 | Confidence: HIGH
```

---

## 4.5 Hedge Preservation — Compression Must Not Flatten a Qualifier Into a Fact

> [!constraint] A source sentence that hedges its own claim MUST keep that hedge through compression, or have the hedge explicitly resolved by a recorded measurement — never silently dropped
> §4 covers explicit status markers (UNCONFIRMED / UNVERIFIED / deprecated / requires-local-download). This subsection covers a related but distinct failure: a source sentence that hedges its own claim in ordinary prose — "most likely", "per the preliminary hypothesis", "except X", "reconfirmed (pending Y)", "appears to", "tentative", "subject to change" — without using one of §4's formal markers. Compression that keeps the flat claim and drops the hedge word manufactures a certainty the source never asserted.
>
> Rule: when compressing a source sentence into an EI row (or any downstream artifact — exit criterion, Signoff anchor), scan the sentence for hedge language. If present:
>
> 1. **Preserve the hedge verbatim** in the compressed row, OR
> 2. **If the hedge has since been resolved by measurement**, replace the hedge with the measured resolution and cite what was measured and when — do not just delete the hedge and keep the flat claim.
>
> Never drop the hedge silently and keep only the flat claim. A dropped hedge is the same failure mode §4 already forbids for formal UNCONFIRMED markers — this subsection extends the same discipline to informal hedge language that never got a formal tag.
>
> WRONG — hedge dropped on compression, flat claim kept:
> ```
> Source: "the citations most likely map to §1.2/§1.3."
> EI row: "The citations map to §1.2/§1.3."
> ```
> The reader of the EI row has no way to know the source was not certain.
>
> CORRECT — hedge preserved, or resolved with cited evidence:
> ```
> Source: "the citations most likely map to §1.2/§1.3."
> EI row (hedge preserved): "The citations most likely map to §1.2/§1.3 (source not certain)."
> — or, if since measured —
> EI row (hedge resolved): "The citations map to §1.2/§1.3 (confirmed by {measurement}, {date}; source's original 'most likely' hedge is now resolved)."
> ```

A word like "reconfirmed" that survives compression while nothing records what re-confirmation actually checked, or when, is a red flag during review.

**Script:** `scripts/lint_execution_input.py` rule `hedge-preservation` prints candidates for this check. It is advisory and never changes the exit code. It cannot see a paraphrase sharing under 60 % of the content words, a source absent from the plan root, or a resolution cited without a date or the word "measured".

### Reviewer Check 080 — Hedge Preservation Through Compression

- **Severity / Role / Type:** ERROR | EI Reviewer | NEW
- **What:** A compressed EI row, exit criterion, or Signoff anchor whose source sentence carried a hedge marker ("most likely", "probably", "appears to", "pending", "preliminary", "tentative", "subject to", "except X", "reconfirmed") MUST either preserve that hedge verbatim or cite the measurement that resolved it. A flat, unhedged claim compressed from hedged source prose, with no cited resolution, is an ERROR.
- **Detection:**
  1. Open the source document(s) the EI/plan cites as `Extracted from:`.
  2. Grep the source for hedge markers in passages the EI compresses.
  3. For each hedge marker found in source, check the corresponding compressed row for either the same hedge or a cited resolution.
  4. If the compressed row states the claim flatly with neither → ERROR.
- **Finding template:**
```
[ERROR] Hedge dropped during compression
File: {EI/plan file path} | Location: {row/section}
Issue: source hedge "{hedge phrase}" dropped; compressed row states the claim as settled fact with no cited resolution
Fix: Restore the hedge or cite the resolving measurement, per references/ei-fidelity.md §4.5 | Confidence: MEDIUM
```

---

## 4.6 Executable Checks — Run Each One Before It Ships in an Execution Input

> [!constraint] An executable check in an EI MUST be executed once before a later task or signoff runs it verbatim
> A check written into an EI is code. This covers a query, a shell command, a `Grep` call and an assertion snippet. The author often writes it before the inspected object exists, and nobody runs it because it is "just the check".
>
> One EI specified a SQL check that compared a view's settled outcome against the same outcome computed in Python. It was meant to return 0. It used `ISNULL(col, -1)` as a NULL sentinel on a column whose type cannot hold -1. It raised an arithmetic overflow against the deployed view, even over 0 rows. A task near the end of the sprint hit the error, retried once with a cast, and got 0. A 0 from a query that first raised is a VACUOUS pass. The signoff would have quoted the original query verbatim and stopped at the error on its evidence anchor.
>
> Rules:
>
> 1. **Execute at scaffold time.** Run the check once against the deployed object. When the object is not deployed yet, run it against a derived-table form of the planned body. Stamp the result beside the check: `Executed {date} against {object}: returned {value}`.
> 2. **Route a check that cannot run yet.** When the object cannot exist at scaffold time, mark the check UNVERIFIED and carry the mark through the four sites in §4. The first task that deploys the object runs every such check once, read-only. That task records any correction as a flag.
> 3. **Treat a query that raised as an unrun gate.** It is never a VACUOUS pass. A changed-query retry that returns 0 is not evidence. Correct the EI text at the source.
> 4. **Apply the rule to all executable text.** A shell command, a `Grep` call or an assertion snippet that a signoff runs verbatim follows the same rules.
>
> WRONG — the EI carries a never-run query:
> ```
> Agreement check (expect 0):
> SELECT COUNT(*) FROM {view} WHERE ISNULL(a, -1) <> ISNULL(b, -1);   -- a, b are a small unsigned type
> ```
> CORRECT — the EI carries a query that was executed once, and the deploying task runs it again:
> ```
> Agreement check (expect 0). Executed {date} against {view}: returned 0.
> SELECT COUNT(*) FROM {view} WHERE ISNULL(CAST(a AS INT), -1) <> ISNULL(CAST(b AS INT), -1);
> ```

### Reviewer Check 117 — Executable EI Check Never Executed

- **Severity / Role / Type:** ERROR | EI Reviewer | NEW
- **What:** Every query, shell command, `Grep` call or assertion snippet in an EI that a later task or signoff runs verbatim MUST carry an `Executed {date} against {object}: returned {value}` stamp, or an UNVERIFIED mark that names the deploying task. A query that raised is an unrun gate, never a pass.
- **Detection:** List each executable snippet that a task file or signoff quotes from the EI. Flag a snippet that has neither the stamp nor the UNVERIFIED mark. Flag a stamp whose value came from a changed-query retry after the first run raised. Flag an UNVERIFIED mark with no deploying task that runs the check. → ERROR.
- **Finding template:**
```
[ERROR] Executable EI check never executed
File: {EI file path} | Location: {section and check}
Issue: The check "{quoted check text}" has no Executed stamp and no UNVERIFIED mark, or it raised before a changed retry returned 0
Fix: Execute the check once, stamp the result or mark it UNVERIFIED with its deploying task, and correct the text at the source, per references/ei-fidelity.md §4.6 | Confidence: HIGH
```

---

## 4.7 A Later Decision Amends the Execution Input — Note, Re-Point, Re-Stamp

> [!constraint] A superseded sentence stays, gains a note, and the EI is reconciled again
> A later decision can supersede a sentence that a written EI states. A scaffold decision that closes an extraction gap is one case. A user's answer to a blocked extraction is another. A task file that reads the stale sentence then patches it by hand. Amend the EI itself.
>
> 1. **Note.** Keep the superseded sentence verbatim (§1). Write one note directly beneath it, in this form: `**Extractor note ({date}):** Superseded by {decision}, recorded in {location}. {What now holds.}`
> 2. **Re-point.** A decision can bring content of a Deferred or Out-of-Scope row into the EI. Remove that row from the log, and add a Cross-References row that maps the section to its source. When the decision changed a row's target, write the new target. Then run the four-step EI consistency procedure again (`agents/ei-extractor.md` Step 3).
> 3. **Re-stamp.** After the last edit, take every counter from one `measure_files.py` call over the EI files and the Deferred log. The first `Extracted:` figure is the line count of the file or Part that carries it. A split EI may add the whole-EI total after it. The lint rule `header-counters` warns when the first figure matches neither count. Change `Source lines:` when the decision changed the source set. Recompute `Retention:`. When task files already cite the EI, measure again each Required Context row that names an edited file, and the totals that hold that row. Re-point each row whose section moved to another part.
> 4. **Owner.** The actor that applies the decision amends the EI. That actor is the scaffolding session, or an extractor dispatched again with its `answers` field. A task file never carries the repair as a guard step.
>
> WRONG — the task file works around the stale sentence:
> ```
> EI:        The export writes one file per region.
> Task file: The EI is out of date. Write one file in total.
> ```
> CORRECT — the EI keeps the sentence and states what superseded it:
> ```
> The export writes one file per region.
> **Extractor note (2026-01-15):** Superseded by the single-file decision, recorded in the Master Plan's decision table. The export writes one file.
> ```

### Reviewer Check 143 — Superseded EI Sentence With No Extractor Note

- **Severity / Role / Type:** WARNING | EI Reviewer | NEW
- **What:** Every EI sentence that a decision recorded after the EI was written supersedes MUST carry an Extractor note directly beneath it. The Cross-References rows, the Deferred log and the header counters MUST reflect the decision.
- **Detection:** List each decision recorded after the EI was written, such as a decision-table row, a scaffold gate answer or a review ruling. Search the EI for the claim each decision changed. A sentence that states the old claim with no note beneath it → WARNING. Compare the first `Extracted:` figure with the measured line count of its file and of the whole EI. A figure that matches neither → WARNING.
- **Finding template:**
```
[WARNING] Superseded EI sentence with no Extractor note
File: {EI file path} | Location: {section}
Issue: "{quoted sentence}" was superseded by {decision} and carries no note, or the header counters predate the edit
Fix: Add the note, re-point the rows and re-stamp the counters, per references/ei-fidelity.md §4.7 | Confidence: MEDIUM
```

---

*Cross-references: [session-planning-protocol.md](session-planning-protocol.md) (plan hierarchy and naming), [task-file-and-tracking-requirements.md](task-file-and-tracking-requirements.md) (Required Context and task-file structure), [verify-before-cite.md](verify-before-cite.md) (§9.B verify-before-cite), [task-content-fidelity.md](task-content-fidelity.md) (§9.A Required Context fidelity), [scaffolding-hygiene.md](scaffolding-hygiene.md) §11 (mega-scaffold review-gate — the scaffold-time enforcement that prevents [destructive-change-requirements.md](destructive-change-requirements.md) §10.1 promises from being silently introduced).*
