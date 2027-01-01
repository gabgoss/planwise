"""The names of `scaffold_plan.py` and `spawn_lists.py` after their split: each one is the same object here and in its home, each replaced name takes effect,
and each text names the place where a reader finds a name.

`HOMES` holds the names that other files took from the two scripts in the version before the split, by the module that defines each one now. A name that moves
again changes its row here. No row goes away while a file still takes the name.
"""
import ast
import functools
import importlib
import json
import re
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

TESTS = Path(__file__).resolve().parent
SCRIPTS = TESTS.parent / "plugins" / "planwise" / "scripts"
sys.dont_write_bytecode = True
sys.path.insert(0, str(SCRIPTS))

import plan_answer_rules
import plan_schema_2
import scaffold_plan as sp
from scaffold_samples import make_spec, make_spec_2

HOMES = {
    "scaffold_plan": {
        "markdown_parser": "fence_step fenced_lines split_row_cells",
        "plan_answer_rules": ("UNIT_RE _answer_lines _answers _field_at _flat _heading_words _is_design _on_disk_same _place_of _plan_changed _unit_text _without_answers "
            "_work_folder store_answers"),
        "plan_command_rules": "COST_KEYS EXPECT_RE FRONT_VALUES IN_PLACE _bars _cost_unit _is_no_file _item_scope _lint_shell _repo_of _step_files",
        "plan_criteria_rules": "COMMIT_RE _plain_words _states_count _word_list",
        "plan_files": "SESSION_FOLDER_RE SPRINT_FOLDER_RE collect_plan_files files_below",
        "plan_headings": ("DELEGATED_MODE_RE HEADING_TEMPLATE_FILES _fence_closes_later _matches check_headings check_scope_lines check_text "
            "file_kind heading_pattern template_heading_sets"),
        "plan_life_rules": "_lint_limits _lint_outputs _lint_parts _share_of",
        "plan_measured_rules": ("EXECUTED LAUNCHERS PYTHON_VALUES READERS SYNTAX_ONLY _behind_options _counted_by _counts_alike _executes _is_path_word _judges_nothing "
            "_launched _lint_executed _names_file _names_part _own_files"),
        "plan_names": ("DEFAULT_NAME_CAPS _spec_strings cap_spec_names config_root fit_name load_name_caps load_render_config over_cap_paths path_cap_lines "
            "repo_prefix"),
        "plan_schema_1": "REPO_KEYS SCHEMA_1",
        "plan_schema_2": "COMPUTED FORMS READER_IDS SCHEMA SCHEMA_2 _question_ids _removes unmasked_braces",
        "plan_spec_base": ("ABBREV_RE AGENTS ALWAYS ASKED Act CHANGE_KINDS ITEM_KINDS LINTED MEDIA_ENDINGS MODES NAME_RE NUMBERED_TASK_RE RUN_KINDS "
            "Site TASK_ID_RE TEXT_ENDINGS UNTESTED When _below _check_steps _citations _cited _claimed_command _costs_none _criterion_id "
            "_criterion_refs _file_key _folder_name _folder_names _gives_verdict _has _home_outputs _is_code _is_text _is_texts _judged _located _lost "
            "_numbered_id _on_disk _once _outputs_named _outside _owes_change _place _plain_text _plan_folder _plan_tasks _postponed_finding _quoted "
            "_recovery_statuses _repository _rows _same_file _split_paths _state _step_of _task_on_disk _twins _words_of _writing_steps file_kinds "
            "path_kind"),
        "plan_step_rules": "_lint_held _lint_steps gate_id_fault",
        "plan_value_forms": "_found_config",
        "read_limits": "estimate_tokens",
        "render_order": "is_int",
        "render_reads": "resolution_forms resolution_gaps row_role",
        "render_rows": "FILL RUNTIME_NAME_RE Rec brace_spans is_outputs_path norm role_for session_dir session_id task_filename task_id write_paths",
        "render_writeback": "build_owned_lines sprint_writeback",
        "scaffold_plan": "SPEC_VALUE_ERRORS _lint_repos lint_spec load_spec main",
        "scaffold_render": ("DATE_RE DEFAULT_TEMPLATES DERIVED_FILL_NAMES PLUGIN_ROOT SEPARATOR TEMPLATE_FILES extract_body footer_separator is_number norm_heading "
            "optional_headings plan_paths read_lf render_all render_doc session_total split_sections sprint_plan_path sprint_total strip_plain_comments "
            "write_tree"),
        "shell_scan": ("ANCHORED_RE ASSIGN_RE DELETERS FORBIDDEN_VERBS GOES_BACK GOES_TO PIPES SEARCHES SHELLS SHELL_KEYWORDS SHELL_VALUES TEXT_RUNNERS Word "
            "_SEARCHES _bare_words _in_folder _is_powershell _is_program _is_stream _listed _members _options _prints_count _program _scan _script_of "
            "_search_words _shell_scripts _to_file"),
        "token_saver_derived": "plain_path role_spellings",
        "token_saver_scan": "_clean_file_cell config_project_root content_class_for",
        "token_saver_writeback": "_fmt_k _fmt_kib",
    },
    "spawn_lists": {
        "plan_names": "NO_NAMES built_spec names_of planned_names",
    },
}
MODULES = {"posixpath"}  # a whole module that `scaffold_plan.py` passes through
ADAPTERS = {"scaffold_plan", "spawn_lists"}
# The modules whose names a test can replace: the adapters and each home that the split made.
SPLIT = ADAPTERS | {"plan_names", "plan_files", "plan_spec_base", "plan_headings", "plan_schema_1", "shell_scan", "plan_schema_2", "plan_value_forms", "plan_answer_rules",
                    "plan_life_rules", "plan_command_rules", "plan_measured_rules", "plan_step_rules", "plan_criteria_rules"}


