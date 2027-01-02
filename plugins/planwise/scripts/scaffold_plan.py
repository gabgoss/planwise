#!/usr/bin/env python
"""Render a plan skeleton from the plan templates and one metadata-only JSON spec.

The templates stay the single source of every heading and every line of body
text. This script reads them at run time, substitutes metadata, derives the
tables a spec can compute, and turns every remaining prose placeholder into a
FILL marker (`<!-- FILL: {name} -->`) for the model to write. A run-time
placeholder (`{plugin_root}`, `{census:<name>}`) stays literal, because the run
fills it. It never carries template text of its own, and the spec never names a
heading.

Commands (run with `python -B`):

    render --spec SPEC.json --out PLAN_DIR [--templates DIR] [--date YYYY-MM-DD] [--config FILE]
        Lint the spec, cut every over-cap Name part (see the docstring of `plan_names.py`), then
        write the plan tree into PLAN_DIR:
          {ABBREV}-Master-Plan.md
          Sprint-{NN}-{Name}/{ABBREV}-S{NN}-Sprint-Plan.md
          Sprint-{NN}-{Name}/Session-{NN}-{Name}/{ABBREV}-S{NN}-{NN}-Orchestration.md
          Sprint-{NN}-{Name}/Session-{NN}-{Name}/{ABBREV}-S{NN}-{NN}-Recovery.md
          Sprint-{NN}-{Name}/Session-{NN}-{Name}/{ABBREV}-S{NN}-{NN}-{NN}-{Agent}-{Name}.md
          Sprint-{NN}-{Name}/Session-{NN}-{Name}/Outputs/.gitkeep
        --templates defaults to this plugin's own templates/ folder.
        --date sets every date placeholder; it defaults to the spec's `created`.
        Exit 0 rendered, 1 rendered but a placeholder survived outside a FILL
        marker, 2 refused (spec lint errors, unreadable spec, non-empty PLAN_DIR,
        a generated path over the path cap, or a render failure on a lint-clean
        spec, reported in one line).

    lint-spec --spec SPEC.json [--templates DIR] [--config FILE]
        Validate the spec. Each error quotes the offending row or key. A Name part
        that render would cut prints a NOTE line and does not change the exit code.
        Exit 0 clean, 1 errors found, 2 unreadable spec.

    check-headings PATH... [--templates DIR]
        Heading conformance. PATH is a plan file or a folder (walked for *.md,
        skipping Outputs/ and nested plans). The file kind comes from the name, except that a
        Master Plan whose `**Type:**` line reads `Execution Plan (scaffolded
        from Discovery)` is graded as `scaffolding-master` against
        templates/scaffolding-master-plan.md. Every H2 outside
        the kind's template H2 set is `stray`, and so is every H2 after the
        template's last H2 (the catch-all section, where plan-specific sections
        go as H3s). An H2 inside an open fence is fence content when the
        fence closes later in the file. A fence that never closes is stuck, and
        a template H2 inside it resets the fence depth to 0 and counts as a
        heading. Prints one line per file and a `stray_h2=<n>` total.
        Exit 0 no stray H2, 1 stray H2 found, 2 a PATH does not exist.

    check-scope-line PATH...
        Single-task scope line. PATH is a plan file or a folder (walked for *.md,
        skipping Outputs/ and nested plans). For each Orchestration file whose Mode line is
        DELEGATED, count the `Execute ONLY` clause of the spawn prompt. The
        clause must appear exactly once. A DIRECT Orchestration and any other
        file are skipped. Prints one line per file and a `scope_line_misses=<n>`
        total. Exit 0 every count is 1, 1 a count is 0 or above 1, 2 a PATH does
        not exist.

    fields: fills the generated blocks of a plan that exists. `plan_fields_command.py` holds the command and its docstring.

This file is the adapter of the spec lint. It holds the command line, `lint_spec` and the rules that fit in no other module, and it offers
each moved name again. So `scaffold_plan.<name>` is the same object as `<name>` in its home, and no caller needs to know the home. A test that replaces
a name on this module reaches only the code that looks the name up here, so each such name has a test of its own.

  `plan_names.py`           the caps on names and paths, and the names that a build writes
  `plan_spec_base.py`       the readers, the conditions and the files of a spec
  `plan_files.py`           the search for the files of a plan
  `plan_headings.py`        `check-headings` and `check-scope-line`
  `plan_schema_1.py`        the spec format, version 1 and the lint rules of both versions
  `plan_schema_2.py`        version 2 and its lint rules
  `plan_value_forms.py`     one value against its form
  `shell_scan.py`           a typed command as the shell reads it
  `plan_answer_rules.py`    the design and the answers
  `plan_life_rules.py`      the write targets, the sizes and the parts
  `plan_command_rules.py`   the commands and the effects
  `plan_measured_rules.py`  the numbers, the executed outputs and the measured runs
  `plan_step_rules.py`      the life of a file, the facts, the gates and the steps
  `plan_criteria_rules.py`  the criteria, the claims, the verdicts and the plan items

Rendering rules: the render engine lives in `scaffold_render.py`, and that module's
docstring states them. This module re-exports every name the engine defines, so
`scaffold_plan.<name>` keeps resolving for each of them.
"""

import argparse
import json
import posixpath  # noqa: F401  -- offered to the callers of this module
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True  # a direct run must not grow scripts/__pycache__
sys.path.insert(0, str(Path(__file__).resolve().parent))

