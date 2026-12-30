"""The optional project config argument of the scaffold render.

`render_all` and `plan_build.render_core` take `config=None` as their last parameter. Every production
path that renders passes the config it holds, and no template kind reads a key of it yet, so a real
config renders the same bytes as no config.
"""
import inspect
import json
import shutil
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parent / "plugins" / "planwise" / "scripts"))
sys.path.insert(0, str(TESTS))

import config_loader
import plan_build as pb
import plan_preflight
import scaffold_plan as sp
import scaffold_render
from test_scaffold_plan import make_spec

TEMPLATE = TESTS.parent / "plugins" / "planwise" / "config.yaml.template"
MISSING = object()


def copy_template(tmp_path):
    path = tmp_path / "config.yaml"
    shutil.copyfile(TEMPLATE, path)
    return path


def real_config(tmp_path):
    return config_loader.load_config(config_path=copy_template(tmp_path))


def spec_file(tmp_path):
    path = tmp_path / "spec.json"
    path.write_text(json.dumps(make_spec()), encoding="utf-8")
    return path


@pytest.fixture
def spy(monkeypatch):
    """Replace render_all with a recorder that delegates to the real render."""
    real = sp.render_all
    seen = []

    def record(*args, **kwargs):
        seen.append(kwargs.get("config", MISSING))
        return real(*args, **kwargs)

    monkeypatch.setattr(sp, "render_all", record)
    return seen


def test_none_config_renders_as_no_config():
    files, _ = sp.render_all(make_spec())
    with_none, _ = sp.render_all(make_spec(), config=None)
    assert with_none == files


def test_real_config_renders_the_same_bytes(tmp_path):
    files, _ = sp.render_all(make_spec())
    with_config, _ = sp.render_all(make_spec(), config=real_config(tmp_path))
    assert with_config == files


@pytest.mark.parametrize("func", [scaffold_render.render_all, pb.render_core])
def test_config_is_the_last_parameter_with_default_none(func):
    params = list(inspect.signature(func).parameters.values())
    assert params[-1].name == "config"
    assert params[-1].default is None


def keys(tmp_path, *extra):
    return pb.main(["keys", "--spec", str(spec_file(tmp_path)), *extra])


def test_keys_passes_the_loaded_config(tmp_path, spy):
    keys(tmp_path, "--config", str(copy_template(tmp_path)))
    assert spy and isinstance(spy[0], dict)


def test_keys_without_config_passes_none(tmp_path, spy, capsys):
    (tmp_path / ".git").touch()  # the search stops here
    keys(tmp_path)
    assert spy == [None]
    assert capsys.readouterr().out.splitlines()[0] == "config: none, shipped defaults"


@pytest.mark.parametrize("command", ["keys", "lint"])
def test_a_config_above_the_spec_sets_the_caps_and_the_root(tmp_path, spy, capsys, command):
    (tmp_path / ".git").touch()
    config = tmp_path / "planwise" / "config.yaml"
    config.parent.mkdir()
    config.write_text("project:\n  plans_dir: Plans\nplan_names:\n  folder_max: 60\n", encoding="utf-8")
    folder = tmp_path / "planwise" / "bodies"
    folder.mkdir()
    spec = make_spec()
    name = "LedgerCoreWithEveryRowOfTheOrchardBook"
    spec["sprints"][0]["name"] = name
    path = folder / "spec.json"
    path.write_text(json.dumps(spec), encoding="utf-8")
    extra = ["--bodies-dir", str(folder)] if command == "lint" else []
    pb.main([command, "--spec", str(path), *extra])
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == f"config: {config.resolve()}"
    assert not [line for line in lines if "cut to" in line]
    assert isinstance(spy[0], dict)
    pb.main([command, "--spec", str(path), *extra, "--config", str(config)])
    assert capsys.readouterr().out.splitlines() == lines[1:]


def test_a_named_config_wins_over_the_one_above_the_spec(tmp_path, spy, capsys):
    (tmp_path / ".git").touch()
    copy_template(tmp_path)
    keys(tmp_path, "--config", str(tmp_path / "absent.yaml"))
    assert spy == [None]
    assert "config: " not in capsys.readouterr().out


def test_keys_with_unreadable_config_passes_none(tmp_path, spy):
    bad = tmp_path / "bad.yaml"
    bad.write_text("plans: [unclosed\n  : : :\n", encoding="utf-8")
    (tmp_path / ".git").touch()
    code_bad = keys(tmp_path, "--config", str(bad))
    code_none = keys(tmp_path)
    assert spy == [None, None]
    assert code_bad == code_none


def test_scaffold_render_passes_the_loaded_config(tmp_path, spy):
    sp.main(["render", "--spec", str(spec_file(tmp_path)), "--out", str(tmp_path / "out"),
             "--config", str(copy_template(tmp_path))])
    assert spy and isinstance(spy[0], dict)


def test_fill_inventory_passes_its_config(tmp_path, spy):
    config = real_config(tmp_path)
    plan_preflight.fill_inventory(config)
    plan_preflight.fill_inventory()
    assert spy[0] is config
    assert spy[1] is None
    assert len(spy) == 2


