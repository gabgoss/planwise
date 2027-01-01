"""Tests for scripts/scaffold_plan.py: one known-good and one known-bad case per gate of the command line, version 1, the config and the render.

The rules of version 2 have a test file for each module that holds them, and `scaffold_samples.py` holds the shared samples.
"""

import copy
import json
import re
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import lint_plan_strategy as lps
import markdown_parser
import scaffold_plan as sp
import scaffold_render as sr
import scaffold_samples
from scaffold_samples import (  # noqa: F401  -- offered to the other test files
    DESIGN,
    GONE,
    ORCH_DELEGATED,
    ORCH_DIRECT,
    OUTSIDE,
    REJECTED,
    TASK_1,
    TASK_REL,
    TEMPLATES,
    UNDO,
    VERSION_1_NOTE,
    _changed,
    _only,
    _spec_2_with,
    _t0,
    _task_error,
    _two_sprint_spec,
    _with_design,
    _write,
    _write_design,
    make_spec,
    make_spec_2,
)

# pytest finds a fixture by its name in the module of the test. Other test files take `orchard` from here.
orchard = scaffold_samples.orchard
rendered = scaffold_samples.rendered


def _walk(root):
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())


# ---- FILL invariant

def test_fill_invariant_clean_render(rendered):
    for rel, text in rendered.items():
        if rel.endswith(".md"):
            assert sp.unmasked_braces(text) == [], rel


def test_run_time_placeholders_render_literal(rendered):
    """The run fills these names at dispatch, so the author gets no marker for them."""
    marker = re.compile(r"<!-- FILL: \{(census:[^}]*|plugin_root)\} -->")
    for rel, text in rendered.items():
        if rel.endswith(".md"):
            assert marker.findall(text) == [], rel
    sprint = [text for rel, text in rendered.items() if sp.file_kind(rel) == "sprint"]
    orchestrations = [text for rel, text in rendered.items() if sp.file_kind(rel) == "orchestration"]
    assert (len(sprint), len(orchestrations)) == (1, 2)
    assert "{census:<Name>}" in sprint[0]
    for text in orchestrations:
        assert "{plugin_root}" in text
        assert "{census:<name>}" in text
    assert sp.unmasked_braces("run `{plugin_root}/x` with {census:n}\n") == []


def test_task_cell_starts_with_the_name_the_write_back_reads(rendered):
    """Each Orchestration and Sprint Plan task row names the file's name segment before the title."""
    sprint = next(text for rel, text in rendered.items() if sp.file_kind(rel) == "sprint")
    checked = 0
    for rel in rendered:
        if sp.file_kind(rel) != "task":
            continue
        stem = Path(rel).stem
        number, name = int(stem.split("-")[3]), stem.split("-")[-1]
        orch = next(text for r, text in rendered.items()
                    if sp.file_kind(r) == "orchestration" and Path(r).parent == Path(rel).parent)
        row = f"| {number} | {name}: Step {number} of the ledger |"
        assert row in orch, (rel, row)
        assert row in sprint, (rel, row)
        checked += 1
    assert checked == 4


def test_every_task_file_carries_a_self_row_seeded_at_its_own_size(rendered):
    """The self row names the file by its bare name, takes the next priority, and states the file's bytes."""
    checked = 0
    for rel, text in rendered.items():
        if sp.file_kind(rel) != "task":
            continue
        row = re.search(rf"^\| 2 \| `{re.escape(Path(rel).name)}` \| ([\d,.]+) \| ~([\d.]+)K \| READ \| this task file", text, re.MULTILINE)
        assert row, rel
        size = len(text.encode("utf-8"))
        assert row.group(1) == sp._fmt_kib(size), (rel, size)
        tokens = sp.estimate_tokens(size, "opus" if "-Opus-" in rel else "sonnet", sp.content_class_for(Path("x.md"))[1])
        assert f"~{row.group(2)}K" == sp._fmt_k(tokens), (rel, size)
        # The subtotal's reads term counts the self row beside the spec row (1.5K).
        sub = next(ln for ln in text.split("\n") if ln.startswith("**Context subtotal:**"))
        assert f"~{1.5 + float(row.group(2)):.1f}K" in sub, (rel, sub)
        checked += 1
    assert checked == 4


def test_a_template_without_a_self_row_renders_none(tmp_path):
    shutil.copytree(TEMPLATES, tmp_path / "t")
    path = tmp_path / "t" / "task-file.md"
    text = path.read_text(encoding="utf-8")
    kept = [ln for ln in text.split("\n") if not (ln.startswith("|") and "self row" in ln)]
    assert len(kept) == len(text.split("\n")) - 1  # the control: one example row went
    path.write_text("\n".join(kept), encoding="utf-8")
    files, _ = sp.render_all(make_spec(), tmp_path / "t")
    task = next(t for rel, t in files.items() if sp.file_kind(rel) == "task")
    assert "this task file" not in task


def test_fill_invariant_fires_on_known_bad_line():
    assert sp.unmasked_braces("plain {leaked} text\n") == ["leaked"]
    assert sp.unmasked_braces("ok <!-- FILL: {fine} --> text\n") == []