from lint_plan_strategy import RUNS_IN_CAUSES, RUNS_IN_RE
from markdown_parser import (  # noqa: F401  -- offered to the callers of this module
    fenced_lines,
    split_row_cells,
)
from plan_answer_rules import (  # noqa: F401  -- offered to the callers of this module
    _BOTH_RULES,
    _CLASHES,
    AROUND,
    LISTS,
    NO_DESIGN_RE,
    NO_WINNER_RE,
    UNIT_RE,
    WINS_RE,
    _answer_lines,
    _answers,
    _field_at,
    _flat,
    _heading_words,
    _is_design,
    _lint_answers,
    _lint_design,
    _lint_empty,
    _on_disk_same,
    _place_of,
    _plan_changed,
    _unit_text,
    _without_answers,
    _work_folder,
    store_answers,
)
from plan_command_rules import (  # noqa: F401  -- offered to the callers of this module
    _KEEPS,
    _KEEPS_PS,
    _NUMBER,
    AFAR_RE,
    BEFORE_WORDS,
    CLAUSE_RE,
    COST_KEYS,
    COST_RE,
    EXPECT_RE,
    FRONT_VALUES,
    IN_PLACE,
    INSTALL_VALUES,
    INSTALL_WORDS,
    INSTALLERS,
    LABEL_RE,
    OWN_VALUES,
    PUBLISH_RE,
    SCOPE_RE,
    SWITCHES,
    WRITERS,
    _bars,
    _clauses,
    _cost_unit,
    _forbidden_verb,
    _installed,
    _is_no_file,
    _is_output,
    _item_scope,
    _joined_replacement,
    _joined_words,
    _lint_bars,
    _lint_before,
    _lint_command,
    _lint_commands,
    _lint_costs,
    _lint_effects,
    _lint_shell,
    _lint_target,
    _live_checks,
    _names_afar,
    _names_install,
    _pattern_re,
    _replaces,
    _repo_of,
    _step_files,
)
from plan_copies import double_at
from plan_criteria_rules import (  # noqa: F401  -- offered to the callers of this module
    COMMIT_RE,
    PLAN_FILE_RE,
    _is_all_absence,
    _knows_task,
    _lint_check,
    _lint_claims,
    _lint_criteria,
    _lint_dependencies,
    _lint_endings,
    _lint_items,
    _lint_members,
    _lint_reason,
    _lint_verdicts,
    _plain_words,
    _plan_document,
    _several_rows,
    _states_count,
    _word_list,
)
from plan_fields_command import cmd_fields, render_typed, typed_lint
from plan_files import (  # noqa: F401  -- offered to the callers of this module
    PLAN_MASTER_RE,
    SESSION_FOLDER_RE,
    SPRINT_FOLDER_RE,
    _outside_nested_plans,
    collect_plan_files,
    files_below,
)
from plan_headings import (  # noqa: F401  -- offered to the callers of this module
    DELEGATED_MODE_RE,
    HEADING_TEMPLATE_FILES,
    SCAFFOLDING_MASTER_RE,
    SCOPE_CLAUSE,
    _fence_closes_later,
    _matches,
    check_headings,
    check_scope_lines,
    check_text,
    file_kind,
    heading_pattern,
    template_heading_sets,
)
from plan_life_rules import (  # noqa: F401  -- offered to the callers of this module
    _lint_limits,
    _lint_outputs,
    _lint_parts,
    _lint_sizes,
    _lint_untouched,
    _share_of,
    _shortens,
    _size_after,
    _size_on_disk,
)
from plan_measured_rules import (  # noqa: F401  -- offered to the callers of this module
    _AUX,
    _BEHIND,
    _COUNT,
    _DENIAL,
    _FAIL,
    _FILL,
    _GIVE,
    _IS,
    _KIND_FORM,
    _NO_OUTPUT,
    _ODD,
    _READ,
    _RECORDS,
    _RESULTS,
    _SETTING,
    _SETTINGS,
    _TAIL,
    _THE,
    _UNIT,
    _WORK,
    _ZERO,
    AGAIN_RE,
    AT_COMMIT_RE,
    BAD_RECORD_RE,
    CAP_RE,
    CONDITION_RE,
    DENIED_RE,
    DENIES_RE,
    DESCRIBES_RE,
    ENDS_FAILED_RE,
    EXACT_RE,
    EXECUTED,
    GIVES_0_RE,
    GIVES_FAIL_RE,
    GOES_ON_RE,
    IS_0_RE,
    IS_FAIL_RE,
    LAUNCHERS,
    LIMIT_RE,
    MAKES_FAIL_RE,
    NEW_SUBJECT_RE,
    NO_COUNT_RE,
    PLAN_LIST_RE,
    PRONOUN_RE,
    PYTHON_VALUES,
    READERS,
    RECORD_KINDS,
    SELECTS,
    SHELL_WORDS,
    SYNTAX_ONLY,
    WRONG_SETTING,
    WRONG_SETTING_RE,
    _acts,
    _behind_options,
    _counted_by,
    _counts_alike,
    _counts_text,
    _executes,
    _gives,
    _is_measured,
    _is_path_word,
    _judges_nothing,
    _launched,
    _lint_executed,
    _lint_measured,
    _lint_records,
    _lint_source,
    _names_file,
    _names_part,
    _names_wish,
    _own_evidence,
    _own_files,
    _record_faults,
    _runs_part,
    _types_figure,
)
from plan_names import (  # noqa: F401  -- offered to the callers of this module
    DEFAULT_NAME_CAPS,
    NAME_WORD_RE,
    _spec_strings,
    cap_spec_names,
    config_root,
    fit_name,
    load_name_caps,
    load_render_config,
    over_cap_paths,
    path_cap_lines,
    repo_prefix,
)
from plan_schema_1 import (  # noqa: F401  -- offered to the callers of this module
    REPO_FORMS,
    REPO_KEYS,
    SCHEMA_1,
)
from plan_schema_2 import (  # noqa: F401  -- offered to the callers of this module
    COMPUTED,
    DROPPED,
    FORMS,
    READER_IDS,
    SCHEMA,
    SCHEMA_2,
    _conditional_output,
    _ends_in_part,
    _question_ids,
    _removes,
    _unremoved_scratch,
    unmasked_braces,
)
from plan_spec_base import (  # noqa: F401  -- offered to the callers of this module
    _IF_APPROVED,
    _IF_CAPPED,
    _IF_COUNT,
    _IF_CRITERIA,
    _IF_FINDING,
    _IF_FOLDER,
    _IF_NEW_CODE,
    _IF_NO_CLAIM,
    _IF_NO_RULE,
    _IF_ONCE,
    _IF_OPEN,
    _IF_READ_AT,
    _IF_REPEATED,
    _IF_SOURCE_ONLY,
    _IF_STEP_NAMED,
    _IF_UNDONE,
    _IF_WRITTEN,
    ABBREV_RE,
    AGENTS,
    ALWAYS,
    ASKED,
    CHANGE_KINDS,
    FACT_KINDS,
    FROM_RE,
    ITEM_KINDS,
    LINE_PART_RE,
    LINTED,
    MEDIA_ENDINGS,
    MODES,
    NAME_RE,
    NUMBERED_TASK_RE,
    RUN_KINDS,
    TASK_ID_RE,
    TEXT_ENDINGS,
    UNTESTED,
    WORD_BREAK_RE,
    Act,
    Site,
    When,
    _absent,
    _below,
    _both,
    _check_named,
    _check_steps,
    _citations,
    _cited,
    _cites_zero,
    _claimed_command,
    _costs_none,
    _criterion_id,
    _criterion_refs,
    _fact_ids,
    _file_key,
    _folder_name,
    _folder_names,
    _given,
    _gives_verdict,
    _has,
    _home_outputs,
    _is,
    _is_code,
    _is_not,
    _is_text,
    _is_texts,
    _judged,
    _located,
    _lost,
    _no_single_reader,
    _numbered_id,
    _on_disk,
    _once,
    _other_plan,
    _outputs_named,
    _outside,
    _owes_change,
    _path_fault,
    _place,
    _plain_text,
    _plan_folder,
    _plan_tasks,
    _postponed_finding,
    _quoted,
    _recovery_statuses,
    _repeated,
    _replaced,
    _repository,
    _rows,
    _same_file,
    _split_paths,
    _starts_paid_program,
    _state,
    _states_verdict,
    _step_named,
    _step_of,
    _task_on_disk,
    _twins,
    _typed_count,
    _words_of,
    _writing_steps,
    file_kinds,
    path_kind,
    prose_reason,
)
from plan_step_rules import (  # noqa: F401  -- offered to the callers of this module
    BAD_CALLS,
    BAD_OUTCOMES,
    GATE_ID_RE,
    _guarded,
    _lint_doubled,
    _lint_facts,
    _lint_gates,
    _lint_held,
    _lint_steps,
    _lint_words,
    _repeats_name,
    gate_id_fault,
)
from plan_value_forms import (  # noqa: F401  -- offered to the callers of this module
    _form,
    _found_config,
    _keys,
    _keys_2,
    _list_of,
    _name,
    _number,
    _optional,
    _pairs,
    _version,
)
from read_limits import estimate_tokens
from scaffold_render import (
    DATE_RE,
    DEFAULT_TEMPLATES,
    DEFAULTS,
    DERIVED_FILL_NAMES,
    FIELD_RE,
    FILL,
    KEEP_COMMENT,
    KIND_HANDLERS,
    MASTER,
    ORCH,
    PLUGIN_ROOT,
    RECOVERY,
    ROW_CLASS,
    RUNTIME_NAME_RE,
    SELF_LABEL,
    SELF_ROW_RENDERS,
    SEPARATOR,
    SPRINT,
    SPRINT_INNER,
    TASK,
    TASK_FILE_RE,
    TEMPLATE_FILES,
    D,
    H,
    M,
    Rec,
    brace_spans,
    brace_sub,
    build_owned_lines,
    comment_open_after,
    consume,
    context_row,
    cross_sprint_ref_problems,
    dep_text,
    derived_cross_sprint_refs,
    extract_body,
    fence_step,
    field_sub,
    footer_separator,
    h_derived,
    h_field,
    header_cells,
    heading_text,
    int_deps,
    is_int,
    is_number,
    is_outputs_path,
    layers,
    lint_command,
    lookup,
    m_intersection,
    m_ordering,
    m_rows,
    m_sprint_criteria,
    m_sprint_rows,
    m_tracking,
    m_writeset_total,
    m_writesets,
    names_absent_file,
    norm,
    norm_heading,
    o_intersection,
    o_layers,
    o_required_context,
    o_surface,
    o_surface_total,
    o_task_files,
    optional_headings,
    output_phrase,
    passthrough,
    plan_paths,
    process,
    r_step_rows,
    rc_kind,
    read_lf,
    render_all,
    render_doc,
    resolution_forms,
    resolution_gaps,
    role_cell,
    role_column,
    role_for,
    role_key,
    row_cell,
    row_forms,
    row_role,
    s_session_block,
    s_session_rows,
    s_writeset_rows,
    self_row,
    session_dir,
    session_id,
    session_total,
    signoff_path,
    sized_row,
    skel_line,
    split_sections,
    sprint_dir,
    sprint_plan_path,
    sprint_total,
    sprint_write_set,
    sprint_writeback,
    strip_comments,
    strip_plain_comments,
    sub_line,
    t_context_rows,
    t_cross_sprint_refs,
    t_depends,
    t_output,
    t_subtotal,
    table_header,
    table_run,
    task_filename,
    task_id,
    task_rows,
    write_paths,
    write_tree,
)
from shell_scan import (  # noqa: F401  -- offered to the callers of this module
    _GREP_LONG,
    _GREP_VALUES,
    _SEARCHES,
    ANCHORED_RE,
    ASSIGN_RE,
    BLANK_PS_RE,
    BLANK_RE,
    BRACE_RE,
    COUNT_PROPERTY_RE,
    DELETERS,
    EXECUTES,
    EXPRESSION_RE,
    FALLBACKS,
    FILTERS,
    FORBIDDEN_VERBS,
    GOES_BACK,
    GOES_TO,
    HEREDOC_END_RE,
    HOST_NAME_RE,
    IN_BACKTICKS_RE,
    IN_SUM_RE,
    MARK_RE,
    MOST_NAMES,
    OPENS_FIRST,
    PIPES,
    PLAIN_RE,
    POWERSHELL_VALUES,
    PROJECTS,
    RANGE_RE,
    SEARCHES,
    SETTERS,
    SHELL_CLOSERS,
    SHELL_FRAMES,
    SHELL_KEYWORDS,
    SHELL_NAME_RE,
    SHELL_OPENERS,
    SHELL_VALUES,
    SHELL_WRAPPERS,
    SHELLS,
    SUM_SETS_RE,
    TAR_CLUSTER_RE,
    TAR_VALUES,
    TEXT_RUNNERS,
    VALUE_RE,
    VARIABLE_RE,
    WINDOWS_RE,
    WORKS_IN,
    WRAPPER_FOLDERS,
    CommandList,
    Part,
    Scan,
    Word,
    _bare_words,
    _brace_names,
    _expanded,
    _find_clauses,
    _hands_on,
    _in_folder,
    _is_powershell,
    _is_program,
    _is_stream,
    _is_value,
    _listed,
    _members,
    _names_set,
    _option_words,
    _options,
    _prints_count,
    _program,
    _range_names,
    _scan,
    _Scanner,
    _script_of,
    _search_words,
    _shell_scripts,
    _shell_words,
    _to_file,
    _valued,
    _work_folders,
)
from token_saver_derived import plain_path, role_spellings
from token_saver_scan import (  # noqa: F401  -- offered to the callers of this module
    _clean_file_cell,
    config_project_root,
    content_class_for,
)
from token_saver_writeback import _fmt_k, _fmt_kib

