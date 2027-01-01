"""Tests for scripts/render_window.py: how the estimate of a task adds up, and how full the main session gets."""

import re
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
SCRIPTS = Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import plan_fields as pf
import plan_price_rules
import render_window as rw
import scaffold_plan as sp
import token_saver_writeback as tsw
from check_expected_output import declared_budget
from dispatch_model_override import subtotal_figures
from test_plan_fields import Sample
from test_render_rows import (
    INDEX,
    ORCHESTRATION,
    PARSE,
    PLAN,
    REPORT,
    line_of,
    pairs_of,
    render_2,
)
from test_scaffold_plan import TEMPLATES, make_spec

SUBTOTAL, HEADER = "**Context subtotal:**", "**Estimated Tokens:**"
TERM_RE = re.compile(r"~([\d.]+)K \(((?:[^()]|\([^()]*\))*)\)")
PART_RE = re.compile(r"([a-z][a-z ]*?) (\d+) x ([\d.]+)K")


@pytest.fixture
def sample(tmp_path):
    return Sample(tmp_path)


def delegate(sample, **main):
    session = sample.spec["sprints"][0]["sessions"][0]
    session["mode"] = "DELEGATED"
    for number, cause in main.items():
        session["tasks"][int(number[-1]) - 1]["runs_in"] = cause


def terms_of(line):
    """{the label of an addend: its figure} of a line."""
    return {label: Decimal(size) for size, label in TERM_RE.findall(line)}


def header_of(text):
    return Decimal(re.fullmatch(r"~([\d.]+)K", line_of(text, HEADER).removeprefix(HEADER).strip())[1])


def total_of(line):
    return Decimal(re.search(r"= \*\*~([\d.]+)K total\*\*$", line)[1])


def window_of(files, rel=ORCHESTRATION):
    return next(line for line in dict(pairs_of(files[rel]))["window"] if line)


def grow(sample, path, size):
    (sample.root / path).write_text("x" * (size - 1) + "\n", encoding="utf-8")


# ---- the estimate of a task

@pytest.mark.parametrize("size", [0, 26_130, 90_157])
def test_the_printed_addends_give_the_total_of_the_header(sample, size):
    if size:
        grow(sample, "tests/test_parse.py", size)
        sample.task["steps"][0]["reads"].append({"path": "tests/test_parse.py", "for": "The cases"})
    # The plain spec holds another figure, as a header that nobody derived would.
    files = render_2(sample, change=lambda core: [task.update(estimate_k=34) for task in core["sprints"][0]["sessions"][0]["tasks"]])[1]
    for rel in (PARSE, INDEX, REPORT):
        line = line_of(files[rel], SUBTOTAL)
        assert sum(terms_of(line).values()) == total_of(line) == header_of(files[rel])
        assert "FILL" not in line and total_of(line) not in (0, 34)


def test_the_budget_of_a_task_over_its_limit_shows_the_total_of_the_header(sample):
    sample.task["over_limit"] = [{"what": "task", "choice": "1M", "why": "One long read"}]
    files = render_2(sample)[1]
    assert line_of(files[PARSE], "**Token Budget:**") == f"**Token Budget:** ~{header_of(files[PARSE])}K (exception: 1M (cost), because: One long read)"
    assert "**Token Budget:**" not in files[INDEX]


def test_the_line_prints_each_addend_that_price_returns(sample, monkeypatch):
    monkeypatch.setattr(plan_price_rules, "ADDENDS", (*plan_price_rules.ADDENDS, ("printed", (lambda *_: 1_250,))))
    spec, files = render_2(sample)
    price = pf.price(spec, spec["sprints"][0]["sessions"][0], spec["sprints"][0]["sessions"][0]["tasks"][0], root=sample.root)
    terms = terms_of(line_of(files[PARSE], SUBTOTAL))
    assert [label.split()[0].rstrip(":") for label in terms] == ["reads", "rules", "output", "working", "printed"]
    assert [abs(shown * 1000 - tokens) <= 50 for shown, tokens in zip(terms.values(), price["addends"].values(), strict=True)] == [True] * 5
    assert terms["printed"] == Decimal("1.3")  # half a tenth goes up


