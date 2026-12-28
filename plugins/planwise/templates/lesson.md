# Lesson File Template

Use this template when creating `LL-{NNN}-{Domain}-{Name}.md` under `{lessons_dir}/`.

---

```yaml
---
id: LL-{NNN}
title: {Descriptive title}
date: {YYYY-MM-DD}
source: {session reference}
category: {anti-pattern | pattern | process}
severity: {low | medium | high}
language: [{python | csharp | javascript | ...}]
technology: [{specific tech}]
domain: [{project domains}]
status: documented
applied-as: null
promotion-target: [rule|code|claude-md|agent|skill|settings]   # one or more target types; multi-value = coarse / split-candidate
origin: {planwise | owned-tool | foreign-tool | model-call | own-rules | own-code | other}   # the matched Resolution Matrix row
enforced-by: "{kind}: {what fires when this failure recurs}"                                # or "none: {one-line reason}"; quoted, because the value holds a colon; kinds are lesson_check_kinds in config.yaml
# promoted-to:                                                  # owning backlog item id(s), e.g. BB-{NNN}; set at capture-archive
# superseded-by:                                                # the newer lesson's id, LL-{NNN}; set when a newer lesson replaces this one
# scripts:                                                      # Scripts/LL-{NNN}/{name} entries, relative to {lessons_dir}; written at capture by lesson_scripts.py --attach
# rule-as:                                                      # DEPRECATED alias for applied-as — read for back-compat, never written
---

# LL-{NNN}-{Domain}: {Same title as frontmatter}

## Context

{What happened — specific file, function, input, error.}

## Lesson

{The insight or fix. Include WRONG/CORRECT code examples for anti-patterns.}

## Applies To

{When this lesson is relevant — technologies, file patterns, scenarios.}

## Session Script

{Only for a lesson captured from a session helper script. Purpose in one sentence. The exact invocation. The inputs the script hardcodes (from the enumerator's flags). Classification: REUSABLE or FEATURE-CANDIDATE. The investigation ask: "Investigate whether this script can be reused or generalized. Inputs to parameterize: …". The file is attached under Scripts/LL-{NNN}/ and listed in `scripts:`.}
```

The frontmatter pointer fields' semantics are defined once, in `references/lessons-schema.md § Pointer Fields — Authoritative Definition`. The `promotion-target:`, `origin:` and `enforced-by:` values are defined once, in the same file, under `Promotion Target — Authoritative Definition`, `Resolution Matrix` and `Enforcement Answer`. Do not restate them here.
