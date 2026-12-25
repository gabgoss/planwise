"""Tests for scripts/snapshot_hashes.py (take, merge and compare modes).

Every fixture tree is built under pytest's tmp_path, never inside the shipped
subtree. Each predicate has a positive control (exit 0) and mutation controls
(exit 1 for a moved, removed, added or line-ending-only change; exit 2 for a
merge conflict, a malformed snapshot or a usage error).
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import snapshot_hashes


def _tree(root: Path) -> Path:
    tree = root / "tree"
    (tree / "sub").mkdir(parents=True)
    (tree / "a.md").write_bytes(b"alpha\nbeta\n")
    (tree / "sub" / "b.md").write_bytes(b"gamma\n")
    return tree


def _take(tmp_path: Path, label: str, *paths: Path) -> Path:
    out = tmp_path / f"{label}.json"
    code = snapshot_hashes.main(["take", "--label", label, "--out", str(out), *map(str, paths)])
    assert code == 0
    return out


def _compare(*snaps: Path) -> int:
    return snapshot_hashes.main(["compare", *map(str, snaps)])


def test_take_writes_label_timestamp_and_raw_byte_hashes(tmp_path):
    tree = _tree(tmp_path)
    missing = tmp_path / "nope.md"
    snap = json.loads(_take(tmp_path, "before", tree, missing).read_text(encoding="utf-8"))
    assert snap["label"] == "before"
    assert snap["taken_utc"].endswith("+00:00")
    paths = [f["path"] for f in snap["files"]]
    assert paths[:2] == sorted(paths[:2])
    assert paths[0].endswith("tree/a.md") and paths[1].endswith("tree/sub/b.md")
    a = snap["files"][0]
    assert a["present"] is True and a["bytes"] == 11
    assert a["sha256"] == hashlib.sha256(b"alpha\nbeta\n").hexdigest()
    assert snap["files"][2] == {"path": paths[2], "present": False, "sha256": None, "bytes": None}


def test_positive_control_unchanged_tree_compares_zero(tmp_path, capsys):
    tree = _tree(tmp_path)
    s1 = _take(tmp_path, "dispatch", tree)
    s2 = _take(tmp_path, "runner-start", tree)
    s3 = _take(tmp_path, "return", tree)
    assert _compare(s1, s2, s3) == 0
    assert "ok: 2 files agree across 3 snapshots" in capsys.readouterr().out


def test_one_byte_changed_exits_one_naming_file_and_label(tmp_path, capsys):
    tree = _tree(tmp_path)
    s1 = _take(tmp_path, "dispatch", tree)
    s2 = _take(tmp_path, "runner-start", tree)
    (tree / "a.md").write_bytes(b"alphA\nbeta\n")
    s3 = _take(tmp_path, "runner-end", tree)
    s4 = _take(tmp_path, "return", tree)
    capsys.readouterr()
    assert _compare(s1, s2, s3, s4) == 1
    out = capsys.readouterr().out
    assert "moved: " in out and "tree/a.md changed at label 'runner-end'" in out
    assert "sub/b.md" not in out


def test_deleted_file_exits_one_as_removed(tmp_path, capsys):
    tree = _tree(tmp_path)
    s1 = _take(tmp_path, "before", tree)
    (tree / "sub" / "b.md").unlink()
    s2 = _take(tmp_path, "after", tree)
    capsys.readouterr()
    assert _compare(s1, s2) == 1
    out = capsys.readouterr().out
    assert "removed: " in out and "sub/b.md changed at label 'after'" in out


def test_named_missing_file_that_appears_exits_one_as_added(tmp_path, capsys):
    target = tmp_path / "late.md"
    s1 = _take(tmp_path, "before", target)
    target.write_bytes(b"x\n")
    s2 = _take(tmp_path, "after", target)
    capsys.readouterr()
    assert _compare(s1, s2) == 1
    assert "added: " in capsys.readouterr().out


def test_crlf_only_rewrite_exits_one(tmp_path, capsys):
    tree = _tree(tmp_path)
    s1 = _take(tmp_path, "before", tree)
    (tree / "a.md").write_bytes(b"alpha\r\nbeta\r\n")
    s2 = _take(tmp_path, "after", tree)
    capsys.readouterr()
    assert _compare(s1, s2) == 1
    assert "moved: " in capsys.readouterr().out


def test_malformed_json_exits_two(tmp_path):
    tree = _tree(tmp_path)
    good = _take(tmp_path, "before", tree)
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    assert _compare(good, bad) == 2


def test_schema_defect_exits_two(tmp_path):
    tree = _tree(tmp_path)
    good = _take(tmp_path, "before", tree)
    data = json.loads(good.read_text(encoding="utf-8"))
    data["files"][0]["present"] = "yes"
    bad = tmp_path / "schema.json"
    bad.write_text(json.dumps(data), encoding="utf-8")
    assert _compare(good, bad) == 2


def test_unreadable_file_exits_two_and_writes_no_snapshot(tmp_path, monkeypatch, capsys, simulated):
    tree = _tree(tmp_path)
    real_open = Path.open

    def locked_open(self, mode="r", *args, **kwargs):
        if self.name == "a.md" and "r" in mode:
            raise simulated.error(PermissionError(13, "Permission denied"))
        return real_open(self, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", locked_open)
    out = tmp_path / "locked.json"
    code = snapshot_hashes.main(["take", "--label", "x", "--out", str(out), str(tree)])
    assert code == 2
    assert not out.exists()
    assert "a.md" in capsys.readouterr().err


def test_own_out_inside_named_directory_is_not_hashed(tmp_path):
    tree = _tree(tmp_path)
    out = tree / "pin.json"
    for label in ("first", "second"):
        assert snapshot_hashes.main(["take", "--label", label, "--out", str(out), str(tree)]) == 0
        snap = json.loads(out.read_text(encoding="utf-8"))
        assert len(snap["files"]) == 2
        assert all(not f["path"].endswith("pin.json") for f in snap["files"])


def test_earlier_snapshot_left_in_named_directory_reads_as_added(tmp_path, capsys):
    # Documented limit: only the current run's own --out is skipped.
    tree = _tree(tmp_path)
    s1 = tree / "s1.json"
    s2 = tmp_path / "s2.json"
    assert snapshot_hashes.main(["take", "--label", "one", "--out", str(s1), str(tree)]) == 0
    assert snapshot_hashes.main(["take", "--label", "two", "--out", str(s2), str(tree)]) == 0
    capsys.readouterr()
    assert _compare(s1, s2) == 1
    assert "added: " in capsys.readouterr().out


def test_usage_errors_exit_two(tmp_path):
    tree = _tree(tmp_path)
    one = _take(tmp_path, "only", tree)
    assert _compare(one) == 2
    assert snapshot_hashes.main(["take", "--out", str(tmp_path / "x.json"), str(tree)]) == 2
    assert snapshot_hashes.main([]) == 2


# ---------------------------------------------------------------------------
# merge
# ---------------------------------------------------------------------------


def _merge(out: Path, *snaps: Path, label: str = "joined") -> int:
    return snapshot_hashes.main(["merge", "--label", label, "--out", str(out), *map(str, snaps)])


def _files(snapshot: Path) -> list[dict]:
    return json.loads(snapshot.read_text(encoding="utf-8"))["files"]


def test_merged_single_file_pins_compare_as_one_baseline(tmp_path, capsys):
    tree = _tree(tmp_path)
    pin_b = _take(tmp_path, "pin-b", tree / "sub" / "b.md")
    pin_a = _take(tmp_path, "pin-a", tree / "a.md")
    merged = tmp_path / "merged.json"
    capsys.readouterr()
    assert _merge(merged, pin_b, pin_a) == 0
    assert f"merged 'joined': 2 files from 2 snapshots -> {merged}" in capsys.readouterr().out
    data = json.loads(merged.read_text(encoding="utf-8"))
    assert data["label"] == "joined"
    assert data["taken_utc"].endswith("+00:00")
    paths = [f["path"] for f in data["files"]]
    assert paths == sorted(paths)
    both = _take(tmp_path, "both", tree)
    assert _compare(merged, both) == 0


def test_file_rewritten_after_its_pin_is_moved_at_the_later_label(tmp_path, capsys):
    tree = _tree(tmp_path)
    pin_a = _take(tmp_path, "pin-a", tree / "a.md")
    pin_b = _take(tmp_path, "pin-b", tree / "sub" / "b.md")
    merged = tmp_path / "merged.json"
    assert _merge(merged, pin_a, pin_b) == 0
    (tree / "a.md").write_bytes(b"rewritten\n")
    later = _take(tmp_path, "author-read", tree)
    capsys.readouterr()
    assert _compare(merged, later) == 1
    out = capsys.readouterr().out
    assert "moved: " in out and "tree/a.md changed at label 'author-read'" in out
    assert "sub/b.md" not in out


def test_input_absent_from_the_merge_is_added(tmp_path, capsys):
    tree = _tree(tmp_path)
    pin_a = _take(tmp_path, "pin-a", tree / "a.md")
    merged = tmp_path / "merged.json"
    assert _merge(merged, pin_a) == 0
    both = _take(tmp_path, "both", tree)
    capsys.readouterr()
    assert _compare(merged, both) == 1
    out = capsys.readouterr().out
    assert "added: " in out and "sub/b.md changed at label 'both'" in out
    assert "tree/a.md" not in out


def test_merge_of_two_agreeing_pins_of_one_file_keeps_one_entry(tmp_path):
    tree = _tree(tmp_path)
    first = _take(tmp_path, "first", tree / "a.md")
    second = _take(tmp_path, "second", tree / "a.md")
    merged = tmp_path / "merged.json"
    assert _merge(merged, first, second) == 0
    assert len(_files(merged)) == 1


@pytest.mark.parametrize("after", [b"rewritten\n", None], ids=["other hash", "deleted"])
def test_merge_conflict_exits_two_naming_path_and_both_labels(tmp_path, capsys, after):
    target = tmp_path / "a.md"
    target.write_bytes(b"alpha\n")
    first = _take(tmp_path, "first", target)
    if after is None:
        target.unlink()
    else:
        target.write_bytes(after)
    second = _take(tmp_path, "second", target)
    merged = tmp_path / "merged.json"
    capsys.readouterr()
    assert _merge(merged, first, second) == 2
    err = capsys.readouterr().err
    assert "error: merge conflict: " in err
    assert "a.md differs between 'first' and 'second'" in err
    assert f"({first} and {second})" in err  # two pins may share one label
    assert not merged.exists()


def test_merge_of_zero_inputs_writes_an_empty_file_list(tmp_path, capsys):
    merged = tmp_path / "merged.json"
    assert _merge(merged) == 0
    assert _files(merged) == []
    assert "0 files from 0 snapshots" in capsys.readouterr().out


def test_merge_of_a_malformed_input_exits_two(tmp_path, capsys):
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    merged = tmp_path / "merged.json"
    assert _merge(merged, bad) == 2
    assert "malformed snapshot" in capsys.readouterr().err
    assert not merged.exists()


def test_merge_to_an_unwritable_output_exits_two(tmp_path, capsys):
    pin = _take(tmp_path, "pin", _tree(tmp_path))
    folder = tmp_path / "is-a-folder"
    folder.mkdir()
    capsys.readouterr()
    assert _merge(folder, pin) == 2
    assert "cannot write" in capsys.readouterr().err


def test_merge_with_an_empty_label_exits_two(tmp_path, capsys):
    merged = tmp_path / "merged.json"
    assert _merge(merged, label="  ") == 2
    assert "--label must not be empty" in capsys.readouterr().err
    assert not merged.exists()


# ---------------------------------------------------------------------------
# one path form
# ---------------------------------------------------------------------------


def test_relative_take_path_is_stored_absolute(tmp_path, monkeypatch, capsys):
    _tree(tmp_path)
    monkeypatch.chdir(tmp_path)
    relative = _take(tmp_path, "relative", Path("tree/a.md"))
    (stored,) = [f["path"] for f in _files(relative)]
    assert os.path.isabs(stored) and stored.endswith("tree/a.md")
    absolute = _take(tmp_path, "absolute", tmp_path / "tree" / "a.md")
    capsys.readouterr()
    assert _compare(relative, absolute) == 0
    assert "ok: 1 files agree across 2 snapshots" in capsys.readouterr().out


def test_report_prints_a_path_the_console_encoding_lacks(tmp_path):
    # A stored path now holds every parent folder, so any user or project name can reach stdout.
    target = tmp_path / "\u043f\u0440\u043e\u0435\u043a\u0442" / "a.md"
    target.parent.mkdir()
    target.write_bytes(b"alpha\n")
    before = _take(tmp_path, "before", target)
    target.write_bytes(b"beta\n")
    after = _take(tmp_path, "after", target)
    env = {**os.environ, "PYTHONIOENCODING": "cp1252", "PYTHONUTF8": "0"}
    run = subprocess.run(
        [sys.executable, "-B", str(SCRIPTS / "snapshot_hashes.py"), "compare", str(before), str(after)],
        capture_output=True,
        env=env,
        check=False,
    )
    assert b"Traceback" not in run.stderr
    assert run.returncode == 1
    assert b"moved: " in run.stdout and b"a.md changed at label 'after'" in run.stdout


def test_one_path_in_two_letter_cases_follows_the_platform_rule(tmp_path, capsys):
    tree = _tree(tmp_path)
    lower = _take(tmp_path, "lower", tree / "a.md")
    upper = _take(tmp_path, "upper", tree / "A.MD")
    one_file = os.path.normcase("a.md") == os.path.normcase("A.MD")
    capsys.readouterr()
    assert _compare(lower, upper) == (0 if one_file else 1)
    if one_file:
        assert "ok: 1 files agree across 2 snapshots" in capsys.readouterr().out


def test_two_spellings_of_one_file_in_one_take_make_one_entry(tmp_path, monkeypatch):
    tree = _tree(tmp_path)
    monkeypatch.chdir(tmp_path)
    pin = _take(tmp_path, "pin", tree / "a.md", Path("tree/a.md"), tree / "A.MD")
    expected = len({os.path.normcase("a.md"), os.path.normcase("A.MD")})
    assert len(_files(pin)) == expected


def test_snapshot_with_two_spellings_of_one_file_is_malformed_where_they_are_one(tmp_path, capsys):
    pin = _take(tmp_path, "pin", _tree(tmp_path) / "a.md")
    data = json.loads(pin.read_text(encoding="utf-8"))
    (entry,) = data["files"]
    data["files"].append({**entry, "path": entry["path"].replace("a.md", "A.MD")})
    doubled = tmp_path / "doubled.json"
    doubled.write_text(json.dumps(data), encoding="utf-8")
    one_file = os.path.normcase("a.md") == os.path.normcase("A.MD")
    capsys.readouterr()
    assert _compare(doubled, doubled) == (2 if one_file else 0)
    if one_file:
        assert "duplicate entry" in capsys.readouterr().err