def test_rendered_task_carries_the_verdict_contract(rendered):
    tasks = {rel: text for rel, text in rendered.items()
             if re.search(r"-S\d{2}-\d{2}-\d{2}-(Sonnet|Opus|Haiku)-", rel)}
    assert len(tasks) == 4
    for rel, text in tasks.items():
        section = text.split("## Verification Commands", 1)[1].split("\n## ", 1)[0]
        for needle in ("[UNCERTAIN]", "count-equality", "never PASS"):
            assert needle in section, (rel, needle)


# ---- lint-spec

def test_lint_good_spec_is_clean():
    assert sp.lint_spec(make_spec(), TEMPLATES) == []


def test_lint_quotes_a_prose_required_context_row():
    spec = make_spec()
    prose = "the ledger parser and its helpers"
    spec["sprints"][0]["sessions"][0]["tasks"][0]["required_context"][0]["path"] = prose
    errors = sp.lint_spec(spec, TEMPLATES)
    assert len(errors) == 1
    assert "prose, not a path" in errors[0]
    assert json.dumps(spec["sprints"][0]["sessions"][0]["tasks"][0]["required_context"][0]) in errors[0]


def test_lint_rejects_missing_field_bad_agent_and_heading_keys():
    spec = make_spec()
    tasks = spec["sprints"][0]["sessions"][1]["tasks"]
    del tasks[0]["title"]
    tasks[1]["agent"] = "Mini"
    spec["extra_sections"] = ["Ledger Notes"]
    spec["optional_sections"] = ["Risk Mitigation"]
    errors = "\n".join(sp.lint_spec(spec, TEMPLATES))
    assert "missing required key 'title'" in errors
    assert "'agent' must be Opus, Sonnet or Haiku" in errors
    assert "unknown key 'extra_sections'" in errors
    assert '"Risk Mitigation" is not an OPTIONAL section' in errors


def test_lint_rejects_a_title_that_repeats_the_task_name():
    spec = make_spec()
    task = spec["sprints"][0]["sessions"][0]["tasks"][0]
    assert task["name"] == "ParseRows"
    task["title"] = "ParseRows: Step 1 of the ledger"
    errors = sp.lint_spec(spec, TEMPLATES)
    assert len(errors) == 1
    assert "'title' repeats the task name" in errors[0]
    for title in ("Parse the ParseRows input", "IndexRows: hand-off"):
        task["title"] = title
        assert sp.lint_spec(spec, TEMPLATES) == [], title


def test_cli_lint_exit_codes(tmp_path):
    good = tmp_path / "good.json"
    good.write_text(json.dumps(make_spec()), encoding="utf-8")
    bad_spec = make_spec()
    bad_spec["sprints"][0]["sessions"][0]["tasks"][1]["required_context"][0]["path"] = "Grep output of the ledger"
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps(bad_spec), encoding="utf-8")
    assert sp.main(["lint-spec", "--spec", str(good)]) == 0
    assert sp.main(["lint-spec", "--spec", str(bad)]) == 1


# ---- the `repos` list of the project config

GOOD_REPO = {
    "path": "tools/press", "rules": ["docs/press.md#Naming"], "min_agent": "Sonnet", "public": False,
    "forbids": ["npm publish"], "paid": ["tools/press/quote.py"], "ships": ["tools/press/dist/**"], "sweep": "",
    "generated": [{"from": ["parts/*.md"], "writes": ["index.md"], "command": "python press.py", "check": "python press.py --check"}],
    "gates": [{"kind": "lint", "paths": ["**/*.py"], "command": "ruff check {path}", "expect": ["exit 0"],
               "fails_on": "import os,sys", "fails_with": "E401", "version": "ruff --version"}],
    "reload": [{"paths": ["agents/*.md"], "how": "start a new session"}],
}


def _repo_errors(entry):
    errors = []
    sp._lint_repos({"repos": [entry]}, errors)
    return errors


def _repo_with(key, part=None, **changes):
    """GOOD_REPO with one value changed, or one key dropped when `part` names it."""
    entry = copy.deepcopy(GOOD_REPO)
    row = entry[key][0]
    row.update(changes)
    row.pop(part, None)
    return entry


def test_repos_refuses_a_generated_entry_that_names_no_written_file():
    assert _repo_errors(_repo_with("generated", "writes")) == [
        "config.repos[0].generated[0]: missing required key 'writes'"]


def test_repos_refuses_a_reload_entry_that_says_not_how():
    assert _repo_errors(_repo_with("reload", "how")) == ["config.repos[0].reload[0]: missing required key 'how'"]


@pytest.mark.parametrize("key,part", [("generated", "from"), ("generated", "command"), ("reload", "paths"), ("gates", "kind")])
def test_repos_refuses_each_other_missing_part(key, part):
    assert _repo_errors(_repo_with(key, part)) == [f"config.repos[0].{key}[0]: missing required key '{part}'"]
    assert _repo_errors(_repo_with(key, **{part: None})) == [f"config.repos[0].{key}[0]: missing required key '{part}'"]


def test_repos_accepts_a_full_entry_a_short_one_and_no_list():
    assert _repo_errors(GOOD_REPO) == []
    assert _repo_errors({"path": "."}) == []
    for config in (None, {}, {"repos": None}, {"repos": []}):
        errors = []
        sp._lint_repos(config, errors)
        assert errors == [], config


