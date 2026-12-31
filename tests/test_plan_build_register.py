"""Tests for the `register` command of scripts/plan_build.py.

Each tree is a real project under tmp_path: a config file, a design source, and the plans
folder the config resolves. The later-build case uses the real sample spec and bodies of
`test_plan_build`.
"""

import argparse
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
SCRIPTS = Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import plan_build as pb
import scaffold_plan as sp
from config_loader import load_config
from parse_plans import parse_index_table
from test_plan_build import _write_spec, bodies_set, make_spec

PLAN, ABBREV, CHAIN, DATE = "OrchardLedger", "QZX", "chain-7f3a", "2030-01-15"
SOURCE = b"# Orchard ledger design\r\n\r\nKeep the ledger flat.\nOne writer.\n"  # mixed line endings stay as they are
STUB_NAME = f"{ABBREV}-Master-Plan.md"
COPY_NAME = f"{ABBREV}-Design-Document.md"


def first_line(chain=CHAIN):
    """The fixed first line of a plan-mode file, read from its one definition."""
    from plan_register import PLAN_MODE_FIRST_LINE

    return PLAN_MODE_FIRST_LINE.format(chain=chain)


def run_script(script, *args, cwd=None):
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    return subprocess.run([sys.executable, "-B", str(SCRIPTS / script), *args], capture_output=True,
                          encoding="utf-8", env=env, check=False, timeout=120, cwd=cwd)


class Tree:
    """One project under tmp_path: a config, a design source and the plans folder the config names."""

    def __init__(self, tmp_path, capsys, source=SOURCE, config_extra=""):
        self.capsys = capsys
        self.base = tmp_path
        self.root = tmp_path / "project"
        self.root.mkdir()
        self.config = self.root / "config.yaml"
        self.config.write_text("plans: plans\n" + config_extra, encoding="utf-8")
        self.design = tmp_path / "design.md"
        if source is not None:
            self.design.write_bytes(source)
        self.plans = Path(load_config(config_path=self.config)["_plans_dir"])
        self.folder = self.plans / PLAN
        self.bodies = self.plans / "Plan-Build" / PLAN
        self.manifest = self.bodies / f"{ABBREV}-build-manifest.json"

    def argv(self, *extra, design=None, plan=PLAN, abbrev=ABBREV):
        return ["register", "--plan-name", plan, "--abbrev", abbrev, "--design", str(design or self.design),
                "--chain", CHAIN, "--config", str(self.config), "--date", DATE, *extra]

    def run(self, *extra, design=None, plan=PLAN, abbrev=ABBREV):
        code = pb.main(self.argv(*extra, design=design, plan=plan, abbrev=abbrev))
        return code, self.capsys.readouterr().out

    def listing(self):
        return sorted(p.relative_to(self.base).as_posix() for p in self.base.rglob("*"))


def refused_once(out):
    return [line for line in out.splitlines() if line.startswith("REFUSED:")]


# ---- a clean register


def test_clean_register_writes_two_folders_and_two_files(tmp_path, capsys):
    tree = Tree(tmp_path, capsys)
    code, out = tree.run("--skip-index")
    assert code == 0, out
    assert tree.folder.is_dir() and tree.bodies.is_dir()
    assert sorted(p.name for p in tree.folder.iterdir()) == [COPY_NAME, STUB_NAME]
    assert "gate=index status=skipped" in out
    assert out.rstrip().endswith("exit=0")


def test_design_document_has_the_source_line_then_the_source_bytes(tmp_path, capsys, monkeypatch):
    home = tmp_path.resolve()
    monkeypatch.setattr(Path, "home", lambda: home)  # the design source then sits under the home folder
    tree = Tree(tmp_path, capsys)
    assert tree.run("--skip-index")[0] == 0
    data = (tree.folder / COPY_NAME).read_bytes()
    line1, rest = data.split(b"\r\n", 1)  # SOURCE's first line ends in CRLF, so the header does too
    assert line1 == f"> Source: ~/design.md, copied {DATE}".encode()
    assert str(home).encode() not in line1 and home.as_posix().encode() not in line1
    blank, body = rest.split(b"\r\n", 1)
    assert blank == b""
    assert body == SOURCE