# The render engine lives in scaffold_render.py. Callers and tests read every engine name and five
# imported helpers from this module, so this list re-exports each of them.
__all__ = [
    "DATE_RE",
    "DEFAULTS",
    "DEFAULT_TEMPLATES",
    "DERIVED_FILL_NAMES",
    "FIELD_RE",
    "FILL",
    "KEEP_COMMENT",
    "KIND_HANDLERS",
    "MASTER",
    "ORCH",
    "PLUGIN_ROOT",
    "RECOVERY",
    "ROW_CLASS",
    "RUNTIME_NAME_RE",
    "SELF_LABEL",
    "SELF_ROW_RENDERS",
    "SEPARATOR",
    "SPRINT",
    "SPRINT_INNER",
    "TASK",
    "TASK_FILE_RE",
    "TEMPLATE_FILES",
    "D",
    "H",
    "M",
    "Rec",
    "_fmt_k",
    "_fmt_kib",
    "brace_spans",
    "brace_sub",
    "build_owned_lines",
    "comment_open_after",
    "consume",
    "content_class_for",
    "context_row",
    "cross_sprint_ref_problems",
    "dep_text",
    "derived_cross_sprint_refs",
    "estimate_tokens",
    "extract_body",
    "fence_step",
    "field_sub",
    "footer_separator",
    "h_derived",
    "h_field",
    "header_cells",
    "heading_text",
    "int_deps",
    "is_int",
    "is_number",
    "is_outputs_path",
    "layers",
    "lint_command",
    "lookup",
    "m_intersection",
    "m_ordering",
    "m_rows",
    "m_sprint_criteria",
    "m_sprint_rows",
    "m_tracking",
    "m_writeset_total",
    "m_writesets",
    "names_absent_file",
    "norm",
    "norm_heading",
    "o_intersection",
    "o_layers",
    "o_required_context",
    "o_surface",
    "o_surface_total",
    "o_task_files",
    "optional_headings",
    "output_phrase",
    "passthrough",
    "plan_paths",
    "process",
    "r_step_rows",
    "rc_kind",
    "read_lf",
    "render_all",
    "render_doc",
    "resolution_forms",
    "resolution_gaps",
    "role_cell",
    "role_column",
    "role_for",
    "role_key",
    "row_cell",
    "row_forms",
    "row_role",
    "s_session_block",
    "s_session_rows",
    "s_writeset_rows",
    "self_row",
    "session_dir",
    "session_id",
    "session_total",
    "signoff_path",
    "sized_row",
    "skel_line",
    "split_row_cells",
    "split_sections",
    "sprint_dir",
    "sprint_plan_path",
    "sprint_total",
    "sprint_write_set",
    "sprint_writeback",
    "strip_comments",
    "strip_plain_comments",
    "sub_line",
    "t_context_rows",
    "t_cross_sprint_refs",
    "t_depends",
    "t_output",
    "t_subtotal",
    "table_header",
    "table_run",
    "task_filename",
    "task_id",
    "task_rows",
    "write_paths",
    "write_tree",
]


