"""The hook-served tool check, tools/check_hook_served_tools.py.

Each tool a hooks module registers with `$.tool.register(` must carry a
reviewed LIVE_CALLS entry, and the module's node test must assert that the
tool call returns a string result. These tests build fixture trees in
pytest's tmp_path and point the check at them with `--root`; the last tests
run it on the real tree.

Run with:  python -m pytest -q -c pytest.ini tests/test_check_hook_served_tools.py
"""

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tools"))

import check_hook_served_tools as chk

REGISTERS = (
    "const FULL_TOOL_NAME = '{tool}'\n"
    "export default ($) => {{ $.tool.register({{ name: 'x' }}) }}\n"
)
STRING_ASSERT = "assert.equal(typeof out.result, 'string')\n"
BUILD_ENTRY = {"module": "build-plan.ts", "build": "2.1.319", "date": "2026-11-08", "grade": "pass"}
BUILD_TOOL = "mcp__planwise__build_plan"


def make_tree(root: Path, modules: dict[str, str], tests: dict[str, str] | None = None) -> Path:
    hooks = root / "plugins" / "planwise" / "hooks"
    hooks.mkdir(parents=True)
    for rel, text in modules.items():
        path = hooks / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    test_dir = root / "tests" / "hooks"
    test_dir.mkdir(parents=True)
    for name, text in (tests or {}).items():
        (test_dir / name).write_text(text, encoding="utf-8")
    return root


def build_plan_tree(root: Path, test_text: str | None) -> Path:
    tests = {} if test_text is None else {"build-plan.test.ts": test_text}
    return make_tree(root, {"build-plan.ts": REGISTERS.format(tool=BUILD_TOOL), "names.ts": "export const A = 1\n"}, tests)


def findings(root: Path, live_calls: dict) -> list[str]:
    result = chk.check(root, live_calls)
    assert result.blind is None, result.blind
    return result.findings


# --- bad arms ---------------------------------------------------------------


def test_unlisted_registering_module_is_reported(tmp_path):
    root = build_plan_tree(tmp_path, STRING_ASSERT)
    found = findings(root, {})
    # The module has no entry, and its full tool name has none either.
    assert len(found) == 2
    assert "hooks/build-plan.ts: registers a tool but no LIVE_CALLS entry" in found[0]
    assert found[1].startswith(BUILD_TOOL + ": the hook code names this tool")


def test_object_assertion_is_reported(tmp_path):
    root = build_plan_tree(tmp_path, "assert.equal(typeof out.result, 'object')\n")
    found = findings(root, {BUILD_TOOL: BUILD_ENTRY})
    assert len(found) == 1
    assert "build-plan.test.ts" in found[0] and "string result" in found[0]


def test_no_assertion_is_reported(tmp_path):
    root = build_plan_tree(tmp_path, "assert.ok(out)\n")
    found = findings(root, {BUILD_TOOL: BUILD_ENTRY})
    assert len(found) == 1
    assert "string result" in found[0]


def test_missing_node_test_is_reported(tmp_path):
    root = build_plan_tree(tmp_path, None)
    found = findings(root, {BUILD_TOOL: BUILD_ENTRY})
    assert len(found) == 1
    assert "build-plan.test.ts" in found[0] and "missing" in found[0]


def test_stale_entry_with_no_register_call_is_reported(tmp_path):
    root = build_plan_tree(tmp_path, STRING_ASSERT)
    stale = {"module": "names.ts", "build": "2.1.300", "date": "2026-10-14", "grade": "pass"}
    found = findings(root, {BUILD_TOOL: BUILD_ENTRY, "mcp__planwise__gone": stale})
    assert len(found) == 1
    assert "mcp__planwise__gone" in found[0] and "stale" in found[0]


def test_stale_entry_whose_tool_name_is_absent_is_reported(tmp_path):
    root = build_plan_tree(tmp_path, STRING_ASSERT)
    renamed = dict(BUILD_ENTRY)
    found = findings(root, {"mcp__planwise__build_plan_old": renamed, BUILD_TOOL: BUILD_ENTRY})
    assert len(found) == 1
    assert "mcp__planwise__build_plan_old" in found[0] and "stale" in found[0]