def test_stub_carries_planning_and_the_manifest_lists_only_the_stub(tmp_path, capsys):
    tree = Tree(tmp_path, capsys)
    assert tree.run("--skip-index")[0] == 0
    stub = tree.folder / STUB_NAME
    text = stub.read_text(encoding="utf-8")
    assert "**Status:** PLANNING" in text
    assert f"]({COPY_NAME})" in text
    files = json.loads(tree.manifest.read_text(encoding="utf-8"))["files"]
    assert files == {STUB_NAME: hashlib.sha256(stub.read_bytes()).hexdigest()}


def test_stub_path_is_the_path_build_renders_for_the_master_plan():
    rendered = sp.render_all(make_spec(), sp.DEFAULT_TEMPLATES)[0]
    assert [rel for rel in rendered if pb.doc_id(rel) == "MASTER"] == [STUB_NAME]
    from plan_register import stub_name

    assert stub_name(ABBREV) == STUB_NAME


# ---- the index gate and the plans readers


def index_rows(tree):
    proc = run_script("generate_plans_index.py", "--config", str(tree.config), "--dry-run", "--json", cwd=tree.root)
    assert proc.returncode == 0, proc.stderr
    index = Path(json.loads(proc.stdout)["index"])
    return parse_index_table(index.read_text(encoding="utf-8")).rows


def test_register_with_the_index_gate_writes_the_plan_row(tmp_path, capsys):
    tree = Tree(tmp_path, capsys)
    code, out = tree.run()
    assert code == 0, out
    assert "gate=index status=ok" in out
    rows = index_rows(tree)
    assert any(row.abbrev == ABBREV and row.path == f"{PLAN}/" for row in rows), rows


@pytest.mark.parametrize("script, extra", [("generate_plans_index.py", ["--dry-run", "--json"]),
                                           ("list_plans.py", []),
                                           ("reconcile_plans.py", [])])
def test_plans_readers_accept_a_registered_tree(tmp_path, capsys, script, extra):
    tree = Tree(tmp_path, capsys)
    code, out = tree.run()
    assert code == 0, out
    proc = run_script(script, "--config", str(tree.config), *extra, cwd=tree.root)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "FALLBACK" not in proc.stdout, proc.stdout


# ---- refusals: exit 2, one REFUSED line, nothing written


def _refusal(tree, *extra, design=None, plan=PLAN, abbrev=ABBREV):
    before = tree.listing()
    code, out = tree.run("--skip-index", *extra, design=design, plan=plan, abbrev=abbrev)
    assert code == 2, out
    assert len(refused_once(out)) == 1, out
    assert tree.listing() == before
    return refused_once(out)[0]


def test_refuses_a_plan_folder_that_holds_a_file(tmp_path, capsys):
    tree = Tree(tmp_path, capsys)
    tree.folder.mkdir(parents=True)
    (tree.folder / "notes.md").write_text("kept\n", encoding="utf-8")
    line = _refusal(tree)
    assert str(tree.folder) in line
    assert [p.name for p in tree.folder.iterdir()] == ["notes.md"]


def test_refuses_an_existing_manifest(tmp_path, capsys):
    tree = Tree(tmp_path, capsys)
    tree.bodies.mkdir(parents=True)
    tree.manifest.write_text('{"files": {}, "stale": {}}\n', encoding="utf-8")
    assert tree.manifest.name in _refusal(tree)


def test_refuses_a_missing_design_source(tmp_path, capsys):
    tree = Tree(tmp_path, capsys, source=None)
    assert "design.md" in _refusal(tree)


def test_refuses_an_empty_design_source(tmp_path, capsys):
    tree = Tree(tmp_path, capsys, source=b"  \r\n\n")
    assert "design.md" in _refusal(tree)


@pytest.mark.parametrize("opening", ["# A design with no fixed line\n", "{other}\n"])
def test_refuses_a_plan_mode_file_without_the_fixed_line(tmp_path, capsys, opening):
    text = opening.replace("{other}", first_line("chain-other")) if "{other}" in opening else opening
    tree = Tree(tmp_path, capsys, source=(text + "\nThe design.\n").encode("utf-8"))
    assert "--plan-mode-file" in _refusal(tree, "--plan-mode-file")