def test_template_holds_an_empty_lint_command_after_default(tmp_path):
    commands = real_config(tmp_path)["build_commands"]
    assert commands["lint"] == ""
    names = list(commands)
    assert names.index("lint") == names.index("default") + 1


def test_template_holds_an_empty_test_command_after_lint(tmp_path):
    commands = real_config(tmp_path)["build_commands"]
    assert commands["test"] == ""
    names = list(commands)
    assert names.index("test") == names.index("lint") + 1


def repo_errors(config):
    errors = []
    sp._lint_repos(config, errors)
    return errors


def test_template_holds_an_empty_repos_list_behind_build_commands(tmp_path):
    config = real_config(tmp_path)
    assert config["repos"] == []
    names = list(config)
    assert names.index("repos") == names.index("build_commands") + 1
    assert repo_errors(config) == []


def test_a_config_without_repos_gives_no_error(tmp_path):
    path = copy_template(tmp_path)
    text = path.read_text(encoding="utf-8")
    assert text.count("\nrepos: []\n") == 1
    path.write_text(text.replace("\nrepos: []\n", "\n"), encoding="utf-8")
    config = config_loader.load_config(config_path=path)
    assert "repos" not in config
    assert repo_errors(config) == []


@pytest.mark.parametrize("has_yaml", [True, False], ids=["pyyaml", "fallback"])
def test_the_commented_repos_example_is_a_correct_entry(tmp_path, monkeypatch, has_yaml):
    if has_yaml:
        pytest.importorskip("yaml")
    monkeypatch.setattr(config_loader, "HAS_YAML", has_yaml)
    path = copy_template(tmp_path)
    head, tail = path.read_text(encoding="utf-8").split("\nrepos: []\n")
    example, rest = tail.split("\n\n", 1)
    lines = example.split("\n")
    assert all(line.startswith("#  ") for line in lines)
    block = "\n".join(line[1:] for line in lines)
    path.write_text(f"{head}\nrepos:\n{block}\n\n{rest}", encoding="utf-8")
    config = config_loader.load_config(config_path=path)
    assert len(config["repos"]) == 1
    assert set(config["repos"][0]) == set(sp.REPO_KEYS["repos"])
    assert repo_errors(config) == []


PY_ROW_FILL = "| `.py` | `<!-- FILL: {per_type_lint_cmd} --> {run:py_path}` |"


def py_row(config):
    files, _ = sp.render_all(make_spec(), config=config)
    text = next(t for k, t in files.items() if k.endswith("-ParseRows.md"))
    return [ln for ln in text.split("\n") if ln.startswith("| `.py` |")]


def test_lint_reader_none_config_renders_the_fill_marker():
    assert py_row(None) == [PY_ROW_FILL]


def test_lint_reader_absent_key_renders_the_fill_marker(tmp_path):
    config = real_config(tmp_path)
    del config["build_commands"]["lint"]
    assert py_row(config) == [PY_ROW_FILL]


@pytest.mark.parametrize("value", ["", "   "])
def test_lint_reader_blank_value_renders_the_fill_marker(tmp_path, value):
    config = real_config(tmp_path)
    config["build_commands"]["lint"] = value
    assert py_row(config) == [PY_ROW_FILL]


@pytest.mark.parametrize("value", ["python -m ruff check ${RUFF_ARGS}", "xargs -I{} python -m ruff check {}"])
def test_lint_reader_braced_value_renders_the_fill_marker(tmp_path, value):
    config = real_config(tmp_path)
    config["build_commands"]["lint"] = value
    assert py_row(config) == [PY_ROW_FILL]


LAYER_LINT_ITEM = "If a later task also edits a file this dispatch edited"
LAYER_LINT_FILL = "run `<!-- FILL: {layer_lint_cmd} -->` on that file"


def layer_lint_lines(config):
    files, _ = sp.render_all(make_spec(), config=config)
    return [ln for k, t in files.items() if k.endswith("-Orchestration.md")
            for ln in t.split("\n") if LAYER_LINT_ITEM in ln]


def test_layer_lint_none_config_renders_the_fill_marker():
    lines = layer_lint_lines(None)
    assert lines and all(LAYER_LINT_FILL in ln for ln in lines)


def test_layer_lint_absent_key_renders_the_fill_marker(tmp_path):
    config = real_config(tmp_path)
    del config["build_commands"]["lint"]
    lines = layer_lint_lines(config)
    assert lines and all(LAYER_LINT_FILL in ln for ln in lines)


@pytest.mark.parametrize("value", ["", "   "])
def test_layer_lint_blank_value_renders_the_fill_marker(tmp_path, value):
    config = real_config(tmp_path)
    config["build_commands"]["lint"] = value
    lines = layer_lint_lines(config)
    assert lines and all(LAYER_LINT_FILL in ln for ln in lines)


def test_layer_lint_set_value_renders_the_command(tmp_path):
    config = real_config(tmp_path)
    config["build_commands"]["lint"] = "python -m ruff check"
    lines = layer_lint_lines(config)
    assert lines and all("run `python -m ruff check` on that file" in ln for ln in lines)