def test_the_parts_of_the_work_add_up_to_its_addend(sample, monkeypatch):
    monkeypatch.setattr(plan_price_rules, "WORK_COSTS", {**plan_price_rules.WORK_COSTS, "step": (1_025, "assumed")})
    sample.task["steps"][1]["retries"] = 4
    line = line_of(render_2(sample)[1][PARSE], SUBTOTAL)
    label, size = next((label, size) for label, size in terms_of(line).items() if label.startswith("working"))
    parts = PART_RE.findall(label)
    assert ("repair rounds", "1", "3") in parts and ("further tries", "4", "0.5") in parts and ("steps", "2", "1.025") in parts
    assert sum(int(number) * Decimal(cost) for _name, number, cost in parts) == size
    assert total_of(line) == sum(terms_of(line).values())


def test_a_piece_of_work_without_a_word_shows_its_own_name(sample, monkeypatch):
    monkeypatch.setattr(plan_price_rules, "WORK_COSTS", {**plan_price_rules.WORK_COSTS, "review": (2_000, "assumed")})
    counts = plan_price_rules.work_counts
    monkeypatch.setattr(plan_price_rules, "work_counts", lambda up, task: {**counts(up, task), "review": 3})
    assert "review 3 x 2K" in line_of(render_2(sample)[1][PARSE], SUBTOTAL)


def test_the_readers_of_the_line_take_its_figures(sample):
    text = render_2(sample)[1][INDEX]
    terms = terms_of(line_of(text, SUBTOTAL))
    assert declared_budget(text) == terms["output"] * 1000
    reads = next(size for label, size in terms.items() if label.startswith("reads"))
    assert subtotal_figures(text) == (float(reads), float(terms["output"]))


def write_plan(sample, files):
    plan = sample.root / PLAN
    for rel, text in files.items():
        (plan / rel).parent.mkdir(parents=True, exist_ok=True)
        (plan / rel).write_text(text, encoding="utf-8", newline="\n")
    return plan


def test_the_write_back_rolls_the_line_and_the_header_again(sample):
    plan = write_plan(sample, render_2(sample)[1])
    before = line_of((plan / PARSE).read_text(encoding="utf-8"), SUBTOTAL)
    longer(plan, PARSE, 30_000)
    tasks = [plan / rel for rel in (PARSE, INDEX, REPORT)]
    report = tsw.write_estimates(tasks, plan, sample.root)
    assert report["unreadable"] == []
    text = (plan / PARSE).read_text(encoding="utf-8")
    line = line_of(text, SUBTOTAL)
    assert sum(terms_of(line).values()) == total_of(line) == header_of(text)
    assert line != before and line.partition(" + ")[2].rpartition(" = ")[0] == before.partition(" + ")[2].rpartition(" = ")[0]
    assert tsw.write_estimates(tasks, plan, sample.root)["written"] == []


def test_the_write_back_writes_the_total_into_the_budget_line(sample):
    sample.task["over_limit"] = [{"what": "task", "choice": "1M", "why": "One read of ~90K"}]
    plan = write_plan(sample, render_2(sample)[1])
    text = (plan / PARSE).read_text(encoding="utf-8")
    (plan / PARSE).write_text(f"{text}\n{'A longer brief. ' * 900}\n", encoding="utf-8", newline="\n")
    tasks = [plan / PARSE, plan / INDEX]
    tsw.write_estimates(tasks, plan, sample.root)
    after = (plan / PARSE).read_text(encoding="utf-8")
    assert header_of(after) != header_of(text)
    assert line_of(after, "**Token Budget:**") == f"**Token Budget:** ~{header_of(after)}K (exception: 1M (cost), because: One read of ~90K)"
    assert tsw.write_estimates(tasks, plan, sample.root)["written"] == []


def test_a_budget_line_behind_the_header_keeps_its_figure(sample):
    plan = write_plan(sample, render_2(sample)[1])
    with (plan / PARSE).open("a", encoding="utf-8", newline="\n") as file:
        file.write("\n**Token Budget:** ~7K (an example)\n")
    tsw.write_estimates([plan / PARSE], plan, sample.root)
    assert "\n**Token Budget:** ~7K (an example)\n" in (plan / PARSE).read_text(encoding="utf-8")