@pytest.mark.parametrize("entry,where", [
    (dict(GOOD_REPO, owner="x"), "config.repos[0]: unknown key 'owner'"),
    (_repo_with("generated", output="x"), "config.repos[0].generated[0]: unknown key 'output'"),
    (_repo_with("gates", cmd="x"), "config.repos[0].gates[0]: unknown key 'cmd'"),
    (_repo_with("reload", when="x"), "config.repos[0].reload[0]: unknown key 'when'"),
], ids=["entry", "generated", "gates", "reload"])
def test_repos_refuses_an_unknown_key_at_each_level(entry, where):
    errors = _repo_errors(entry)
    assert len(errors) == 1 and errors[0].startswith(where), errors


@pytest.mark.parametrize("entry,where", [
    ({"rules": []}, "config.repos[0]: missing required key 'path'"),
    ("tools/press", "config.repos[0]: expected an object"),
    (dict(GOOD_REPO, path=""), "config.repos[0]: 'path' must be"),
    (dict(GOOD_REPO, min_agent="Mini"), "config.repos[0]: 'min_agent' must be Opus, Sonnet or Haiku"),
    (dict(GOOD_REPO, public="yes"), "config.repos[0]: 'public' must be true or false"),
    (dict(GOOD_REPO, forbids="npm publish"), "config.repos[0]: 'forbids' must be a list"),
    (dict(GOOD_REPO, gates={"kind": "lint"}), "config.repos[0]: 'gates' must be a list"),
    (_repo_with("gates", kind="style"), "config.repos[0].gates[0]: 'kind' must be lint, test or other"),
    (_repo_with("generated", writes=[]), "config.repos[0].generated[0]: 'writes' must be a non-empty list"),
    (_repo_with("reload", how=" "), "config.repos[0].reload[0]: 'how' must be"),
])
def test_repos_refuses_a_wrong_value_with_its_field(entry, where):
    errors = _repo_errors(entry)
    assert len(errors) == 1 and errors[0].startswith(where), errors


def test_repos_that_is_no_list_is_refused():
    errors = []
    sp._lint_repos({"repos": {"path": "."}}, errors)
    assert len(errors) == 1 and errors[0].startswith("config: 'repos' must be a list")


# ---- orchestration Required Context by mode

REFERENCE_DOCS = ("session-planning-protocol.md", "session-context-budget.md", "session-plan-requirements.md")


def _required_context_files(text):
    section = text.split("## Required Context Files", 1)[1].split("\n---", 1)[0]
    return re.findall(r"^\| \d \| `([^`]+)` \|", section, flags=re.MULTILINE)


def test_delegated_orchestration_lints_clean_and_lists_plan_files_only(tmp_path, rendered):
    out = _write(tmp_path, rendered)
    assert lps.main([str(out / ORCH_DELEGATED)]) == 0
    text = (out / ORCH_DELEGATED).read_text(encoding="utf-8")
    assert _required_context_files(text) == ["QZX-Master-Plan.md", "QZX-S01-01-Recovery.md"]
    assert not any(name in text.split("## Execution Strategy", 1)[0] for name in REFERENCE_DOCS)


def test_direct_orchestration_keeps_the_reference_doc_rows_and_lints_clean(tmp_path, rendered):
    out = _write(tmp_path, rendered)
    assert lps.main([str(out / ORCH_DIRECT)]) == 0
    text = (out / ORCH_DIRECT).read_text(encoding="utf-8")
    assert _required_context_files(text) == [*REFERENCE_DOCS, "QZX-Master-Plan.md", "QZX-S01-02-Recovery.md"]


def test_delegated_known_bad_unfiltered_table_fails_the_linter(tmp_path, rendered):
    out = _write(tmp_path, rendered)
    target = out / ORCH_DELEGATED
    direct = (out / ORCH_DIRECT).read_text(encoding="utf-8")
    table = direct.split("## Required Context Files", 1)[1].split("\n---", 1)[0]
    text = target.read_text(encoding="utf-8")
    old = text.split("## Required Context Files", 1)[1].split("\n---", 1)[0]
    target.write_text(text.replace(old, table), encoding="utf-8", newline="\n")
    assert lps.main([str(target)]) == 1


# ---- the main-session marker

MARKER = "main session, because step 1 starts agents"


def test_a_spec_with_no_runs_in_renders_no_runs_in_line(rendered):
    tasks = [text for rel, text in rendered.items() if sp.file_kind(rel) == "task"]
    assert len(tasks) == 4
    assert not any("Runs In" in text for text in tasks)