# ---- the same object in both places

def _bound(text):
    """The names that the top level of a script defines, without the imported ones."""
    found = set()
    for node in ast.parse(text).body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            found.add(node.name)
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            found |= {part.id for target in targets for part in ast.walk(target) if isinstance(part, ast.Name) and isinstance(part.ctx, ast.Store)}
    return found


@functools.cache
def _defined(module):
    return frozenset(_bound((SCRIPTS / f"{module}.py").read_text(encoding="utf-8")))


def _fault(adapter, home, name, defined):
    """Why a name of the adapter is not that of its home, or None."""
    if not hasattr(adapter, name):
        return "the adapter lost it"
    if name not in defined:
        return "its home does not define it"
    return None if getattr(adapter, name) is getattr(home, name) else "the adapter holds another object"


@pytest.mark.parametrize(("adapter", "home"), [(adapter, home) for adapter, homes in HOMES.items() for home in homes])
def test_each_offered_name_is_the_object_of_its_home(adapter, home):
    here, there = importlib.import_module(adapter), importlib.import_module(home)
    faults = {name: fault for name in HOMES[adapter][home].split() if (fault := _fault(here, there, name, _defined(home)))}
    assert faults == {}


def test_the_passed_module_is_the_module_itself():
    for name in MODULES:
        assert getattr(sp, name) is importlib.import_module(name)


def test_the_list_holds_each_name_once_and_has_the_length_of_the_first_count():
    names = [name for homes in HOMES["scaffold_plan"].values() for name in homes.split()]
    assert len(names) == len(set(names)) == 234, "the count of the version before the split, less the module in MODULES"


def test_a_lost_name_and_another_object_are_found():
    home = SimpleNamespace(cut=[1], keep=[2])
    assert _fault(SimpleNamespace(cut=home.cut), home, "cut", {"cut"}) is None
    assert _fault(SimpleNamespace(), home, "cut", {"cut"}) == "the adapter lost it"
    assert _fault(SimpleNamespace(cut=[1]), home, "cut", {"cut"}) == "the adapter holds another object"
    assert _fault(SimpleNamespace(cut=home.cut), home, "cut", {"keep"}) == "its home does not define it"


