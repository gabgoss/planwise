"""Old bodies files: a bare fill of a name the scaffolder now derives, and an indexed fill whose count moved.

Every fixture comes from a real `build`: the manifest and its marker record are written by `write_manifest`.
"""

import json
import sys
from pathlib import Path

sys.dont_write_bytecode = True
TESTS = Path(__file__).resolve().parent
SCRIPTS = TESTS.parent / "plugins" / "planwise" / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(TESTS))

import plan_build as pb
import scaffold_plan as sp
from test_plan_build import TASK_DOC, Build, add_keys, bodies_set, index_of, make_spec
from test_plan_build_manifest import ORCH_DOCS, gain_markers, lint, templates_copy

ORCH = ORCH_DOCS[0]
OLD_BODY = "The command an older bodies file still carries."
SHIFT_TAIL = ("Fix: rewrite the fill as a section body, or as a bare fill when every occurrence "
              "takes the same text.")


def note(doc, key):
    return (f"NOTE: doc={doc} key=fill: {key}: the scaffolder now fills this name, so the build ignores this body "
            "and keeps the rendered text. Fix: delete the body from the bodies file.")


def shift_line(doc, name, k, old, new):
    return (f"LINT: doc={doc} key=fill: {name} [{k}]: the marker count changed from {old} at the last build "
            f"to {new}, so occurrence {k} may name another place. {SHIFT_TAIL}")


def counts_of(info):
    counts = {}
    for name, _h2, _h3 in info["markers"]:
        counts[name] = counts.get(name, 0) + 1
    return counts


def built_text(build, pattern):
    return "".join(p.read_text(encoding="utf-8") for p in build.out.rglob(pattern))


def with_old_fill(index, name="test-cmd"):
    return add_keys(bodies_set(index), ORCH, f"<!-- fill: {name} -->\n\n{OLD_BODY}\n")


def names_only(build):
    """Rewrite the built record to {doc: sorted names}, the shape every build before the counts wrote."""
    data = json.loads(build.manifest.read_text(encoding="utf-8"))
    data["markers"] = {doc: sorted(names) for doc, names in data["markers"].items()}
    build.manifest.write_text(json.dumps(data), encoding="utf-8")


def once_marker(index, doc=ORCH):
    """A marker name that occurs exactly once in `doc`."""
    return next(name for name, n in counts_of(index[doc]).items() if n == 1)


def indexed_build(tmp_path, capsys):
    """A plan whose bodies fill one once-only orchestration marker as `[1]`, built against a template copy."""
    index = index_of(tmp_path, make_spec())
    name = once_marker(index)
    bodies = add_keys(bodies_set(index, skip={(ORCH, name)}), ORCH, f"<!-- fill: {name} [1] -->\n\nThe first one.\n")
    build = Build(tmp_path, capsys, bodies)
    templates = templates_copy(tmp_path)
    code, out = build.run("--templates", str(templates))
    assert code == 0, out
    return build, templates, name


def test_the_derived_name_set_names_each_template_kind():
    assert set(sp.DERIVED_FILL_NAMES) == {"task", "orchestration", "recovery", "sprint", "master"}
    assert {"lint-cmd", "notebook-exec-cmd", "path", "driver-cli", "ext", "cmd", "location", "reason", "command",
            "model", "ratio", "YYYY-MM-DD", "N", "per_type_lint_cmd"} <= sp.DERIVED_FILL_NAMES["task"]
    assert {"test-cmd", "layer_lint_cmd", "layer_test_cmd"} <= sp.DERIVED_FILL_NAMES["orchestration"]
    assert "gate id" not in sp.DERIVED_FILL_NAMES["orchestration"]


def test_a_bare_fill_of_a_derived_name_lints_with_one_note(tmp_path, capsys):
    build = Build(tmp_path, capsys, with_old_fill(index_of(tmp_path, make_spec())))
    code, out = lint(build)
    assert code == 0, out
    assert [ln for ln in out.splitlines() if ln.startswith("NOTE: ")] == [note(ORCH, "test-cmd")], out
    assert "LINT:" not in out


def test_build_ignores_the_derived_fill_and_keeps_the_rendered_text(tmp_path, capsys):
    build = Build(tmp_path, capsys, with_old_fill(index_of(tmp_path, make_spec())))
    code, out = build.run()
    assert code == 0, out
    assert out.splitlines().count(note(ORCH, "test-cmd")) == 1, out
    orch = built_text(build, "*S01-01-Orchestration.md")
    assert orch and OLD_BODY not in orch
    assert OLD_BODY not in built_text(build, "*.md")


def test_an_indexed_fill_whose_count_changed_exits_2_with_one_lint_line(tmp_path, capsys):
    build, templates, name = indexed_build(tmp_path, capsys)
    gain_markers(templates, name)
    code, out = lint(build, "--templates", str(templates))
    assert code == 2, out
    assert [ln for ln in out.splitlines() if ln.startswith("LINT: ")] == [shift_line(ORCH, name, 1, 1, 2)], out


def test_an_indexed_fill_whose_count_held_prints_no_new_line(tmp_path, capsys):
    build, templates, _name = indexed_build(tmp_path, capsys)
    code, out = lint(build, "--templates", str(templates))
    assert code == 0, out
    assert "LINT:" not in out and "NOTE:" not in out and "count changed" not in out


