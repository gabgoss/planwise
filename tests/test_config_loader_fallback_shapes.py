"""The no-PyYAML fallback reader returns what PyYAML returns, or refuses the shape by name.

`yaml_fallback.safe_load` is the reader `load_config` uses when PyYAML is not installed.
For a shape it reads, it returns the value `yaml.safe_load` returns. For any other shape
it raises `UnreadableYaml` with the line, and `load_config` names PyYAML and the command
that installs it. It never returns a different value without saying so.

The backlog migrator re-reads config.yaml after it adds an abbreviation. A reader that
misplaced an entry used to make that check fail and end the run `write_failed`. The
`abbreviations:` cases hide PyYAML (`HAS_YAML` False) and run the loader and the migrator
over each shape. Their fixtures come from the migration suite's own builders: bytes under
tmp_path, never under plugins/planwise/."""
import datetime
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import config_gen
import estimate_reconcile
import pyyaml_remedy
import scaffold_plan
import test_backlog_migration as base
import yaml_fallback
from test_backlog_migration import bm, config_loader, sup

PLUGIN_ROOT = Path(__file__).resolve().parent.parent / "plugins" / "planwise"
PROJECT_FIXTURE = Path(__file__).resolve().parent / "fixtures" / "config_fallback" / "project-config.yaml"

# Each row: id, the `abbreviations:` entries as written, the dict a PyYAML read gives for that block.
SHAPES = [
    ("quoted-keys",
     '  APP: Application features\n  "Y": Yes label\n  \'N\': No label\n  BUG: Bug fixes\n',
     {"APP": "Application features", "Y": "Yes label", "N": "No label", "BUG": "Bug fixes"}),
    ("hyphen-and-dot-keys",
     "  A-B: Hyphen key\n  c.d: Dot key\n  BUG: Bug fixes\n",
     {"A-B": "Hyphen key", "c.d": "Dot key", "BUG": "Bug fixes"}),
    ("folded-block-scalar",
     "  APP: >\n    Application\n    features\n  BUG: Bug fixes\n",
     {"APP": "Application features\n", "BUG": "Bug fixes"}),
    ("literal-block-scalar",
     "  APP: |\n    line one\n    line two\n  BUG: Bug fixes\n",
     {"APP": "line one\nline two\n", "BUG": "Bug fixes"}),
    ("strip-chomped-block-scalar",
     "  APP: >-\n    Application\n    features\n\n  BUG: Bug fixes\n",
     {"APP": "Application features", "BUG": "Bug fixes"}),
    ("keep-chomped-block-scalar",
     "  APP: |+\n    line one\n\n  BUG: Bug fixes\n",
     {"APP": "line one\n\n", "BUG": "Bug fixes"}),
    ("folded-paragraphs",
     "  APP: >\n    first\n    para\n\n    second\n  BUG: Bug fixes\n",
     {"APP": "first para\nsecond\n", "BUG": "Bug fixes"}),
    ("nested-entry",
     "  APP:\n    name: Application\n    note: x\n  BUG: Bug fixes\n",
     {"APP": {"name": "Application", "note": "x"}, "BUG": "Bug fixes"}),
    ("nested-entry-last",
     "  BUG: Bug fixes\n  APP:\n    name: Application\n",
     {"BUG": "Bug fixes", "APP": {"name": "Application"}}),
    ("every-shape-together",
     '  "Y": Yes label\n  APP:\n    name: Application\n  C-D: >\n    folded\n    text\n  BUG: Bug fixes\n',
     {"Y": "Yes label", "APP": {"name": "Application"}, "C-D": "folded text\n", "BUG": "Bug fixes"}),
]
SIBLINGS = "plan_statuses:\n  - DRAFT\n  - LIVE\nproject:\n  name: sample\n"


def _text(entries: str, eol: str = "\n") -> str:
    return ("abbreviations:\n" + entries + SIBLINGS).replace("\n", eol)


@pytest.mark.parametrize("eol", ["\n", "\r\n"], ids=["lf", "crlf"])
@pytest.mark.parametrize("name,entries,expected", SHAPES, ids=[s[0] for s in SHAPES])
def test_the_fallback_reader_returns_the_dict_pyyaml_returns(name, entries, expected, eol):
    parsed = yaml_fallback.safe_load(_text(entries, eol))
    assert parsed["abbreviations"] == expected, parsed
    assert parsed["plan_statuses"] == ["DRAFT", "LIVE"], "a section after the block was misplaced"
    assert parsed["project"] == {"name": "sample"}
    assert set(parsed) == {"abbreviations", "plan_statuses", "project"}, f"an entry leaked to the top level: {set(parsed)}"