# ---- a name that a test replaces

def _replaced(text):
    """{(module, name)} that a test file replaces on a module of SPLIT: by `setattr`, `patch.object`, `delattr`, an assignment or a text with the whole path."""
    tree, alias, found = ast.parse(text), {}, set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            alias.update({one.asname or one.name: one.name for one in node.names if one.name in SPLIT})

    def module(node):
        # `base.sp` is the alias of another test file, which several of them import whole.
        name = node.id if isinstance(node, ast.Name) else node.attr if isinstance(node, ast.Attribute) else None
        return alias.get(name) or {"sp": "scaffold_plan"}.get(name)

    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.ctx, (ast.Store, ast.Del)) and module(node.value):
            found.add((module(node.value), node.attr))
        if isinstance(node, ast.Call) and getattr(node.func, "attr", getattr(node.func, "id", "")) in ("setattr", "delattr", "object") and len(node.args) > 1:
            first, second = node.args[:2]
            if module(first) and isinstance(second, ast.Constant):
                found.add((module(first), second.value))
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and (held := re.fullmatch(r"(\w+)\.(\w+)", node.value)) and held[1] in SPLIT and held[2] != "py":
            found.add((held[1], held[2]))
    return found


def _spec(tmp_path, spec):
    path = tmp_path / "spec.json"
    path.write_text(json.dumps(spec), encoding="utf-8")
    return str(path)


