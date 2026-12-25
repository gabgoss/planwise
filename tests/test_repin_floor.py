"""Tests for tools/repin_floor.py, the writer of the pins in tests/test_context_floor.py.

Each test points the tool at a copy of that file and at a small plugin tree in `tmp_path`, so none
rewrites the real pins. The conflicts come from `git merge-file`, not from typed markers.
"""

import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tools"))

import repin_floor

REAL_PIN_FILE = REPO / "tests" / "test_context_floor.py"
SKILL = "---\nname: x\n---\n# skill\n"
HANDLERS = {
    "plan.md": "# plan\n\n**Plan-specific references (always load):**\n- `references/one.md`\n\n---\n",
    "plan-Part-2-More.md": "more\n",
    "run.md": "# run\n" * 20,
    "backlog.md": "# backlog\n" * 30,
}


def write_tree(root, newline):
    files = {f"handlers/{name}": body for name, body in HANDLERS.items()}
    files |= {"skills/planwise/SKILL.md": SKILL, "references/one.md": "one\n" * 40}
    for name, body in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body.replace("\n", newline).encode("utf-8"))
    return root


def with_pins(text, **pins):
    for name, value in pins.items():
        text, count = re.subn(rf"(?m)^{name}_FLOOR_PIN = [^\r\n]*", f"{name}_FLOOR_PIN = {value}", text)
        assert count == 1, name
    return text


@pytest.fixture
def pin_file(tmp_path, monkeypatch):
    path = tmp_path / "test_context_floor.py"
    path.write_bytes(REAL_PIN_FILE.read_bytes())
    monkeypatch.setattr(repin_floor, "PIN_FILE", path)
    monkeypatch.setattr(repin_floor, "PLUGIN_ROOT", write_tree(tmp_path / "plugin", "\r\n"))
    return path


def text_of(path):
    return path.read_bytes().decode("utf-8")


def merge(tmp_path, base, ours, theirs, *flags):
    """The bytes git leaves in the working tree for a conflicted file."""
    paths = []
    for name, text in (("ours", ours), ("base", base), ("theirs", theirs)):
        paths.append(tmp_path / name)
        paths[-1].write_bytes(text.encode("utf-8"))
    done = subprocess.run(["git", "merge-file", "-p", *flags, *map(str, paths)], capture_output=True, check=False)
    assert done.returncode == 1, "the fixture must hold exactly one conflict"
    return done.stdout


def test_real_pin_lines_hold_a_number_and_nothing_else():
    pins = [line for line in text_of(REAL_PIN_FILE).splitlines() if "_FLOOR_PIN = " in line]
    assert [re.fullmatch(r"([A-Z]+)_FLOOR_PIN = [0-9]+", line)[1] for line in pins] == ["PLAN", "RUN", "BACKLOG"]


def test_floor_is_the_same_on_an_lf_and_a_crlf_checkout(tmp_path):
    crlf = write_tree(tmp_path / "crlf", "\r\n")
    lf = write_tree(tmp_path / "lf", "\n")
    derive = repin_floor.derive_structural_floor
    raw = [derive(root)["subcommands"]["plan"]["tokens"] for root in (crlf, lf)]
    assert raw[0] > raw[1], "the control: the raw bytes of the two checkouts differ"
    assert repin_floor.measure(lf) == repin_floor.measure(crlf)
    assert repin_floor.measure(crlf)["plan"] == raw[0]


def test_write_sets_each_pin_to_its_floor_and_keeps_every_other_byte(pin_file, capsys):
    before = text_of(pin_file)
    assert repin_floor.main([]) == 0
    floors = repin_floor.measure(repin_floor.PLUGIN_ROOT)
    expected = with_pins(before, PLAN=floors["plan"], RUN=floors["run"], BACKLOG=floors["backlog"])
    assert text_of(pin_file) == expected != before
    assert "written" in capsys.readouterr().out
    assert repin_floor.main([]) == 0
    assert "unchanged" in capsys.readouterr().out


def test_write_drops_the_history_comment_of_an_older_branch(pin_file):
    pin_file.write_bytes(with_pins(text_of(pin_file), RUN="5  # re-pinned from 4; before that: 3").encode("utf-8"))
    assert repin_floor.main([]) == 0
    assert f"\nRUN_FLOOR_PIN = {repin_floor.measure(repin_floor.PLUGIN_ROOT)['run']}" in text_of(pin_file)
    assert "before that" not in text_of(pin_file)


@pytest.mark.parametrize(("pin_offset", "code"), [(0, 0), (7, 0), (-1, 1)])
def test_check_prints_floor_pin_and_slack_and_writes_nothing(pin_file, capsys, pin_offset, code):
    floors = repin_floor.measure(repin_floor.PLUGIN_ROOT)
    text = with_pins(text_of(pin_file), PLAN=floors["plan"] + pin_offset, RUN=floors["run"], BACKLOG=floors["backlog"])
    pin_file.write_bytes(text.encode("utf-8"))
    assert repin_floor.main(["--check"]) == code
    rows = capsys.readouterr().out.splitlines()
    assert rows[0] == f"plan {floors['plan']} {floors['plan'] + pin_offset} {pin_offset}"
    assert [row.split()[0] for row in rows] == ["plan", "run", "backlog"]
    assert text_of(pin_file) == text