@pytest.mark.parametrize("name,entries,expected", SHAPES, ids=[s[0] for s in SHAPES])
def test_the_expected_dicts_are_what_pyyaml_returns(name, entries, expected):
    yaml = pytest.importorskip("yaml")
    assert yaml.safe_load(_text(entries))["abbreviations"] == expected


@pytest.mark.parametrize("name,entries,expected", SHAPES, ids=[s[0] for s in SHAPES])
def test_load_config_without_pyyaml_reads_each_shape(tmp_path, monkeypatch, name, entries, expected):
    monkeypatch.setattr(config_loader, "HAS_YAML", False)
    path = tmp_path / "planwise" / "config.yaml"
    base._write(path, _text(entries))
    config = config_loader.load_config(Path(bm.__file__), config_path=path)
    assert config["abbreviations"] == expected


@pytest.mark.parametrize("name,entries,expected", SHAPES, ids=[s[0] for s in SHAPES])
def test_the_migrator_without_pyyaml_never_ends_write_failed_on_each_shape(tmp_path, monkeypatch, name, entries, expected):
    monkeypatch.setattr(config_loader, "HAS_YAML", False)
    cfg, backlog = base._project(tmp_path)
    config_path = backlog.parent / "config.yaml"
    config = base.CONFIG.split("abbreviations:")[0] + "abbreviations:\n" + entries
    base._write(config_path, config)
    report = base._migrate(cfg)
    assert report.state == "migrated", (report.state, report.detail)
    reloaded = config_loader.load_config(Path(bm.__file__), config_path=config_path)
    # INFRA is the abbreviation the fixture's third item carries and no shape configures; SMP is added too.
    assert {"INFRA", "SMP"} <= sup.configured_abbrevs(reloaded)
    assert set(expected) <= sup.configured_abbrevs(reloaded)


def test_index_files_nest_inside_project_so_a_custom_index_name_is_honoured_without_pyyaml(tmp_path, monkeypatch):
    # `index_files:` is an indented key with no value. An older reader made it a top-level section,
    # so `project.index_files` was missing and a custom index name was silently ignored.
    monkeypatch.setattr(config_loader, "HAS_YAML", False)
    path = tmp_path / "planwise" / "config.yaml"
    base._write(path, 'project:\n  name: x\n  index_files:\n    backlog: "Custom-Backlog.md"\n')
    config = config_loader.load_config(Path(bm.__file__), config_path=path)
    assert config["project"]["index_files"] == {"backlog": "Custom-Backlog.md"}
    assert "index_files" not in config
    assert config_loader.resolve_index_name(config, "backlog") == "Custom-Backlog.md"


def test_a_block_scalar_in_a_section_that_precedes_a_list_does_not_swallow_it(tmp_path):
    text = "notes:\n  text: |\n    kept\n    as written\nplan_statuses:\n  - A\n  - B\n"
    parsed = yaml_fallback.safe_load(text)
    assert parsed == {"notes": {"text": "kept\nas written\n"}, "plan_statuses": ["A", "B"]}


def test_a_key_only_line_followed_by_a_list_reads_that_list_as_its_value():
    # The list may sit at the key's own column. An older reader put it at the top level.
    text = "section:\n  buckets:\n  - id: A\n"
    assert yaml_fallback.safe_load(text) == {"section": {"buckets": [{"id": "A"}]}}