def test_accepts_a_plan_mode_file_whose_first_non_blank_line_is_the_fixed_line(tmp_path, capsys):
    source = f"\n  \n{first_line()}\r\n\n# Design\n".encode()
    tree = Tree(tmp_path, capsys, source=source)
    code, out = tree.run("--skip-index", "--plan-mode-file")
    assert code == 0, out
    assert (tree.folder / COPY_NAME).read_bytes().split(b"\n", 2)[2] == source


def test_fixed_line_names_the_command_and_the_chain():
    line = first_line()
    assert "/planwise plan" in line and CHAIN in line
    assert "\n" not in line


# ---- review fixes: the names register writes from, the BOM, the header line ending, the exit-3 text


@pytest.mark.parametrize("plan", ["Orchard/Ledger", "Orchard\\Ledger", ".", "..", "../Escaped", "a/../b"])
def test_refuses_a_plan_name_that_is_not_one_folder_name(tmp_path, capsys, plan):
    tree = Tree(tmp_path, capsys)
    line = _refusal(tree, plan=plan)
    assert "--plan-name" in line and "Fix:" in line


@pytest.mark.parametrize("plan", ["Plan-Build", "Plan-Chains", "Plan-Runs", "Plan-Decisions", "plan-build"])
def test_refuses_a_plan_name_that_is_a_reserved_plans_folder(tmp_path, capsys, plan):
    tree = Tree(tmp_path, capsys)
    line = _refusal(tree, plan=plan)
    assert "reserved" in line and plan in line


def test_refuses_a_plan_name_over_the_folder_cap(tmp_path, capsys):
    tree = Tree(tmp_path, capsys, config_extra="plan_names:\n  folder_max: 10\n")
    line = _refusal(tree)
    assert "folder_max" in line and PLAN in line


@pytest.mark.parametrize("name, needle", [("a/b", "is not one folder name"), ("", "is not one folder name"),
                                          ("plan-runs", "is reserved"), ("OrchardLedger", "folder_max cap of 10")])
def test_plan_name_refusal_gives_the_line_of_register_for_the_name_alone(tmp_path, name, needle):
    from plan_register import name_refusal, plan_name_refusal

    caps = {"folder_max": 10, "path_max": 160}
    line = plan_name_refusal(name, tmp_path, caps)
    assert line.startswith("REFUSED: --plan-name ") and needle in line
    assert name_refusal(argparse.Namespace(plan_name=name, abbrev=ABBREV), tmp_path, caps, tmp_path) == line
    assert plan_name_refusal("Orchard", tmp_path, caps) is None


def test_refuses_a_path_over_the_path_cap(tmp_path, capsys):
    tree = Tree(tmp_path, capsys, config_extra="plan_names:\n  path_max: 50\n")
    line = _refusal(tree)
    assert "path_max" in line and f"{ABBREV}-build-manifest.json" in line


@pytest.mark.parametrize("abbrev", ["qzx", "Q", "1AB", "QZX/..", "ABCDEFG"])
def test_refuses_an_abbreviation_the_spec_loader_refuses(tmp_path, capsys, abbrev):
    tree = Tree(tmp_path, capsys)
    line = _refusal(tree, abbrev=abbrev)
    assert "--abbrev" in line and "2-6 of A-Z and 0-9, letter first" in line


def test_accepts_a_plan_mode_file_that_starts_with_a_bom(tmp_path, capsys):
    source = b"\xef\xbb\xbf" + first_line().encode() + b"\n\n# Design\n"
    tree = Tree(tmp_path, capsys, source=source)
    code, out = tree.run("--skip-index", "--plan-mode-file")
    assert code == 0, out


@pytest.mark.parametrize("plan_mode", [False, True])
def test_design_document_drops_a_leading_bom_of_the_source(tmp_path, capsys, plan_mode):
    text = (first_line().encode() + b"\r\n\r\n" if plan_mode else b"") + b"# Orchard design\r\n\r\nOne writer.\r\n"
    tree = Tree(tmp_path, capsys, source=b"\xef\xbb\xbf" + text)
    code, out = tree.run("--skip-index", *(["--plan-mode-file"] if plan_mode else []))
    assert code == 0, out
    data = (tree.folder / COPY_NAME).read_bytes()
    assert b"\xef\xbb\xbf" not in data
    header, blank, body = data.split(b"\r\n", 2)
    assert header.startswith(b"> Source: ") and header.endswith(f", copied {DATE}".encode())
    assert blank == b""
    assert body == text