def test_a_typed_budget_of_version_1_keeps_its_figure(tmp_path):
    spec = make_spec()
    spec["sprints"][0]["sessions"][0]["tasks"][0]["token_budget"] = "~7K (exception: one long read)"
    files = sp.render_all(spec, TEMPLATES)[0]
    rel, text = next((rel, text) for rel, text in files.items() if "**Token Budget:** ~7K" in text)
    task = tmp_path / rel
    task.parent.mkdir(parents=True)
    task.write_text(text.replace(line_of(text, SUBTOTAL), f"{SUBTOTAL} ~900K (reads) + ~2K (output) = **~902K total**"), encoding="utf-8", newline="\n")
    tsw.write_estimates([task], tmp_path, tmp_path)
    after = task.read_text(encoding="utf-8")
    assert "900K" not in line_of(after, SUBTOTAL) and "**Token Budget:** ~7K (exception: one long read)" in after


def test_a_plan_of_version_1_keeps_the_markers_of_the_line():
    files = sp.render_all(make_spec(), TEMPLATES)[0]
    texts = [text for text in files.values() if f"\n{SUBTOTAL}" in text]
    assert texts and all("FILL: {O}" in line_of(text, SUBTOTAL) and "(rules)" not in text for text in texts)
    assert not any("**Main session window:**" in text for text in files.values())


# ---- the window of the main session

def test_a_direct_session_of_six_tasks_shows_its_whole_window(sample):
    session, fields = sample.spec["sprints"][0]["sessions"][0], sample.files["S01-01"]["tasks"]
    session.update(mode="DIRECT", mode_reason="The user asked for it")
    grow(sample, "docs/orchard-guide.md", 78_000)
    for number in range(3, 7):
        name = f"docs/part-{number}.md"
        session["tasks"].append({"number": number, "name": f"Part{number}", "title": "Write a part", "agent": "Sonnet", "agent_reason": "One document",
                                 "outputs": [{"path": name, "action": "create"}]})
        fields.append({"number": number, "outputs": [{"path": name, "adds_bytes": 100}],
                       "steps": [{"number": 1, "text": "Write it.", "reads": [{"path": "docs/orchard-guide.md", "for": "The rows"}]}],
                       "criteria": [{"text": "It stands.", "checks": [{"command": f"test -s {name}", "expect": ["exit 0"], "fails_on": "today"}]}]})
    spec, _errors = sample.derived()
    files = sp.render_all(pf.to_core(spec, sample.root), TEMPLATES, project_root=sample.root, plan_dir=sample.root / PLAN, fields=spec, config={})[0]
    line = window_of(files)
    terms = terms_of(line)
    assert [*terms] == ["start cost, assumed", "Orchestration", "Recovery", "6 task files", "reads of the main-session tasks 01, 02, 03, 04, 05, 06", "2 further files of the orchestrator"]
    assert terms["reads of the main-session tasks 01, 02, 03, 04, 05, 06"] >= 4 * 30
    total = Decimal(re.match(r"\*\*Main session window:\*\* ~([\d.]+)K tokens, above the session target of 150K: ", line)[1])
    assert total == sum(terms.values()) > 150


def test_the_files_of_the_plan_have_the_sizes_of_the_surface(sample):
    delegate(sample)
    text = render_2(sample)[1][ORCHESTRATION]
    surface = {row[1]: Decimal(row[4].strip("~K ")) for row in (["", *(cell.strip() for cell in line.split("|")[1:])] for line in text.split("\n") if line.startswith("| `"))
               if len(row) > 5 and row[4].startswith("~")}
    terms = terms_of(dict(pairs_of(text))["window"][0])
    assert terms["Orchestration"] == surface["`QZX-S01-01-Orchestration.md`"] > 0
    assert terms["Recovery"] == surface["`QZX-S01-01-Recovery.md`"] > 0
    assert terms["2 task files"] == surface[f"`{PARSE.rpartition('/')[2]}`"] + surface[f"`{INDEX.rpartition('/')[2]}`"]