def test_a_runs_in_value_renders_and_the_strategy_lint_honours_it(tmp_path):
    spec = make_spec()
    tasks = spec["sprints"][0]["sessions"][1]["tasks"]
    for task in tasks:
        task["agent"] = "Opus"
    tasks[1]["runs_in"] = MARKER
    assert sp.lint_spec(spec, TEMPLATES) == []
    files, _ = sp.render_all(spec, TEMPLATES)
    out = _write(tmp_path, files)
    session = (out / ORCH_DIRECT).parent
    marked = next(session.glob("*-Opus-VerifyRows.md"))
    text = marked.read_text(encoding="utf-8")
    assert text.count(f"\n**Runs In:** {MARKER}\n") == 1
    # The author writes the cited step after the build.
    text, count = re.subn(r"(?m)^1\. [^\r\n]*","1. Dispatch one agent per row.", text.split("## Execution Steps", 1)[1], count=1)
    assert count == 1
    head = marked.read_text(encoding="utf-8").split("## Execution Steps", 1)[0]
    marked.write_text(f"{head}## Execution Steps{text}", encoding="utf-8", newline="\n")
    findings, _count, honoured = lps.lint(out / ORCH_DIRECT)
    assert findings == []
    assert [line.split(": ", 1)[1] for line in honoured] == ["main-session task 2 (starts agents, step 1)"]
    # Control: without the marker the same two Opus tasks require DELEGATED.
    marked.write_text(marked.read_text(encoding="utf-8").replace(f"**Runs In:** {MARKER}\n", ""),
                      encoding="utf-8", newline="\n")
    findings, _count, honoured = lps.lint(out / ORCH_DIRECT)
    assert honoured == []
    assert len(findings) == 1
    assert "require DELEGATED" in findings[0]


@pytest.mark.parametrize("value", [
    "main session",
    "main session, because step 1 feels right",
    "Main session, because step 1 asks the user",
    "",
    7,
    ["main session, because step 1 asks the user"],
])
def test_a_malformed_runs_in_fails_lint(value):
    spec = make_spec()
    spec["sprints"][0]["sessions"][0]["tasks"][0]["runs_in"] = value
    errors = sp.lint_spec(spec, TEMPLATES)
    assert len(errors) == 1
    assert "'runs_in' must read \"main session, because step {n} {cause}\"" in errors[0]
    assert json.dumps(value) in errors[0]


def test_a_null_runs_in_is_the_same_as_an_absent_one():
    spec = make_spec()
    spec["sprints"][0]["sessions"][0]["tasks"][0]["runs_in"] = None
    assert sp.lint_spec(spec, TEMPLATES) == []
    files, _ = sp.render_all(spec, TEMPLATES)
    assert not any("Runs In" in text for rel, text in files.items() if sp.file_kind(rel) == "task")


# ---- the blind line

def test_a_spec_with_no_blind_to_renders_no_blind_to_line(rendered):
    tasks = [text for rel, text in rendered.items() if sp.file_kind(rel) == "task"]
    assert len(tasks) == 4
    assert not any("**Blind To:**" in text for text in tasks)


def test_a_blind_to_value_renders_its_line():
    spec = make_spec()
    spec["sprints"][0]["sessions"][0]["tasks"][1]["blind_to"] = "01, census:answer_key"
    assert sp.lint_spec(spec, TEMPLATES) == []
    files, _ = sp.render_all(spec, TEMPLATES)
    lines = [line for rel, text in files.items() if sp.file_kind(rel) == "task"
             for line in text.splitlines() if line.startswith("**Blind To:**")]
    assert lines == ["**Blind To:** 01, census:answer_key"]


@pytest.mark.parametrize("value", ["", "  ", 1, ["01"], "01\n02", "\n01", "01\n"])
def test_a_malformed_blind_to_fails_lint(value):
    spec = make_spec()
    spec["sprints"][0]["sessions"][0]["tasks"][0]["blind_to"] = value
    errors = sp.lint_spec(spec, TEMPLATES)
    assert len(errors) == 1
    assert "'blind_to' must be a one-line string" in errors[0]
    assert json.dumps(value) in errors[0]


@pytest.mark.parametrize("value", ["", 40, ["1M (cost)"], "~40K\n(1M)"])
def test_a_malformed_token_budget_fails_lint(value):
    spec = make_spec()
    spec["sprints"][0]["sessions"][0]["tasks"][0]["token_budget"] = value
    errors = sp.lint_spec(spec, TEMPLATES)
    assert len(errors) == 1
    assert "'token_budget' must be a one-line string" in errors[0]


def test_a_token_budget_string_renders_its_line():
    spec = make_spec()
    spec["sprints"][0]["sessions"][0]["tasks"][0]["token_budget"] = "~40K (exception: none)"
    assert sp.lint_spec(spec, TEMPLATES) == []
    files, _ = sp.render_all(spec, TEMPLATES)
    lines = [line for rel, text in files.items() if sp.file_kind(rel) == "task"
             for line in text.splitlines() if line.startswith("**Token Budget:**")]
    assert lines == ["**Token Budget:** ~40K (exception: none)"]


# ---- the template's own fences

def _commonmark_outside_fences(lines):
    """The lines a CommonMark reader takes as outside every fence. A fence closes on a bare marker of its
    own character, at least as long as the opener."""
    fence = None
    for line in lines:
        marker = re.match(r" {0,3}(`{3,}|~{3,})(.*)", line)
        if fence:
            if marker and marker.group(1)[0] == fence[0] and len(marker.group(1)) >= len(fence) \
                    and not marker.group(2).strip():
                fence = None
        elif marker and not (marker.group(1)[0] == "`" and "`" in marker.group(2)):
            fence = marker.group(1)
        else:
            yield line


