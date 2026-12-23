#!/usr/bin/env python3
"""Direct unit tests for config_loader's shared `context:`-block editor.

`config_loader.find_context_block` (locate) and `config_loader.splice_context_block`
(replace-or-append) are the single shared home for the YAML `context:`-block
text surgery `init_project.py::merge_context_subkeys` and
`token_saver.py::_write_back` each need. Both consumers delegate locating the
block to `find_context_block`, but only `_write_back` rides the
replace-or-append splice — `merge_context_subkeys` keeps its own additive-only,
skip-if-present policy local (it must NEVER overwrite a user's already-set
value), which is exactly what the policy test below pins.

These tests cover the shared functions' own DIRECT call surface. The
consumer-level contracts (block-mapping replacement end-to-end, rollback on an
unparseable write, comment/flow-style preservation through a full
migrate-then-calibrate flow) are already pinned by test_config_write_integrity.py
and are not duplicated here.

Run with:  python -m pytest tests/test_config_loader_context_block.py -q
"""

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

# Allow imports whether pytest is launched from the repo root or scripts/.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import config_loader
import init_project as ip


# ---------------------------------------------------------------------------
# find_context_block — the shared LOCATE half
# ---------------------------------------------------------------------------
class TestFindContextBlock(unittest.TestCase):

    def test_locates_block_with_commented_subkeys(self):
        lines = ["project:", "  name: X", "# Context window tier.", "context:", "  plan_tier: pro", "  # measured overhead", "  token_saver: false", "scoring:", "  priority_high: 30", ""]
        result = config_loader.find_context_block(lines)
        self.assertIsNotNone(result)
        header_idx, end, indent = result
        self.assertEqual(lines[header_idx], "context:")
        self.assertEqual(indent, "  ")
        # end is the index of the first line of the NEXT top-level key.
        self.assertEqual(lines[end], "scoring:")

    def test_indent_taken_from_first_indented_member_not_a_comment(self):
        lines = ["context:", "    # over-indented comment first", "  plan_tier: pro", "next_key:", ""]
        _header_idx, _end, indent = config_loader.find_context_block(lines)
        self.assertEqual(indent, "  ", "a comment line must not set the subkey indent")

    def test_trailing_blank_and_comment_lines_trimmed_from_block_end(self):
        lines = ["context:", "  plan_tier: pro", "", "# a comment introducing the NEXT key", "scoring:", "  priority_high: 30", ""]
        _header_idx, end, _indent = config_loader.find_context_block(lines)
        # block ends right after plan_tier, not swallowing the blank/comment run.
        self.assertEqual(lines[end - 1], "  plan_tier: pro")

    def test_block_at_end_of_file_has_no_following_top_level_key(self):
        # No trailing newline, so the split produces no trailing blank element
        # to trim — end lands exactly at len(lines).
        lines = ["project:", "  name: X", "context:", "  plan_tier: pro"]
        _header_idx, end, _indent = config_loader.find_context_block(lines)
        self.assertEqual(end, len(lines))

    def test_absent_context_block_returns_none(self):
        lines = ["project:", "  name: X", "scoring:", "  priority_high: 30", ""]
        self.assertIsNone(config_loader.find_context_block(lines))