def lint_spec(spec, templates_dir=DEFAULT_TEMPLATES, project_root=None, config=None, notes=None, design_parts=False, *, shared=None):
    """Return a list of error strings; an empty list means the spec obeys the schema of its version.

    `config` is the loaded project config. Without it a version 2 spec reads the config below `project_root`.
    With neither one, the rules that need the config do not run. Without `project_root` no version 2 rule
    looks for a file on disk. `notes` is a list that receives each line that is no error. With `design_parts` a
    design part that no item and no change names is an error. Set it when the spec holds the changes of all tasks.
    `shared` is the dict that a build also gives to `resolve`, `edges` and `to_core` of `plan_fields.py`, so one index serves them all.

    The lint changes two things in the spec. Each version 2 gate without the outcome `no answer` receives it, and each entry of
    `depends_on` that `edges` of `plan_fields.py` finds itself goes, with a line in `notes`.
    """
    errors, site = [], None
    version = _version(spec, 1, "plan", errors)
    if version is None:
        return errors
    if version == 1 and notes is not None:
        notes.append("the spec is read as version 1, so no rule of version 2 runs on its plan")
    late = version == 1 and any(se.get("spec_version") == 2 for sp in (_rows(spec, "sprints") if isinstance(spec, dict) else [])
                                for se in _rows(sp, "sessions"))
    if version == 2 or late:
        if config is None and project_root:
            config = _found_config(project_root)
        _lint_repos(config, errors)
        site = Site(Path(project_root) if project_root else None, _plan_folder(spec, config), [])
    up = {"config": config, "notes": notes, "design_parts": design_parts, "texts": {}, "search": shared}
    root = Path(project_root) if project_root else Path.cwd()
    opt = optional_headings(templates_dir)
    # The merged spec of an old plan holds the facts and items of its new sessions.
    added = {key: spec[key] for key in ("facts", "items") if key in spec} if late else {}
    if not _keys({key: value for key, value in spec.items() if key not in added} if added else spec, "plan", "plan", errors, version, up):
        return errors
    up.update(plan=spec, site=site)
    for key, value in added.items():
        _form(value, key, SCHEMA_2["plan"][key][0], "plan", errors, up)
        errors.extend(f"{at}: 'id' is {row['id']}, and a plan of version 1 holds only the {key} of its sessions of version 2, such as "
                      f"S01-02.{row['id']}. Type this one in the fields file of its session"
                      for at, row in _located(spec, key, "plan") if _is_text(row.get("id")) and not re.match(r"S\d{2,}-\d{2,}\.", row["id"]))
    if not ABBREV_RE.match(str(spec["abbrev"])):
        errors.append(f"plan: 'abbrev' must be 2-6 of A-Z and 0-9, letter first, got {json.dumps(spec['abbrev'])}")
    elif version == 2 and (other := _other_plan(spec, config)):
        errors.append(f"plan: the plan {other} already holds the abbreviation {spec['abbrev']}; take another one")
    if not DATE_RE.match(str(spec["created"])):
        errors.append(f"plan: 'created' must be YYYY-MM-DD, got {json.dumps(spec['created'])}")
    req = spec.get("requirements", DEFAULTS["requirements"])
    if not (isinstance(req, str) and req.strip() and len(req.splitlines()) == 1):
        errors.append("plan: 'requirements' must be one line of text, the path of the requirements copy "
                      f"or \"none\", got {json.dumps(req, ensure_ascii=False)}")
    _optional(spec, ("master",), opt, "plan", errors)
    for key in ("dependencies", "decisions") if version == 1 else ():
        if _list_of(spec, key, "plan", errors, "a list of rows"):
            for k, row in enumerate(spec.get(key, [])):
                _keys(row, key, f"plan.{key}[{k}]", errors)
    if not _list_of(spec, "sprints", "plan", errors, "a list of sprints"):
        return errors
    if version == 2:
        _lint_facts(spec, errors, site)
        _lint_design(spec, errors, site, design_parts, config)
        _lint_items(spec, errors, site, notes)
        _lint_dependencies(spec, errors, up, notes)
        _lint_commands(spec, "plan", "plan", errors, _citations(spec), up)
    elif added:
        _lint_facts(spec, errors, site)
        _lint_items(spec, errors, site, notes)
        _lint_commands(added, "plan", "plan", errors, _citations(spec), up)
    _lint_empty(spec, errors, version)
    numbers = {s["number"] for s in spec["sprints"] if isinstance(s, dict) and is_int(s.get("number"))}
    _pairs(spec, numbers, errors)
    sprint_numbers, sprint_folders = set(), _on_disk(site and site.folder, SPRINT_FOLDER_RE, _folder_names("Sprint", spec["sprints"], config))
    for si, sp in enumerate(spec["sprints"]):
        sw = f"sprint[{si}]"
        if not _keys(sp, "sprint", sw, errors, version, up):
            continue
        _number(sp, "sprint", sw, errors, sprint_numbers, spec["sprints"] if version == 2 else None, sprint_folders)
        _name(sp, "name", sw, errors)
        _optional(sp, ("sprint",), opt, sw, errors)
        if not _list_of(sp, "sessions", sw, errors, "a list of sessions"):
            continue
        session_numbers = set()
        session_folders = _on_disk(sprint_folders.get(sp["number"]) if is_int(sp["number"]) else None, SESSION_FOLDER_RE, _folder_names("Session", sp["sessions"], config))
        for ei, se in enumerate(sp["sessions"]):
            ew = f"{sw}.session[{ei}]"
            own = _version(se, version, ew, errors)
            around = {**up, "sprint": sp}
            if own is None or not _keys(se, "session", ew, errors, own, around):
                continue
            _number(se, "session", ew, errors, session_numbers, sp["sessions"] if version == 2 else None, session_folders)
            _name(se, "name", ew, errors)
            _optional(se, ("orchestration", "recovery"), opt, ew, errors)
            if own == 1 and se["mode"] not in MODES:
                errors.append(f"{ew}: 'mode' must be DIRECT or DELEGATED, got {json.dumps(se['mode'])}")
            if _list_of(se, "tasks", ew, errors, "a list of tasks"):
                folder = session_folders.get(se["number"]) if is_int(se["number"]) else None
                around.update(session=se, folder=folder)
                _lint_tasks(se["tasks"], ew, opt, root, errors, own, around)
                if own == 2:
                    _lint_gates(se, ew, errors, around)
    if site:
        _lint_answers(spec, errors, site, config)
    return errors


