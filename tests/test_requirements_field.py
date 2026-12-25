"""Tests for the `**Requirements:**` Master Plan header field and its spec key `requirements`."""

import json
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
TESTS = Path(__file__).resolve().parent
SCRIPTS = TESTS.parent / "plugins" / "planwise" / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(TESTS))

import plan_build as pb
import scaffold_plan as sp
import scaffold_render as sr
from test_plan_build import make_spec

TEMPLATES = sp.DEFAULT_TEMPLATES
LABEL = "**Requirements:**"
VALUE = "../Plan-Build/OrchardLedger/QZX-Requirements.md"
BAD_VALUES = ["", "  ", "a\nb", None, 3, ["a.md"]]


def _master(files):
    """The (path, text) of the one Master Plan of a rendered tree."""
    hits = [(rel, text) for rel, text in files.items() if sp.file_kind(rel) == "master"]
    assert len(hits) == 1, [rel for rel, _ in hits]
    return hits[0]


def _first_block(name):
    lines = (Path(TEMPLATES) / name).read_text(encoding="utf-8").splitlines()
    start = next(k for k, ln in enumerate(lines) if ln.startswith("```markdown"))
    end = next(k for k in range(start + 1, len(lines)) if lines[k].strip() == "```")
    return lines[start + 1:end]


def _render(**extra):
    spec = make_spec()
    spec.update(extra)
    return sp.render_all(spec, TEMPLATES)[0]


@pytest.mark.parametrize("name", ["master-plan.md", "scaffolding-master-plan.md"])
def test_template_holds_one_field_after_resolves(name):
    block = _first_block(name)
    hits = [k for k, ln in enumerate(block) if ln.startswith(LABEL)]
    assert len(hits) == 1, name
    assert block[hits[0] - 1].startswith("**Resolves:**"), name


def test_default_renders_none_after_resolves():
    assert sr.DEFAULTS["requirements"] == "none"
    lines = _master(_render())[1].splitlines()
    k = lines.index("**Requirements:** none")
    assert lines[k - 1].rstrip("\r") == "**Resolves:** none"
    assert lines.count("**Requirements:** none") == 1


def test_value_renders_and_differs_in_one_line_of_one_file():
    base, with_key = _render(), _render(requirements=VALUE)
    assert base.keys() == with_key.keys()
    changed = [rel for rel in base if base[rel] != with_key[rel]]
    assert changed == [_master(base)[0]]
    old, new = base[changed[0]].splitlines(), with_key[changed[0]].splitlines()
    assert len(old) == len(new)
    diff = [(a, b) for a, b in zip(old, new) if a != b]
    assert diff == [("**Requirements:** none", f"**Requirements:** {VALUE}")]


@pytest.mark.parametrize("value", BAD_VALUES, ids=lambda v: json.dumps(v))
def test_lint_refuses_a_bad_value(value):
    spec = make_spec()
    spec["requirements"] = value
    errors = sp.lint_spec(spec, TEMPLATES)
    mine = [e for e in errors if "'requirements'" in e]
    assert len(mine) == 1, errors
    assert json.dumps(value, ensure_ascii=False) in mine[0]
    assert "one line of text" in mine[0]


@pytest.mark.parametrize("value", [VALUE, "none"])
def test_lint_accepts_a_path_and_none(value):
    spec = make_spec()
    spec["requirements"] = value
    assert not [e for e in sp.lint_spec(spec, TEMPLATES) if "requirements" in e]


def _master_markers(files):
    index = pb.doc_index(files, TEMPLATES)
    docs = [d for d, info in index.items() if info["kind"] == "master"]
    assert len(docs) == 1
    return index[docs[0]]["markers"]


def test_the_field_is_never_a_marker():
    assert _master_markers(_render()) == _master_markers(_render(requirements=VALUE))


def test_meta_plan_keeps_the_value():
    tree = pb.meta_tree(_render(requirements=VALUE), "QZX")
    text = next(t for rel, t in tree.items() if rel.endswith("-Master-Plan.md"))
    assert f"{LABEL} {VALUE}" in text.splitlines()