# ---------------------------------------------------------------------------
# splice_context_block — the shared SPLICE half, replace path
# ---------------------------------------------------------------------------
class TestSpliceContextBlockReplace(unittest.TestCase):

    def test_replace_preserves_comments_and_key_order(self):
        text = (
            "project:\n"
            "  name: X\n"
            "context:\n"
            "  plan_tier: pro          # tier comment\n"
            "  token_saver: false      # engine off\n"
            "  context_window: 200000\n"
            "scoring:\n"
            "  priority_high: 30\n"
        )
        result = config_loader.splice_context_block(text, {"token_saver": "true"})
        self.assertIn("token_saver: true      # engine off", result)
        # Neighbouring lines and their comments are untouched, in original order.
        lines = result.split("\n")
        self.assertLess(
            lines.index("  plan_tier: pro          # tier comment"),
            lines.index("  token_saver: true      # engine off"),
        )
        self.assertLess(
            lines.index("  token_saver: true      # engine off"),
            lines.index("  context_window: 200000"),
        )
        self.assertIn("  priority_high: 30", result)

    def test_replace_matches_key_anywhere_in_text_not_only_inside_block(self):
        # The splice's key search is a whole-text regex, matching the original
        # implementation's targeted-line-editor behaviour (not block-scoped).
        text = 'plugin_version: "1.0.0"\ncontext:\n  plan_tier: pro\n'
        result = config_loader.splice_context_block(text, {"plugin_version": '"1.0.1"'})
        self.assertIn('plugin_version: "1.0.1"', result)
        self.assertNotIn("1.0.0", result)

    def test_block_style_child_replacement_leaves_no_orphans(self):
        text = (
            "context:\n"
            "  plan_tier: pro\n"
            "  token_saver_context_breakdown:\n"
            "    system_prompt: 2600\n"
            "    free_space: 975000\n"
            '  token_saver_overhead_measured_on: "2026-06-01"\n'
        )
        result = config_loader.splice_context_block(
            text, {"token_saver_context_breakdown": "{system_prompt: 3900}"}
        )
        self.assertNotIn("system_prompt: 2600", result)
        self.assertNotIn("free_space: 975000", result)
        self.assertIn("token_saver_context_breakdown: {system_prompt: 3900}", result)
        # The sibling key below the consumed block survives untouched.
        self.assertIn('token_saver_overhead_measured_on: "2026-06-01"', result)

    def test_block_parent_inline_comment_survives_child_consumption(self):
        text = (
            "context:\n"
            "  breakdown:   # measured per-category\n"
            "    a: 1\n"
            "    b: 2\n"
            "scoring:\n"
            "  priority_high: 30\n"
        )
        result = config_loader.splice_context_block(text, {"breakdown": "{c: 3}"})
        self.assertIn("# measured per-category", result)
        self.assertNotIn("a: 1", result)
        self.assertIn("breakdown: {c: 3}   # measured per-category", result)

    def test_lone_comment_under_a_valueless_key_is_not_swallowed(self):
        text = "context:\n  breakdown:\n    # not measured yet\n"
        result = config_loader.splice_context_block(text, {"breakdown": "{}"})
        self.assertIn("# not measured yet", result, "a lone note must survive")
        self.assertIn("breakdown: {}", result)

    def test_idempotent_re_splice(self):
        text = "context:\n  token_saver: false\n"
        once = config_loader.splice_context_block(text, {"token_saver": "true"})
        twice = config_loader.splice_context_block(once, {"token_saver": "true"})
        self.assertEqual(once, twice, "re-splicing the same value must be a no-op")

    def test_value_with_own_comment_replaces_existing_comment(self):
        text = "context:\n  k: 1  # old\n"
        result = config_loader.splice_context_block(text, {"k": "2  # new"})
        line = next(ln for ln in result.split("\n") if ln.lstrip().startswith("k:"))
        self.assertEqual(line, "  k: 2  # new")
        self.assertEqual(line.count("#"), 1)

    def test_value_with_own_comment_collapses_repeated_comments(self):
        text = (
            "context:\n"
            "  k: {min: 1}  # uncalibrated-range (single capture)"
            "  # uncalibrated-range (capture failed)\n"
        )
        result = config_loader.splice_context_block(
            text, {"k": "{min: 2}  # uncalibrated-range (single capture)"}
        )
        line = next(ln for ln in result.split("\n") if ln.lstrip().startswith("k:"))
        self.assertEqual(line.count("#"), 1)
        self.assertNotIn("(capture failed)", line)
        self.assertEqual(line, "  k: {min: 2}  # uncalibrated-range (single capture)")

    def test_quoted_value_containing_hash_keeps_existing_comment(self):
        text = "context:\n  k: 1  # keep me\n"
        result = config_loader.splice_context_block(text, {"k": '"run #2"'})
        line = next(ln for ln in result.split("\n") if ln.lstrip().startswith("k:"))
        self.assertEqual(line, '  k: "run #2"  # keep me')

    def test_existing_quoted_hash_does_not_hide_real_comment(self):
        text = 'context:\n  k: "a #b"  # keep me\n'
        result = config_loader.splice_context_block(text, {"k": "2"})
        line = next(ln for ln in result.split("\n") if ln.lstrip().startswith("k:"))
        self.assertEqual(line, "  k: 2  # keep me")

    def test_value_without_comment_still_preserves_existing_comment(self):
        text = "context:\n  k: 1  # keep me\n"
        result = config_loader.splice_context_block(text, {"k": "2"})
        line = next(ln for ln in result.split("\n") if ln.lstrip().startswith("k:"))
        self.assertEqual(line, "  k: 2  # keep me")


