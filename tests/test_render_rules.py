"""Tests for scripts/render_rules.py: the rules and the lines that bind the files of a task."""

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
SCRIPTS = Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import lint_task_file_structure as lint
import plan_fields as pf
import plan_price_rules as price
import render_rules as ru
import render_steps as st
import scaffold_plan as sp
from check_identifier_leaks import git_env
from test_plan_fields import Sample
from test_render_checks import ran
from test_render_rows import INDEX, PARSE, PLAN, pairs_of, render_2
from test_scaffold_plan import TEMPLATES, make_spec

RULE = "---\npaths:\n  - \"src/**\"\n---\n\n# Parser Rules\n\nSee [the guide](../../docs/orchard-guide.md#ledger).\n\n## Line Ends\n\nWrite `lf` only.\n\n## Names\n\nUse whole words.\n"


@pytest.fixture
def sample(tmp_path):
    return Sample(tmp_path)


def put(sample, path, text=RULE):
    (sample.root / path).parent.mkdir(parents=True, exist_ok=True)
    (sample.root / path).write_text(text, encoding="utf-8")


def rules_in(text):
    return dict(pairs_of(text)).get("rules", [])


def found(sample, config=None, task=0, texts=()):
    spec, errors = sample.derived()
    assert errors == []
    sprint = spec["sprints"][0]
    session = sprint["sessions"][0]
    return ru.task_rules(spec, sprint, session, session["tasks"][task], sample.root, config, texts)


def repos(*rules, path="."):
    return {"repos": [{"path": path, "rules": list(rules)}]}


# ---- the rules in the task file

def test_a_task_that_edits_a_file_under_a_project_rule_holds_the_rule(sample):
    put(sample, ".claude/rules/parser.md")
    files = render_2(sample)[1]
    lines = rules_in(files[PARSE])
    assert "**Rule:** `.claude/rules/parser.md`" in lines
    assert "> Write `lf` only." in lines and "> # Parser Rules" in lines
    assert not any("paths:" in line for line in lines)
    assert rules_in(files[INDEX]) == []  # this task writes nothing below `src`


def test_a_rule_that_two_outputs_share_is_pasted_once(sample):
    put(sample, ".claude/rules/parser.md", RULE.replace("src/**", "{src,docs}/**"))
    lines = rules_in(render_2(sample, config=repos(".claude/rules/parser.md"))[1][PARSE])
    assert sum(line.startswith("**Rule:**") for line in lines) == 1
    assert lines.count("> Use whole words.") == 1


def test_a_rule_with_a_heading_gives_its_section_only(sample):
    put(sample, "docs/style.md")
    lines = rules_in(render_2(sample, config=repos("docs/style.md#Line Ends"))[1][PARSE])
    assert "**Rule:** `docs/style.md` ## Line Ends" in lines
    assert "> Write `lf` only." in lines
    assert not any("whole words" in line or "Parser Rules" in line for line in lines)


@pytest.mark.parametrize(("rules", "wanted"), [
    (["docs/style.md#Line Ends", "docs/style.md"], [("docs/style.md", "")]),
    (["docs/style.md#line-ends", "./docs/style.md#Line Ends"], [("docs/style.md", "## Line Ends")]),
    (["docs/style.md#Names", "docs/style.md#Parser Rules"], [("docs/style.md", "# Parser Rules")]),
    (["docs/style.md#Gone"], [("docs/style.md", "")]),
    (["docs/style.md#Names", "docs/style.md#Line Ends"], [("docs/style.md", "## Names"), ("docs/style.md", "## Line Ends")]),
])
def test_each_place_of_a_rule_stands_once(sample, rules, wanted):
    put(sample, "docs/style.md")
    assert [tuple(rule) for rule in found(sample, repos(*rules))] == wanted