def test_a_delegated_session_counts_its_returns_and_no_read(sample):
    delegate(sample)
    grow(sample, "docs/orchard-guide.md", 52_000)
    terms = terms_of(window_of(render_2(sample)[1]))
    assert "2 returns x 18 lines" in terms and not any("reads" in label for label in terms)
    assert terms["2 returns x 18 lines"] == Decimal("1.4")


def test_a_main_session_task_of_a_delegated_session_adds_its_reads(sample):
    delegate(sample, task_1="main session, because step 1 asks the user")
    grow(sample, "docs/orchard-guide.md", 52_000)
    sample.task["steps"][0]["reads"][0].pop("part")
    terms = terms_of(window_of(render_2(sample)[1]))
    assert "1 return x 18 lines" in terms
    # The task file stands among the task files, so it is no part of the reads.
    assert terms["reads of the main-session task 01"] == Decimal("20.0")


def test_each_dispatch_of_a_task_gives_a_return(sample):
    delegate(sample)
    sample.task["stops"] = [{"after_step": 1, "leaves": "The parser"}]
    assert "3 returns x 18 lines" in terms_of(window_of(render_2(sample)[1]))


def config_of(median=None, target=None):
    context = {}
    if median is not None:
        context["token_saver_session_start_range"] = {"min": 1, "median": median, "max": 90_000}
    if target is not None:
        context["token_saver_session_target"] = target
    return {"context": context}


@pytest.mark.parametrize(("median", "label", "size"), [(None, "start cost, assumed", "54.0"), (0, "start cost, assumed", "54.0"), (71_000, "start cost", "71.0")])
def test_the_line_says_whether_somebody_measured_the_start_cost(sample, median, label, size):
    assert terms_of(window_of(render_2(sample, config=config_of(median))[1]))[label] == Decimal(size)


@pytest.mark.parametrize(("target", "told"), [(None, "within the session target of 150K"), (200_500, "within the session target of 200.5K"), ("60000", "above the session target of 60K"),
                                              (0, "within the session target of 150K"), ("many", "within the session target of 150K"), (True, "within the session target of 150K")])
def test_the_line_names_the_session_target_of_the_config(sample, target, told):
    assert f", {told}: " in window_of(render_2(sample, config=config_of(target=target))[1])


def test_a_window_as_large_as_the_target_is_within_it(sample):
    line = window_of(render_2(sample, config={})[1])
    size = int(sum(terms_of(line).values()) * 1000)
    assert "within" in window_of(render_2(sample, config=config_of(target=size))[1])
    assert "above" in window_of(render_2(sample, config=config_of(target=size - 1))[1])


def surface_of(text):
    return {row[0].strip("` "): Decimal(row[3].strip("~K ")) for row in (line.split("|")[1:] for line in text.split("\n") if line.startswith("| `"))
            if len(row) > 4 and row[3].strip().startswith("~")}


def sum_of(line):
    return Decimal(re.match(r"\*\*Main session window:\*\* ~([\d.]+)K tokens, ", line)[1])


def longer(plan, rel, size):
    with (plan / rel).open("a", encoding="utf-8", newline="\n") as file:
        file.write("\n" + "x" * size + "\n")


def window_now(plan):
    text = (plan / ORCHESTRATION).read_text(encoding="utf-8")
    return window_of({ORCHESTRATION: text}), surface_of(text)


def test_the_write_back_writes_the_window_again(sample):
    sample.task["steps"][0]["reads"][0].pop("part")
    plan = write_plan(sample, render_2(sample, config=config_of(target=85_000))[1])
    before = window_now(plan)[0]
    assert "within the session target of 85K" in before
    longer(plan, PARSE, 30_000)
    longer(plan, ORCHESTRATION.replace("Orchestration", "Recovery"), 9_000)
    grow(sample, "docs/orchard-guide.md", 52_000)
    tasks = [plan / PARSE, plan / INDEX]
    report = tsw.write_estimates(tasks, plan, sample.root)
    line, surface = window_now(plan)
    terms = terms_of(line)
    assert [*terms] == [*terms_of(before)] and terms["start cost, assumed"] == Decimal("54.0")
    assert terms["Orchestration"] == surface["QZX-S01-01-Orchestration.md"]
    assert terms["Recovery"] == surface["QZX-S01-01-Recovery.md"] > terms_of(before)["Recovery"] + 3
    assert terms["2 task files"] == sum(surface[rel.rpartition("/")[2]] for rel in (PARSE, INDEX)) > terms_of(before)["2 task files"] + 10
    assert terms["reads of the main-session tasks 01, 02"] == Decimal("20.0")
    assert sum_of(line) == sum(terms.values()) and "above the session target of 85K" in line
    assert [(change["old"], change["new"]) for change in report["changes"] if change["what"] == "Main session window"] == [(before, line)]
    size = (plan / ORCHESTRATION).stat().st_size
    assert f"| `QZX-S01-01-Orchestration.md` | READ | {size / 1024:.1f} |" in (plan / ORCHESTRATION).read_text(encoding="utf-8")
    assert tsw.write_estimates(tasks, plan, sample.root)["written"] == []