def _case_lint_spec(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(sp, "lint_spec", lambda *_args, **_more: ["replaced"])
    assert sp.main(["lint-spec", "--spec", _spec(tmp_path, make_spec())]) == 1
    return "LINT: replaced" in capsys.readouterr().out


def _case_load_spec(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(sp, "load_spec", lambda _path: (None, "replaced"))
    assert sp.main(["lint-spec", "--spec", _spec(tmp_path, make_spec())]) == 2
    return "ERROR: replaced" in capsys.readouterr().out


def _case_render_all(monkeypatch, tmp_path, capsys):
    def fail(*_args, **_more):
        raise ValueError("replaced")
    monkeypatch.setattr(sp, "render_all", fail)
    assert sp.main(["render", "--spec", _spec(tmp_path, make_spec()), "--out", str(tmp_path / "plan")]) == 2
    return "ValueError: replaced" in capsys.readouterr().out


def _case_sprint_writeback(monkeypatch, tmp_path, capsys):
    plan = tmp_path / "plan"
    assert sp.main(["render", "--spec", _spec(tmp_path, make_spec()), "--out", str(plan)]) == 0
    monkeypatch.setattr(sp, "sprint_writeback", lambda _files, _abbrev, _master=None: ({}, [], ["replaced"]))
    assert sp.main(["writeback", "--dir", str(plan)]) == 1
    return "replaced" in capsys.readouterr().out.splitlines()


def _case_lint_answers(monkeypatch, _tmp_path, _capsys):
    monkeypatch.setattr(sp, "_lint_answers", lambda _spec, errors, *_rest: errors.append("replaced"))
    return "replaced" in sp.lint_spec(make_spec_2())


def _case_reader_ids(monkeypatch, _tmp_path, _capsys):
    monkeypatch.setattr(plan_schema_2, "READER_IDS", plan_schema_2.READER_IDS | {"replaced"})
    return "replaced" in plan_schema_2._question_ids()


def _case_asked(monkeypatch, tmp_path, _capsys):
    def fail(*_args):
        raise LookupError("replaced")
    monkeypatch.setattr(plan_answer_rules, "_asked", fail)
    spec = {**make_spec_2(), "answers": [{"ask": "any", "about": "plan", "answer": "yes", "reason": "A sample."}]}
    with pytest.raises(LookupError, match="replaced"):
        sp.store_answers(spec, tmp_path)
    return True


CASES = {
    ("scaffold_plan", "lint_spec"): _case_lint_spec, ("scaffold_plan", "load_spec"): _case_load_spec, ("scaffold_plan", "render_all"): _case_render_all,
    ("scaffold_plan", "sprint_writeback"): _case_sprint_writeback, ("scaffold_plan", "_lint_answers"): _case_lint_answers,
    ("plan_schema_2", "READER_IDS"): _case_reader_ids, ("plan_answer_rules", "_asked"): _case_asked,
}


def test_each_replaced_name_has_a_case():
    """A name without a case can be replaced where nobody looks it up, and the test that replaces it then proves nothing."""
    found = {pair: path.name for path in sorted(TESTS.glob("*.py")) if path != Path(__file__) for pair in _replaced(path.read_text(encoding="utf-8"))}
    assert {pair: name for pair, name in found.items() if pair not in CASES} == {}, "replace the name where the code looks it up, and add a case"
    assert set(CASES) - set(found) == set(), "no test replaces these names any more"


@pytest.mark.parametrize("pair", CASES, ids=".".join)
def test_a_replaced_name_takes_effect(pair, monkeypatch, tmp_path, capsys):
    assert CASES[pair](monkeypatch, tmp_path, capsys)


@pytest.mark.parametrize("line", [
    'monkeypatch.setattr(sp, "_rows", None)', 'mock.patch.object(sp, "_rows", None)', "sp._rows = None", 'mock.patch("scaffold_plan._rows", None)',
    'monkeypatch.setattr("scaffold_plan._rows", None)', 'monkeypatch.setattr(base.sp, "_rows", None)', 'monkeypatch.delattr(sp, "_rows")', "del sp._rows"])
def test_each_way_to_replace_a_name_is_seen(line):
    assert _replaced(f"import scaffold_plan as sp\n{line}\n") == {("scaffold_plan", "_rows")}


def test_a_replacement_on_the_adapter_does_not_reach_a_moved_function(monkeypatch):
    """The reason for the cases: `_plan_tasks` looks `_rows` up in its home, so a replacement on the adapter changes nothing."""
    plan = {"sprints": [{"sessions": [{"tasks": [{"number": 1}]}]}]}
    monkeypatch.setattr(sp, "_rows", lambda *_args: [])
    assert len(list(sp._plan_tasks(plan))) == 1


# ---- a text that says where a name stands

PLACE_RE = re.compile(r"((?:`\w+(?:\([^`]*\))?`(?:,\s+|\s+and\s+|,\s+and\s+))*`\w+(?:\([^`]*\))?`)\s+(?:of|in)\s+`(\w+)\.py`")


def _wrong_places(text, defined):
    """[(name, module)] for each text such as "`<name>` of `<module>.py`" whose module defines no such name. A comment may break the line."""
    flat = re.sub(r"\n[ \t]*#?[ \t]*", " ", text)
    return [(name, held[2]) for held in PLACE_RE.finditer(flat) if held[2] in SPLIT for name in re.findall(r"`(\w+)", held[1]) if name not in defined(held[2])]


def test_each_text_names_the_place_where_the_reader_finds_the_name():
    files = [path for path in SCRIPTS.parent.rglob("*") if path.suffix in (".py", ".md", ".template", ".ts")]
    wrong = {path.name: places for path in files if (places := _wrong_places(path.read_text(encoding="utf-8"), _defined))}
    assert wrong == {}
    assert sum(len(PLACE_RE.findall(path.read_text(encoding="utf-8"))) for path in files) > 20, "the pattern finds the texts"


@pytest.mark.parametrize("text", ["by `gone` of `scaffold_plan.py`", "`gone` in `scaffold_plan.py`", "`main` and `gone` of `scaffold_plan.py`",
                                  "# `gone`\n# of `scaffold_plan.py`", "`gone(a, b)` of `scaffold_plan.py`"])
def test_a_text_with_a_moved_name_is_found(text):
    assert _wrong_places(text, {"scaffold_plan": {"main"}}.get) == [("gone", "scaffold_plan")]
    assert _wrong_places(text.replace("gone", "main"), {"scaffold_plan": {"main"}}.get) == []