@pytest.mark.parametrize(("text", "wanted"), [
    ("Follow `.claude/rules/names.md`.", [(".claude/rules/names.md", "")]),
    ("Follow .claude/rules/names.md, as always.", [(".claude/rules/names.md", "")]),
    ("Follow `.claude/rules/names.md#Line Ends` and go on.", [(".claude/rules/names.md", "## Line Ends")]),
    ("Follow [it](.claude/rules/names.md#line-ends).", [(".claude/rules/names.md", "## Line Ends")]),
    ("Follow `.claude/rules/names.md` ## Names here.", [(".claude/rules/names.md", "## Names")]),
    ("Follow .claude\\rules\\names.md.", [(".claude/rules/names.md", "")]),
    ("Follow docs/orchard-guide.md.", []), ("Follow .claude/rules/names.mdx.", []), ("Follow the names.", []),
])
def test_a_rule_that_a_text_names_is_found(sample, text, wanted):
    put(sample, ".claude/rules/names.md", RULE.partition("---\n\n")[2])
    assert [tuple(rule) for rule in found(sample, texts=[text])] == wanted
    sample.task["steps"][0]["text"] = text
    assert [tuple(rule) for rule in found(sample)] == wanted


def test_a_text_names_a_rule_of_another_repos_entry(sample):
    put(sample, "docs/style.md")
    config = repos("docs/style.md", path="elsewhere")
    assert found(sample, config) == []
    sample.task["criteria"][0]["text"] = "The parser follows docs/style.md."
    assert [tuple(rule) for rule in found(sample, config)] == [("docs/style.md", "")]


@pytest.mark.parametrize("config", [None, {}, {"repos": None}, {"repos": "src"}, {"repos": [{"path": "."}, 3]}, {"repos": [{"path": ".", "rules": "x.md"}]},
                                    {"repos": [{"path": ".", "rules": [3, " "]}]}])
def test_a_config_without_rules_gives_none(sample, config):
    assert found(sample, config, texts=[None, 3]) == []


def test_a_rule_that_is_not_on_the_disk_is_named(sample):
    lines = rules_in(render_2(sample, config=repos("docs/gone.md#Names"))[1][PARSE])
    assert any("`docs/gone.md`" in line and "not on the disk" in line for line in lines)


def test_a_rule_file_that_the_task_creates_is_no_rule_yet(sample):
    sample.spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"][1]["path"] = ".claude/rules/parse.md"
    sample.task["outputs"][1]["path"] = ".claude/rules/parse.md"
    assert found(sample, texts=["Write .claude/rules/parse.md."]) == []


def test_a_pasted_rule_changes_no_structure_of_the_task_file(sample):
    text = "# Rules\n\n## Success Criteria\n\n| 1 | a |\n\n```\n<!-- /from: rules -->\n## Open\n"
    bare = render_2(sample)[1][PARSE]
    put(sample, "docs/style.md", text)
    ruled = render_2(sample, config=repos("docs/style.md"))[1][PARSE]

    def frame(body):
        own = ("### Rules of the Repositories", "<!-- from: rules -->", "<!-- /from: rules -->")  # a task without a rule has no such section
        return [line for line in body.split("\n") if line.startswith(("#", "```", "| ", "<!--")) and not line.startswith(own)]
    assert "> <!-- /from: rules -->" in ruled
    assert [line for line in frame(ruled) if "~" not in line] == [line for line in frame(bare) if "~" not in line]


def test_a_plan_of_version_1_keeps_its_file(tmp_path):
    put(Sample(tmp_path), ".claude/rules/all.md", RULE.replace("src/**", "**"))
    files, _rec = sp.render_all(make_spec(), TEMPLATES, project_root=tmp_path / "orchard", config=repos(".claude/rules/all.md"))
    assert not any("**Rule:**" in text for text in files.values())


def test_a_rule_below_the_home_folder_names_no_user(sample, monkeypatch):
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(sample.root.parent / "keeper"))
    put(sample, "../keeper/style.md", "# Style\n\nOne line.\n")
    lines = rules_in(render_2(sample, config=repos("~/style.md"))[1][PARSE])
    assert lines[0] == "**Rule:** `~/style.md`" and "> One line." in lines


# ---- the links

