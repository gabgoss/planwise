"""Tests for scripts/plan_price_rules.py: the addends of a task estimate."""

import copy
import json
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import plan_fields as pf
import plan_price_rules as prices
import scaffold_plan as sp
import test_plan_fields as base
from read_limits import bytes_per_token, estimate_tokens
from test_plan_fields import _read, _write
from test_render_rows import PARSE, make_meta, render_2
from test_scaffold_plan import make_spec


@pytest.fixture
def sample(tmp_path):
    """The shared sample, whose last task reads no file beside those that a test gives it."""
    sample = base.Sample(tmp_path)
    del sample.report["criteria"][0]["checks"][0]["expect_from"]
    return sample


SONNET = bytes_per_token("sonnet")


def _price(sample, task=2):
    """(the price of a task behind `derive`, the task)."""
    spec, errors = sample.derived()
    assert errors == []
    session = spec["sprints"][0]["sessions"][task // 2]
    row = session["tasks"][task % 2]
    return pf.price(spec, session, row, root=sample.root), row


def _own(sample, monkeypatch, size=0):
    """Give the task file a fixed size."""
    monkeypatch.setattr(prices, "_task_file_bytes", lambda *_args: size)


def _fill(sample, name, size):
    (sample.root / name).parent.mkdir(parents=True, exist_ok=True)
    (sample.root / name).write_bytes(b"x" * (size - 1) + b"\n")


def test_the_total_is_the_sum_of_the_addends_and_no_typed_figure(sample, monkeypatch):
    _own(sample, monkeypatch)
    _fill(sample, "docs/big.md", 104_000)
    sample.report["steps"][0]["reads"] = [_read("docs/big.md")]
    sample.report["outputs"][0].update(adds_bytes=65_000, size_from="docs/big.md")
    price, _task = _price(sample)
    assert set(price) == {"addends", "total", "assumed"} and list(price["addends"]) == ["reads", "rules", "output", "work"]
    assert price["addends"]["reads"] == pytest.approx(104_000 / SONNET, abs=1)
    assert price["addends"]["output"] == pytest.approx(65_000 / SONNET, abs=1)
    assert price["total"] == sum(price["addends"].values())


def _batch(sample, value, **read):
    """The last task edits the files of a folder that a fact lists."""
    for k in range(4):
        _fill(sample, f"docs/cards/c{k}.md", 2_600)
    _fill(sample, "docs/cards/notes.txt", 90_000)
    sample.spec["facts"].append({"id": "picked", "kind": "measured", "command": "grep -rl rows docs/cards", "counted": "number: the cards", **({"value": value} if value is not None else {})})
    sample.spec["sprints"][0]["sessions"][1]["tasks"][0]["outputs"].append({"path": "docs/cards/", "action": "edit", "endings": [".md"], "names_from": "picked"})
    sample.report["outputs"].append({"path": "docs/cards/", "adds_bytes": 0, "holds": [{"name": "## Rows", "from": "step 1"}]})
    sample.report["steps"][0]["reads"] = [_read("docs/cards/", **read)] if read else []
    spec = sample.merged()
    session = spec["sprints"][0]["sessions"][1]
    return pf.price(spec, session, session["tasks"][0], root=sample.root)["addends"]["reads"]


@pytest.mark.parametrize(("value", "count"), [(12, 12), ("12 cards", 12), (["a.md", "b.md"], 2), (None, 4)])
def test_the_files_that_a_query_picks_cost_their_number_times_the_mean_size(sample, monkeypatch, value, count):
    _own(sample, monkeypatch)
    assert _batch(sample, value) == pytest.approx(count * 2_600 / SONNET, abs=1), "no row of the task names the files"


def test_a_folder_costs_once_and_nothing_when_a_step_only_searches_it(sample, monkeypatch):
    _own(sample, monkeypatch)
    assert _batch(sample, 12, part="") == pytest.approx(12 * 2_600 / SONNET, abs=1)


def test_a_searched_folder_costs_nothing(sample, monkeypatch):
    _own(sample, monkeypatch)
    assert _batch(sample, 12, use="search") == 0


def test_a_read_of_a_whole_folder_counts_its_files(sample, monkeypatch):
    _own(sample, monkeypatch)
    for k in range(3):
        _fill(sample, f"docs/cards/c{k}.md", 2_600)
    sample.report["steps"][0]["reads"] = [_read("docs/cards")]
    assert _price(sample)[0]["addends"]["reads"] == pytest.approx(3 * 2_600 / SONNET, abs=1)


def test_a_path_that_a_fact_picks_costs_the_number_of_the_fact(sample, monkeypatch):
    _own(sample, monkeypatch)
    _batch(sample, 12)
    sample.spec["sprints"][0]["sessions"][1]["tasks"][0]["outputs"].pop()
    sample.report["outputs"].pop()
    sample.spec["facts"][-1].update(kind="set", value=["c0.md", "c1.md", "c2.md"])
    sample.report["steps"][0]["reads"] = [_read("docs/cards/{fact:picked}")]
    spec = sample.merged()
    session = spec["sprints"][0]["sessions"][1]
    assert pf.price(spec, session, session["tasks"][0], root=sample.root)["addends"]["reads"] > 0


def test_each_row_counts_once_and_a_row_with_a_use_costs_nothing(sample, monkeypatch):
    _own(sample, monkeypatch)
    _fill(sample, "docs/big.md", 26_000)
    once = pytest.approx(26_000 / SONNET, abs=1)
    sample.report["steps"][0]["reads"] = [_read("docs/big.md"), _read("docs/big.md", use="search"), _read("docs/big.md")]
    assert _price(sample)[0]["addends"]["reads"] == once
    sample.report["steps"].append({"number": 2, "text": "Look again.", "reads": [_read("./docs/big.md")]})
    assert _price(sample)[0]["addends"]["reads"] == once
    for use in ("search", "run", "copy"):
        sample.report["steps"][0]["reads"] = [_read("docs/big.md", use=use)]
        sample.report["steps"][1]["reads"] = []
        assert _price(sample)[0]["addends"]["reads"] == 0


def test_a_part_costs_its_section(sample, monkeypatch):
    _own(sample, monkeypatch)
    text = "# Big\n\n## One\n" + "x" * 2_600 + "\n\n## Two\n" + "y" * 26_000 + "\n"
    (sample.root / "docs/big.md").write_bytes(text.encode())
    sample.report["steps"][0]["reads"] = [_read("docs/big.md", part="## One")]
    assert _price(sample)[0]["addends"]["reads"] == pytest.approx(2_610 / SONNET, abs=3)


def test_a_report_that_a_check_opens_counts_and_the_file_of_a_command_does_not(sample, monkeypatch):
    _own(sample, monkeypatch)
    _fill(sample, "docs/state.md", 26_000)
    sample.report["steps"][0]["reads"] = [_read("docs/orchard-guide.md", use="search")]
    sample.report["criteria"][0]["checks"] = [{"method": "Read the state", "reads": ["docs/state.md"], "expect": ['seen "rows"'], "fails_on": "today"}]
    assert _price(sample)[0]["addends"]["reads"] == pytest.approx(26_000 / SONNET, abs=1)
    sample.report["criteria"][0]["checks"] = [{"command": "python tools/x.py", "reads": ["docs/state.md"], "expect": ["exit 0"], "fails_on": "today"}]
    assert _price(sample)[0]["addends"]["reads"] == 0


def test_a_file_that_only_a_source_names_costs_its_size_and_loads_its_rule(sample, monkeypatch):
    _own(sample, monkeypatch)
    _fill(sample, "docs/state.md", 26_000)
    _rule(sample, "state.md", ["docs/state.md"], 2_600)
    sample.report["steps"][0]["reads"] = []
    assert _price(sample)[0]["addends"]["reads"] == _rules(sample) == 0
    sample.report["criteria"][0]["checks"][0]["expect_from"] = "docs/state.md"
    assert _price(sample)[0]["addends"]["reads"] == pytest.approx(26_000 / SONNET, abs=1) and _rules(sample) == 1_000


def test_a_file_of_the_installed_plugin_costs_its_size(sample, monkeypatch):
    _own(sample, monkeypatch)
    sample.report["steps"][0]["reads"] = [_read("{plugin_root}/README.md")]
    size = (Path(prices.__file__).resolve().parent.parent / "README.md").stat().st_size
    assert _price(sample)[0]["addends"]["reads"] == estimate_tokens(size, "sonnet") > 0


def test_a_cut_and_a_file_that_a_command_writes_cost_no_output(sample, monkeypatch):
    _own(sample, monkeypatch)
    _fill(sample, "docs/index-notes.md", 9_000)
    sample.index["outputs"][0]["adds_bytes"] = -4_000
    assert _price(sample, 1)[0]["addends"]["output"] == 0
    sample.index["outputs"][0]["adds_bytes"] = "0.4 x docs/index-notes.md"
    assert _price(sample, 1)[0]["addends"]["output"] == 0
    sample.index["outputs"][0]["adds_bytes"] = 4_000
    assert _price(sample, 1)[0]["addends"]["output"] == pytest.approx(4_000 / bytes_per_token("opus"), abs=1)
    sample.index["outputs"][0]["made_by"] = "python tools/x.py"
    spec = sample.merged()
    session = spec["sprints"][0]["sessions"][0]
    assert pf.price(spec, session, session["tasks"][1], root=sample.root)["addends"]["output"] == 0


def test_a_file_of_an_earlier_task_has_the_size_that_this_task_gives_it(sample, monkeypatch):
    _own(sample, monkeypatch)
    sample.task["outputs"][1].update(adds_bytes=26_000, size_from="docs/orchard-guide.md")
    sample.report["steps"][0]["reads"] = [_read("docs/parse-notes.md")]
    assert _price(sample)[0]["addends"]["reads"] == pytest.approx(26_000 / SONNET, abs=1)


def test_the_task_file_costs_its_size_on_the_disk_or_else_an_estimate(sample):
    sample.report["steps"][0]["reads"] = [_read("docs/orchard-guide.md", use="search")]
    guess, _task = _price(sample)
    assert guess["addends"]["reads"] > 1_000
    folder = sample.config["_plans_dir"] / "OrchardLedger" / "Sprint-01-LedgerCore" / "Session-02-WriteReport"
    folder.mkdir(parents=True)
    (folder / "QZX-S01-02-01-Sonnet-ReportRows.md").write_bytes(b"x" * 26_000)
    (sample.root / "planwise" / "config.yaml").write_text("project:\n  name: Orchard\npaths:\n  planwise_root: planwise\n  plans_dir: Plans\n", encoding="utf-8")
    assert _price(sample)[0]["addends"]["reads"] == pytest.approx(26_000 / SONNET, abs=1)


def _guess_and_size(sample, number):
    """(the bytes that the estimate gives the file of a task, those of the rendered file)."""
    spec, files = render_2(sample)
    up = [up for kind, _at, up in pf._walk(spec, sample.config, sample.root) if kind == "task"][number]
    text = next(text for name, text in files.items() if name.rpartition("/")[2].startswith(f"{sp._numbered_id(up, up['task'])}-"))
    return prices._task_file_bytes(spec, up, up["task"]), len(text.encode("utf-8"))


@pytest.mark.parametrize("number", [0, 1, 2])
def test_the_estimate_of_a_new_task_file_is_near_the_rendered_size(sample, number):
    guess, size = _guess_and_size(sample, number)
    assert guess == pytest.approx(size, rel=0.4)


def _paste_a_rule(sample):
    rows = "".join(f"## Rule {n}\n\nWrite each line with one line end, and name the reason beside it.\n\n" for n in range(120))
    (sample.root / ".claude" / "rules").mkdir(parents=True, exist_ok=True)
    (sample.root / ".claude" / "rules" / "parser.md").write_text(f'---\npaths:\n  - "src/**"\n---\n\n# Parser Rules\n\n{rows}', encoding="utf-8")


@pytest.mark.parametrize("meta", [False, True])
def test_the_file_of_a_task_counts_with_its_real_size_in_each_kind_of_plan(sample, meta):
    if meta:
        make_meta(sample)
    text = render_2(sample)[1][PARSE] + "A long text of the author.\n" * 3_000
    path = sp._plan_folder(sample.spec, sample.config) / PARSE
    path.parent.mkdir(parents=True)
    path.write_text(text, encoding="utf-8", newline="\n")
    spec, errors = sample.derived()
    assert errors == []
    up = next(up for kind, _at, up in pf._walk(spec, sample.config, sample.root) if kind == "task")
    assert up["folder"] == path.parent and prices._task_file_bytes(spec, up, up["task"]) == len(text.encode("utf-8"))


def test_the_estimate_counts_a_claim_a_pasted_rule_and_the_blocks_of_an_sql_output(sample):
    plain = _guess_and_size(sample, 0)[0]
    sample.spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"].append({"path": "src/rows.sql", "action": "create"})
    sample.task["outputs"].append({"path": "src/rows.sql", "adds_bytes": 900})
    assert sample.task["claims"]
    with_sql = _guess_and_size(sample, 0)[0]
    _paste_a_rule(sample)
    guess, size = _guess_and_size(sample, 0)
    assert guess == pytest.approx(size, rel=0.4)
    assert with_sql > plain + 1_000 and guess > with_sql + 8_000


def test_the_estimate_leaves_out_a_block_that_the_task_omits(sample):
    whole = _guess_and_size(sample, 0)[0]
    sample.task["omit_sections"] = [{"name": "Change-Surface Census", "reason": "One new function"}]
    guess, size = _guess_and_size(sample, 0)
    assert guess < whole - 1_000 and guess == pytest.approx(size, rel=0.4)


def test_price_changes_nothing_and_answers_none_for_a_task_that_it_cannot_price(sample, tmp_path):
    spec, _errors = sample.derived()
    before, session = copy.deepcopy(spec), spec["sprints"][0]["sessions"][0]
    first = pf.price(spec, session, session["tasks"][0], root=sample.root)
    assert pf.price(spec, session, session["tasks"][0], root=sample.root) == first and spec == before
    assert json.dumps(first)
    assert pf.price(spec, session, {"number": 9}, root=sample.root) is None
    old = make_spec()
    session = old["sprints"][0]["sessions"][0]
    assert pf.price(old, session, session["tasks"][0], root=tmp_path) is None and old == make_spec()


@pytest.mark.parametrize("wrong", [7, "x", [7], {"x": 1}, None])
def test_a_value_of_a_wrong_form_ends_in_no_traceback(sample, wrong):
    _write(sample.root, "docs/cards/a.md")
    for key in ("steps", "criteria", "outputs", "agent"):
        spec = sample.merged()
        session = spec["sprints"][0]["sessions"][1]
        session["tasks"][0][key] = wrong
        assert pf.price(spec, session, session["tasks"][0], root=sample.root)["total"] >= 0


# ---- the rules that load by path

def _rule(sample, name, paths, size):
    path = sample.root / ".claude" / "rules" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    head = "---\npaths:\n" + "".join(f'  - "{glob}"\n' for glob in paths) + "---\n" if paths else ""
    path.write_bytes((head + "x" * (size - len(head) - 1) + "\n").encode())


def _rules(sample, task=2):
    return _price(sample, task)[0]["addends"]["rules"]


def test_the_rule_of_an_edited_file_costs_its_tokens(sample):
    assert _rules(sample, 1) == 0
    _rule(sample, "notes.md", ["docs/index-*.md"], 23_400)
    assert _rules(sample, 1) == estimate_tokens(23_400) == 9_000
    assert _rules(sample) == 0, "the task of the second session touches no such file"


def test_a_rule_that_matches_two_files_counts_once_and_each_rule_counts(sample):
    _rule(sample, "notes.md", ["docs/**"], 2_600)
    sample.report["steps"][0]["reads"] = [_read("docs/index-notes.md"), _read("docs/orchard-guide.md")]
    assert _rules(sample) == 1_000
    _rule(sample, "guide.md", ["src/**", "docs/orchard-guide.md"], 5_200)
    assert _rules(sample) == 3_000


def test_a_rule_without_paths_or_for_another_file_costs_nothing(sample):
    _rule(sample, "global.md", [], 2_600)
    _rule(sample, "lib.md", ["lib/**", "docs/orchard-guide.markdown"], 2_600)
    assert _rules(sample) == 0


def test_a_rule_on_the_task_file_counts(sample):
    _rule(sample, "plans.md", ["planwise/Plans/**/*-ReportRows.md"], 2_600)
    (sample.root / "planwise" / "config.yaml").write_text("project:\n  name: Orchard\npaths:\n  planwise_root: planwise\n  plans_dir: Plans\n", encoding="utf-8")
    assert _rules(sample) == 1_000 and _rules(sample, 1) == 0


def test_a_file_that_nobody_opens_loads_no_rule(sample):
    _rule(sample, "notes.md", ["docs/**"], 2_600)
    for use in ("search", "run", "copy"):
        sample.report["steps"][0]["reads"] = [_read("docs/orchard-guide.md", use=use)]
        assert _rules(sample) == 0
    sample.report["criteria"][0]["checks"] = [{"method": "Read the state", "reads": ["docs/orchard-guide.md"], "expect": ['seen "rows"'], "fails_on": "today"}]
    assert _rules(sample) == 1_000


def test_a_folder_loads_the_rules_of_its_files(sample):
    _rule(sample, "cards.md", ["docs/cards/*.md"], 2_600)
    _rule(sample, "code.md", ["docs/cards/*.py"], 2_600)
    _fill(sample, "docs/cards/a.md", 100)
    sample.report["steps"][0]["reads"] = [_read("docs/cards")]
    assert _rules(sample) == 1_000
    sample.report["steps"][0]["reads"] = [_read("docs/orchard-guide.md")]
    sample.spec["facts"].append({"id": "picked", "kind": "measured", "command": "ls", "counted": "number: the cards, of today, files"})
    sample.spec["sprints"][0]["sessions"][1]["tasks"][0]["outputs"].append({"path": "docs/cards/", "action": "create", "endings": [".py"], "names_from": "picked"})
    sample.report["outputs"].append({"path": "docs/cards/", "adds_bytes": 0, "holds": [{"name": "## Rows", "from": "step 1"}]})
    spec = sample.merged()
    session = spec["sprints"][0]["sessions"][1]
    assert pf.price(spec, session, session["tasks"][0], root=sample.root)["addends"]["rules"] == 1_000


# ---- the working share

def _work(sample, task=2):
    price = _price(sample, task)[0]
    return price["addends"]["work"], price["assumed"]


def test_twenty_test_runs_cost_more_than_one(sample):
    sample.report["steps"][0]["runs"] = [{"command": "python -m pytest tests"}]
    one, assumed = _work(sample)
    sample.report["steps"][0]["runs"][0]["times"] = 1
    assert _work(sample) == (one, assumed)
    sample.report["steps"][0]["runs"][0]["times"] = 20
    assert _work(sample) == (one + 19 * prices.WORK_COSTS["run"][0], assumed + 1)


def test_each_kind_of_work_counts(sample):
    costs = {kind: tokens for kind, (tokens, _basis) in prices.WORK_COSTS.items()}
    sample.spec["sprints"][0]["sessions"][1]["mode"] = "DELEGATED"
    base_work = _work(sample)[0]
    sample.report["criteria"][0]["items"] = ["pear", "plum", "fig"]
    assert _work(sample)[0] == base_work + 3 * costs["item"]
    sample.report["criteria"][0]["checks"][0].update(repeats=4)
    spec = sample.merged()
    session = spec["sprints"][0]["sessions"][1]
    assert pf.price(spec, session, session["tasks"][0], root=sample.root)["addends"]["work"] == base_work + 3 * costs["item"] + 3 * costs["run"]
    del sample.report["criteria"][0]["checks"][0]["repeats"], sample.report["criteria"][0]["items"]
    sample.report["steps"].append({"number": 2, "text": "Look again."})
    assert _work(sample)[0] == base_work + costs["step"], "a step without a run and a check is tried once"


@pytest.mark.parametrize(("mode", "typed", "retries"), [("DIRECT", None, 3), ("DELEGATED", None, 1), (None, None, 3), ("DIRECT", 0, 0), ("DELEGATED", 5, 5)])
def test_a_step_that_can_fail_has_the_retries_of_its_mode_or_its_own(sample, mode, typed, retries):
    session = sample.spec["sprints"][0]["sessions"][1]
    session.update({"mode": mode} if mode else {})
    before = _work(sample)[0]
    sample.report["steps"][0].update(runs=[{"command": "python tools/x.py"}], **({} if typed is None else {"retries": typed}))
    assert _work(sample)[0] == before + retries * prices.WORK_COSTS["retry"][0]


@pytest.mark.parametrize(("effect", "step", "tries"), [
    ({"kind": "run once"}, {}, 0), ({"kind": "run once"}, {"retries": 2}, 2), ({"kind": "delete"}, {}, 3),
    ({"kind": "paid", "cost_per_launch": "3 USD", "cost_total": "3 USD"}, {}, 0), ({"kind": "paid", "cost_per_launch": "0.1 USD", "cost_total": "0.3 USD"}, {}, 2),
    ({"kind": "paid", "cost_per_launch": "3 USD", "cost_total": "2 USD"}, {}, 0), ({"kind": "paid", "cost_per_launch": "3 USD"}, {}, 0),
    ({"kind": "paid", "cost_per_launch": "3", "cost_total": "9 USD"}, {}, 0), ({"kind": "paid", "cost_per_launch": "3 EUR", "cost_total": "9 USD"}, {}, 0),
    ({"kind": "paid", "cost_per_launch": 3, "cost_total": [9]}, {}, 0), ({"kind": "paid", "cost_per_launch": "0 USD", "cost_total": "0 USD"}, {}, 3),
    ({"kind": "outside write", "cost_expected": "1 USD", "cost_per_launch": "1 USD", "cost_total": "2 USD"}, {}, 1),
    ({"kind": "outside write", "cost_expected": "none"}, {}, 3), ({"kind": "live", "cost_expected": "none"}, {}, 3),
    ({"kind": "paid", "cost_per_launch": "1 USD", "cost_total": "9 USD"}, {"runs": [{"command": "x", "times": 3}]}, 2),
    ({"kind": "paid", "cost_per_launch": "1 USD", "cost_total": "300 USD"}, {}, 3),
])
def test_an_effect_limits_how_often_its_step_runs_again(effect, step, tries):
    task = {"steps": [{"text": "Look."}, {"runs": [{"command": "x"}], **step}], "effects": [{"step": 2, **effect}]}
    up = {"task": task, "session": {"mode": "DIRECT"}}
    assert prices.tries_of(task["steps"][1], 2, up) == tries
    assert prices.tries_of(task["steps"][0], 1, up) == 3
    assert prices.work_counts(up, task)["retry"] == tries


def test_the_repeats_of_a_check_are_launches_of_the_paid_step():
    task = {"steps": [{"checks": ["C1"]}], "effects": [{"step": 1, "kind": "paid", "cost_per_launch": "1 USD", "cost_total": "6 USD"}],
            "criteria": [{"id": "C1", "checks": [{"command": "x", "repeats": 3}]}]}
    assert prices.tries_of(task["steps"][0], 1, {"task": task, "session": {"mode": "DIRECT"}}) == 1


def test_a_check_on_code_has_a_repair_round_and_one_on_a_text_has_none(sample):
    costs = prices.WORK_COSTS
    before = _work(sample, 0)[0]  # one check on the module, and one on the notes
    sample.task["criteria"][1]["checks"][0]["proves"] = ["src/orchard/parse.py"]
    assert _work(sample, 0)[0] == before + costs["repair"][0]
    assert before >= costs["repair"][0]


def test_a_changed_file_is_read_a_second_time(sample):
    before = _work(sample)[0]
    sample.spec["sprints"][0]["sessions"][1]["tasks"][0]["outputs"].append({"path": "docs/index-notes.md", "action": "edit"})
    sample.report["outputs"].append({"path": "docs/index-notes.md", "adds_bytes": 0})
    spec = sample.merged()
    session = spec["sprints"][0]["sessions"][1]
    assert pf.price(spec, session, session["tasks"][0], root=sample.root)["addends"]["work"] == before + prices.WORK_COSTS["read"][0]


def test_the_report_counts_the_assumed_figures_that_it_used(sample, monkeypatch):
    work, assumed = _work(sample)
    assert work > 0 and 0 < assumed < len(prices.WORK_COSTS)
    monkeypatch.setitem(prices.WORK_COSTS, "step", (700, "2030-01-15: runs 4 to 9 of the ledger"))
    assert _work(sample)[1] == assumed - 1


def test_each_figure_is_a_number_with_its_basis():
    assert set(prices.WORK_COSTS) == {"repair", "retry", "read", "step", "run", "item"}
    for tokens, basis in prices.WORK_COSTS.values():
        assert isinstance(tokens, int) and tokens > 0 and (basis == "assumed" or basis[:4].isdigit())


@pytest.mark.parametrize("value", ["docs/rows.md", ["docs/rows.md"]], ids=["text", "list"])
def test_a_check_of_a_document_that_a_fact_names_tests_no_code(value):
    task = {"outputs": [{"path": "src/rows.py", "action": "edit"}, {"path": "docs/rows.md", "action": "edit"}]}
    up = {"plan": {"facts": [{"id": "listed", "value": value}]}, "task": task}
    assert not prices._on_code({"command": "grep -c x {fact:listed}"}, task, up)
    assert prices._on_code({"command": "grep -c x src/rows.py {fact:listed}"}, task, up)


def test_each_file_of_a_list_fact_costs_what_the_typed_file_costs(sample, monkeypatch):
    _own(sample, monkeypatch)
    paths = ["docs/big.md", "docs/small.md"]
    _fill(sample, paths[0], 52_000)
    _fill(sample, paths[1], 2_600)
    sample.spec["facts"].append({"id": "files", "kind": "set", "value": paths, "from": "assumption"})
    sample.report["steps"][0]["reads"] = [_read(path) for path in paths]
    typed = _price(sample)[0]["addends"]["reads"]
    sample.report["steps"][0]["reads"] = [_read("{fact:files}")]
    assert _price(sample)[0]["addends"]["reads"] == typed == pytest.approx(54_600 / SONNET, abs=2)
    sample.report["steps"][0]["reads"].append(_read(paths[0]))
    assert _price(sample)[0]["addends"]["reads"] == typed, "a file counts once"
    sample.report["steps"][0]["reads"] = [_read("{fact:files}", use="search")]
    assert _price(sample)[0]["addends"]["reads"] == 0


def test_a_rule_for_a_file_of_a_list_fact_counts(sample):
    _fill(sample, ".claude/rules/notes.md", 10)
    (sample.root / ".claude/rules/notes.md").write_text("---\npaths:\n  - docs/big.md\n---\n" + "A rule.\n" * 300, encoding="utf-8")
    _fill(sample, "docs/big.md", 100)
    sample.spec["facts"].append({"id": "files", "kind": "set", "value": ["docs/big.md", "docs/orchard-guide.md"], "from": "assumption"})
    sample.report["steps"][0]["reads"] = [_read("{fact:files}")]
    assert _price(sample)[0]["addends"]["rules"] > 0
    sample.spec["facts"][-1]["value"] = ["docs/orchard-guide.md"]
    assert _price(sample)[0]["addends"]["rules"] == 0


def test_two_quoted_parts_of_a_file_cost_their_paragraphs_and_not_the_file_twice(sample, monkeypatch):
    _own(sample, monkeypatch)
    rows = [f"Row {k} " + "y" * 2_600 for k in range(20)]
    (sample.root / "docs" / "big.md").write_bytes("\n\n".join(rows).encode())
    sample.report["steps"][0]["reads"] = [_read("docs/big.md", part='"Row 3"'), _read("docs/big.md", part='"Row 7"')]
    assert _price(sample)[0]["addends"]["reads"] == pytest.approx(2 * 2_607 / SONNET, abs=2)
    sample.report["steps"][0]["reads"] = [_read("docs/big.md")]
    assert _price(sample)[0]["addends"]["reads"] > 20 * 2_600 / SONNET