def test_failed_grade_is_reported(tmp_path):
    root = build_plan_tree(tmp_path, STRING_ASSERT)
    found = findings(root, {BUILD_TOOL: dict(BUILD_ENTRY, grade="fail")})
    assert len(found) == 1
    assert "grade" in found[0] and "fail" in found[0]


def test_entry_with_no_evidence_form_is_reported(tmp_path):
    root = build_plan_tree(tmp_path, STRING_ASSERT)
    found = findings(root, {BUILD_TOOL: {"module": "build-plan.ts"}})
    assert len(found) == 1
    assert "evidence" in found[0]


def test_object_schema_waiver_is_not_an_evidence_form(tmp_path):
    # The host refuses an object as a plugin tool's result, so no entry may waive the
    # string-result assertion by naming an object schema.
    root = build_plan_tree(tmp_path, "assert.ok(out)\n")
    entry = {"module": "build-plan.ts", "object_schema": "BuildPlanResult"}
    found = findings(root, {BUILD_TOOL: entry})
    assert len(found) == 1
    assert "evidence" in found[0]


def test_second_tool_through_one_wrapper_is_reported(tmp_path):
    module = (
        "const FULL_TOOL_NAME = 'mcp__planwise__build_plan'\n"
        "const host = { registerTool: (tool) => $.tool.register(tool) }\n"
        "await host.registerTool({ name: 'build_plan' })\n"
        "await host.registerTool({ name: 'list_plans' })\n"
    )
    root = make_tree(tmp_path, {"build-plan.ts": module}, {"build-plan.test.ts": STRING_ASSERT})
    found = findings(root, {BUILD_TOOL: BUILD_ENTRY})
    assert len(found) == 1
    assert "build-plan.ts" in found[0] and "2 tool registrations" in found[0]


def test_full_tool_name_with_no_entry_is_reported(tmp_path):
    root = make_tree(
        tmp_path,
        {
            "build-plan.ts": REGISTERS.format(tool=BUILD_TOOL),
            "names.ts": "export const OTHER = 'mcp__planwise__list_plans'\n",
        },
        {"build-plan.test.ts": STRING_ASSERT},
    )
    found = findings(root, {BUILD_TOOL: BUILD_ENTRY})
    assert len(found) == 1
    assert "mcp__planwise__list_plans" in found[0] and "no LIVE_CALLS entry" in found[0]


def test_commented_out_assertion_is_reported(tmp_path):
    for text in ("// assert.equal(typeof out.result, 'string')\n", "/* assert.equal(typeof out.result, 'string') */\n"):
        root = build_plan_tree(tmp_path / str(len(text)), text)
        found = findings(root, {BUILD_TOOL: BUILD_ENTRY})
        assert len(found) == 1, text
        assert "string result" in found[0]


def test_register_call_in_a_comment_is_not_counted(tmp_path):
    root = make_tree(
        tmp_path,
        {
            "build-plan.ts": REGISTERS.format(tool=BUILD_TOOL),
            "names.ts": "/** The tool is served through $.tool.register( in build-plan.ts. */\nexport const A = 1\n",
        },
        {"build-plan.test.ts": STRING_ASSERT},
    )
    result = chk.check(root, {BUILD_TOOL: BUILD_ENTRY})
    assert (result.blind, result.registers, result.findings) == (None, 1, [])


def test_tool_name_only_in_an_unimported_file_is_stale(tmp_path):
    root = make_tree(
        tmp_path,
        {
            "build-plan.ts": "export default ($) => { $.tool.register({ name: 'x' }) }\n",
            "other.ts": f"export const NAME = '{BUILD_TOOL}'\n",
        },
        {"build-plan.test.ts": STRING_ASSERT},
    )
    found = findings(root, {BUILD_TOOL: BUILD_ENTRY})
    # The stale entry leaves the registering module with no valid entry.
    assert len(found) == 2
    assert BUILD_TOOL in found[0] and "stale" in found[0]
    assert "hooks/build-plan.ts: registers a tool but no LIVE_CALLS entry" in found[1]