@pytest.mark.parametrize("template", ["task-file.md", "orchestration.md", "sprint-plan.md", "recovery.md"])
def test_every_body_heading_stands_outside_a_commonmark_fence(template):
    """A nested sample must not close the fence around it: a later bare fence would then swallow headings."""
    body = sr.extract_body(TEMPLATES / template).splitlines()
    stacked = markdown_parser.fenced_lines(body)
    wanted = [line for i, line in enumerate(body) if i not in stacked and line.startswith("## ")]
    seen = set(_commonmark_outside_fences(body))
    assert wanted and [line for line in wanted if line not in seen] == []


# ---- file set

def test_rendered_paths_equal_the_spec_derived_set(tmp_path, rendered):
    out = _write(tmp_path, rendered)
    expected = sorted(sp.plan_paths(make_spec()))
    assert _walk(out) == expected
    assert len(expected) == 12  # master + sprint + 2 sessions x (orchestration, recovery, 2 tasks, .gitkeep)
    task = next(out.rglob("QZX-S01-01-01-Sonnet-ParseRows.md"))
    task.rename(task.with_name("QZX-S01-01-01-Sonnet-ParseRowz.md"))
    assert _walk(out) != expected


# ---- line endings, post-fence sections, OPTIONAL sections

def test_crlf_template_input_gives_lf_output(tmp_path):
    lf_dir, crlf_dir = tmp_path / "lf", tmp_path / "crlf"
    lf_dir.mkdir()
    crlf_dir.mkdir()
    for name in sp.TEMPLATE_FILES.values():
        text = (TEMPLATES / name).read_bytes().replace(b"\r\n", b"\n")
        (lf_dir / name).write_bytes(text)
        (crlf_dir / name).write_bytes(text.replace(b"\n", b"\r\n"))
    lf_files, _ = sp.render_all(make_spec(), lf_dir)
    crlf_files, _ = sp.render_all(make_spec(), crlf_dir)
    assert crlf_files == lf_files
    assert all("\r" not in t for t in crlf_files.values())


def test_recovery_post_fence_sections_are_not_rendered(rendered):
    recovery = next(t for rel, t in rendered.items() if rel.endswith("-Recovery.md"))
    post_fence = [ln for ln in sp.read_lf(TEMPLATES / "recovery.md").split("\n")[
        max(i for i, ln in enumerate(sp.read_lf(TEMPLATES / "recovery.md").split("\n")) if ln.startswith("```")):]
        if ln.startswith("## ")]
    assert post_fence, "the recovery template carries no H2 after its closing fence"
    for heading in post_fence:
        assert heading not in recovery


def test_optional_section_omitted_unless_opted_in():
    spec = make_spec()
    plain, _ = sp.render_all(spec, TEMPLATES)
    assert "## Out of Scope" not in plain["QZX-Master-Plan.md"]
    opted = copy.deepcopy(spec)
    opted["optional_sections"] = ["Out of Scope"]
    files, _ = sp.render_all(opted, TEMPLATES)
    assert "## Out of Scope" in files["QZX-Master-Plan.md"]
    assert sp.unmasked_braces(files["QZX-Master-Plan.md"]) == []


META_H3S = ["Source Material", "Expected Consolidated Context Parts", "Hypotheses", "User-Action Gates"]
GATED_SESSION = "Sprint-01-LedgerCore/Session-01-ReadPath/QZX-S01-01-"
OTHER_SESSION = "Sprint-01-LedgerCore/Session-02-WritePath/QZX-S01-02-"