# ---------------------------------------------------------------------------
# splice_context_block — the shared SPLICE half, append path
# ---------------------------------------------------------------------------
class TestSpliceContextBlockAppend(unittest.TestCase):

    def test_missing_key_appended_under_context_block(self):
        text = "context:\n  plan_tier: pro\nscoring:\n  priority_high: 30\n"
        result = config_loader.splice_context_block(text, {"token_saver": "true"})
        lines = result.split("\n")
        self.assertIn("  token_saver: true", lines)
        # Appended strictly before the next top-level key.
        self.assertLess(lines.index("  token_saver: true"), lines.index("scoring:"))

    def test_absent_context_block_appends_at_end_of_text(self):
        text = "project:\n  name: X\n"
        result = config_loader.splice_context_block(text, {"token_saver": "true"})
        self.assertTrue(result.rstrip("\n").endswith("  token_saver: true"))

    def test_mixed_replace_and_append_in_one_call(self):
        text = "context:\n  plan_tier: pro\n"
        result = config_loader.splice_context_block(
            text, {"plan_tier": "max", "token_saver": "true"}
        )
        self.assertIn("plan_tier: max", result)
        self.assertIn("token_saver: true", result)


# ---------------------------------------------------------------------------
# File round-trip — the boundary that owns CRLF/LF normalization (Path's own
# universal-newlines read/write, untouched by this refactor); this proves the
# pure text function composes cleanly with the real file read/write path.
# ---------------------------------------------------------------------------
class TestSpliceContextBlockFileRoundTrip(unittest.TestCase):

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pw_context_block_"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def test_file_round_trip_preserves_untouched_lines_and_comments(self):
        path = self.tmp / "config.yaml"
        original = (
            "project:\n"
            "  name: RoundTrip\n"
            "context:\n"
            "  plan_tier: pro          # tier comment\n"
            "  token_saver: false      # engine off\n"
            "scoring:\n"
            "  priority_high: 30\n"
        )
        path.write_text(original, encoding="utf-8")

        text = path.read_text(encoding="utf-8")
        text = config_loader.splice_context_block(text, {"token_saver": "true"})
        config_loader.write_config_checked(path, text)

        result = path.read_text(encoding="utf-8")
        self.assertIn("token_saver: true      # engine off", result)
        self.assertIn("plan_tier: pro          # tier comment", result)
        self.assertIn("priority_high: 30", result)


# ---------------------------------------------------------------------------
# merge_context_subkeys — REQUIRED policy regression gate
# ---------------------------------------------------------------------------
class TestMergeContextSubkeysSkipIfPresentPolicy(unittest.TestCase):
    """merge_context_subkeys must SKIP an existing sub-key, never replace it —
    the opposite policy from splice_context_block's replace-if-present.

    test_config_write_integrity.py::test_migrate_that_adds_a_key_is_idempotent
    cannot distinguish skip-if-present from replace-if-present: its fixture's
    sub-key values already equal the migrated defaults, so they read the same
    either way. This test uses NON-default, user-set values specifically so a
    future change that routes merge_context_subkeys through the shared
    replace-if-present splice function is caught here rather than silently
    shipping a --migrate that clobbers a user's calibration.
    """

    def test_non_default_user_value_survives_byte_identical(self):
        text = (
            "context:\n"
            "  plan_tier: pro\n"
            "  context_window: 200000\n"
            "  token_saver: true\n"
            "  token_saver_runner_overhead: 26000\n"
        )
        result = ip.merge_context_subkeys(text)

        # The user's non-default values must be untouched, byte-for-byte —
        # NOT reset to the additions' defaults (false / 0).
        self.assertIn("  token_saver: true\n", result)
        self.assertIn("  token_saver_runner_overhead: 26000\n", result)

        # The absent sub-keys are still backfilled with their defaults.
        self.assertIn("token_saver_session_target: 150000", result)
        self.assertIn("token_saver_orchestrator_overhead: 0", result)
        self.assertIn("token_saver_context_breakdown: {}", result)