@pytest.mark.parametrize(("target", "wanted"), [
    ("../../docs/guide.md", "../../docs/guide.md"), ("names.md", "../../.claude/rules/names.md"), ("names.md#a-b", "../../.claude/rules/names.md#a-b"),
    ("#line-ends", "../../.claude/rules/parser.md#line-ends"), ("../../plans/one/file.md", "file.md"), ("../../plans/one/", "./"), ("sub/", "../../.claude/rules/sub/"),
    ("https://example.org/a.md", "https://example.org/a.md"), ("mailto:a@example.org", "mailto:a@example.org"), ("C:/x/a.md", "C:/x/a.md"), ("/x/a.md", "/x/a.md"),
    ("{plugin_root}/a.md", "{plugin_root}/a.md"), ("", ""), ("a%20b.md", "../../.claude/rules/a%20b.md"), ("sub\\a.md", "../../.claude/rules/sub/a.md"),
])
def test_a_link_leads_from_the_written_file_to_the_same_place(tmp_path, target, wanted):
    source, written = ".claude/rules/parser.md", "plans/one/task.md"
    assert ru.relative_link(source, target, written) == wanted
    assert ru.relative_link(tmp_path / source, target, tmp_path / written) == wanted


def test_a_link_inside_one_file_stays():
    assert ru.relative_link("a/b.md", "#top", "a/b.md") == "#top"


def test_the_links_of_a_pasted_rule_lead_from_the_folder_of_the_task(sample):
    text = ("# Links\n\nSee [`one`](one.md), ![two](<two b.md> \"Two\") and [net](https://example.org).\n\n[ref]: three.md\n\n"
            "Not `[four](four.md)`.\n\n```\n[five](five.md)\n```\n")
    put(sample, "docs/links.md", text)
    lines = rules_in(render_2(sample, config=repos("docs/links.md"))[1][PARSE])
    up = "../" * len((PLAN / PARSE).parent.parts)
    assert f"> See [`one`]({up}docs/one.md), ![two](<{up}docs/two b.md> \"Two\") and [net](https://example.org)." in lines
    assert f"> [ref]: {up}docs/three.md" in lines
    assert "> Not `[four](four.md)`." in lines and "> [five](five.md)" in lines


def test_the_code_of_a_pasted_rule_keeps_its_links_also_in_a_list_and_behind_a_quote(sample):
    put(sample, "docs/links.md", "# Links\n\n1. Run this:\n   ```\n   [five](five.md)\n   ```\n\n> ```\n> [six](six.md)\n> ```\n\nThen [seven](seven.md).\n")
    lines = rules_in(render_2(sample, config=repos("docs/links.md"))[1][PARSE])
    up = "../" * len((PLAN / PARSE).parent.parts)
    assert ">    [five](five.md)" in lines and "> > [six](six.md)" in lines
    assert f"> Then [seven]({up}docs/seven.md)." in lines


# ---- an output in another repository

@pytest.fixture
def press(sample):
    """The first task edits a file of a repository of its own below `vendor/press`."""
    put(sample, "vendor/press/docs/rows.md", "# Notes\n")
    subprocess.run(["git", "init", "-q", str(sample.root / "vendor/press")], check=True, capture_output=True, env=git_env())
    sample.spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"][1].update(path="vendor/press/docs/rows.md", action="edit")
    sample.task["outputs"][1]["path"] = "vendor/press/docs/rows.md"
    sample.task["criteria"][1]["checks"][0]["command"] = "grep -c '^## Row Format' vendor/press/docs/rows.md"
    sample.report["steps"][0]["reads"][0]["path"] = "vendor/press/docs/rows.md"
    return sample


def test_an_output_in_another_repository_gets_the_status_the_commit_and_the_peer_line(press):
    lines = "\n".join(rules_in(render_2(press)[1][PARSE]))
    assert "Read `git -C vendor/press status --porcelain` before the first edit and after the last one." in lines
    assert "The status of the plan's repository says nothing about vendor/press." in lines
    assert "`git -C vendor/press add -- docs/rows.md` and then `git -C vendor/press commit -m \"<message>\" -- docs/rows.md`" in lines
    assert "Leave a file that the task did not write out of both commands." in lines
    assert "A changed path in vendor/press that no output of this task names belongs to a peer. Leave it as it is and report it." in lines