def _lint_tasks(tasks, ew, opt, root, errors, version, up):
    from plan_lint_rules import drop_order, explained_order
    seen, task_numbers = set(), set()
    explained = explained_order(tasks, ew, up) if version == 2 else []
    task_files, statuses = _on_disk(up["folder"], NUMBERED_TASK_RE), _recovery_statuses(up["folder"])
    for ti, t in enumerate(tasks):
        tw = f"{ew}.task[{ti}]"
        ok = _keys(t, "task", tw, errors, version, up)
        site = up["site"]
        if version == 2 and isinstance(t, dict):
            status = statuses.get(t.get("number") if is_int(t.get("number")) else None, "PENDING")
            around = {**up, "pending": status == "PENDING", "before": site._replace(acts=list(site.acts))}
            _lint_held(t, tw, errors, up, status)
        elif site and isinstance(t, dict) and _is_texts(t.get("outputs")):
            for path in t["outputs"]:
                if name := role_spellings(plain_path(_clean_file_cell(path)), root)[-1]:
                    site.acts.append(Act("name", _file_key(name, up), _numbered_id(up, t)))
        if isinstance(t, dict) and is_int(t.get("number")) and not ok:
            seen.add(t["number"])
        if not ok:
            continue
        _number(t, "task", tw, errors, task_numbers, tasks if version == 2 else None, task_files)
        _name(t, "name", tw, errors)
        if str(t["title"]).lstrip().startswith(f"{t['name']}:"):
            errors.append(
                f"{tw}: 'title' repeats the task name {json.dumps(t['name'] + ':')}; "
                f"the task tables render '{{name}}: {{title}}', so drop the prefix from the title, "
                f"got {json.dumps(t['title'], ensure_ascii=False)}"
            )
        elif version == 2 and _repeats_name(t["title"], t["name"]):
            errors.append(f"{tw}: 'title' repeats the task name {json.dumps(t['name'])} and must say what the task "
                          f"does, got {json.dumps(t['title'], ensure_ascii=False)}")
        _optional(t, ("task",), opt, tw, errors)
        runs_in = t.get("runs_in")
        if runs_in is not None and not (isinstance(runs_in, str) and RUNS_IN_RE.match(runs_in)):
            errors.append(
                f"{tw}: 'runs_in' must read \"main session, because step {{n}} {{cause}}\" with a cause of "
                f"{', '.join(RUNS_IN_CAUSES)}, got {json.dumps(runs_in, ensure_ascii=False)}"
            )
        for key, sample in (("blind_to", "01, census:{name}"), ("token_budget", "~40K (exception: none)")):
            value = t.get(key) if version == 1 or key == "blind_to" else None
            if value is not None and not (isinstance(value, str) and value.strip() and value.splitlines() == [value]):
                errors.append(
                    f"{tw}: '{key}' must be a one-line string such as \"{sample}\", "
                    f"got {json.dumps(value, ensure_ascii=False)}"
                )
        if version != 1:  # `_keys` tested the other fields of version 2
            _lint_outputs(t, tw, errors, around)
            _lint_steps(t, tw, errors, up)
            _lint_effects(t, tw, errors, up)
            _lint_criteria(t, tw, errors, around)
            _lint_changes(t, tw, errors, {**around, "task": t})
            _lint_claims(t, tw, errors, up)
            _lint_verdicts(t, tw, errors, up)
            _lint_commands(t, "task", tw, errors, _citations(up["plan"], t), {**up, "task": t})
            continue
        if t["agent"] not in AGENTS:
            errors.append(f"{tw}: 'agent' must be Opus, Sonnet or Haiku, got {json.dumps(t['agent'])}")
        if not is_number(t["estimate_k"]):
            errors.append(f"{tw}: 'estimate_k' must be a number, got {json.dumps(t['estimate_k'])}")
        _list_of(t, "outputs", tw, errors, "a non-empty list of non-empty path strings",
                 item_ok=lambda v: isinstance(v, str) and bool(v.strip()), nonempty=True)
        if _list_of(t, "depends_on", tw, errors, "a list of task numbers (integers) and literal strings",
                    item_ok=lambda v: is_int(v) or isinstance(v, str)):
            for d in int_deps(t):
                if d not in seen:
                    errors.append(f"{tw}: depends_on {d} is not an earlier task of this session")
        if is_int(t["number"]):
            seen.add(t["number"])
        if _list_of(t, "required_context", tw, errors, "a list of Required Context rows"):
            found = len(errors)
            for ri, row in enumerate(t["required_context"]):
                _lint_rc_row(row, f"{tw}.required_context[{ri}]", root, errors)
            if len(errors) == found:
                _lint_cross_sprint_refs(t, tw, errors)
    if explained:
        drop_order(explained, up["notes"])