# Each row: id, a document, the value `yaml.safe_load` gives for it.
READ_SHAPES = [
    ("indentless-list", "a:\n  b:\n  - x\n  - y\n  c: 1\n", {"a": {"b": ["x", "y"], "c": 1}}),
    ("column-0-list", "statuses:\n- A\n- B\nnext: 1\n", {"statuses": ["A", "B"], "next": 1}),
    ("list-of-mappings",
     "buckets:\n- id: A\n  triggers:\n    technology:\n    - sql\n    domain: [DB, SCHEMA]\n- id: B\n",
     {"buckets": [{"id": "A", "triggers": {"technology": ["sql"], "domain": ["DB", "SCHEMA"]}}, {"id": "B"}]}),
    ("nested-sequence", "- - a\n  - b\n-\n- c\n", [["a", "b"], None, "c"]),
    ("plain-over-two-lines", "d: first part\n  second part.\ne: 1\n", {"d": "first part second part.", "e": 1}),
    ("plain-with-blank-line", "d: first\n\n  second\n", {"d": "first\nsecond"}),
    ("plain-on-the-next-line", "a:\n  value on the next line\n  - still the value\n",
     {"a": "value on the next line - still the value"}),
    ("flow-map-then-comment", "r: {min: 1, max: 3}  # note\n", {"r": {"min": 1, "max": 3}}),
    ("empty-flows", "a: []\nb: {}\nc: {name}\nd: [a, [b, {e: 'f, g'}],]\n",
     {"a": [], "b": {}, "c": {"name": None}, "d": ["a", ["b", {"e": "f, g"}]]}),
    ("bools-and-nulls", "a: on\nb: off\nc: ~\nd: null\ne:\nf: Yes\ng: 'on'\n",
     {"a": True, "b": False, "c": None, "d": None, "e": None, "f": True, "g": "on"}),
    ("numbers", "a: 010\nb: 0x1F\nc: 1_000\nd: 1:30\ne: -1.5\nf: .inf\ng: 1.0e+3\nh: 1e3\ni: -5\n",
     {"a": 8, "b": 31, "c": 1000, "d": 90, "e": -1.5, "f": float("inf"), "g": 1000.0, "h": "1e3", "i": -5}),
    ("dates", "d: 2026-12-23\ne: '2026-12-23'\n", {"d": datetime.date(2026, 12, 23), "e": "2026-12-23"}),
    ("quoted-and-word-keys", "\"Y\": 1\n'N': 2\nON: 3\n", {"Y": 1, "N": 2, True: 3}),
    ("escapes", 'a: "x\\ty \\" \\u00e9"\nb: \'it\'\'s\'\n', {"a": "x\ty \" \u00e9", "b": "it's"}),
    ("comments", "a: it's fine # c\nb: a#b\nc: x  # \"q\"\n", {"a": "it's fine", "b": "a#b", "c": "x"}),
    ("block-scalar-keeps-its-spaces", "a: |\n  one  \n    two\nb: >-\n  x\n    y\n  z\n",
     {"a": "one  \n  two\n", "b": "x\n  y\nz"}),
    ("block-scalar-with-comment-header", "a: >  # why\n  text\n", {"a": "text\n"}),
    ("marker-and-bom", "\ufeff---\na: 1\n", {"a": 1}),
    ("dash-alone-in-a-flow", "language: [-]\nb: [-, x]\n", {"language": ["-"], "b": ["-", "x"]}),
    ("comments-only", "# nothing\n\n", None),
    ("top-level-scalar", "just a string\n", "just a string"),
]


@pytest.mark.parametrize("eol", ["\n", "\r\n"], ids=["lf", "crlf"])
@pytest.mark.parametrize("name,text,expected", READ_SHAPES, ids=[s[0] for s in READ_SHAPES])
def test_each_shape_reads_as_its_literal(name, text, expected, eol):
    assert yaml_fallback.safe_load(text.replace("\n", eol)) == expected


@pytest.mark.parametrize("name,text,expected", READ_SHAPES, ids=[s[0] for s in READ_SHAPES])
def test_each_literal_is_what_pyyaml_returns(name, text, expected):
    yaml = pytest.importorskip("yaml")
    assert yaml.safe_load(text) == expected