def test_the_window_of_a_delegated_session_keeps_its_returns(sample):
    delegate(sample)
    plan = write_plan(sample, render_2(sample)[1])
    longer(plan, INDEX, 30_000)
    tsw.write_estimates([plan / INDEX], plan, sample.root)
    line, surface = window_now(plan)
    assert terms_of(line)["2 returns x 18 lines"] == Decimal("1.4")
    assert terms_of(line)["2 task files"] == sum(surface[rel.rpartition("/")[2]] for rel in (PARSE, INDEX)) > 14


# ---- the further files of the orchestrator

GUIDE = "docs/orchard-guide.md"
PLAN_FILES = [f"{PLAN.as_posix()}/{name}" for name in ("Sprint-01-LedgerCore/QZX-S01-Sprint-Plan.md", "QZX-Master-Plan.md")]


def further_of(files, rel=ORCHESTRATION):
    """[(path, figure, whether it is an estimate)] of the line below the window."""
    line = line_of(files[rel], "**Further files of the orchestrator:** ")
    return [(path, Decimal(size), bool(estimated)) for path, size, estimated in re.findall(r"`([^`]+)`(?:, the part `[^`]+`)? ~([\d.]+)K(, estimated)?", line)]


def gate(sample, *hands):
    """A gate of a DELEGATED session for each of these documents."""
    delegate(sample)
    sample.spec["sprints"][0]["sessions"][0]["gates"] = [
        {"id": f"G{n}", "before": "QZX-S01-01-02", "hands": text, "outcomes": [{"value": "go", "allows": "yes", "then": "go on"}]} for n, text in enumerate(hands, 1)]


def test_a_document_of_a_gate_and_the_plans_count_in_the_window(sample):
    gate(sample, GUIDE)
    grow(sample, GUIDE, 520_000)
    line = window_of(files := render_2(sample)[1])
    found = further_of(files)
    assert [row[0] for row in found] == [*PLAN_FILES, GUIDE] and [row[2] for row in found] == [True, True, False]
    assert terms_of(line)["3 further files of the orchestrator"] == sum(row[1] for row in found) >= 150
    assert "above the session target of 150K" in line


def test_a_file_that_another_addend_holds_counts_once(sample):
    orch = ORCHESTRATION.rpartition("/")[0]
    gate(sample, GUIDE, f"`{GUIDE}`", f"{PLAN.as_posix()}/{ORCHESTRATION}", f"{PLAN.as_posix()}/{orch}/{PARSE.rpartition('/')[2]}")
    assert [row[0] for row in further_of(render_2(sample)[1])] == [*PLAN_FILES, GUIDE]
    sample.task["steps"][0]["reads"][0].pop("part")
    sample.spec["sprints"][0]["sessions"][0]["tasks"][0]["runs_in"] = "main session, because step 1 asks the user"
    assert [row[0] for row in further_of(render_2(sample)[1])] == PLAN_FILES


def test_a_part_of_a_file_has_the_size_of_its_part(sample):
    gate(sample, f"{GUIDE} ## Rows")
    (sample.root / GUIDE).write_text("# Guide\n\n" + "x" * 90_000 + "\n\n## Rows\n\n" + "y" * 5_000 + "\n", encoding="utf-8")
    files = render_2(sample)[1]
    assert f"`{GUIDE}`, the part `## Rows` ~" in line_of(files[ORCHESTRATION], "**Further files")
    assert 1 < further_of(files)[-1][1] < 5