def _lint_changes(task, where, errors, up):
    """The changes of one version 2 task: where each one is made, which examples prove it and who calls what is new."""
    from plan_change_rules import CHANGE_RULES
    for _id, rule in CHANGE_RULES:
        rule(task, where, errors, up)


def _lint_cross_sprint_refs(task, where, errors):
    """The extra Cross-Sprint Refs paths of a task whose rows linted clean."""
    if "cross_sprint_refs" not in task:
        return
    if not _list_of(task, "cross_sprint_refs", where, errors, "a list of Required Context paths",
                    item_ok=lambda v: isinstance(v, str) and bool(v.strip()) and "`" not in v):
        return
    reasons = {
        "sprint folder": "which sits under a Sprint-NN folder: the build derives this plan's, and another "
                         "plan's sprint is no sprint of this one; delete the entry",
        "unread": "which no required_context row names; list a file the task reads, and keep a producer's "
                  "Task ID in depends_on",
    }
    for entry, reason in cross_sprint_ref_problems(task):
        errors.append(f"{where}: cross_sprint_refs names {json.dumps(entry, ensure_ascii=False)}, {reasons[reason]}")


def _lint_rc_row(row, where, root, errors):
    quoted = json.dumps(row, ensure_ascii=False)
    kind = rc_kind(row)
    if f"rc:{kind}" not in SCHEMA[1]:
        errors.append(f"{where}: Required Context row kind must be path, span or command: {quoted}")
        return
    required, optional = SCHEMA[1][f"rc:{kind}"]
    missing, unknown = sorted(required - row.keys()), sorted(row.keys() - required - optional)
    if missing or unknown:
        detail = "; ".join(filter(None, [missing and f"missing {', '.join(missing)}",
                                         unknown and f"unknown {', '.join(unknown)}"]))
        errors.append(f"{where}: Required Context {kind} row is malformed ({detail}): {quoted}")
        return
    for key in ("kib", "tokens_k"):
        if not is_number(row[key]):
            errors.append(f"{where}: Required Context '{key}' must be a number, got "
                          f"{json.dumps(row[key], ensure_ascii=False)}: {quoted}")
    if kind in ("path", "span"):
        if not isinstance(row["path"], str) or not row["path"].strip():
            errors.append(f"{where}: Required Context 'path' must be a non-empty string: {quoted}")
            return
        reason = prose_reason(row["path"], root)
        if reason:
            errors.append(f"{where}: Required Context path is prose, not a path ({reason}); a command's "
                          f"output belongs in a kind \"command\" row: {quoted}")