def test_meta_plan_sections_render_only_when_opted_in():
    plain, _ = sp.render_all(make_spec(), TEMPLATES)
    assert "## Discovery Inputs" not in plain["QZX-Master-Plan.md"]
    # The heading line, not the phrase: the Recovery Change Log note names the section in prose.
    assert "\n## User-Action Gate" not in plain[GATED_SESSION + "Orchestration.md"]
    assert "\n## User-Action Gate" not in plain[GATED_SESSION + "Recovery.md"]

    opted = make_spec()
    opted["optional_sections"] = ["Discovery Inputs"]
    opted["sprints"][0]["sessions"][0]["optional_sections"] = ["User-Action Gate"]
    files, _ = sp.render_all(opted, TEMPLATES)

    master = files["QZX-Master-Plan.md"]
    assert master.count("\n## Discovery Inputs") == 1
    for heading in META_H3S:
        assert master.count(f"\n### {heading} <!-- REQUIRED when: spec version is 2 -->\n") == 1, heading
    assert sp.check_text(master, *sp.template_heading_sets(TEMPLATES)["master"])[1] == []

    # The Parts table names each Part's kind, and the gates table is preceded by the two gates of a Discovery plan.
    parts_header = "| Part | Topic | Kind | Scope | Target Bytes | Target Tokens |"
    assert master.count(parts_header) == 1
    assert master.count("<!-- FILL: {sprint or reference} -->") == 1
    data_row = master.split(parts_header)[1].split("\n")[2]
    assert data_row.count("<!-- FILL: {N} -->") == 3
    assert data_row.count("<!-- FILL: {topic} -->") == 1
    gates = master.split("\n### User-Action Gates <!-- REQUIRED when: spec version is 2 -->\n")[1].split("\n## ")[0]
    assert "approaches gate" in gates
    assert "ratification gate" in gates
    assert parts_header not in plain["QZX-Master-Plan.md"]
    assert "approaches gate" not in plain["QZX-Master-Plan.md"]
    assert "ratification gate" not in plain["QZX-Master-Plan.md"]

    for kind in ("Orchestration", "Recovery"):
        gated = files[GATED_SESSION + kind + ".md"]
        assert gated.count("\n## User-Action Gate") == 1, kind
        assert "\n## User-Action Gate" not in files[OTHER_SESSION + kind + ".md"], kind
        assert sp.check_text(gated, *sp.template_heading_sets(TEMPLATES)[kind.lower()])[1] == [], kind

    # The gate's no-answer branch and answers table. An unanswered or all-deferred gate never reads RATIFIED.
    gated_orch = files[GATED_SESSION + "Orchestration.md"]
    gated_rec = files[GATED_SESSION + "Recovery.md"]
    other_orch = files[OTHER_SESSION + "Orchestration.md"]
    other_rec = files[OTHER_SESSION + "Recovery.md"]
    answers_header = "| Gate | Question | Answer | Answered By | Date | Rationale |"
    # The render drops the template's guidance comment, so the Orchestration pins the column and its FILL.
    assert "| No Answer |" in gated_orch
    assert "the gate stays `OPEN` and the blocked task, or the session end, does not proceed" in gated_orch
    assert answers_header in gated_rec
    assert "never reads `RATIFIED`" in gated_rec
    assert "| No Answer |" not in other_orch
    assert answers_header not in other_rec

    # An open `session end` gate holds the closeout, the commit and the push. The template says so in the
    # gate row and the checklist, and the run handler reads the row by that name.
    assert "task-id, or `session end` to hold the closeout, the commit and the push" in gated_orch
    for orch in (gated_orch, other_orch):
        assert "An open `session end` gate holds this item" in orch
        assert "reads `RATIFIED` in Recovery" in orch
    run_handler = (TEMPLATES.parent / "handlers" / "run.md").read_text(encoding="utf-8")
    assert "find each row whose Blocks Task names `session end`" in run_handler


def test_schema_pin_fence_parity_is_bounded(rendered):
    depth = ()
    for line in ("```", "**Schema Pin**", "```sql", "DDL", "```", "Live as of", "```"):
        depth = sp.fence_step(line, depth)
    assert depth == ()
    task = rendered["Sprint-01-LedgerCore/Session-01-ReadPath/QZX-S01-01-01-Sonnet-ParseRows.md"]
    assert "Live as of: {YYYY-MM-DD}" in task
    assert "> [!constraint] No `~?` Placeholders in Token Estimates" in task


# ---- refusal

def test_render_refuses_a_non_empty_out(tmp_path):
    spec_path = tmp_path / "spec.json"
    spec_path.write_text(json.dumps(make_spec()), encoding="utf-8")
    out = tmp_path / "out"
    out.mkdir()
    (out / "keep.md").write_text("x", encoding="utf-8")
    assert sp.main(["render", "--spec", str(spec_path), "--out", str(out)]) == 2
    assert _walk(out) == ["keep.md"]
    fresh = tmp_path / "fresh"
    assert sp.main(["render", "--spec", str(spec_path), "--out", str(fresh)]) == 0
    assert _walk(fresh) == sorted(sp.plan_paths(make_spec()))
    shutil.rmtree(fresh)


# A spec that json.loads cannot turn into a value: an integer past the 4,300-digit conversion limit
# (ValueError), nesting deeper than the recursion limit (RecursionError), and plain malformed text.
UNPARSEABLE_SPECS = {"huge-int": "1" * 5000, "deep-nesting": "[" * 100000, "bad": "{bad"}


@pytest.mark.parametrize("payload", UNPARSEABLE_SPECS.values(), ids=UNPARSEABLE_SPECS.keys())
def test_render_and_lint_spec_refuse_an_unparseable_spec(tmp_path, capsys, payload):
    spec_path = tmp_path / "spec.json"
    spec_path.write_text(payload, encoding="utf-8")
    out = tmp_path / "out"
    assert sp.main(["render", "--spec", str(spec_path), "--out", str(out)]) == 2
    assert "REFUSED: cannot read spec" in capsys.readouterr().out
    assert not out.exists()
    assert sp.main(["lint-spec", "--spec", str(spec_path)]) == 2
    assert "ERROR: cannot read spec" in capsys.readouterr().out


# ---- review fixes: one known-good and one known-bad case per correctness finding

def _bare_env():
    return SimpleNamespace(tmpl="t", rec=sp.Rec(), vals={}, spec={}, item={})


def test_comments_stripped_on_plain_lines_only():
    body = ("## Notes\n\nplain <!-- gone one -->\n<!-- gone two -->\n> <!-- callout kept -->\n"
            "```text\n<!-- fence kept -->\n```\n")
    text = sp.render_doc(body, _bare_env(), [])
    assert "gone" not in text
    assert "> <!-- callout kept -->" in text
    assert "<!-- fence kept -->" in text