def tree(folder, **sizes):
    for name, size in sizes.items():
        file = folder / name.replace("__", "/").replace("_md", ".md")
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("x" * size, encoding="utf-8")


def test_a_folder_of_the_installed_plugin_has_the_size_of_its_files(sample):
    size = rw._tokens_today("{plugin_root}/templates/", "", sample.root, None)
    assert size == rw._tokens_today((SCRIPTS.parent / "templates").as_posix(), "", sample.root, None) > 20_000


@pytest.mark.parametrize("is_repository", [False, True])
@pytest.mark.parametrize("place", ["../beside", "vendor/press"])
def test_a_folder_that_the_project_does_not_list_has_the_size_of_its_files(sample, place, is_repository):
    root, folder = sample.root / "project", sample.root / "project" / place
    root.mkdir()
    tree(folder, docs__a_md=4_000, docs__deep__b_md=4_000)
    whole = rw._tokens_today(f"{place}/docs", "", root, None)
    assert whole > 1_500
    (folder / "docs" / "__pycache__").mkdir()
    (folder / "docs" / "__pycache__" / "c.md").write_text("x" * 9_000, encoding="utf-8")
    (folder / "docs" / "left.md").write_text("x" * 9_000, encoding="utf-8")
    if is_repository:
        (folder / ".gitignore").write_text("__pycache__/\nleft.md\n", encoding="utf-8")
        subprocess.run(["git", "init", "-q", str(folder)], check=True, capture_output=True)
        assert rw._tokens_today(f"{place}/docs/", "", root, None) == whole
    else:
        assert whole * 3 < rw._tokens_today(f"{place}/docs/", "", root, None) < whole * 4


def test_a_folder_that_its_repository_ignores_as_a_whole_has_the_size_of_its_files(sample):
    folder = sample.root / "home"
    tree(folder, plugins__docs__a_md=4_000)
    subprocess.run(["git", "init", "-q", str(folder)], check=True, capture_output=True)
    (folder / ".gitignore").write_text("plugins/\n", encoding="utf-8")
    (sample.root / "project").mkdir()
    assert rw._tokens_today("../home/plugins/docs", "", sample.root / "project", None) > 700


def test_an_ignored_folder_of_the_project_counts_and_the_repository_in_it_answers_for_itself(sample):
    root = sample.root / "project"
    tree(root, vendor__in__docs__a_md=4_000, vendor__in__node__b_md=90_000)
    (root / ".gitignore").write_text("vendor/\n", encoding="utf-8")
    (root / "vendor" / "in" / ".gitignore").write_text("node/\n.gitignore\n", encoding="utf-8")
    for folder in (root, root / "vendor" / "in"):
        subprocess.run(["git", "init", "-q", str(folder)], check=True, capture_output=True)
    sizes = [rw._tokens_today(path, "", root, None) for path in ("vendor/in/docs/", "vendor/in/", "vendor/")]
    assert sizes[0] > 700 and len(set(sizes)) == 1


def test_the_root_comes_from_the_own_plan_beside_the_master_plan_of_another_one(tmp_path):
    plan = tmp_path / "Plans" / "A"
    for path in (plan / "Sprint-01-Rows" / "ABC-S01-Sprint-Plan.md", tmp_path / "Plans" / "B" / "XYZ-Master-Plan.md"):
        path.parent.mkdir(parents=True)
        path.write_text("# Plan\n", encoding="utf-8")
    foreign, own = ("Plans/B/XYZ-Master-Plan.md", 1.0), ("Plans/A/Sprint-01-Rows/ABC-S01-Sprint-Plan.md", 1.0)
    assert rw._project_root([foreign, own], plan, []) == rw._project_root([foreign], plan, [own[0]]) == tmp_path


def test_each_spelling_of_a_folder_gives_its_size(sample):
    tree(sample.root, docs__deep__a_md=4_000)
    sizes = {rw._tokens_today(path, "", sample.root, None) for path in ("docs/deep", "./docs/deep/", (sample.root / "docs/deep").as_posix(), "docs/../docs/deep")}
    assert len(sizes) == 1 and sizes.pop() > 700