# ---------------------------------------------------------------------------
# get_token_saver_extension_config — the five extension context: sub-keys
# (token_saver_injection_ceiling, token_saver_session_start_range,
# token_saver_injected_rules_estimate, token_saver_orchestrator_advisory,
# token_saver_session_checkpoint). Same concern as the classes above: these
# are context: sub-keys, so this file is the right target.
# ---------------------------------------------------------------------------
class TestGetTokenSaverExtensionConfigDefaults(unittest.TestCase):

    def test_absent_context_block_returns_documented_defaults(self):
        result = config_loader.get_token_saver_extension_config({})
        self.assertEqual(result["token_saver_injection_ceiling"], 40000)
        self.assertEqual(
            result["token_saver_session_start_range"],
            {"min": 0, "median": 0, "max": 0},
        )
        self.assertEqual(result["token_saver_injected_rules_estimate"], 0)
        self.assertEqual(result["token_saver_orchestrator_advisory"], "measured")
        self.assertEqual(
            result["token_saver_session_checkpoint"],
            {"window": 400000, "turns": 194},
        )
        self.assertEqual(result["run_layer_stop"], "off")
        self.assertEqual(result["plan_authoring"], "workflow")
        self.assertEqual(result["plan_inline_max_sessions"], 1)

    def test_absent_keys_within_a_present_context_block_use_defaults(self):
        config = {"context": {"plan_tier": "pro"}}
        result = config_loader.get_token_saver_extension_config(config)
        self.assertEqual(result["token_saver_injection_ceiling"], 40000)
        self.assertEqual(result["token_saver_orchestrator_advisory"], "measured")


class TestGetTokenSaverExtensionConfigMalformedBlock(unittest.TestCase):

    def test_non_dict_context_falls_back_to_all_defaults(self):
        result = config_loader.get_token_saver_extension_config({"context": "not-a-dict"})
        self.assertEqual(result["token_saver_injection_ceiling"], 40000)
        self.assertEqual(
            result["token_saver_session_checkpoint"], {"window": 400000, "turns": 194}
        )
        self.assertEqual(result["run_layer_stop"], "off")

    def test_null_context_falls_back_to_all_defaults(self):
        result = config_loader.get_token_saver_extension_config({"context": None})
        self.assertEqual(result["token_saver_orchestrator_advisory"], "measured")


