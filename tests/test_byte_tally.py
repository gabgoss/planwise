"""Tests for scripts/byte_tally.py: exit contract 0 / 1 / 2."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = (
    Path(__file__).resolve().parent.parent
    / "plugins"
    / "planwise"
    / "scripts"
    / "byte_tally.py"
)


def run(*args):
    return subprocess.run(
        [sys.executable, "-B", str(SCRIPT), *map(str, args)],
        capture_output=True,
        text=True,
        check=False,
    )


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def test_lf_file_exits_zero(tmp_path):
    f = write(tmp_path / "a.md", b"a\nb\n")
    result = run(f)
    assert result.returncode == 0
    assert result.stdout.startswith("lf ")
    assert result.stdout.strip().splitlines()[-1] == "files=1 mixed=0"


def test_crlf_file_exits_zero(tmp_path):
    f = write(tmp_path / "a.md", b"a\r\nb\r\n")
    result = run(f)
    assert result.returncode == 0
    assert result.stdout.startswith("crlf ")
    assert result.stdout.strip().splitlines()[-1] == "files=1 mixed=0"


def test_mixed_file_exits_one(tmp_path):
    f = write(tmp_path / "a.md", b"a\r\nb\n")
    result = run(f)
    assert result.returncode == 1
    assert result.stdout.startswith("mixed ")
    assert result.stdout.strip().splitlines()[-1] == "files=1 mixed=1"


def test_crlf_to_lf_snapshot_counts_changed(tmp_path):
    write(tmp_path / "before" / "a.md", b"a\r\nb\r\n")
    write(tmp_path / "after" / "a.md", b"a\nb\n")
    result = run("--before", tmp_path / "before", "--after", tmp_path / "after")
    assert result.returncode == 1
    assert result.stdout.strip().splitlines()[-1] == "files=1 mixed=0 changed=1"


def test_unchanged_snapshot_exits_zero(tmp_path):
    write(tmp_path / "before" / "a.md", b"a\r\nb\r\n")
    write(tmp_path / "after" / "a.md", b"a\r\nb\r\nc\r\n")
    result = run("--before", tmp_path / "before", "--after", tmp_path / "after")
    assert result.returncode == 0
    assert result.stdout.strip().splitlines()[-1] == "files=1 mixed=0 changed=0"


def test_usage_exits_two(tmp_path):
    for args in ((), ("--before", tmp_path), ("--unknown",)):
        result = run(*args)
        assert (result.returncode, result.stdout) == (2, "")
        assert result.stderr.startswith("usage: byte_tally.py ")
    assert run(tmp_path / "absent.md").returncode == 2


# ---- a file name that the encoding of stdout lacks

def run_bytes(encoding, cwd, *args):
    env = {**os.environ, "PYTHONIOENCODING": encoding}
    done = subprocess.run([sys.executable, "-B", str(SCRIPT), *args], cwd=cwd, env=env, capture_output=True, check=False)
    return done.returncode, done.stdout.replace(os.linesep.encode(), b"\n"), done.stderr


# The last three rows printed before the escape existed, so their bytes must not change.
@pytest.mark.parametrize(("encoding", "name", "printed"), [
    ("cp1252", "\u0436.md", b"\\u0436.md"),
    ("cp1252:surrogateescape", "\u0436.md", b"\\u0436.md"),
    ("ascii", "caf\u00e9.md", b"caf\\xe9.md"),
    ("cp1252", "caf\u00e9.md", b"caf\xe9.md"),
    ("cp1252:surrogateescape", "\udc81.md", b"\x81.md"),
    ("utf-8", "\u0436.md", b"\xd0\xb6.md"),
])
def test_both_row_modes_print_a_name_in_the_encoding_of_stdout(tmp_path, encoding, name, printed):
    for folder in ("before", "after"):
        write(tmp_path / folder / name, b"a\n")
    counts = b"lf crlf=0 lf=1 cr=0 " + printed
    assert run_bytes(encoding, tmp_path / "after", name) == (0, counts + b"\nfiles=1 mixed=0\n", b"")
    snapshots = run_bytes(encoding, tmp_path, "--before", "before", "--after", "after")
    assert snapshots == (0, b"same lf->lf " + counts + b"\nfiles=1 mixed=0 changed=0\n", b"")


def test_a_mixed_file_with_such_a_name_still_exits_one(tmp_path):
    write(tmp_path / "\u0436.md", b"a\r\nb\n")
    code, out, err = run_bytes("cp1252", tmp_path, "\u0436.md")
    assert (code, out.splitlines()[-1], err) == (1, b"files=1 mixed=1", b"")


# ---- --class-only

def test_class_only_prints_one_line_per_path_with_its_class(tmp_path):
    files = [write(tmp_path / "a b.md", b"a\r\nb\r\n"), write(tmp_path / "c.md", b"a\nb"), write(tmp_path / "empty.md", b""),
             write(tmp_path / "one.bin", b"\x00\xff")]
    result = run("--class-only", *files)
    assert result.returncode == 0
    assert result.stdout.splitlines() == [f"{files[0]} crlf", f"{files[1]} lf", f"{files[2]} none", f"{files[3]} none"]


def test_class_only_output_is_equal_after_ten_added_lines(tmp_path):
    f = write(tmp_path / "a.md", b"a\r\nb\r\n")
    before, counts = run("--class-only", f), run(f)
    write(f, b"a\r\nb\r\n" + b"more\r\n" * 10)
    after = run("--class-only", f)
    assert after.stdout == before.stdout
    assert run(f).stdout != counts.stdout
    write(f, b"a\nb\n")
    assert run("--class-only", f).stdout != before.stdout


def test_class_only_mixed_file_still_exits_one(tmp_path):
    good, bad = write(tmp_path / "a.md", b"a\n"), write(tmp_path / "b.md", b"a\r\nb\n")
    result = run("--class-only", good, bad)
    assert result.returncode == 1
    assert result.stdout.splitlines() == [f"{good} lf", f"{bad} mixed"]


def test_class_only_prints_a_name_that_the_console_encoding_lacks(tmp_path):
    f = write(tmp_path / "\u0436.md", b"a\n")
    done = subprocess.run([sys.executable, "-B", str(SCRIPT), "--class-only", str(f)], capture_output=True, check=False)
    assert (done.returncode, done.stdout.decode("utf-8")) == (0, f"{f} lf\n")


def test_class_only_usage_and_unreadable_paths_exit_two(tmp_path):
    f = write(tmp_path / "a.md", b"a\n")
    assert run("--class-only").returncode == 2
    assert run("--class-only", tmp_path / "absent.md").returncode == 2
    assert run("--class-only", tmp_path).returncode == 2
    for args in (("--class-only", "--before", tmp_path, "--after", tmp_path), ("--before", tmp_path, "--after", tmp_path, "--class-only")):
        result = run(*args)
        assert result.returncode == 2
        assert "--class-only reads paths and compares no snapshots" in result.stderr
    assert run("--class-only", "--class-only", f).returncode == 2