def test_the_write_back_measures_the_further_files_again(sample):
    gate(sample, GUIDE, "docs/parse-notes.md", "docs/deep/")
    (sample.root / "docs/deep").mkdir()
    grow(sample, "docs/deep/one.md", 9_000)
    files = render_2(sample)[1]
    plan = write_plan(sample, files)
    before = {path: size for path, size, _estimated in further_of(files)}
    grow(sample, GUIDE, 200_000)
    grow(sample, "docs/deep/two.md", 30_000)
    report = tsw.write_estimates([plan / PARSE], plan, sample.root)
    assert not [entry for entry in report["unreadable"] if entry["what"] == "Main session window"]
    text = (plan / ORCHESTRATION).read_text(encoding="utf-8")
    now = {path: (size, estimated) for path, size, estimated in further_of({ORCHESTRATION: text})}
    assert [*now] == [*before] and now[GUIDE][0] > 60 and now["docs/deep"][0] > before["docs/deep"] + 8
    assert all(now[path][0] > 0 and not now[path][1] for path in PLAN_FILES)
    # The first task writes this file, so the plan gives its size.
    assert now["docs/parse-notes.md"] == (before["docs/parse-notes.md"], True) and before["docs/parse-notes.md"] > 0
    terms = terms_of(window_now(plan)[0])
    assert terms[f"{len(now)} further files of the orchestrator"] == sum(size for size, _estimated in now.values())
    assert sum_of(window_now(plan)[0]) == sum(terms.values())
    assert tsw.write_estimates([plan / PARSE], plan, sample.root)["written"] == []


def test_a_sprint_plan_that_the_same_run_rewrites_has_its_new_size_in_the_window(sample):
    gate(sample, GUIDE)
    files, place = render_2(sample)[1], sample.root / PLAN_FILES[0]

    def written(pad):
        """The plan with a Sprint Plan that is `pad` bytes longer, and the size of this file before the run and behind it."""
        plan = write_plan(sample, files)
        longer(plan, PARSE, 30_000)
        with place.open("a", encoding="utf-8", newline="\n") as file:
            file.write("x" * pad)
        size = place.stat().st_size
        assert tsw.write_estimates([plan / PARSE], plan, sample.root)["errors"] == []
        return plan, size, place.stat().st_size

    def shown(size):
        return rw._thousands(plan_price_rules._tokens(size, place.name, None))

    _plan, before, after = written(0)
    assert before != after
    plan, before, after = written(next(pad for pad in range(400) if shown(before + pad) != shown(after + pad)))
    assert shown(before) != shown(after)
    now = {path: size for path, size, _estimated in further_of({ORCHESTRATION: (plan / ORCHESTRATION).read_text(encoding="utf-8")})}
    assert now[PLAN_FILES[0]] == shown(after)
    assert tsw.write_estimates([plan / PARSE], plan, sample.root)["written"] == []


@pytest.mark.parametrize(("change", "reason"), [("gone", GUIDE), ("line", "no line names"), ("count", "counts 3"), ("form", "cannot be read"), ("root", "project root")])
def test_a_further_file_that_nobody_can_measure_keeps_the_line_and_is_reported(sample, change, reason):
    gate(sample, GUIDE)
    plan = write_plan(sample, render_2(sample)[1])
    orch = plan / ORCHESTRATION
    text = orch.read_text(encoding="utf-8")
    if change == "gone":
        (sample.root / GUIDE).unlink()
    elif change == "line":
        text = text.replace("**Further files of", "**Files of")
    elif change == "count":
        text = re.sub(rf"; `{GUIDE}` ~[\d.]+K", "", text)
    elif change == "form":
        text = text.replace(f"; `{GUIDE}`", f", and `{GUIDE}`")
    else:
        text = text.replace(PLAN_FILES[1], "elsewhere/QZX-Master-Plan.md")
    orch.write_text(text, encoding="utf-8", newline="\n")
    before = window_now(plan)[0]
    longer(plan, PARSE, 30_000)
    report = tsw.write_estimates([plan / PARSE], plan, sample.root)
    after = orch.read_text(encoding="utf-8")
    assert window_now(plan)[0] == before and report["errors"] == []
    assert [line for line in after.split("\n") if "iles of the orchestrator:**" in line] == [line for line in text.split("\n") if "iles of the orchestrator:**" in line]
    assert [reason in entry["reason"] for entry in report["unreadable"] if entry["what"] == "Main session window"] == [True]