class TestGetTokenSaverExtensionConfigCoercion(unittest.TestCase):

    def test_injection_ceiling_accepts_numeric_string(self):
        config = {"context": {"token_saver_injection_ceiling": "50000"}}
        result = config_loader.get_token_saver_extension_config(config)
        self.assertEqual(result["token_saver_injection_ceiling"], 50000)

    def test_injection_ceiling_malformed_string_falls_back(self):
        config = {"context": {"token_saver_injection_ceiling": "not-a-number"}}
        result = config_loader.get_token_saver_extension_config(config)
        self.assertEqual(result["token_saver_injection_ceiling"], 40000)

    def test_injection_ceiling_bool_falls_back(self):
        # bool is an int subclass in Python; a stray YAML `true` here is a
        # type mismatch, not a calibrated ceiling.
        config = {"context": {"token_saver_injection_ceiling": True}}
        result = config_loader.get_token_saver_extension_config(config)
        self.assertEqual(result["token_saver_injection_ceiling"], 40000)

    def test_injection_ceiling_non_finite_float_falls_back(self):
        # YAML reads `.inf`, `-.inf` and `.nan` as floats; int() of one raises,
        # which would crash every caller of the accessor.
        for value in (float("inf"), float("-inf"), float("nan")):
            with self.subTest(value=value):
                config = {"context": {"token_saver_injection_ceiling": value}}
                result = config_loader.get_token_saver_extension_config(config)
                self.assertEqual(result["token_saver_injection_ceiling"], 40000)

    def test_non_finite_yaml_scalars_round_trip_to_defaults(self):
        import yaml

        text = "context:\n  token_saver_injection_ceiling: .inf\n  plan_inline_max_sessions: .nan\n"
        result = config_loader.get_token_saver_extension_config(yaml.safe_load(text))
        self.assertEqual(result["token_saver_injection_ceiling"], 40000)
        self.assertEqual(result["plan_inline_max_sessions"], 1)

    def test_injection_ceiling_float_truncates_to_int(self):
        config = {"context": {"token_saver_injection_ceiling": 45000.7}}
        result = config_loader.get_token_saver_extension_config(config)
        self.assertEqual(result["token_saver_injection_ceiling"], 45000)

    def test_session_start_range_partial_dict_backfills_missing_subkeys(self):
        config = {"context": {"token_saver_session_start_range": {"min": 22000}}}
        result = config_loader.get_token_saver_extension_config(config)
        self.assertEqual(
            result["token_saver_session_start_range"],
            {"min": 22000, "median": 0, "max": 0},
        )

    def test_session_start_range_non_dict_falls_back_whole(self):
        config = {"context": {"token_saver_session_start_range": "corrupt"}}
        result = config_loader.get_token_saver_extension_config(config)
        self.assertEqual(
            result["token_saver_session_start_range"],
            {"min": 0, "median": 0, "max": 0},
        )

    def test_injected_rules_estimate_accepts_numeric_string(self):
        config = {"context": {"token_saver_injected_rules_estimate": "2000"}}
        result = config_loader.get_token_saver_extension_config(config)
        self.assertEqual(result["token_saver_injected_rules_estimate"], 2000)

    def test_orchestrator_advisory_accepts_off(self):
        config = {"context": {"token_saver_orchestrator_advisory": "off"}}
        result = config_loader.get_token_saver_extension_config(config)
        self.assertEqual(result["token_saver_orchestrator_advisory"], "off")

    def test_orchestrator_advisory_normalizes_case_and_whitespace(self):
        config = {"context": {"token_saver_orchestrator_advisory": " MEASURED "}}
        result = config_loader.get_token_saver_extension_config(config)
        self.assertEqual(result["token_saver_orchestrator_advisory"], "measured")

    def test_orchestrator_advisory_unrecognized_value_falls_back(self):
        config = {"context": {"token_saver_orchestrator_advisory": "sometimes"}}
        result = config_loader.get_token_saver_extension_config(config)
        self.assertEqual(result["token_saver_orchestrator_advisory"], "measured")

    def test_orchestrator_advisory_non_string_falls_back(self):
        config = {"context": {"token_saver_orchestrator_advisory": 1}}
        result = config_loader.get_token_saver_extension_config(config)
        self.assertEqual(result["token_saver_orchestrator_advisory"], "measured")

    def test_session_checkpoint_partial_dict_backfills_missing_subkey(self):
        config = {"context": {"token_saver_session_checkpoint": {"window": 500000}}}
        result = config_loader.get_token_saver_extension_config(config)
        self.assertEqual(
            result["token_saver_session_checkpoint"],
            {"window": 500000, "turns": 194},
        )

    def test_session_checkpoint_non_dict_falls_back_whole(self):
        config = {"context": {"token_saver_session_checkpoint": "corrupt"}}
        result = config_loader.get_token_saver_extension_config(config)
        self.assertEqual(
            result["token_saver_session_checkpoint"],
            {"window": 400000, "turns": 194},
        )

    def test_run_layer_stop_absent_key_defaults_to_off(self):
        config = {"context": {"plan_tier": "pro"}}
        result = config_loader.get_token_saver_extension_config(config)
        self.assertEqual(result["run_layer_stop"], "off")

    def test_run_layer_stop_accepts_on(self):
        config = {"context": {"run_layer_stop": "on"}}
        result = config_loader.get_token_saver_extension_config(config)
        self.assertEqual(result["run_layer_stop"], "on")

    def test_run_layer_stop_accepts_off(self):
        config = {"context": {"run_layer_stop": "off"}}
        result = config_loader.get_token_saver_extension_config(config)
        self.assertEqual(result["run_layer_stop"], "off")

    def test_run_layer_stop_normalizes_case_and_whitespace(self):
        config = {"context": {"run_layer_stop": " On "}}
        result = config_loader.get_token_saver_extension_config(config)
        self.assertEqual(result["run_layer_stop"], "on")

    def test_run_layer_stop_unrecognized_value_falls_back(self):
        config = {"context": {"run_layer_stop": "maybe"}}
        result = config_loader.get_token_saver_extension_config(config)
        self.assertEqual(result["run_layer_stop"], "off")

    def test_run_layer_stop_yaml_boolean_maps_onto_enum(self):
        # PyYAML (YAML 1.1) reads a bare `on` / `off` scalar as a boolean, so
        # the documented `run_layer_stop: on` reaches the accessor as True.
        # The boolean maps onto the enum; it is not a malformed value.
        on = config_loader.get_token_saver_extension_config({"context": {"run_layer_stop": True}})
        off = config_loader.get_token_saver_extension_config({"context": {"run_layer_stop": False}})
        self.assertEqual(on["run_layer_stop"], "on")
        self.assertEqual(off["run_layer_stop"], "off")

    def test_run_layer_stop_bare_yaml_scalars_round_trip(self):
        # The exact text a consumer writes in config.yaml, parsed the way the
        # loader parses it, must reach the enum value the text names.
        import yaml

        for text, expected in (("on", "on"), ("off", "off"), ('"on"', "on")):
            config = yaml.safe_load(f"context:\n  run_layer_stop: {text}\n")
            result = config_loader.get_token_saver_extension_config(config)
            self.assertEqual(result["run_layer_stop"], expected, text)

    def test_run_layer_stop_non_bool_non_string_falls_back(self):
        # An int is neither a YAML boolean nor a string; it is malformed.
        config = {"context": {"run_layer_stop": 1}}
        result = config_loader.get_token_saver_extension_config(config)
        self.assertEqual(result["run_layer_stop"], "off")

    def test_plan_authoring_absent_key_defaults_to_workflow(self):
        config = {"context": {"plan_tier": "pro"}}
        result = config_loader.get_token_saver_extension_config(config)
        self.assertEqual(result["plan_authoring"], "workflow")

    def test_plan_authoring_accepts_workflow(self):
        config = {"context": {"plan_authoring": "workflow"}}
        result = config_loader.get_token_saver_extension_config(config)
        self.assertEqual(result["plan_authoring"], "workflow")

    def test_plan_authoring_accepts_delegated(self):
        config = {"context": {"plan_authoring": "delegated"}}
        result = config_loader.get_token_saver_extension_config(config)
        self.assertEqual(result["plan_authoring"], "delegated")

    def test_plan_authoring_accepts_inline(self):
        config = {"context": {"plan_authoring": "inline"}}
        result = config_loader.get_token_saver_extension_config(config)
        self.assertEqual(result["plan_authoring"], "inline")

    def test_plan_authoring_normalizes_case_and_whitespace(self):
        config = {"context": {"plan_authoring": " Delegated "}}
        result = config_loader.get_token_saver_extension_config(config)
        self.assertEqual(result["plan_authoring"], "delegated")

    def test_plan_authoring_unrecognized_value_falls_back(self):
        config = {"context": {"plan_authoring": "sometimes"}}
        result = config_loader.get_token_saver_extension_config(config)
        self.assertEqual(result["plan_authoring"], "workflow")

    def test_plan_authoring_non_string_falls_back(self):
        # Neither enum word is a YAML boolean, so no bool mapping exists: a
        # bool, an int or None is malformed and reads as the default.
        for value in (True, False, 1, None):
            config = {"context": {"plan_authoring": value}}
            result = config_loader.get_token_saver_extension_config(config)
            self.assertEqual(result["plan_authoring"], "workflow", repr(value))

    def test_plan_authoring_bare_yaml_scalar_round_trips(self):
        # The exact text a consumer writes in config.yaml, parsed the way the
        # loader parses it, must reach the enum value the text names.
        import yaml

        config = yaml.safe_load("context:\n  plan_authoring: delegated\n")
        result = config_loader.get_token_saver_extension_config(config)
        self.assertEqual(result["plan_authoring"], "delegated")

    def test_plan_inline_max_sessions_absent_key_defaults_to_one(self):
        config = {"context": {"plan_tier": "pro"}}
        result = config_loader.get_token_saver_extension_config(config)
        self.assertEqual(result["plan_inline_max_sessions"], 1)

    def test_plan_inline_max_sessions_accepts_an_override(self):
        for value, expected in ((3, 3), (0, 0), ("2", 2)):
            with self.subTest(value=value):
                config = {"context": {"plan_inline_max_sessions": value}}
                result = config_loader.get_token_saver_extension_config(config)
                self.assertEqual(result["plan_inline_max_sessions"], expected)

    def test_plan_inline_max_sessions_malformed_value_falls_back_to_one(self):
        # 0 is a legal value (the gate is off), so only a negative count, a
        # bool or a non-numeric value reads as the default.
        for value in (-1, -0.5, float("inf"), float("-inf"), float("nan"), True, False, "many", None, [2], {"n": 2}):
            with self.subTest(value=value):
                config = {"context": {"plan_inline_max_sessions": value}}
                result = config_loader.get_token_saver_extension_config(config)
                self.assertEqual(result["plan_inline_max_sessions"], 1)

    def test_plan_inline_max_sessions_bare_yaml_scalar_round_trips(self):
        import yaml

        config = yaml.safe_load("context:\n  plan_inline_max_sessions: 2\n")
        result = config_loader.get_token_saver_extension_config(config)
        self.assertEqual(result["plan_inline_max_sessions"], 2)