# Each row: id, a document outside the subset, the line the refusal names.
REFUSED = [
    ("anchor", "a: &x 1\n", 1),
    ("alias", "a: 1\nb: *x\n", 2),
    ("tag", "a: !!str 1\n", 1),
    ("second-document", "a: 1\n---\nb: 2\n", 2),
    ("directive", "%YAML 1.1\n---\na: 1\n", 1),
    ("complex-key", "? a\n: b\n", 1),
    ("merge-key", "a: 1\n<<: {c: 2}\n", 2),
    ("tab-indent", "a:\n\tb: 1\n", 2),
    ("flow-over-two-lines", "a: {b: 1,\n  c: 2}\n", 1),
    ("quoted-over-two-lines", 'a: "x\n  y"\n', 1),
    ("colon-in-plain", "a: b: c\n", 1),
    ("colon-in-a-continuation", "a: b\n  c: d\n", 2),
    ("dedent-to-no-level", "a:\n    b: 1\n  c: 2\n", 3),
    ("text-after-a-quote", "a: 'x' y\n", 1),
    ("unclosed-flow", "a: [b\n", 1),
    ("list-item-beside-keys", "a: 1\n- b\n", 2),
    ("unknown-escape", 'a: "\\q"\n', 1),
    ("impossible-date", "a: 2026-13-40\n", 1),
    ("value-indicator", "a: =\n", 1),
    ("indented-block-header", "a: |2\n   x\n", 1),
    ("tab-after-the-marker", "---\t\na: 1\n", 1),
    ("tab-before-a-marker-comment", "--- \t# c\na: 1\n", 1),
    # PyYAML takes a key of at most 1024 characters before its colon.
    ("long-plain-key", "k" * 1025 + ": 1\n", 1),
    ("long-quoted-key", "a: 1\n'" + "k" * 1023 + "': 1\n", 2),
    ("long-flow-key", "a: {" + "k" * 1025 + ": 1}\n", 1),
    # PyYAML raises OverflowError and RecursionError here; the reader refuses instead.
    ("number-too-large", "a: 1" + ":00" * 200 + ".0\n", 1),
    ("flow-nested-too-deep", "a: " + "[" * 5000 + "]" * 5000 + "\n", 1),
    ("block-nested-too-deep", "- " * 5000 + "a\n", 1),
]


@pytest.mark.parametrize("name,text,line", REFUSED, ids=[s[0] for s in REFUSED])
def test_a_shape_outside_the_subset_is_refused_with_its_line(name, text, line):
    with pytest.raises(yaml_fallback.UnreadableYaml) as caught:
        yaml_fallback.safe_load(text)
    assert caught.value.line == line, str(caught.value)
    assert str(caught.value).startswith(f"line {line}: ")


# Inputs PyYAML parses that sit near the edge of the subset. The reader may refuse any of
# them. It may never return a different value.
NEAR_THE_EDGE = [
    "a: b\n  - c\n", "a: -b\n", "a: ?b\n", "a: :b\n", "a: b ?c\n", "a: {b:1}\n", "a: {\"b\":1}\n",
    "a: [a b, c d]\n", "a: {b :1}\n", "a: [-1, -b]\n", "a: x,y\n", "a: x[0]\n", "a[0]: 1\n",
    "a b: c d\n", "a : 1\n", "a: 1 # c # d\n", "a: '#x' # y\n", "a:    spaced    \n",
    "a: \"x\"#c\n", "- a: 1\n\n  b: 2\n", "a:\n- b\n-   c: 1\n    d: 2\n", "a:\n  - |\n    x\n  - y\n",
    "a: >\n\n  b\n", "a: |+\n  b\n\n\nc: 1\n", "a: |\n  b", "a: |\nc: 1\n",
    "a: >\n  b\n # c\nd: 1\n", "a: 12abc\n", "a: 1.2.3\n", "a: +.5\n", "a: 0\n", "a: -0b10\n",
    "a: 190:20:30.15\n", "a: 2001-12-14t21:59:43.10-05:00\n", "a: 2001-12-14 21:59:43.10\n",
    "a: {b: c, d: [e]}\n", "? :\n", "a: b\n\n# c\nd: e\n", "a:\n\n  b: 1\n", "a:\n# c\n- b\n",
    "a:\n  b:\nc: 1\n", "a: \u00a0b\n", "a\u00a0: 1\n", "a: it's [x] {y}\n", "key: C:/x/y\n",
    "key: \"C:\\\\x\"\n", "a: |-\n  # not a comment\n  b\n", "a: ...\n", "a: ---\n", "a: [-b]\n",
]


@pytest.mark.parametrize("text", NEAR_THE_EDGE, ids=[repr(t) for t in NEAR_THE_EDGE])
def test_the_reader_never_returns_a_value_pyyaml_does_not(text):
    yaml = pytest.importorskip("yaml")
    try:
        got = yaml_fallback.safe_load(text)
    except yaml_fallback.UnreadableYaml:
        return
    assert repr(got) == repr(yaml.safe_load(text))


@pytest.mark.parametrize("text", ["k" * 1024 + ": 1\n", "a: {" + "k" * 1024 + ": 1}\n"], ids=["block", "flow"])
def test_a_key_at_the_length_limit_still_reads(text):
    yaml = pytest.importorskip("yaml")
    assert yaml_fallback.safe_load(text) == yaml.safe_load(text)