@pytest.mark.parametrize("plans", [PLAN_FILES[1:], PLAN_FILES, [f"./{PLAN_FILES[1]}", PLAN_FILES[0]]])
def test_the_write_back_finds_the_root_when_a_task_of_the_main_session_reads_the_plans(sample, plans):
    gate(sample, other := "docs/gate-guide.md")
    grow(sample, other, 9_000)
    sample.spec["sprints"][0]["sessions"][0]["tasks"][0]["runs_in"] = "main session, because step 1 asks the user"
    sample.task["steps"][0]["reads"] += [{"path": path, "for": "The plan"} for path in plans]
    files = render_2(sample)[1]
    assert not {PLAN_FILES[1]} & {row[0] for row in further_of(files)}
    plan = write_plan(sample, files)
    grow(sample, other, 200_000)
    report = tsw.write_estimates([plan / PARSE], plan, sample.root)
    assert not [entry for entry in report["unreadable"] if entry["what"] == "Main session window"]
    found = further_of({ORCHESTRATION: (plan / ORCHESTRATION).read_text(encoding="utf-8")})
    assert {path: size for path, size, _guess in found}[other] > 60


def test_a_window_without_the_addend_rolls_as_before(sample):
    plan = write_plan(sample, render_2(sample)[1])
    orch = plan / ORCHESTRATION
    text = re.sub(r" \+ ~[\d.]+K \(\d+ further files of the orchestrator\)", "", orch.read_text(encoding="utf-8"))
    orch.write_text("\n".join(line for line in text.split("\n") if not line.startswith("**Further files")), encoding="utf-8", newline="\n")
    longer(plan, PARSE, 30_000)
    report = tsw.write_estimates([plan / PARSE], plan, sample.root)
    terms = terms_of(window_now(plan)[0])
    assert not any("further" in label for label in terms) and terms["2 task files"] > 10
    assert not [entry for entry in report["unreadable"] if entry["what"] == "Main session window"]


@pytest.mark.parametrize("change", ["task", "form", "surface"])
def test_a_window_that_nobody_can_measure_stays_and_is_reported(sample, change):
    plan = write_plan(sample, render_2(sample)[1])
    orch = plan / ORCHESTRATION
    if change == "task":
        (plan / PARSE).with_name("QZX-S01-01-03-Sonnet-More.md").write_text((plan / PARSE).read_text(encoding="utf-8").replace("QZX-S01-01-01", "QZX-S01-01-03"), encoding="utf-8")
    elif change == "form":
        orch.write_text(orch.read_text(encoding="utf-8").replace("K (Recovery)", "K for Recovery"), encoding="utf-8", newline="\n")
    else:
        orch.write_text(orch.read_text(encoding="utf-8").replace("## Session Surface", "## Files"), encoding="utf-8", newline="\n")
    before = window_now(plan)[0]
    longer(plan, PARSE, 30_000)
    report = tsw.write_estimates([plan / PARSE], plan, sample.root)
    assert window_now(plan)[0] == before and report["errors"] == []
    assert [entry["file"] for entry in report["unreadable"] if entry["what"] == "Main session window"] == [str(orch)]


def test_a_window_line_that_an_author_typed_stays(sample):
    plan = write_plan(sample, render_2(sample)[1])
    orch = plan / ORCHESTRATION
    text = "\n".join(line for line in orch.read_text(encoding="utf-8").split("\n") if "from: window" not in line)
    orch.write_text(text, encoding="utf-8", newline="\n")
    before = line_of(text, "**Main session window:**")
    longer(plan, PARSE, 30_000)
    report = tsw.write_estimates([plan / PARSE], plan, sample.root)
    assert line_of(orch.read_text(encoding="utf-8"), "**Main session window:**") == before
    assert not any(entry["what"] == "Main session window" for entry in report["unreadable"])


@pytest.mark.parametrize("config", [None, {}, {"context": None}, {"context": []}])
def test_a_config_without_values_gives_the_shipped_figures(config):
    assert rw.session_target(config) == 150_000