def _lint_repos(config, errors):
    """The `repos` list of the project config; no config, no key and a blank key all mean the empty list.

    A key with a blank YAML value counts as absent, so a required one is reported as missing.
    """
    def quoted(value):
        return json.dumps(value, ensure_ascii=False, default=str)

    def visit(rows, kind, where):
        keys = REPO_KEYS[kind]
        for k, row in enumerate(rows):
            at = f"{where}[{k}]"
            if not isinstance(row, dict):
                errors.append(f"{at}: expected an object, got {quoted(row)}")
                continue
            errors.extend(f"{at}: unknown key '{key}' (the keys are {', '.join(keys)})"
                          for key in row if key not in keys)
            for key, (form, required) in keys.items():
                value = row.get(key)
                what, ok = REPO_FORMS[form]
                if value is None:
                    if required:
                        errors.append(f"{at}: missing required key '{key}'")
                elif not ok(value):
                    errors.append(f"{at}: '{key}' must be {what}, got {quoted(value)}")
                elif form == "rows":
                    visit(value, key, f"{at}.{key}")

    repos = (config or {}).get("repos")
    if repos is None:
        return
    if not isinstance(repos, list):
        errors.append(f"config: 'repos' must be a list of objects, got {quoted(repos)}")
        return
    visit(repos, "repos", "config.repos")


# ---------------------------------------------------------------- CLI

def load_spec(path):
    try:
        return json.loads(Path(path).read_bytes().decode("utf-8")), None
    # ValueError covers UnicodeDecodeError, JSONDecodeError and the integer digit limit;
    # RecursionError covers nesting deeper than the interpreter's recursion limit.
    except (OSError, ValueError, RecursionError) as exc:
        return None, f"cannot read spec {path}: {exc}"


# Every error class a malformed spec value can raise inside render_all (LookupError covers KeyError
# and IndexError, ArithmeticError covers a zero division).
SPEC_VALUE_ERRORS = (ArithmeticError, AssertionError, AttributeError, LookupError, StopIteration,
                     TypeError, ValueError)


def cmd_render(args):
    spec, err = load_spec(args.spec)
    if err:
        print(f"REFUSED: {err}. Fix: pass a readable UTF-8 JSON spec.")
        return 2
    if args.bodies_dir and (code := render_typed(spec, args)) is not None:
        return code
    root = config_root(args.config)
    config, version_notes = load_render_config(args.config), []
    errors = lint_spec(spec, args.templates, root, config=config, notes=version_notes)
    for line in version_notes:
        print(f"NOTE: {line}")
    if errors:
        for e in errors:
            print(f"LINT: {e}")
        print(f"REFUSED: {len(errors)} spec lint error(s). Fix: correct the spec, then re-run "
              f"`scaffold_plan.py lint-spec --spec {args.spec}` until it prints `lint=clean`.")
        return 2
    out = Path(args.out)
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        print(f"REFUSED: {out} exists and is not an empty folder. Fix: pass a new or empty --out folder; "
              "the renderer never overwrites plan files.")
        return 2
    caps, cap_note = load_name_caps(args.config)
    spec, notes, cap_errors = cap_spec_names(spec, caps)
    for line in filter(None, [cap_note, *notes]):
        print(f"NOTE: {line}")
    if cap_errors:
        for e in cap_errors:
            print(f"LINT: {e}")
        print(f"REFUSED: {len(cap_errors)} name cap error(s). Fix: raise the cap in the config's plan_names block.")
        return 2
    try:
        files, _rec = render_all(spec, args.templates, date=args.date, project_root=root, plan_dir=out, config=config)
    except SPEC_VALUE_ERRORS as exc:  # defence in depth: lint_spec should reject any spec that fails here
        reason = " ".join(f"{type(exc).__name__}: {exc}".split())
        print(f"REFUSED: the render failed on a lint-clean spec ({reason}). Fix: correct the spec; "
              "lint-spec did not catch this case.")
        return 2
    over = path_cap_lines(list(files), out, caps)
    if over:
        print("\n".join(over))
        return 2
    write_tree(files, out)
    fills = sum(t.count("<!-- FILL: ") for t in files.values())
    leaked = {rel: unmasked_braces(t) for rel, t in files.items() if rel.endswith(".md")}
    leaked = {rel: names for rel, names in leaked.items() if names}
    print(f"rendered {len(files)} files to {out}; fill_markers={fills}; surviving_placeholders="
          f"{sum(len(v) for v in leaked.values())}")
    for rel, names in leaked.items():
        print(f"SURVIVING: {rel}: {', '.join(names)}")
    return 1 if leaked else 0


def cmd_lint(args):
    spec, err = load_spec(args.spec)
    if err:
        print(f"ERROR: {err}")
        return 2
    version_notes = []
    spec, errors = typed_lint(spec, args, version_notes)
    for line in version_notes:
        print(f"NOTE: {line}")
    for e in errors:
        print(f"LINT: {e}")
    if not errors:
        caps, cap_note = load_name_caps(args.config)
        _capped, notes, cap_errors = cap_spec_names(spec, caps)
        for line in filter(None, [cap_note, *notes]):
            print(f"NOTE: {line}")
        errors = cap_errors
        for e in errors:
            print(f"LINT: {e}")
    print("lint=clean" if not errors else f"lint_errors={len(errors)}")
    return 1 if errors else 0


def cmd_check(args):
    missing = [p for p in args.paths if not Path(p).exists()]
    if missing:
        print(f"ERROR: no such path: {', '.join(missing)}")
        return 2
    if said := double_at(*args.paths):
        print(f"ERROR: {said}")
        return 2
    results = check_headings(args.paths, args.templates)
    total = 0
    for r in results:
        if r["kind"] is None:
            print(f"{r['path']}: skip (not a plan file name)")
            continue
        total += len(r["stray"])
        tail = "; ".join(r["stray"])
        print(f"{r['path']}: kind={r['kind']} h2={r['h2']} stray={len(r['stray'])}" + (f" [{tail}]" if tail else ""))
    print(f"stray_h2={total} files={sum(1 for r in results if r['kind'])}")
    return 1 if total else 0