def test_task_file_keeps_the_callout_exemplar_comment(rendered):
    task = rendered[TASK_REL]
    assert "> <!-- netted to ~34K by the targeted-read discipline" in task
    assert "Below the table, each of these rows" not in task  # a plain-line comment is still stripped


TYPE_CASES = {
    "outputs_empty": (lambda s: _t0(s).update(outputs=[]), "'outputs' must be a non-empty list"),
    "outputs_string": (lambda s: _t0(s).update(outputs="src/a.py"), "'outputs' must be a non-empty list"),
    "kib_string": (lambda s: _t0(s)["required_context"][0].update(kib="4"), "'kib' must be a number"),
    "tokens_k_string": (lambda s: _t0(s)["required_context"][0].update(tokens_k="1.5"),
                        "'tokens_k' must be a number"),
    "sprint_number_string": (lambda s: s["sprints"][0].update(number="1"), "'number' must be an integer"),
    "task_number_bool": (lambda s: _t0(s).update(number=True), "'number' must be an integer"),
    "depends_on_bool": (lambda s: s["sprints"][0]["sessions"][0]["tasks"][1].update(depends_on=[True]),
                        "'depends_on' must be a list of task numbers"),
    "pair_unhashable": (lambda s: s.update(parallel_pairs=[[[1], 1]]), "is not a pair of two different"),
    "pair_self": (lambda s: s.update(parallel_pairs=[[1, 1]]), "is not a pair of two different"),
}


def test_typed_fields_known_good_pair_and_types_lint_clean():
    spec = _two_sprint_spec()
    spec["parallel_pairs"] = [[1, 2]]
    assert sp.lint_spec(spec, TEMPLATES) == []
    files, _ = sp.render_all(spec, TEMPLATES)
    assert "| Sprint-01 ∥ Sprint-02 |" in files["QZX-Master-Plan.md"]


@pytest.mark.parametrize("case", sorted(TYPE_CASES))
def test_typed_field_errors_are_lint_lines_and_render_refuses(tmp_path, capsys, case):
    mutate, expected = TYPE_CASES[case]
    spec = make_spec()
    mutate(spec)
    errors = sp.lint_spec(spec, TEMPLATES)
    assert any(expected in e for e in errors), errors
    spec_path = tmp_path / "spec.json"
    spec_path.write_text(json.dumps(spec), encoding="utf-8")
    assert sp.main(["render", "--spec", str(spec_path), "--out", str(tmp_path / "out")]) == 2
    assert not (tmp_path / "out").exists()
    assert any(ln.startswith("LINT: ") and expected in ln for ln in capsys.readouterr().out.splitlines())


DUPLICATE_CASES = {
    "sprint": (lambda s: s["sprints"][1].update(number=1), "duplicate sprint number 1"),
    "session": (lambda s: s["sprints"][0]["sessions"][1].update(number=1), "duplicate session number 1"),
    "task": (lambda s: s["sprints"][0]["sessions"][0]["tasks"][1].update(number=1), "duplicate task number 1"),
}


@pytest.mark.parametrize("case", sorted(DUPLICATE_CASES))
def test_duplicate_numbers_fail_lint(case):
    mutate, expected = DUPLICATE_CASES[case]
    spec = _two_sprint_spec()
    assert sp.lint_spec(spec, TEMPLATES) == []
    mutate(spec)
    assert any(expected in e for e in sp.lint_spec(spec, TEMPLATES))


def test_render_all_refuses_to_overwrite_a_path_it_produced():
    spec = make_spec()
    assert len(sp.render_all(spec, TEMPLATES)[0]) == 12
    spec["sprints"][0]["sessions"][1].update(number=1, name="ReadPath")
    with pytest.raises(AssertionError, match="already produced"):
        sp.render_all(spec, TEMPLATES)


@pytest.mark.parametrize("path", ["Makefile", "Dockerfile", "src/orchard/", "src/output_writer.py",
                                  "docs/output-format.md"])
def test_one_word_paths_are_not_prose(path):
    spec = make_spec()
    _t0(spec)["required_context"][0]["path"] = path
    assert sp.lint_spec(spec, TEMPLATES) == []


@pytest.mark.parametrize("path", ["the ledger parser and its helpers", "Grep 'ledger' over src/orchard"])
def test_multi_word_prose_paths_still_fail_lint(path):
    spec = make_spec()
    _t0(spec)["required_context"][0]["path"] = path
    errors = sp.lint_spec(spec, TEMPLATES)
    assert len(errors) == 1 and "prose, not a path" in errors[0]


def test_template_h2_inside_a_closed_fence_does_not_desync():
    patterns, catch = sp.template_heading_sets(TEMPLATES)["task"]
    pasted = "## Objective\n\n```markdown\n## Objective\n```\n\n## Ledger Notes\n"
    assert sp.check_text(pasted, patterns, catch) == (2, ["## Ledger Notes"])


def test_template_h2_inside_a_stuck_fence_still_resyncs():
    patterns, catch = sp.template_heading_sets(TEMPLATES)["task"]
    stuck = "## Objective\n\n```\nnever closed\n\n## Notes for Agent\n"
    assert sp.check_text(stuck, patterns, catch) == (2, [])


def _open_runs(lines):
    """The count of fence levels still open after `lines`, from an empty stack."""
    depth = ()
    for line in lines:
        depth = sp.fence_step(line, depth)
    return len(depth)