def test_tool_name_only_in_a_comment_is_stale(tmp_path):
    module = f"// was {BUILD_TOOL}\nexport default ($) => {{ $.tool.register({{ name: 'x' }}) }}\n"
    root = make_tree(tmp_path, {"build-plan.ts": module}, {"build-plan.test.ts": STRING_ASSERT})
    found = findings(root, {BUILD_TOOL: BUILD_ENTRY})
    assert len(found) == 2
    assert "stale" in found[0]
    assert "registers a tool but no LIVE_CALLS entry" in found[1]


def test_tool_name_in_an_imported_names_file_passes(tmp_path):
    module = (
        "import { FULL_TOOL_NAME } from './feedback/names.ts'\n"
        "export default ($) => { $.tool.register({ name: 'draft_feedback' }) }\n"
    )
    root = make_tree(
        tmp_path,
        {"draft-feedback.ts": module, "feedback/names.ts": "export const FULL_TOOL_NAME = 'mcp__planwise__draft_feedback'\n"},
        {"draft-feedback.test.ts": STRING_ASSERT},
    )
    entry = {"module": "draft-feedback.ts", "build": "2.1.300", "date": "2026-10-14", "grade": "pass"}
    assert findings(root, {"mcp__planwise__draft_feedback": entry}) == []


# --- good arms --------------------------------------------------------------


def test_string_assertion_passes(tmp_path):
    root = build_plan_tree(tmp_path, STRING_ASSERT)
    result = chk.check(root, {BUILD_TOOL: BUILD_ENTRY})
    assert (result.blind, result.registers, result.findings) == (None, 1, [])


def test_strict_equality_form_passes(tmp_path):
    root = build_plan_tree(tmp_path, "assert.ok(typeof res.result === 'string')\n")
    assert findings(root, {BUILD_TOOL: BUILD_ENTRY}) == []


def test_unproven_entry_is_accepted(tmp_path):
    root = build_plan_tree(tmp_path, STRING_ASSERT)
    entry = {"module": "build-plan.ts", "unproven": "no build with the tool was available"}
    assert findings(root, {BUILD_TOOL: entry}) == []


def test_module_in_a_subfolder_maps_to_a_dashed_test_name(tmp_path):
    root = make_tree(
        tmp_path,
        {"feedback/live.tsx": REGISTERS.format(tool="mcp__planwise__live")},
        {"feedback-live.test.ts": STRING_ASSERT},
    )
    entry = {"module": "feedback/live.tsx", "build": "2.1.300", "date": "2026-10-14", "grade": "pass"}
    assert findings(root, {"mcp__planwise__live": entry}) == []


# --- exit codes and the blind walk -----------------------------------------


def test_hooks_folder_with_no_file_exits_2(tmp_path, capsys):
    make_tree(tmp_path, {})
    assert chk.main(["--root", str(tmp_path)]) == 2
    assert "blind" in capsys.readouterr().out


def test_missing_hooks_folder_exits_2(tmp_path):
    assert chk.main(["--root", str(tmp_path)]) == 2


def test_no_register_call_exits_2(tmp_path):
    make_tree(tmp_path, {"names.ts": "export const A = 1\n"})
    assert chk.main(["--root", str(tmp_path)]) == 2


def test_a_finding_exits_1_with_the_summary_line(tmp_path, capsys):
    build_plan_tree(tmp_path, None)
    assert chk.main(["--root", str(tmp_path)]) == 1
    last = capsys.readouterr().out.strip().splitlines()[-1]
    assert last.startswith("walked 2 hook files; 1 register calls; ")
    assert not last.endswith("; 0 findings")


# --- the live tree ----------------------------------------------------------


def test_live_tree_has_no_finding():
    result = chk.check(chk.DEFAULT_ROOT, chk.LIVE_CALLS)
    assert result.blind is None
    assert result.registers >= 2
    assert result.findings == []


def test_live_tree_main_exits_0(capsys):
    assert chk.main([]) == 0
    assert capsys.readouterr().out.strip().splitlines()[-1].endswith("; 0 findings")