def test_the_printed_commit_takes_a_new_file_and_an_edited_one(press):
    outputs = press.spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"]
    outputs.append({"path": "vendor/press/docs/new.md", "action": "create"})
    press.task["outputs"].append({"path": "vendor/press/docs/new.md"})
    line = next(line for line in rules_in(render_2(press)[1][PARSE]) if "The orchestrator commits" in line)
    put(press, "vendor/press/docs/new.md", "# New\n")
    for key in ("name", "email"):
        assert ran(press, f"git -C vendor/press config user.{key} a@example.org")[0] == 0
    for command in re.findall(r"`(git [^`]+)`", line):
        code, told = ran(press, command)
        assert code == 0, told
    assert ran(press, "git -C vendor/press ls-tree -r --name-only HEAD")[1].split() == ["docs/new.md", "docs/rows.md"]


@pytest.mark.parametrize("command, target", [("mv", "vendor/press/docs/lines.md"), ("mv", "docs/lines.md"), ("git -C vendor/press mv", "vendor/press/docs/lines.md")])
def test_the_printed_commit_takes_the_old_place_of_a_moved_file(press, command, target):
    planned, typed = press.spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"][1], press.task["outputs"][1]
    planned.update(path=target, action="move", moved_from="vendor/press/docs/rows.md")
    typed["path"] = press.report["steps"][0]["reads"][0]["path"] = target
    press.task["criteria"][1]["checks"][0]["command"] = f"grep -c '^## Row Format' {target}"
    git = "git -C vendor/press"
    for line in (f"{git} config user.name a", f"{git} config user.email a@example.org", f"{git} add -A", f"{git} commit -q -m Rows"):
        assert ran(press, line)[0] == 0
    spec, _errors = press.derived()
    files = sp.render_all(pf.to_core(spec, press.root), TEMPLATES, project_root=press.root, plan_dir=press.root / PLAN, fields=spec)[0]
    line = next(line for line in rules_in(files[PARSE]) if "The orchestrator commits" in line)
    inside = target.startswith("vendor")
    assert ran(press, f"{command} {'docs/rows.md docs/lines.md' if command != 'mv' else f'vendor/press/docs/rows.md {target}'}")[0] == 0
    for text in re.findall(r"`(git [^`]+)`", line):
        code, told = ran(press, text)
        assert code == 0, told
    assert ran(press, f"{git} ls-tree -r --name-only HEAD")[1].split() == (["docs/lines.md"] if inside else [])
    assert ran(press, f"{git} status --porcelain")[1].strip() == ""


def test_a_root_behind_a_link_changes_no_link_of_a_rule(sample, tmp_path):
    put(sample, ".claude/rules/parser.md")
    link = tmp_path / "linked"
    if sys.platform == "win32":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(sample.root)], check=True, capture_output=True)
    else:
        os.symlink(sample.root, link)
    spec = sample.derived()[0]
    files = sp.render_all(pf.to_core(spec, link), TEMPLATES, project_root=link, plan_dir=sample.root / PLAN, fields=spec)[0]
    wanted = "../" * len((PLAN / PARSE).parent.parts)
    assert f"> See [the guide]({wanted}docs/orchard-guide.md#ledger)." in rules_in(files[PARSE])


def test_the_binding_source_row_and_the_sentence_of_step_1_satisfy_the_lint_of_a_task_file(press):
    spec, files = render_2(press)
    file = press.root / PLAN / PARSE
    file.parent.mkdir(parents=True)
    copy = pf.session_copy(spec, spec["sprints"][0]["sessions"][0], root=press.root)
    (file.parent / "QZX-S01-01-Fields.json").write_text(copy, encoding="utf-8")

    def findings(text):
        file.write_text(text, encoding="utf-8")
        return {finding.rule for finding in lint.lint_text(text, str(file))}

    asked = {lint.RULE_CROSS_REPO_STEP_ONE, lint.RULE_CROSS_REPO_BINDING}
    assert files[PARSE].count(st.FULL_READ) == 1
    assert findings(files[PARSE]) & asked == set()
    assert findings(files[PARSE].replace(st.FULL_READ, "").replace("BINDING SOURCE", "")) >= asked  # the lint sees the other repository