def test_fence_step_run_length():
    four, three = "`" * 4, "`" * 3
    assert _open_runs([four, "text", four]) == 0
    assert _open_runs([four + "markdown", three]) == 1
    assert _open_runs([four + "markdown", three, "x", three]) == 1
    assert _open_runs([four + "markdown", three, "x", three, four]) == 0
    assert _open_runs([four + "markdown", three + "bash", "x", three]) == 1
    assert _open_runs([four + "markdown", three + "bash", "x", three, four]) == 0
    assert _open_runs([three, "s", three + "sql", "d", three, "l"]) == 1
    assert _open_runs([three, "s", three + "sql", "d", three, "l", three]) == 0


def test_check_text_four_backtick_block_hides_inner_h2():
    patterns, catch = sp.template_heading_sets(TEMPLATES)["task"]
    inner = "## Objective\n\n" + "`" * 4 + "markdown\n" + "`" * 3 + "\n## Objective\n" + "`" * 3 + "\n" + "`" * 4 + "\n\n## Notes for Agent\n"
    assert sp.check_text(inner, patterns, catch) == (2, [])


def test_fence_stack_callers_treat_an_inner_three_backtick_run_as_content():
    import plan_build as pb
    import scaffold_deviations as sd

    four, three = "`" * 4, "`" * 3
    patterns, _ = sp.template_heading_sets(TEMPLATES)["task"]
    wrapped = [four + "markdown", three, "{}", three, four]
    levels = pb.heading_levels(["## Objective"] + [wrapped[0], wrapped[1], "### Inner", wrapped[3], wrapped[4], "### Real"], patterns)
    assert levels == {0: 2, 6: 3}
    lines = ["a", "---", "b", wrapped[0], wrapped[1], "---", wrapped[3], wrapped[4], "c"]
    assert pb.footer_separator(lines, 0, len(lines)) == 1
    text = "\n".join(["<!-- doc: D1 -->", "<!-- section: ## Objective -->", wrapped[0], wrapped[1],
                      "<!-- fill: x -->", wrapped[3], wrapped[4]])
    docs, errors = pb.parse_bodies(text)
    assert errors == [] and docs["D1"]["fills"] == {}
    heads, plain = sd.outside_fence("\n".join(["## Objective", wrapped[0], wrapped[1], "## Notes for Agent",
                                               wrapped[3], wrapped[4], "plain line"]), patterns)
    assert list(heads) == ["## Objective"] and plain == ["plain line"]


OUTPUT_LINE = "**Output:** `{path where deliverable should be saved, e.g., Outputs/{Abbrev}-{description}.md}`"


def test_handler_rewrites_a_wrapped_field_line_whole(tmp_path, rendered):
    expected = "**Output:** `src/orchard/parse.py`, and `Outputs/QZX-parse.md`"
    assert expected in rendered[TASK_REL].split("\n")
    for name in sp.TEMPLATE_FILES.values():
        text = sp.read_lf(TEMPLATES / name)
        if name == "task-file.md":
            assert OUTPUT_LINE in text
            text = text.replace(OUTPUT_LINE, OUTPUT_LINE.replace("saved, e.g.", "saved,\ne.g."))
        (tmp_path / name).write_bytes(text.encode("utf-8"))
    task = sp.render_all(make_spec(), tmp_path)[0][TASK_REL]
    assert expected in task.split("\n")
    assert "e.g., Outputs/" not in task


def test_render_reports_a_residual_failure_in_one_line(tmp_path, capsys, monkeypatch):
    spec_path = tmp_path / "spec.json"
    spec_path.write_text(json.dumps(make_spec()), encoding="utf-8")

    def boom(*_args, **_kwargs):
        raise ValueError("first\nsecond")

    monkeypatch.setattr(sp, "render_all", boom)
    assert sp.main(["render", "--spec", str(spec_path), "--out", str(tmp_path / "out")]) == 2
    out = capsys.readouterr().out.splitlines()
    assert out == [VERSION_1_NOTE,
                   ("REFUSED: the render failed on a lint-clean spec (ValueError: first second). "
                    "Fix: correct the spec; lint-spec did not catch this case.")]


def _scaffold_render_names():
    """Every public module-level name scaffold_render.py defines: its functions, classes and assignments."""
    import ast

    import scaffold_render

    tree = ast.parse(Path(scaffold_render.__file__).read_text(encoding="utf-8"))
    names = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            names.append(node.name)
        elif isinstance(node, ast.Assign):
            names.extend(t.id for t in node.targets if isinstance(t, ast.Name))
    if not names:
        raise RuntimeError("scaffold_render.py defines no module-level name; the re-export test would see nothing")
    return sorted(n for n in names if not n.startswith("_"))


@pytest.mark.parametrize("name", _scaffold_render_names())
def test_split_keeps_every_render_name_on_scaffold_plan(name):
    """The render engine moved to scaffold_render.py; every name it defines still resolves on scaffold_plan."""
    import scaffold_render

    assert hasattr(sp, name), f"scaffold_plan no longer re-exports {name} from scaffold_render"
    assert getattr(sp, name) is getattr(scaffold_render, name)