@pytest.mark.parametrize("flags", [(), ("--diff3",)])
def test_a_conflict_on_pins_is_settled_by_the_measured_number(pin_file, tmp_path, flags):
    base = text_of(pin_file)
    ours, theirs = with_pins(base, PLAN=11, RUN=12), with_pins(base, PLAN="21  # an older branch", RUN=22)
    pin_file.write_bytes(merge(tmp_path, base, ours, theirs, *flags))
    conflicted = text_of(pin_file)
    assert "<<<<<<<" in conflicted
    assert repin_floor.main(["--check"]) == 2, "a conflicted file has no pin to compare"
    assert text_of(pin_file) == conflicted
    assert repin_floor.main([]) == 0
    floors = repin_floor.measure(repin_floor.PLUGIN_ROOT)
    assert text_of(pin_file) == with_pins(base, PLAN=floors["plan"], RUN=floors["run"], BACKLOG=floors["backlog"])


def test_a_conflict_that_holds_more_than_pins_is_refused(pin_file, tmp_path, capsys):
    base = text_of(pin_file)
    ours = with_pins(base, BACKLOG=11)
    theirs = with_pins(base, BACKLOG="21\r\nEXTRA = 1")
    conflicted = merge(tmp_path, base, ours, theirs)
    pin_file.write_bytes(conflicted)
    assert repin_floor.main([]) == 2
    assert "not only pin lines" in capsys.readouterr().err
    assert pin_file.read_bytes() == conflicted


def test_a_conflict_in_a_measured_file_is_refused(pin_file, tmp_path, capsys):
    before = pin_file.read_bytes()
    run = repin_floor.PLUGIN_ROOT / "handlers" / "run.md"
    run.write_bytes(merge(tmp_path, "a\n", "b\n", "c\n"))
    assert repin_floor.main([]) == 2
    assert "handlers/run.md holds a conflict marker" in capsys.readouterr().err
    assert pin_file.read_bytes() == before


@pytest.mark.parametrize("marker", ["<<<<<<< HEAD", "||||||| base", "=======", ">>>>>>> b"])
@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_one_marker_left_by_a_half_resolved_merge_is_refused(pin_file, marker, newline):
    leftover = f"{marker}{newline}".encode()
    before = pin_file.read_bytes()
    pin_file.write_bytes(before + leftover)
    assert repin_floor.main([]) == 2
    assert pin_file.read_bytes() == before + leftover
    pin_file.write_bytes(before)
    run = repin_floor.PLUGIN_ROOT / "handlers" / "run.md"
    run.write_bytes(run.read_bytes() + leftover)
    assert repin_floor.main([]) == 2
    assert pin_file.read_bytes() == before


@pytest.mark.parametrize("line", [
    "RUN_FLOOR_PIN = 88_671", "RUN_FLOOR_PIN=5", "",
    # Both sides of a merge kept: Python takes the last one, so a good line beside it proves nothing.
    "RUN_FLOOR_PIN = 88671\nRUN_FLOOR_PIN = 99_999", "RUN_FLOOR_PIN = 88671\nRUN_FLOOR_PIN: int = 9",
    "RUN_FLOOR_PIN = 88671\nRUN_FLOOR_PIN += 9", "RUN_FLOOR_PIN = 88671\nRUN_FLOOR_PIN = 99999",
])
@pytest.mark.parametrize("argv", [[], ["--check"]])
def test_a_pin_line_it_cannot_parse_is_refused(pin_file, capsys, line, argv):
    text = re.sub(r"(?m)^RUN_FLOOR_PIN = [0-9]+", line, text_of(pin_file))
    pin_file.write_bytes(text.encode("utf-8"))
    assert repin_floor.main(argv) == 2
    assert "['backlog', 'plan', 'run']" in capsys.readouterr().err
    assert text_of(pin_file) == text


def test_a_byte_order_mark_is_accepted_and_kept(pin_file):
    pin_file.write_bytes(b"\xef\xbb\xbf" + pin_file.read_bytes())
    assert repin_floor.main([]) == 0
    assert pin_file.read_bytes().startswith(b'\xef\xbb\xbf"""')
    assert repin_floor.main(["--check"]) == 0


def test_a_pin_file_that_is_not_python_is_refused(pin_file, capsys):
    broken = text_of(pin_file) + "def (:\n"
    pin_file.write_bytes(broken.encode("utf-8"))
    assert repin_floor.main([]) == 2
    assert "is not valid Python" in capsys.readouterr().err
    assert text_of(pin_file) == broken


@pytest.mark.parametrize("broken", ["", "PLAN_FLOOR_PIN = 1\nPLAN_FLOOR_PIN = 2\n", "GONE_FLOOR_PIN = 1\n"])
def test_a_pin_file_it_cannot_read_is_refused(pin_file, broken):
    pin_file.write_bytes(broken.encode("utf-8"))
    assert repin_floor.main([]) == 2
    assert text_of(pin_file) == broken


def test_an_absent_always_load_reference_is_refused(pin_file, capsys):
    before = pin_file.read_bytes()
    (repin_floor.PLUGIN_ROOT / "references" / "one.md").unlink()
    assert repin_floor.main([]) == 2
    assert "the plan flow always loads references/one.md" in capsys.readouterr().err
    assert pin_file.read_bytes() == before


def test_a_handler_that_is_not_utf8_is_refused(pin_file, capsys):
    before = pin_file.read_bytes()
    plan = repin_floor.PLUGIN_ROOT / "handlers" / "plan.md"
    plan.write_bytes(plan.read_bytes() + b"\xff\r\n")
    assert repin_floor.main([]) == 2
    assert "handlers/plan.md is not valid UTF-8" in capsys.readouterr().err
    assert pin_file.read_bytes() == before


def test_a_tree_with_no_skill_body_is_refused(pin_file):
    (repin_floor.PLUGIN_ROOT / "skills" / "planwise" / "SKILL.md").unlink()
    assert repin_floor.main([]) == 2