# ---- the items that a task names

LOCK = {"id": "D9", "kind": "decision", "statement": "Each writer locks the ledger first", "reason": "Two writers lost rows", "reason_from": "own judgment"}
LOCKED = "- D9 (decision): Each writer locks the ledger first. Reason: Two writers lost rows."


def test_a_decision_that_a_step_only_cites_stands_in_its_task_file(sample):
    sample.spec["items"].append(dict(LOCK))
    assert not any(LOCKED in text for text in render_2(sample)[1].values())
    sample.task["steps"][0]["text"] = "Write the parser and apply D9."
    files = render_2(sample)[1]
    assert LOCKED in rules_in(files[PARSE])
    assert "### Rules of the Repositories" in files[PARSE]
    assert LOCKED not in files[INDEX]


def test_a_flag_stands_in_each_task_that_it_names(sample):
    sample.spec["items"].append({"id": "F9", "kind": "flag", "statement": "The ledger moved to `data/`", "tasks": ["S01-01-01"]})
    files = render_2(sample)[1]
    assert "- F9 (flag): The ledger moved to `data/`" in rules_in(files[PARSE])
    assert "The ledger moved" not in files[INDEX]


def names_in(sample, texts=()):
    spec, errors = sample.derived()
    assert errors == []
    session = spec["sprints"][0]["sessions"][0]
    return [item["id"] for item in ru.task_items(spec, spec["sprints"][0], session, session["tasks"][0], sample.root, texts=texts)]


@pytest.mark.parametrize(("text", "wanted"), [
    ("Apply D9.", ["D9"]), ("See `D9`/R1, not D90.", ["R1", "D9"]), ("Apply D9.4 or D9-a or a.D9.", []), ("Nothing.", []),
    ("Do what N1 says.", ["S01-01.N1"]), ("Do what S01-01.N1 says.", ["S01-01.N1"]), ("Do what S01-02.N1 says.", ["S01-02.N1"]),
    ("Keep D1.", []),  # the step covers D1 and prints it
    ("Meet C1.", []),  # the criterion of the task
])
def test_a_text_names_an_item_by_its_id(sample, text, wanted):
    sample.spec["items"] += [dict(LOCK), {"id": "C1", "kind": "rule", "statement": "One rule with the name of a criterion", "check": {"none": "no check"}}]
    sample.spec["items"][-1].pop("check")
    spec = sample.derived()[0]
    session = spec["sprints"][0]["sessions"][0]

    def found_ids(texts):
        return [item["id"] for item in ru.task_items(spec, spec["sprints"][0], session, session["tasks"][0], sample.root, texts=texts)]

    assert found_ids([text]) == wanted  # a text of the bodies file
    session["tasks"][0]["steps"][0]["text"] = text
    assert found_ids([]) == wanted


def test_an_item_that_a_named_item_names_comes_along(sample):
    sample.spec["items"] += [dict(LOCK, statement="Lock as D10 says"), dict(LOCK, id="D10", statement="Lock by the path, against D9")]
    assert names_in(sample, ["Apply D9."]) == ["D9", "D10"]
    sample.spec["items"][0]["statement"] = "The ledger stays flat, as in D9."  # the item that the step prints
    assert names_in(sample) == ["D9", "D10"]


@pytest.mark.parametrize("key", ["reason", "answer", "default"])
def test_an_item_that_the_reason_the_answer_or_the_default_names_comes_along(sample, key):
    sample.spec["items"] += [dict(LOCK), dict(LOCK, id="D10")]
    spec = sample.derived()[0]
    next(item for item in spec["items"] if item["id"] == "D9")[key] = "As D10 says"
    session = spec["sprints"][0]["sessions"][0]
    assert [item["id"] for item in ru.task_items(spec, spec["sprints"][0], session, session["tasks"][0], sample.root, texts=["Apply D9."])] == ["D9", "D10"]