# ---------------------------------------------------------------------------
# Migration — the five new sub-keys reach a PRE-EXISTING context: block via
# merge_context_subkeys(), the exact mechanism migrate_config() (config_gen.py)
# delegates to for that case (the no-top-level-keys-added branch). A full
# InitConfig/template fixture proving migrate_config() itself calls this path
# is test_config_write_integrity.py's job (see this file's own module
# docstring: consumer-level end-to-end contracts are pinned there, not here)
# -- this proves the sub-key merge itself lands all five, which is exactly
# what that end-to-end flow relies on.
# ---------------------------------------------------------------------------
class TestMergeContextSubkeysAddsSprint08Keys(unittest.TestCase):

    def test_all_five_new_keys_land_on_a_pre_existing_context_block(self):
        text = (
            "context:\n"
            "  plan_tier: pro\n"
            "  token_saver: true\n"
            "  token_saver_session_target: 150000\n"
            "  token_saver_runner_overhead: 26000\n"
            "  token_saver_orchestrator_overhead: 30000\n"
            "  token_saver_context_breakdown: {}\n"
            '  token_saver_overhead_measured_on: "2026-08-01"\n'
        )
        result = ip.merge_context_subkeys(text)

        self.assertIn("  token_saver_injection_ceiling: 40000", result)
        self.assertIn(
            "  token_saver_session_start_range: {min: 0, median: 0, max: 0}", result
        )
        self.assertIn("  token_saver_injected_rules_estimate: 0", result)
        self.assertIn("  token_saver_orchestrator_advisory: measured", result)
        self.assertIn(
            "  token_saver_session_checkpoint: {window: 400000, turns: 194}", result
        )
        # The existing calibrated values are untouched, byte-for-byte.
        self.assertIn("  token_saver_runner_overhead: 26000\n", result)
        self.assertIn("  token_saver_orchestrator_overhead: 30000\n", result)

    def test_already_present_new_key_is_skipped_not_replaced(self):
        text = (
            "context:\n"
            "  token_saver: true\n"
            "  token_saver_injection_ceiling: 75000\n"
        )
        result = ip.merge_context_subkeys(text)
        # A user's already-set non-default ceiling must survive untouched,
        # and the default must not have been re-added alongside it.
        self.assertIn("  token_saver_injection_ceiling: 75000\n", result)
        self.assertEqual(result.count("token_saver_injection_ceiling"), 1)

    def test_plan_authoring_lands_on_a_pre_existing_context_block(self):
        text = "context:\n  plan_tier: pro\n  run_layer_stop: off\n"
        result = ip.merge_context_subkeys(text)
        self.assertIn("  run_layer_stop: off\n", result)
        # The added line is whole, on its own line, and inside the block.
        lines = result.split("\n")
        self.assertIn("  plan_authoring: workflow", lines)
        self.assertEqual(lines.count("  plan_authoring: workflow"), 1)
        self.assertGreater(lines.index("  plan_authoring: workflow"), lines.index("context:"))

    def test_already_present_plan_authoring_is_skipped_not_replaced(self):
        text = "context:\n  token_saver: true\n  plan_authoring: delegated\n"
        result = ip.merge_context_subkeys(text)
        # A user's already-set value must survive untouched, and the default
        # must not have been re-added alongside it.
        self.assertIn("  plan_authoring: delegated\n", result)
        self.assertEqual(result.count("plan_authoring"), 1)

    def test_plan_inline_max_sessions_lands_on_a_pre_existing_context_block(self):
        text = "context:\n  plan_tier: pro\n  plan_authoring: delegated\n"
        result = ip.merge_context_subkeys(text)
        lines = result.split("\n")
        self.assertEqual(lines.count("  plan_inline_max_sessions: 1"), 1)
        self.assertGreater(lines.index("  plan_inline_max_sessions: 1"), lines.index("context:"))
        self.assertIn("  plan_authoring: delegated\n", result)

    def test_already_present_plan_inline_max_sessions_is_skipped_not_replaced(self):
        text = "context:\n  token_saver: true\n  plan_inline_max_sessions: 0\n"
        result = ip.merge_context_subkeys(text)
        self.assertIn("  plan_inline_max_sessions: 0\n", result)
        self.assertEqual(result.count("plan_inline_max_sessions"), 1)


if __name__ == "__main__":
    unittest.main()