def test_a_names_only_record_skips_the_shift_check_until_one_build_writes_counts(tmp_path, capsys):
    build, templates, name = indexed_build(tmp_path, capsys)
    names_only(build)
    gained = tmp_path / "gained"
    gained.mkdir()
    gained = templates_copy(gained)
    gain_markers(gained, name)
    code, out = lint(build, "--templates", str(gained))
    assert code == 1, out  # occurrence [2] has no body, as before the counts existed
    assert "LINT:" not in out and "count changed" not in out
    code, out = build.run("--templates", str(templates))
    assert code == 0, out
    recorded = json.loads(build.manifest.read_text(encoding="utf-8"))["markers"][ORCH]
    assert recorded[name] == 1
    code, out = lint(build, "--templates", str(gained))
    assert code == 2, out
    assert [ln for ln in out.splitlines() if ln.startswith("LINT: ")] == [shift_line(ORCH, name, 1, 1, 2)], out


def indexed(build, name, *occurrences):
    """Rewrite the orchestration's indexed fills of `name` to one body per occurrence number given."""
    path = build.bodies / "QZX-bodies-S01-01.md"
    text = path.read_text(encoding="utf-8").replace(f"<!-- fill: {name} [1] -->\n\nThe first one.\n", "")
    fills = "".join(f"<!-- fill: {name} [{k}] -->\n\nOccurrence {k}.\n\n" for k in occurrences)
    opener = f"<!-- doc: {ORCH} -->\n"
    assert opener in text
    path.write_bytes(text.replace(opener, f"{opener}\n{fills}", 1).encode("utf-8"))


def test_a_grown_count_whose_bodies_index_every_occurrence_passes(tmp_path, capsys):
    build, templates, name = indexed_build(tmp_path, capsys)
    gain_markers(templates, name)
    indexed(build, name, 1, 2)
    code, out = lint(build, "--templates", str(templates))
    assert code == 0, out
    assert "LINT:" not in out and "count changed" not in out
    code, out = build.run("--templates", str(templates))
    assert code == 0, out
    assert json.loads(build.manifest.read_text(encoding="utf-8"))["markers"][ORCH][name] == 2


def test_a_grown_count_with_a_partial_set_of_indexed_bodies_keeps_the_shift_line(tmp_path, capsys):
    build, templates, name = indexed_build(tmp_path, capsys)
    gain_markers(templates, name, name)
    indexed(build, name, 1, 2)
    code, out = lint(build, "--templates", str(templates))
    assert code == 2, out
    assert [ln for ln in out.splitlines() if ln.startswith("LINT: ")] == [
        shift_line(ORCH, name, 1, 1, 3), shift_line(ORCH, name, 2, 1, 3)], out


def test_a_shrunk_count_with_every_occurrence_indexed_keeps_the_shift_line(tmp_path, capsys):
    index = index_of(tmp_path, make_spec())
    name = once_marker(index)
    gained = templates_copy(tmp_path)
    gain_markers(gained, name)
    bodies = add_keys(bodies_set(index, skip={(ORCH, name)}), ORCH,
                      f"<!-- fill: {name} [1] -->\n\nOne.\n\n<!-- fill: {name} [2] -->\n\nTwo.\n")
    build = Build(tmp_path, capsys, bodies)
    code, out = build.run("--templates", str(gained))
    assert code == 0, out
    assert json.loads(build.manifest.read_text(encoding="utf-8"))["markers"][ORCH][name] == 2
    code, out = lint(build)
    assert code == 2, out
    assert shift_line(ORCH, name, 1, 2, 1) in out.splitlines(), out


def test_a_bare_fill_of_an_unknown_name_still_occurs_nowhere(tmp_path, capsys):
    build = Build(tmp_path, capsys, with_old_fill(index_of(tmp_path, make_spec()), "A name no template knows"))
    code, out = lint(build)
    assert code == 2, out
    assert f"LINT: doc={ORCH} key=fill: A name no template knows: the marker occurs nowhere in this doc" in out.splitlines()


def test_a_derived_name_fill_in_an_omitted_section_keeps_the_cut_marker_error(tmp_path, capsys):
    spec = make_spec()
    spec["sprints"][0]["sessions"][0]["tasks"][0]["omit_sections"] = ["Verification Commands"]
    bodies = add_keys(bodies_set(index_of(tmp_path, spec)), TASK_DOC, "<!-- fill: per_type_lint_cmd -->\n\nx\n")
    code, out = Build(tmp_path, capsys, bodies, spec).run()
    assert code == 2, out
    assert f"LINT: doc={TASK_DOC} key=fill: per_type_lint_cmd: the marker occurs nowhere in this doc" in out.splitlines()
    assert "NOTE:" not in out


def test_config_derived_fills_bind_without_config_and_take_the_note_when_the_config_fills_them(tmp_path, capsys):
    index = index_of(tmp_path, make_spec())
    assert {"layer_lint_cmd", "layer_test_cmd"} <= set(counts_of(index[ORCH]))
    assert "per_type_lint_cmd" in counts_of(index[TASK_DOC])
    build = Build(tmp_path, capsys, bodies_set(index))
    code = pb.main(["keys", "--spec", str(build.spec)])
    assert code == 0, capsys.readouterr().out
    capsys.readouterr()
    code, out = lint(build)
    assert code == 0 and "NOTE:" not in out, out
    build.config.write_text("plans: plans\nbuild_commands:\n  test: tox -e unit\n  lint: flake8 --strict\n",
                            encoding="utf-8")
    code, out = build.run()
    assert code == 0, out
    lines = out.splitlines()
    for doc in ORCH_DOCS:
        assert note(doc, "layer_lint_cmd") in lines and note(doc, "layer_test_cmd") in lines, out
    assert note(TASK_DOC, "per_type_lint_cmd") in lines, out
    orch = built_text(build, "*S01-01-Orchestration.md")
    assert "tox -e unit" in orch and "flake8 --strict" in orch
    assert "flake8 --strict" in next(build.out.rglob("QZX-S01-01-01-*.md")).read_text(encoding="utf-8")