def test_a_flag_with_the_id_of_a_criterion_still_reaches_its_task(sample):
    spec = sample.derived()[0]
    spec["items"] = [{"id": "C1", "kind": "flag", "statement": "The ledger moved", "tasks": ["QZX-S01-01-01"]}]
    session = spec["sprints"][0]["sessions"][0]
    assert [item["id"] for item in ru.task_items(spec, spec["sprints"][0], session, session["tasks"][0], sample.root)] == ["C1"]


def test_an_item_that_a_quote_of_the_source_names_comes_along(sample):
    sample.spec["items"] += [dict(LOCK), {"id": "R7", "kind": "rule", "source": {"path": "docs/orchard-guide.md", "part": '"Apply D9 first"'}}]
    spec = sample.derived()[0]
    session = spec["sprints"][0]["sessions"][0]
    assert [item["id"] for item in ru.task_items(spec, spec["sprints"][0], session, session["tasks"][0], sample.root, texts=["See R7."])] == ["D9", "R7"]


@pytest.mark.parametrize("change", [{"defect": "It breaks D9"}, {"keeps": ["The lock of D9"]}])
def test_an_item_that_a_change_names_stands_in_the_task_file(sample, change):
    sample.spec["items"].append(dict(LOCK))
    spec = sample.derived()[0]
    session = spec["sprints"][0]["sessions"][0]
    session["tasks"][0]["changes"][0].update(change)
    assert [item["id"] for item in ru.task_items(spec, spec["sprints"][0], session, session["tasks"][0], sample.root)] == ["D9"]


@pytest.mark.parametrize(("tasks", "meta", "found"), [
    (["QZX-S01-01-01"], False, True), (["QZX-META-S01-01-01"], True, True), ([" QZX-S01-01-01 "], False, True), (["QZX-S01-01-02"], False, False),
    (["writes: src/orchard"], False, True), (["writes: src/orchard/parse.py"], False, True), (["writes: src/other"], False, False)])
def test_a_flag_finds_its_task_in_each_form_of_tasks(sample, tasks, meta, found):
    spec = sample.derived()[0]
    spec["items"].append({"id": "F9", "kind": "flag", "statement": "The ledger moved", "tasks": tasks})
    spec["meta"] = meta
    session = spec["sprints"][0]["sessions"][0]
    assert ("F9" in [item["id"] for item in ru.task_items(spec, spec["sprints"][0], session, session["tasks"][0], sample.root)]) is found


@pytest.mark.parametrize("statement", ["It costs {size:QZX-S01-01-01} here.", "As {fact:nothing} says.", ""])
def test_the_price_of_a_task_resolves_no_text_of_an_item(sample, statement):
    sample.spec["items"].append({"id": "F9", "kind": "flag", "statement": statement, "tasks": ["QZX-S01-01-01"]})
    spec, errors = sample.derived()
    assert errors == []
    sample.errors()  # each fault is an error line, and none stops the lint
    task = spec["sprints"][0]["sessions"][0]["tasks"][0]
    assert price.pasted_items(spec, spec["sprints"][0], spec["sprints"][0]["sessions"][0], task, sample.root, None) >= len(statement)


# ---- the texts of the bodies file

@pytest.mark.parametrize("texts", [{"fills": [("step 1", "Follow `docs/names.md`.")]}, {"sections": [("Notes for Agent", "Follow `docs/names.md ## Names`.")]}])
def test_a_rule_that_only_a_body_text_names_is_pasted_into_its_task(sample, texts):
    put(sample, "docs/names.md")
    config = repos("docs/names.md", path="other")
    spec = sample.derived()[0]

    def rendered(name):
        bodies = {name: {"source": "bodies", "fills": {(key, None): text for key, text in texts.get("fills", ())}, "sections": dict(texts.get("sections", ()))}}
        return sp.render_all(pf.to_core(spec, sample.root), TEMPLATES, project_root=sample.root, plan_dir=sample.root / PLAN, fields=spec, bodies=bodies,
                             config=config)[0]

    files = rendered("S01-01-02")
    assert any(line.startswith("**Rule:** `docs/names.md`") for line in rules_in(files[INDEX]))
    assert rules_in(files[PARSE]) == []
    assert rules_in(rendered("S01-01-01")[INDEX]) == []