def cmd_scope_line(args):
    missing = [p for p in args.paths if not Path(p).exists()]
    if missing:
        print(f"ERROR: no such path: {', '.join(missing)}")
        return 2
    if said := double_at(*args.paths):
        print(f"ERROR: {said}")
        return 2
    results = check_scope_lines(args.paths)
    misses = 0
    for r in results:
        ok = r["count"] == 1
        misses += 0 if ok else 1
        print(f"{r['path']}: kind=orchestration scope_line={r['count']}" + ("" if ok else " MISS"))
    print(f"scope_line_misses={misses} files={len(results)}")
    return 1 if misses else 0


def cmd_writeback(args):
    """Apply `sprint_writeback` to a plan folder on disk, the path a hand-filled scaffold takes."""
    root = Path(args.dir)
    found = [p for p in root.rglob("*.md") if "Outputs" not in p.relative_to(root).parts] if root.is_dir() else []
    found = _outside_nested_plans(found)
    masters = [p for p in found if p.parent == root and PLAN_MASTER_RE.match(p.name)]
    if len(masters) != 1:
        print(f"REFUSED: {args.dir} holds {len(masters)} Master Plan files at its top level. "
              "Fix: pass the plan folder that holds exactly one.")
        return 2
    if said := double_at(root):
        print(f"REFUSED: {said}. No file was written.")
        return 2
    halves = {p.parent for p in found if PLAN_MASTER_RE.match(p.name)}  # the root and its own Exec- or Meta- half
    changed, notes, findings, sprints = {}, [], [], 0
    for half in sorted(halves):  # each Sprint Plan reads the register of the plan half that holds it
        held = [p for p in found if next((f for f in (p.parent, *p.parents) if f in halves), None) == half]
        own = sorted(p for p in held if p.name.endswith("-Sprint-Plan.md"))
        # The task files and Orchestrations take the derived Depends On entries.
        sessions = sorted(p for p in held if p.name.endswith("-Orchestration.md") or TASK_FILE_RE.search(p.name))
        master = min(p for p in found if p.parent == half and PLAN_MASTER_RE.match(p.name))
        register = sorted((p for p in found if p.parent == half and "-Master-Plan" in p.name),
                          key=lambda p, m=master: (p != m, p.name))
        # A fields copy tells `sprint_writeback` that the session is of version 2, whose lines come from its fields.
        copies = sorted({copy for p in sessions for copy in p.parent.glob("*-Fields.json")})
        files = {p.relative_to(root).as_posix(): p.read_bytes().decode("utf-8")
                 for p in [*register, *own, *sessions, *copies]}
        new, half_notes, half_findings = sprint_writeback(files, re.sub(r"^Meta-|(?:-META)?-Master-Plan\.md$", "", master.name))
        changed.update({rel: text for rel, text in new.items() if text != files[rel]})
        notes, findings, sprints = notes + half_notes, findings + half_findings, sprints + len(own)
    for line in notes + findings:
        print(line)
    if findings:  # write nothing, so the repair still has the rows the tables held
        print(f"writeback changed=0 sprint_plans={sprints} findings={len(findings)}: no file written. "
              "Fix: repair each finding, then run this command again.")
        return 1
    for rel, text in changed.items():
        (root / rel).write_text(text, encoding="utf-8", newline="")
    print(f"writeback changed={len(changed)} sprint_plans={sprints} findings=0")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="Render, lint and check plan skeletons from the plan templates.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("render", help="render the plan tree from a spec")
    r.add_argument("--spec", required=True)
    r.add_argument("--out", required=True)
    r.add_argument("--templates", default=str(DEFAULT_TEMPLATES))
    r.add_argument("--date", help="YYYY-MM-DD for every date placeholder (default: the spec's created)")
    r.add_argument("--config", help="the project config: its plan_names block sets the name caps and its project is the root "
                   "(default: the shipped caps and the working directory)")
    s = sub.add_parser("lint-spec", help="validate a spec")
    s.add_argument("--spec", required=True)
    s.add_argument("--templates", default=str(DEFAULT_TEMPLATES))
    s.add_argument("--config", help="the project config: its plan_names block sets the name caps and its project is the root "
                   "(default: the shipped caps and the working directory)")
    for command in (r, s):
        command.add_argument("--bodies-dir", help="the folder with the fields files of a spec of version 2")
    c = sub.add_parser("check-headings",help="report H2 headings outside the template set")
    c.add_argument("paths", nargs="+", metavar="PATH")
    c.add_argument("--templates", default=str(DEFAULT_TEMPLATES))
    k = sub.add_parser("check-scope-line", help="report DELEGATED Orchestrations without exactly one Execute ONLY clause")
    k.add_argument("paths", nargs="+", metavar="PATH")
    w = sub.add_parser("writeback", help="write the Sprint Plan Deliverables totals and Contract Keys rows, and the "
                   "cross-session and cross-sprint Depends On entries, of a filled plan")
    w.add_argument("--dir", required=True, help="the plan folder that holds the Master Plan")
    f = sub.add_parser("fields", help="fill the generated blocks of a plan that exists, from its fields files")
    for name in ("--spec", "--bodies-dir", "--session", "--out"):
        f.add_argument(name, required=True)
    f.add_argument("--config")
    args = ap.parse_args(argv)
    if args.cmd == "fields":
        return cmd_fields(args)
    if args.cmd == "writeback":
        return cmd_writeback(args)
    if args.cmd == "render":
        if args.date and not DATE_RE.match(args.date):
            print(f"REFUSED: --date {args.date} is not YYYY-MM-DD. Fix: pass a date such as 2026-01-31.")
            return 2
        return cmd_render(args)
    if args.cmd == "lint-spec":
        return cmd_lint(args)
    if args.cmd == "check-scope-line":
        return cmd_scope_line(args)
    return cmd_check(args)


if __name__ == "__main__":
    sys.exit(main())