@pytest.mark.parametrize("source, eol", [(b"# D\r\n\r\nBody.\r\n", b"\r\n"), (b"# D\nBody.\r\n", b"\n"),
                                         (b"# D, no line ending", b"\n")])
def test_header_lines_take_the_source_line_ending(tmp_path, capsys, source, eol):
    tree = Tree(tmp_path, capsys, source=source)
    assert tree.run("--skip-index")[0] == 0
    data = (tree.folder / COPY_NAME).read_bytes()
    assert data.startswith(b"> Source: ")
    assert data.endswith(eol + eol + source)
    assert data[:-len(source) - 2 * len(eol)].endswith(f", copied {DATE}".encode())
    assert data.count(b"\r\n") - source.count(b"\r\n") == (2 if eol == b"\r\n" else 0)


def test_exit_3_before_any_file_write_says_nothing_was_written(tmp_path, capsys, monkeypatch, simulated):
    tree = Tree(tmp_path, capsys)

    def refuse_mkdir(self, *a, **k):
        raise simulated.error(PermissionError("denied"))

    monkeypatch.setattr(Path, "mkdir", refuse_mkdir)
    code, out = tree.run("--skip-index")
    assert code == 3, out
    failed = [line for line in out.splitlines() if line.startswith("FAILED:")]
    assert len(failed) == 1 and "wrote no file" in failed[0], out
    assert "after its first write" not in out and "remove the partial files" not in out


def test_exit_3_after_a_file_write_says_so(tmp_path, capsys, monkeypatch, simulated):
    tree = Tree(tmp_path, capsys)

    def refuse_manifest(*a, **k):
        raise simulated.error(OSError("disk full"))

    monkeypatch.setattr(pb, "store_manifest", refuse_manifest)
    code, out = tree.run("--skip-index")
    assert code == 3, out
    failed = [line for line in out.splitlines() if line.startswith("FAILED:")]
    assert len(failed) == 1 and "after a file write" in failed[0] and "remove the partial files" in failed[0], out


# ---- the later build and the guard


def test_build_after_register_replaces_the_stub_and_keeps_the_design_document(tmp_path, capsys):
    tree = Tree(tmp_path, capsys)
    assert tree.run("--skip-index")[0] == 0
    rendered = sp.render_all(make_spec(), sp.DEFAULT_TEMPLATES)[0]
    for name, text in bodies_set(pb.doc_index(rendered, sp.DEFAULT_TEMPLATES)).items():
        (tree.bodies / name).write_bytes(text.encode("utf-8"))
    spec = _write_spec(tree.bodies)
    stub = (tree.folder / STUB_NAME).read_bytes()
    copy = (tree.folder / COPY_NAME).read_bytes()
    code = pb.main(["build", "--spec", str(spec), "--bodies-dir", str(tree.bodies), "--out", str(tree.folder),
                    "--config", str(tree.config), "--skip-index"])
    out = capsys.readouterr().out
    assert code in (0, 1), out
    assert "REFUSED" not in out and "CHANGED" not in out
    assert (tree.folder / STUB_NAME).read_bytes() != stub
    assert (tree.folder / COPY_NAME).read_bytes() == copy
    files = json.loads(tree.manifest.read_text(encoding="utf-8"))["files"]
    assert COPY_NAME not in files and STUB_NAME in files


def test_guard_refusal_text_is_unchanged_on_a_folder_with_files_and_no_manifest(tmp_path, capsys):
    tree = Tree(tmp_path, capsys)
    assert tree.run("--skip-index")[0] == 0
    absent = tmp_path / f"{ABBREV}-absent-manifest.json"
    expected = (f"REFUSED: {tree.folder} holds files and {absent.name} does not exist. "
                "Fix: pass an empty folder, or re-run with --force to overwrite.")
    assert pb.guard_refusal(tree.folder, absent, [STUB_NAME]) == [expected]


def test_register_help_names_config():
    proc = run_script("plan_build.py", "register", "--help")
    assert proc.returncode == 0, proc.stderr
    assert "--config" in proc.stdout and "--plan-mode-file" in proc.stdout