def _rendered_template(tmp_path) -> str:
    """config.yaml as init writes it, from the real producer."""
    (tmp_path / "planwise").mkdir()
    cfg = config_gen.InitConfig(project_name="sample", project_root=tmp_path, plugin_root=PLUGIN_ROOT)
    config_gen.generate_config(cfg)
    return (tmp_path / "planwise" / "config.yaml").read_text(encoding="utf-8")


@pytest.mark.parametrize("eol", ["\n", "\r\n"], ids=["lf", "crlf"])
@pytest.mark.parametrize("source", ["template", "rendered", "project"])
def test_a_whole_config_reads_as_pyyaml_reads_it(tmp_path, source, eol):
    yaml = pytest.importorskip("yaml")
    if source == "rendered":
        text = _rendered_template(tmp_path)
    else:
        path = PLUGIN_ROOT / "config.yaml.template" if source == "template" else PROJECT_FIXTURE
        text = path.read_text(encoding="utf-8")
    text = text.replace("\r\n", "\n").replace("\n", eol)
    expected = yaml.safe_load(text)
    assert set(expected) >= {"project", "context", "statuses", "categorization", "build_commands", "repos", "plan_checks"} - ({"repos", "plan_checks"} if source == "project" else set())
    assert yaml_fallback.safe_load(text) == expected


def test_load_config_without_pyyaml_names_pyyaml_for_a_shape_it_cannot_read(tmp_path, monkeypatch):
    monkeypatch.setattr(config_loader, "HAS_YAML", False)
    path = tmp_path / "planwise" / "config.yaml"
    base._write(path, "project:\n  name: x\nextra: &anchor 1\n")
    with pytest.raises(ValueError) as caught:
        config_loader.load_config(Path(bm.__file__), config_path=path)
    message = str(caught.value)
    assert str(path.resolve()) in message and "line 3" in message
    assert "PyYAML" in message and pyyaml_remedy.pyyaml_install_command(tmp_path) in message


def test_a_script_without_pyyaml_exits_1_on_a_shape_it_cannot_read(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(config_loader, "HAS_YAML", False)
    path = tmp_path / "planwise" / "config.yaml"
    base._write(path, "project:\n  name: x\nextra: *gone\n")
    monkeypatch.setattr(sys, "argv", ["script.py", "--config", str(path)])
    with pytest.raises(SystemExit) as caught:
        config_loader.load_config(Path(bm.__file__))
    assert caught.value.code == 1
    err = capsys.readouterr().err
    assert err.startswith("Error: ") and "line 3" in err
    assert pyyaml_remedy.pyyaml_install_command(tmp_path) in err


def test_a_write_back_search_that_finds_an_unreadable_config_says_so(tmp_path, monkeypatch):
    # The search reads a missing config as "no root". A config it found and cannot read is not that.
    monkeypatch.setattr(config_loader, "HAS_YAML", False)
    base._write(tmp_path / "planwise" / "config.yaml", "project:\n  name: x\nextra: &anchor 1\n")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["estimate_reconcile.py"])
    with pytest.raises(estimate_reconcile.PlanReadError) as caught:
        estimate_reconcile._searched_root()
    assert "line 3" in str(caught.value) and "PyYAML" in str(caught.value)


def test_the_name_caps_note_names_pyyaml_for_a_config_the_reader_refuses(tmp_path, monkeypatch):
    monkeypatch.setattr(config_loader, "HAS_YAML", False)
    path = tmp_path / "planwise" / "config.yaml"
    base._write(path, "project:\n  name: x\nextra: &anchor 1\n")
    caps, note = scaffold_plan.load_name_caps(str(path))
    assert caps == scaffold_plan.DEFAULT_NAME_CAPS
    assert pyyaml_remedy.pyyaml_install_command(tmp_path) in note


def test_read_config_mapping_reads_the_file_without_pyyaml(tmp_path, monkeypatch):
    monkeypatch.setattr(config_loader, "HAS_YAML", False)
    path = tmp_path / "config.yaml"
    base._write(path, 'plugin_version: "1.2.3"\nproject:\n  name: x\n')
    assert config_loader.read_config_mapping(path) == {"plugin_version": "1.2.3", "project": {"name": "x"}}
    for refused in ("a: &x 1\n", "- a\n- b\n", ""):
        base._write(path, refused)
        assert config_loader.read_config_mapping(path) == {}, refused
    assert config_loader.read_config_mapping(tmp_path / "absent.yaml") == {}
