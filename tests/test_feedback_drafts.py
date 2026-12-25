"""Tests for scripts/feedback_drafts.py: every command, every branch, every delete."""

import io
import json
import re
import subprocess
import sys
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SCRIPTS_DIR = HERE.parent / "plugins" / "planwise" / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))
import feedback_drafts as fd

# The directory the imported module actually lives in, so file-reading tests follow the import.
SCRIPTS_DIR = Path(fd.__file__).resolve().parent

BUG_BODY = (
    "### What happened\n\nIt broke.\n\n"
    "### What I expected\n\nIt works.\n\n"
    "### Steps to reproduce\n\nRun it.\n\n"
    "### Environment\n\n- planwise version: 1.0.0\n- Subcommand involved: not command-specific\n"
    "- OS / shell: test\n"
)
HEADINGS = ["### What happened", "### What I expected", "### Steps to reproduce", "### Environment"]


def iso(days_ago: float = 0) -> str:
    when = datetime.now(timezone.utc) - timedelta(days=days_ago)
    return when.strftime("%Y-%m-%dT%H:%M:%SZ")


def make_draft(
    directory: Path,
    name: str,
    *,
    draft_id: str = "id-1",
    created_at: str = "",
    status: str = "queued",
    title: str = "A title",
    kind: str = "bug",
    drafted_by: str = "model",
    crlf: bool = False,
    body: str = BUG_BODY,
) -> Path:
    """Write a draft as bytes, so a CRLF fixture really holds CRLF."""
    created = created_at or iso(1)
    front = (
        "---\n"
        f"draft_id: {draft_id}\n"
        f"created_at: {created}\n"
        f"drafted_by: {drafted_by}\n"
        "producer: prompt\n"
        "trigger: model_judgment\n"
        f"kind: {kind}\n"
        f"title: {title}\n"
        "subcommand: not command-specific\n"
        "source_session_id: unknown\n"
        "plugin_version: 1.0.0\n"
        "cli_version: unknown\n"
        "model: unknown\n"
        "os: test\n"
        f"status: {status}\n"
        "---\n"
    )
    text = front + "\n" + body
    if crlf:
        text = text.replace("\n", "\r\n")
    path = directory / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))
    return path


def run(argv, capsys):
    code = fd.main(argv)
    out = capsys.readouterr()
    return code, out.out, out.err


@pytest.fixture(autouse=True)
def _no_ambient_session_id(monkeypatch):
    """A Claude Code session sets CLAUDE_CODE_SESSION_ID in the shell that runs the suite."""
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID", raising=False)


def fm_value(path: Path, key: str) -> str:
    for line in path.read_bytes().decode("utf-8").splitlines():
        if line.startswith(f"{key}:"):
            return line.split(":", 1)[1].strip()
    return ""


@pytest.fixture
def fdir(tmp_path):
    directory = tmp_path / "drafts"
    directory.mkdir()
    return directory


def fill_queue(directory: Path, count: int, first_age: int = 2) -> list:
    """`count` queued drafts, oldest first by created_at (ages descend)."""
    paths = []
    for index in range(count):
        age = first_age + (count - index)
        paths.append(
            make_draft(
                directory,
                f"2026-01-01-draft-bug-q{index:02d}.md",
                draft_id=f"q{index:02d}",
                created_at=iso(age),
                title=f"Queued title {index}",
            )
        )
    return paths


# ---------------------------------------------------------------- admit


def test_admit_fills_ids_and_status(fdir, capsys):
    path = make_draft(fdir, "2026-01-01-draft-bug-new.md", draft_id="pending", created_at="pending", status="pending")
    code, out, _ = run(["admit", str(path), "--feedback-dir", str(fdir)], capsys)
    assert code == 0
    assert fm_value(path, "draft_id") not in ("", "pending")
    assert fm_value(path, "created_at") not in ("", "pending")
    assert fm_value(path, "status") == "queued"
    assert fm_value(path, "draft_id") in out


def test_admit_passes_through_filled_ids(fdir, capsys):
    path = make_draft(fdir, "2026-01-01-draft-bug-new.md", draft_id="keep-me", created_at=iso(3))
    before = path.read_bytes()
    code, _, _ = run(["admit", str(path), "--feedback-dir", str(fdir)], capsys)
    assert code == 0
    assert path.read_bytes() == before


def test_cap_deletes_the_oldest_queued_model_draft_only(fdir, capsys):
    queue = fill_queue(fdir, fd.QUEUE_CAP)
    newest = make_draft(fdir, "2026-01-01-draft-bug-new.md", draft_id="pending", created_at="pending", status="pending", title="Brand new")
    code, _, _ = run(["admit", str(newest), "--feedback-dir", str(fdir)], capsys)
    assert code == 0
    assert not queue[0].exists()
    assert all(p.exists() for p in queue[1:])
    assert newest.exists()


def test_eviction_never_deletes_a_discarded_draft(fdir, capsys):
    discarded = make_draft(fdir, "2026-01-01-draft-bug-gone.md", draft_id="d1", created_at=iso(25), status="discarded", title="Old discarded")
    queue = fill_queue(fdir, fd.QUEUE_CAP)
    newest = make_draft(fdir, "2026-01-01-draft-bug-new.md", draft_id="pending", created_at="pending", status="pending", title="Brand new")
    run(["admit", str(newest), "--feedback-dir", str(fdir)], capsys)
    assert discarded.exists()
    assert not queue[0].exists()


def test_hand_written_draft_is_never_listed_touched_or_deleted(fdir, capsys):
    hand = fdir / "2026-10-07-bug-x.md"
    hand.write_bytes(b"### What happened\n\nHand written.\n")
    foreign = make_draft(fdir, "2026-01-01-draft-bug-theirs.md", draft_id="u1", created_at=iso(90), drafted_by="user", title="Theirs")
    marker = fdir / "2026-10-07-bug-x.md.posted"
    marker.write_bytes(b"posted: 2026-10-08\n")
    hand_before, foreign_before, marker_before = hand.read_bytes(), foreign.read_bytes(), marker.read_bytes()

    fill_queue(fdir, fd.QUEUE_CAP)
    newest = make_draft(fdir, "2026-01-01-draft-bug-new.md", draft_id="pending", created_at="pending", status="pending", title="Brand new")
    run(["admit", str(newest), "--feedback-dir", str(fdir)], capsys)
    code, out, _ = run(["list", "--json", "--all", "--feedback-dir", str(fdir)], capsys)
    run(["expire", "--feedback-dir", str(fdir)], capsys)

    listed = {item["path"] for item in json.loads(out)}
    assert code == 0
    assert "2026-10-07-bug-x.md" not in listed
    assert "2026-01-01-draft-bug-theirs.md" not in listed
    assert hand.read_bytes() == hand_before
    assert foreign.read_bytes() == foreign_before
    assert marker.read_bytes() == marker_before


def test_expiry_at_29_days_leaves_queued(fdir, capsys):
    path = make_draft(fdir, "2026-01-01-draft-bug-a.md", draft_id="a1", created_at=iso(29))
    code, _, _ = run(["expire", "--feedback-dir", str(fdir)], capsys)
    assert code == 0
    assert fm_value(path, "status") == "queued"


def test_expiry_at_31_days_flips_expired_and_deletes_nothing(fdir, capsys):
    path = make_draft(fdir, "2026-01-01-draft-bug-a.md", draft_id="a1", created_at=iso(31))
    code, _, _ = run(["expire", "--feedback-dir", str(fdir)], capsys)
    assert code == 0
    assert path.exists()
    assert fm_value(path, "status") == "expired"


def test_is_expired_boundary_is_exclusive(fdir):
    now = datetime(2026, 3, 1, 12, 0, tzinfo=timezone.utc)
    limit = timedelta(days=fd.EXPIRY_DAYS)
    stamp = "%Y-%m-%dT%H:%M:%SZ"
    at = make_draft(fdir, "2026-01-01-draft-bug-at.md", draft_id="at", created_at=(now - limit).strftime(stamp))
    past = make_draft(fdir, "2026-01-01-draft-bug-past.md", draft_id="past", created_at=(now - limit - timedelta(seconds=1)).strftime(stamp))
    blank = make_draft(fdir, "2026-01-01-draft-bug-blank.md", draft_id="blank", created_at="not-a-time")
    drafts = {d.path: d for d in fd._iter_drafts(fdir)}
    assert not fd.is_expired(drafts[at], now)
    assert fd.is_expired(drafts[past], now)
    assert not fd.is_expired(drafts[blank], now)


def test_count_queued_matches_list_and_writes_nothing(fdir, capsys, monkeypatch):
    now = datetime(2026, 3, 1, 12, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(fd, "_now", lambda: now)
    stamp = "%Y-%m-%dT%H:%M:%SZ"
    limit = timedelta(days=fd.EXPIRY_DAYS)
    make_draft(fdir, "2026-01-01-draft-bug-fresh.md", draft_id="fresh", created_at=(now - timedelta(days=1)).strftime(stamp))
    make_draft(fdir, "2026-01-01-draft-bug-at.md", draft_id="at", created_at=(now - limit).strftime(stamp))
    make_draft(fdir, "2026-01-01-draft-bug-past.md", draft_id="past", created_at=(now - limit - timedelta(seconds=1)).strftime(stamp))
    make_draft(fdir, "2026-01-01-draft-bug-gone.md", draft_id="gone", status="discarded")
    before = {p.name: p.read_bytes() for p in fdir.iterdir()}

    assert fd.count_queued(fdir) == 2
    assert {p.name: p.read_bytes() for p in fdir.iterdir()} == before

    code, out, _ = run(["list", "--json", "--feedback-dir", str(fdir)], capsys)
    assert code == 0
    assert sum(1 for item in json.loads(out) if item["status"] == "queued") == 2


def test_count_queued_on_an_absent_directory_is_zero(tmp_path):
    assert fd.count_queued(tmp_path / "missing") == 0


def test_list_writes_nothing_and_still_reports_an_over_age_draft_as_expired(fdir, capsys):
    old = make_draft(fdir, "2026-01-01-draft-bug-old.md", draft_id="old", created_at=iso(31), title="Old one")
    make_draft(fdir, "2026-01-01-draft-bug-fresh.md", draft_id="fresh", created_at=iso(1), title="Fresh one")
    before = {p.name: p.read_bytes() for p in fdir.iterdir()}

    code, out, _ = run(["list", "--feedback-dir", str(fdir)], capsys)
    assert code == 0
    assert {p.name: p.read_bytes() for p in fdir.iterdir()} == before
    assert any(line.split("\t")[:2] == ["old", "expired"] for line in out.splitlines())

    code, out, _ = run(["list", "--json", "--all", "--feedback-dir", str(fdir)], capsys)
    assert code == 0
    assert {p.name: p.read_bytes() for p in fdir.iterdir()} == before
    assert {item["draft_id"]: item["status"] for item in json.loads(out)} == {"old": "expired", "fresh": "queued"}

    code, out, _ = run(["list", "--table", "--feedback-dir", str(fdir)], capsys)
    assert code == 0
    assert {p.name: p.read_bytes() for p in fdir.iterdir()} == before
    assert "Expired (1)" in out
    assert fm_value(old, "status") == "queued"

    code, _, _ = run(["expire", "--feedback-dir", str(fdir)], capsys)
    assert code == 0
    assert fm_value(old, "status") == "expired"


def test_admit_ignores_an_over_age_queued_draft_with_the_same_title(fdir, capsys):
    old = make_draft(fdir, "2026-01-01-draft-bug-old.md", draft_id="old", created_at=iso(31), title="Same")
    new = make_draft(fdir, "2026-01-01-draft-bug-new.md", draft_id="pending", created_at="pending", status="pending", title="Same")
    code, _, _ = run(["admit", str(new), "--feedback-dir", str(fdir)], capsys)
    assert code == 0
    assert new.exists()
    assert fm_value(old, "status") == "expired"


def test_duplicate_title_exits_3_removes_file_and_prints_one_line(fdir, capsys):
    make_draft(fdir, "2026-01-01-draft-bug-first.md", draft_id="f1", created_at=iso(2), title="Same Title!")
    dup = make_draft(fdir, "2026-01-01-draft-bug-second.md", draft_id="pending", created_at="pending", status="pending", title="same   title")
    code, _, err = run(["admit", str(dup), "--feedback-dir", str(fdir)], capsys)
    assert code == 3
    assert not dup.exists()
    assert len(err.strip().splitlines()) == 1


def test_oversize_exits_3_and_removes_file(fdir, capsys):
    big = make_draft(fdir, "2026-01-01-draft-bug-big.md", draft_id="pending", created_at="pending", status="pending", body=BUG_BODY + "x" * (fd.MAX_BYTES + 10))
    code, _, err = run(["admit", str(big), "--feedback-dir", str(fdir)], capsys)
    assert code == 3
    assert not big.exists()
    assert len(err.strip().splitlines()) == 1


def test_malformed_frontmatter_exits_3_and_is_never_deleted(fdir, capsys):
    path = fdir / "2026-01-01-draft-bug-bad.md"
    path.write_bytes(b"---\ndrafted_by: model\ndraft_id: pending\n\n### What happened\n\nNo closing delimiter.\n")
    before = path.read_bytes()
    code, _, err = run(["admit", str(path), "--feedback-dir", str(fdir)], capsys)
    assert code == 3
    assert path.read_bytes() == before
    assert len(err.strip().splitlines()) == 1


def test_body_line_cannot_authorize_a_delete(fdir, capsys):
    path = fdir / "2026-01-01-draft-bug-body.md"
    path.write_bytes(b"---\ntitle: x\n\n### What happened\n\ndrafted_by: model\n")
    code, _, _ = run(["admit", str(path), "--feedback-dir", str(fdir)], capsys)
    assert code == 3
    assert path.exists()


def test_drafted_by_with_trailing_comment_follows_the_parsed_value(fdir, capsys):
    path = make_draft(
        fdir,
        "2026-01-01-draft-bug-note.md",
        draft_id="pending",
        created_at="pending",
        status="pending",
        drafted_by="model # note",
        body=BUG_BODY + "x" * (fd.MAX_BYTES + 10),
    )
    parsed = fd._parse_fm(path.read_bytes().decode("utf-8"))
    code, _, _ = run(["admit", str(path), "--feedback-dir", str(fdir)], capsys)
    assert code == 3
    assert path.exists() == (parsed is None or parsed.get("drafted_by") != "model")


def test_admit_outside_the_feedback_directory_exits_2_and_keeps_the_file(tmp_path, fdir, capsys):
    outside = make_draft(
        tmp_path / "elsewhere",
        "2026-01-01-draft-bug-big.md",
        draft_id="pending",
        created_at="pending",
        status="pending",
        body=BUG_BODY + "x" * (fd.MAX_BYTES + 10),
    )
    before = outside.read_bytes()
    code, _, err = run(["admit", str(outside), "--feedback-dir", str(fdir)], capsys)
    assert code == 2
    assert outside.read_bytes() == before
    assert len(err.strip().splitlines()) == 1


def test_admit_inside_archive_exits_2_and_changes_nothing(fdir, capsys):
    archive = fdir / "Archive"
    siblings = fill_queue(archive, fd.QUEUE_CAP)
    old = make_draft(archive, "2026-01-01-draft-bug-old.md", draft_id="o1", created_at=iso(90), title="Old archived")
    target = make_draft(archive, "2026-01-01-draft-bug-new.md", draft_id="pending", created_at="pending", status="pending", title="Brand new")
    snapshot = {p: p.read_bytes() for p in [*siblings, old, target]}
    code, _, _ = run(["admit", str(target), "--feedback-dir", str(archive)], capsys)
    assert code == 2
    assert {p: p.read_bytes() for p in archive.iterdir()} == snapshot


def test_admit_replaces_a_draft_id_that_belongs_to_another_draft(fdir, capsys):
    first = make_draft(fdir, "2026-01-01-draft-bug-one.md", draft_id="dup", title="First one")
    second = make_draft(fdir, "2026-01-01-draft-bug-two.md", draft_id="dup", title="Second one")
    code, out, err = run(["admit", str(second), "--feedback-dir", str(fdir)], capsys)
    new_id = fm_value(second, "draft_id")
    assert code == 0
    assert new_id not in ("dup", "")
    assert new_id in out
    assert "dup" in err and new_id in err
    assert len(err.strip().splitlines()) == 1
    assert run(["discard", new_id, "--feedback-dir", str(fdir)], capsys)[0] == 0
    assert fm_value(second, "status") == "discarded"
    assert fm_value(first, "status") == "queued"


def test_admit_exits_3_when_eviction_deletes_the_admitted_draft(fdir, capsys):
    queue = fill_queue(fdir, fd.QUEUE_CAP)
    old = make_draft(fdir, "2026-01-01-draft-bug-old.md", draft_id="o1", created_at=iso(20), title="Backfilled old")
    code, out, err = run(["admit", str(old), "--feedback-dir", str(fdir)], capsys)
    assert code == 3
    assert "admitted" not in out
    assert "evicted on admission" in err
    assert not old.exists()
    assert all(p.exists() for p in queue)


def test_malformed_file_not_provably_a_model_draft_is_kept(fdir, capsys):
    path = fdir / "2026-01-01-draft-bug-plain.md"
    path.write_bytes(b"### What happened\n\nNo frontmatter at all.\n")
    code, _, _ = run(["admit", str(path), "--feedback-dir", str(fdir)], capsys)
    assert code == 3
    assert path.exists()


def test_name_mismatch_exits_2_and_leaves_file_untouched(fdir, capsys):
    path = fdir / "2026-10-07-bug-x.md"
    path.write_bytes(b"anything\n")
    code, _, _ = run(["admit", str(path), "--feedback-dir", str(fdir)], capsys)
    assert code == 2
    assert path.read_bytes() == b"anything\n"


def test_admit_refuses_a_status_that_is_not_a_known_value(fdir, capsys):
    for index, status in enumerate(["Queued", "queud"]):
        path = make_draft(fdir, f"2026-01-01-draft-bug-s{index}.md", draft_id="pending", created_at="pending", status=status, title=f"Status {index}")
        code, out, err = run(["admit", str(path), "--feedback-dir", str(fdir)], capsys)
        assert code == 3, status
        assert "admitted" not in out
        assert len(err.strip().splitlines()) == 1


@pytest.mark.parametrize("status", ["expired", "discarded", "promoted"])
def test_admit_leaves_a_draft_in_a_later_lifecycle_state_untouched(fdir, capsys, status):
    path = make_draft(fdir, "2026-01-01-draft-bug-tracked.md", draft_id="t1", created_at=iso(40), status=status, title="Tracked record")
    before = path.read_bytes()
    code, out, err = run(["admit", str(path), "--feedback-dir", str(fdir)], capsys)
    assert code == 2
    assert "admitted" not in out
    assert status in err
    assert path.read_bytes() == before


def test_admit_names_each_draft_it_evicts(fdir, capsys):
    queue = fill_queue(fdir, fd.QUEUE_CAP)
    new = make_draft(fdir, "2026-01-01-draft-bug-newest.md", draft_id="n1", created_at=iso(0), title="Newest one")
    code, out, err = run(["admit", str(new), "--feedback-dir", str(fdir)], capsys)
    assert code == 0
    assert "admitted n1" in out
    assert not queue[0].exists()
    assert "evicted q00" in err and queue[0].name in err


def test_a_project_under_a_folder_named_archive_still_works(tmp_path, capsys):
    directory = tmp_path / "archive" / "proj" / "planwise" / "Feedback"
    path = make_draft(directory, "2026-01-01-draft-bug-a.md", draft_id="pending", created_at="pending", status="pending")
    assert run(["admit", str(path), "--feedback-dir", str(directory)], capsys)[0] == 0
    code, out, _ = run(["list", "--json", "--feedback-dir", str(directory)], capsys)
    assert code == 0
    assert len(json.loads(out)) == 1


@pytest.mark.parametrize("command", [["list"], ["expire"], ["discard", "x1"], ["promote", "x1"]])
def test_a_relative_or_missing_feedback_dir_exits_1(tmp_path, capsys, command):
    for bad in ("relative/Feedback", str(tmp_path / "does-not-exist")):
        code, out, err = run([*command, "--feedback-dir", bad], capsys)
        assert code == 1, bad
        assert "no drafts" not in out
        assert len(err.strip().splitlines()) == 1


def test_list_through_config_says_when_the_directory_does_not_exist(tmp_path, capsys):
    root = tmp_path / "planwise"
    root.mkdir()
    config = root / "config.yaml"
    config.write_bytes(b"project:\n  name: demo\n  feedback_dir: Drafts\n")
    code, out, _ = run(["list", "--config", str(config)], capsys)
    assert code == 0
    assert "does not exist" in out


def test_admit_clamps_a_future_created_at_to_now(fdir, capsys):
    future = iso(-5)
    path = make_draft(fdir, "2026-01-01-draft-bug-future.md", draft_id="f1", created_at=future, title="From the future")
    code, _, err = run(["admit", str(path), "--feedback-dir", str(fdir)], capsys)
    assert code == 0
    stored = fm_value(path, "created_at")
    assert stored != future
    assert fd._parse_created(stored) <= datetime.now(timezone.utc)
    assert future in err and stored in err
    assert len(err.strip().splitlines()) == 1
    listed = json.loads(run(["list", "--json", "--feedback-dir", str(fdir)], capsys)[1])
    assert [item["draft_id"] for item in listed] == ["f1"]


def test_admit_exits_3_when_the_draft_expires_on_admission(fdir, capsys):
    path = make_draft(fdir, "2026-01-01-draft-bug-old.md", draft_id="o1", created_at="2020-01-01T00:00:00Z", title="Long ago")
    code, out, err = run(["admit", str(path), "--feedback-dir", str(fdir)], capsys)
    assert code == 3
    assert "admitted" not in out
    assert "expired on admission" in err
    assert path.exists()
    assert fm_value(path, "status") == "expired"


def test_admit_exits_3_on_an_unparseable_created_at(fdir, capsys):
    path = make_draft(fdir, "2026-01-01-draft-bug-odd.md", draft_id="pending", created_at="last tuesday", status="pending", title="Odd date")
    code, out, err = run(["admit", str(path), "--feedback-dir", str(fdir)], capsys)
    assert code == 3
    assert "admitted" not in out
    assert len(err.strip().splitlines()) == 1


def test_admit_without_a_directory_option_exits_2_and_changes_nothing(fdir, capsys):
    stale = make_draft(fdir, "2026-01-01-draft-bug-stale.md", draft_id="s1", created_at=iso(90), title="Stale queued")
    target = make_draft(fdir, "2026-01-01-draft-bug-new.md", draft_id="pending", created_at="pending", status="pending", title="Brand new")
    before = {p: p.read_bytes() for p in (stale, target)}
    code, out, err = run(["admit", str(target)], capsys)
    assert code == 2
    assert "admitted" not in out
    assert len(err.strip().splitlines()) == 1
    assert {p: p.read_bytes() for p in (stale, target)} == before


@pytest.mark.parametrize("command", [["list"], ["expire"], ["discard", "x1"], ["promote", "x1"], ["blocked-list"], ["dismiss-blocked", "--all"]])
def test_every_directory_command_refuses_an_archive_directory(fdir, capsys, command):
    archived = make_draft(fdir / "Archive", "2026-01-01-draft-bug-old.md", draft_id="x1", created_at=iso(90))
    before = archived.read_bytes()
    code, _, err = run([*command, "--feedback-dir", str(fdir / "Archive")], capsys)
    assert code == 1
    assert len(err.strip().splitlines()) == 1
    assert archived.read_bytes() == before


def test_admit_refuses_a_duplicated_frontmatter_key(fdir, capsys):
    path = make_draft(fdir, "2026-01-01-draft-bug-dup.md", draft_id="pending", created_at="pending", status="pending", title="Doubled key")
    path.write_bytes(path.read_bytes().replace(b"status: pending\n", b"status: pending\nstatus: queued\n", 1))
    code, out, err = run(["admit", str(path), "--feedback-dir", str(fdir)], capsys)
    assert code == 3
    assert "admitted" not in out
    assert "duplicate key status" in err


def test_write_leaves_no_temp_file_when_the_replace_fails(fdir, monkeypatch, simulated):
    path = make_draft(fdir, "2026-01-01-draft-bug-a.md", draft_id="a1")
    before = path.read_bytes()

    def broken_replace(_src, _dst):
        raise simulated.error(OSError("replace failed"))

    monkeypatch.setattr(fd.os, "replace", broken_replace)
    with pytest.raises(OSError, match="replace failed"):
        fd._write(path, "new text")
    monkeypatch.undo()
    assert sorted(p.name for p in fdir.iterdir()) == [path.name]
    assert path.read_bytes() == before
    fd._write(path, "new text")
    assert path.read_bytes() == b"new text"
    assert sorted(p.name for p in fdir.iterdir()) == [path.name]


def test_malformed_config_yaml_exits_1_with_one_line(tmp_path, capsys):
    pytest.importorskip("yaml")
    root = tmp_path / "planwise"
    root.mkdir()
    config = root / "config.yaml"
    config.write_bytes(b"project: {name: [unclosed\n  feedback_dir: Drafts\n")
    code, _, err = run(["list", "--config", str(config)], capsys)
    assert code == 1
    assert len(err.strip().splitlines()) == 1
    assert "cannot resolve the feedback directory" in err
    assert "Traceback" not in err


# ---------------------------------------------------------------- create

DUPLICATE = "duplicate title among queued drafts"


def draft_bytes(scratch: Path, **fields) -> bytes:
    """The text `create` reads on stdin."""
    return make_draft(scratch, "source.md", **fields).read_bytes()


def create(directory: Path, data: bytes) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-B", str(SCRIPTS_DIR / "feedback_drafts.py"), "create", "--feedback-dir", str(directory)], input=data, capture_output=True, check=False)


def create_pair(directory: Path, first: bytes, second: bytes) -> list:
    """Run two creates started at the same moment."""
    barrier = threading.Barrier(2)
    results = [None, None]

    def one(index: int, data: bytes) -> None:
        barrier.wait()
        results[index] = create(directory, data)

    threads = [threading.Thread(target=one, args=(index, data)) for index, data in enumerate((first, second))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return results


def created_line(done: subprocess.CompletedProcess) -> "tuple[str, str]":
    """The id and file name of a create that exited 0."""
    assert done.returncode == 0, done.stderr.decode("utf-8", errors="replace")
    word, draft_id, name = done.stdout.decode("ascii").split()
    assert word == "admitted"
    assert fd.DRAFT_NAME_RE.match(name)
    return draft_id, name


def test_concurrent_creates_with_one_title_leave_one_file(fdir, tmp_path):
    first = draft_bytes(tmp_path / "a", draft_id="id-a", title="Same title")
    second = draft_bytes(tmp_path / "b", draft_id="id-b", title="Same title")
    results = create_pair(fdir, first, second)
    assert sorted(done.returncode for done in results) == [0, 3]
    winner, loser = sorted(results, key=lambda done: done.returncode)
    draft_id, name = created_line(winner)
    assert DUPLICATE in loser.stderr.decode("utf-8")
    assert [p.name for p in fdir.iterdir()] == [name]  # one draft, and no lock file left behind
    assert fm_value(fdir / name, "draft_id") == draft_id


def test_concurrent_creates_sharing_a_slug_leave_two_files(fdir, tmp_path):
    long = "A title long enough to be cut at forty chars"
    created = iso(1)
    first = draft_bytes(tmp_path / "a", draft_id="id-a", title=f"{long} first", created_at=created)
    second = draft_bytes(tmp_path / "b", draft_id="id-b", title=f"{long} second", created_at=created)
    made = dict(created_line(done) for done in create_pair(fdir, first, second))
    stem = f"{created[:10]}-draft-bug-{fd.slugify(long + ' first')}"
    assert fd.slugify(long + " first") == fd.slugify(long + " second")
    assert sorted(made.values()) == [f"{stem}-2.md", f"{stem}.md"]
    for draft_id, name in made.items():
        assert fm_value(fdir / name, "draft_id") == draft_id


def test_create_takes_the_next_name_past_a_discarded_draft(fdir, tmp_path):
    created = iso(1)
    stem = f"{created[:10]}-draft-bug-same-title"
    discarded = make_draft(fdir, f"{stem}.md", draft_id="old", created_at=created, status="discarded", title="Same title")
    before = discarded.read_bytes()
    _, name = created_line(create(fdir, draft_bytes(tmp_path / "a", title="Same title", created_at=created)))
    assert name == f"{stem}-2.md"
    assert discarded.read_bytes() == before


def test_create_keeps_non_ascii_text_byte_for_byte(fdir, tmp_path):
    data = draft_bytes(tmp_path / "a", title="Crème brûlée – naïve ✓", body=BUG_BODY.replace("It broke.", "壊れた — naïve ✓"))
    _, name = created_line(create(fdir, data))
    assert (fdir / name).read_bytes() == data


def test_a_held_lock_refuses_and_writes_nothing(fdir, tmp_path, capsys, monkeypatch):
    data = draft_bytes(tmp_path / "a", title="Same title")
    waiting = make_draft(fdir, "2026-01-01-draft-bug-waiting.md", draft_id="pending", created_at="pending", status="pending")
    before = waiting.read_bytes()
    monkeypatch.setattr(fd, "LOCK_WAIT_SECONDS", 0.2)
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(data)))
    with fd._dir_lock(fdir):
        code, out, err = run(["create", "--feedback-dir", str(fdir)], capsys)
        assert (code, out) == (1, "")
        assert len(err.strip().splitlines()) == 1
        assert "holds the lock" in err
        # `admit` waits on the same lock, and a timeout leaves its file as written.
        code, _, _ = run(["admit", str(waiting), "--feedback-dir", str(fdir)], capsys)
        assert code == 1
    assert waiting.read_bytes() == before
    assert [p.name for p in fdir.iterdir()] == [waiting.name]


HOLD_THE_LOCK = """
import sys, time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import feedback_drafts as fd
with fd._dir_lock(Path(sys.argv[2])):
    print("held", flush=True)
    time.sleep(60)
"""


def test_a_lock_its_process_died_holding_blocks_nobody(fdir, tmp_path):
    holder = subprocess.Popen([sys.executable, "-B", "-c", HOLD_THE_LOCK, str(SCRIPTS_DIR), str(fdir)], stdout=subprocess.PIPE)
    try:
        assert holder.stdout.readline().strip() == b"held"
    finally:
        holder.kill()
        holder.wait()
        holder.stdout.close()
    assert (fdir / fd.LOCK_NAME).exists()  # the dead process left its file
    _, name = created_line(create(fdir, draft_bytes(tmp_path / "a")))
    assert [p.name for p in fdir.iterdir()] == [name]


def test_a_directory_that_refuses_the_lock_file_is_not_reported_as_locked(fdir, tmp_path, capsys, monkeypatch, simulated):
    def refuse(*args, **kwargs):
        raise simulated.error(PermissionError(13, "Access is denied"))

    monkeypatch.setattr(fd, "LOCK_WAIT_SECONDS", 0.2)
    monkeypatch.setattr(fd.os, "open", refuse)
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(draft_bytes(tmp_path / "a"))))
    code, _, err = run(["create", "--feedback-dir", str(fdir)], capsys)
    assert code == 1
    assert "could not write the draft" in err
    assert "holds the lock" not in err


def test_a_lock_file_refusal_that_clears_is_retried_on_windows_only(fdir, monkeypatch, simulated):
    """Windows can refuse the lock file for the moment in which another process removes it, so
    `_dir_lock` retries a PermissionError there until its deadline. Elsewhere the refusal is final."""
    real_open = fd.os.open
    lock = fdir / fd.LOCK_NAME
    refused = []

    def refuse_once(path, *args, **kwargs):
        if Path(path) == lock and not refused:
            refused.append(path)
            raise simulated.error(PermissionError(13, "Access is denied"))
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr(fd, "LOCK_RETRY_SECONDS", 0.01)
    monkeypatch.setattr(fd.os, "open", refuse_once)
    if fd.os.name == "nt":
        with fd._dir_lock(fdir):
            assert lock.exists()
    else:
        with pytest.raises(PermissionError), fd._dir_lock(fdir):
            pass
    assert len(refused) == 1


def test_create_pads_an_early_year_in_the_name(fdir, tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(fd, "_upkeep", lambda directory, path: None)  # such a draft would expire at once
    data = draft_bytes(tmp_path / "a", created_at="0999-01-01T00:00:00Z")
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(data)))
    code, out, _ = run(["create", "--feedback-dir", str(fdir)], capsys)
    assert code == 0
    assert out.split()[2].startswith("0999-01-01-draft-bug-")


def test_create_makes_a_missing_directory(tmp_path):
    directory = tmp_path / "planwise" / "Feedback" / "Feedback-Drafts"
    _, name = created_line(create(directory, draft_bytes(tmp_path / "a")))
    assert [p.name for p in directory.iterdir()] == [name]


@pytest.mark.parametrize("data, reason", [
    (b"no frontmatter\n", "malformed frontmatter"),
    (b"\xff\xfe", "not UTF-8"),
    (b"x" * (fd.MAX_BYTES + 1), "oversize"),
], ids=["no-frontmatter", "not-utf8", "oversize"])
def test_create_refuses_bad_input_and_writes_nothing(fdir, data, reason):
    done = create(fdir, data)
    assert done.returncode == 3
    assert reason in done.stderr.decode("utf-8")
    assert list(fdir.iterdir()) == []


# ---------------------------------------------------------------- promote, discard


def test_promote_writes_standard_draft_and_flips_status(fdir, capsys):
    path = make_draft(fdir, "2026-01-01-draft-bug-a.md", draft_id="a1", title="Hello, World!")
    code, out, _ = run(["promote", "a1", "--feedback-dir", str(fdir)], capsys)
    assert code == 0
    target = Path(out.strip())
    assert target.parent == fdir
    assert target.name.endswith("-bug-hello-world.md")
    text = target.read_bytes().decode("utf-8")
    assert not text.startswith("---")
    assert "draft_id" not in text
    positions = [text.index(h) for h in HEADINGS]
    assert positions == sorted(positions)
    assert text.rstrip("\n").splitlines()[-1] == fd.PROVENANCE_LINE
    assert text.index("### Environment") < text.index(fd.PROVENANCE_LINE)
    assert fm_value(path, "status") == "promoted"
    assert fm_value(path, "promoted_to") == target.name


def test_second_promote_exits_3(fdir, capsys):
    make_draft(fdir, "2026-01-01-draft-bug-a.md", draft_id="a1")
    assert run(["promote", "a1", "--feedback-dir", str(fdir)], capsys)[0] == 0
    code, _, _ = run(["promote", "a1", "--feedback-dir", str(fdir)], capsys)
    assert code == 3


def test_promote_and_discard_unknown_id_exit_1(fdir, capsys):
    assert run(["promote", "nope", "--feedback-dir", str(fdir)], capsys)[0] == 1
    assert run(["discard", "nope", "--feedback-dir", str(fdir)], capsys)[0] == 1


def test_discard_flips_only_the_status_line(fdir, capsys):
    path = make_draft(fdir, "2026-01-01-draft-bug-a.md", draft_id="a1")
    before = path.read_bytes().decode("utf-8").split("\n")
    code, _, _ = run(["discard", "a1", "--feedback-dir", str(fdir)], capsys)
    after = path.read_bytes().decode("utf-8").split("\n")
    assert code == 0
    changed = [(b, a) for b, a in zip(before, after, strict=True) if b != a]
    assert changed == [("status: queued", "status: discarded")]


def test_crlf_frontmatter_round_trips_except_the_one_line(fdir, capsys):
    path = make_draft(fdir, "2026-01-01-draft-bug-a.md", draft_id="a1", crlf=True)
    before = path.read_bytes()
    run(["discard", "a1", "--feedback-dir", str(fdir)], capsys)
    after = path.read_bytes()
    assert after == before.replace(b"status: queued", b"status: discarded")
    assert b"\r\n" in after
    assert after.count(b"\n") == after.count(b"\r\n")


# ---------------------------------------------------------------- list, directory resolution


def test_archive_contents_are_ignored(fdir, capsys):
    archived = make_draft(fdir / "Archive", "2026-01-01-draft-bug-old.md", draft_id="x1", created_at=iso(90))
    before = archived.read_bytes()
    code, out, _ = run(["list", "--json", "--all", "--feedback-dir", str(fdir)], capsys)
    run(["expire", "--feedback-dir", str(fdir)], capsys)
    assert code == 0
    assert json.loads(out) == []
    assert archived.read_bytes() == before
    assert run(["discard", "x1", "--feedback-dir", str(fdir)], capsys)[0] == 1


def test_list_json_has_frontmatter_keys_plus_relative_path(fdir, capsys):
    make_draft(fdir, "2026-01-01-draft-bug-a.md", draft_id="a1")
    make_draft(fdir, "2026-01-01-draft-bug-b.md", draft_id="b1", status="discarded", title="Other")
    _, out, _ = run(["list", "--json", "--feedback-dir", str(fdir)], capsys)
    items = json.loads(out)
    assert len(items) == 1
    assert list(items[0]) == [*fd.FRONTMATTER_KEYS, "path"]
    assert items[0]["path"] == "2026-01-01-draft-bug-a.md"
    _, out_all, _ = run(["list", "--json", "--all", "--feedback-dir", str(fdir)], capsys)
    assert len(json.loads(out_all)) == 2


def test_config_resolves_directory_and_feedback_dir_wins(tmp_path, capsys):
    root = tmp_path / "planwise"
    root.mkdir()
    config = root / "config.yaml"
    config.write_bytes(b"project:\n  name: demo\n  feedback_dir: Drafts\n")
    make_draft(root / "Drafts", "2026-01-01-draft-bug-a.md", draft_id="a1")
    other = tmp_path / "other"
    make_draft(other, "2026-01-01-draft-bug-b.md", draft_id="b1", title="Other")

    _, out, _ = run(["list", "--json", "--config", str(config)], capsys)
    assert [i["draft_id"] for i in json.loads(out)] == ["a1"]
    _, out2, _ = run(["list", "--json", "--config", str(config), "--feedback-dir", str(other)], capsys)
    assert [i["draft_id"] for i in json.loads(out2)] == ["b1"]


def test_missing_directory_option_exits_1(capsys):
    code, _, err = run(["list"], capsys)
    assert code == 1
    assert "--feedback-dir" in err


def test_direct_run_of_list_on_an_empty_directory_prints_empty_array(tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    done = subprocess.run(
        [sys.executable, "-B", str(SCRIPTS_DIR / "feedback_drafts.py"), "list", "--feedback-dir", str(empty), "--json"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0
    assert json.loads(done.stdout) == []


# ---------------------------------------------------------------- enable-posting


CONFIG_TEXT = "# top comment\nproject:\n  name: demo\n\nfeedback:\n  # keep this comment\n  enabled: false   # trailing note\n  repo: gabgoss/planwise\n\nother: 1\n"


@pytest.mark.parametrize("eol", ["\n", "\r\n"])
def test_enable_posting_flips_once_then_is_a_no_op(tmp_path, capsys, eol):
    config = tmp_path / "config.yaml"
    original = CONFIG_TEXT.replace("\n", eol).encode("utf-8")
    config.write_bytes(original)
    code, out, _ = run(["enable-posting", "--config", str(config)], capsys)
    assert code == 0
    assert "false -> true" in out
    flipped = config.read_bytes()
    assert flipped == original.replace(b"enabled: false", b"enabled: true")
    code2, out2, _ = run(["enable-posting", "--config", str(config)], capsys)
    assert code2 == 0
    assert "true -> true" in out2
    assert config.read_bytes() == flipped


def test_enable_posting_inserts_when_block_or_line_is_absent(tmp_path, capsys):
    no_line = tmp_path / "a.yaml"
    no_line.write_bytes(b"feedback:\n  repo: gabgoss/planwise\n")
    assert run(["enable-posting", "--config", str(no_line)], capsys)[0] == 0
    assert no_line.read_bytes() == b"feedback:\n  enabled: true\n  repo: gabgoss/planwise\n"

    no_block = tmp_path / "b.yaml"
    no_block.write_bytes(b"project:\n  name: demo\n")
    assert run(["enable-posting", "--config", str(no_block)], capsys)[0] == 0
    assert no_block.read_bytes() == b"project:\n  name: demo\nfeedback:\n  enabled: true\n"


def test_enable_posting_missing_config_exits_1(tmp_path, capsys):
    assert run(["enable-posting", "--config", str(tmp_path / "none.yaml")], capsys)[0] == 1


def test_enable_posting_inserts_with_the_block_indent(tmp_path, capsys):
    config = tmp_path / "config.yaml"
    config.write_bytes(b"feedback:\n    repo: a/b\n    drafts: quiet\n")
    assert run(["enable-posting", "--config", str(config)], capsys)[0] == 0
    assert config.read_bytes() == b"feedback:\n    enabled: true\n    repo: a/b\n    drafts: quiet\n"
    if fd.yaml is not None:
        assert fd.yaml.safe_load(config.read_bytes())["feedback"]["enabled"] is True


@pytest.mark.skipif(fd.yaml is None, reason="needs PyYAML to check the result")
def test_enable_posting_never_writes_a_config_that_would_not_parse(tmp_path, capsys):
    config = tmp_path / "config.yaml"
    original = b"feedback:\n  - one\n  - two\n"
    config.write_bytes(original)
    code, out, err = run(["enable-posting", "--config", str(config)], capsys)
    assert code == 1
    assert "-> true" not in out
    assert len(err.strip().splitlines()) == 1
    assert config.read_bytes() == original


def test_enable_posting_keeps_a_quoted_true_as_written(tmp_path, capsys):
    config = tmp_path / "config.yaml"
    original = b'feedback:\n  enabled: "true"\n'
    config.write_bytes(original)
    assert run(["enable-posting", "--config", str(config)], capsys)[0] == 0
    assert config.read_bytes() == original


# ---------------------------------------------------------------- posting-state


@pytest.mark.parametrize(
    ("text", "state"),
    [
        (b"feedback:\n  enabled: true\n", "enabled"),
        (b'feedback:\n  enabled: "True"   # quoted\n', "enabled"),
        (b"feedback:\n  enabled: false\n", "disabled"),
        (b"feedback:\n  # note\n  enabled: no\n", "disabled"),
        (b"feedback:\n  repo: gabgoss/planwise\n", "absent"),
        (b"feedback:\n  enabled:\n  repo: gabgoss/planwise\n", "absent"),
        (b"project:\n  name: demo\n", "absent"),
        (b"", "absent"),
        (b"feedback:\r\n  enabled: false\r\n", "disabled"),
    ],
)
def test_posting_state_tells_absent_from_an_explicit_decision(tmp_path, capsys, text, state):
    config = tmp_path / "config.yaml"
    config.write_bytes(text)
    code, out, err = run(["posting-state", "--config", str(config)], capsys)
    assert (code, out.strip(), err) == (0, state, "")
    assert config.read_bytes() == text


def test_posting_state_missing_config_exits_1(tmp_path, capsys):
    code, out, err = run(["posting-state", "--config", str(tmp_path / "none.yaml")], capsys)
    assert code == 1
    assert out == ""
    assert "not found" in err


def test_posting_state_refuses_a_feedback_key_that_is_not_a_block(tmp_path, capsys):
    config = tmp_path / "config.yaml"
    original = b"feedback: {enabled: true}\n"
    config.write_bytes(original)
    code, out, err = run(["posting-state", "--config", str(config)], capsys)
    assert code == 1
    assert out == ""
    assert "block mapping" in err
    assert config.read_bytes() == original


@pytest.mark.parametrize(
    "text",
    [
        b"feedback:\n  enabled: true\n",
        b"feedback:\n  enabled: false\n",
        b"feedback:\n  repo: gabgoss/planwise\n",
        b"feedback:\n  enabled:\n",
        b"project:\n  name: demo\n",
        b"",
    ],
)
def test_read_posting_state_returns_the_word_the_command_prints(tmp_path, capsys, text):
    config = tmp_path / "config.yaml"
    config.write_bytes(text)
    code, out, _err = run(["posting-state", "--config", str(config)], capsys)
    assert code == 0
    assert fd.read_posting_state(config) == out.strip()
    assert config.read_bytes() == text


def test_read_posting_state_raises_instead_of_guessing(tmp_path):
    block = tmp_path / "config.yaml"
    block.write_bytes(b"feedback: {enabled: true}\n")
    with pytest.raises(ValueError, match="block mapping"):
        fd.read_posting_state(block)
    with pytest.raises(OSError):
        fd.read_posting_state(tmp_path / "none.yaml")


# ---------------------------------------------------------------- disable-drafts


def _disable(config: Path, capsys):
    return run(["disable-drafts", "--config", str(config)], capsys)


def test_disable_drafts_flips_notify_to_off_and_keeps_the_rest(tmp_path, capsys):
    config = tmp_path / "config.yaml"
    original = b"# top\nproject:\n  name: x\nfeedback:\n  enabled: false  # c\n  drafts: notify  # keep me\n  repo: a/b\n"
    config.write_bytes(original)
    code, out, _ = _disable(config, capsys)
    assert code == 0
    assert "notify -> off" in out
    assert config.read_bytes() == original.replace(b"drafts: notify", b"drafts: off")


def test_disable_drafts_keeps_crlf(tmp_path, capsys):
    config = tmp_path / "config.yaml"
    original = b"feedback:\r\n  drafts: quiet\r\n"
    config.write_bytes(original)
    assert _disable(config, capsys)[0] == 0
    assert config.read_bytes() == b"feedback:\r\n  drafts: off\r\n"


def test_disable_drafts_inserts_when_the_key_or_block_is_absent(tmp_path, capsys):
    no_key = tmp_path / "a.yaml"
    no_key.write_bytes(b"feedback:\n  repo: a/b\n")
    code, out, _ = _disable(no_key, capsys)
    assert code == 0
    assert "unset -> off" in out
    assert no_key.read_bytes() == b"feedback:\n  drafts: off\n  repo: a/b\n"
    no_block = tmp_path / "b.yaml"
    no_block.write_bytes(b"project:\n  name: demo\n")
    assert _disable(no_block, capsys)[0] == 0
    assert no_block.read_bytes() == b"project:\n  name: demo\nfeedback:\n  drafts: off\n"


def test_disable_drafts_missing_config_exits_1(tmp_path, capsys):
    assert _disable(tmp_path / "none.yaml", capsys)[0] == 1


@pytest.mark.skipif(fd.yaml is None, reason="needs PyYAML to check the result")
def test_disable_drafts_indented_comment_line_does_not_set_the_indent(tmp_path, capsys):
    config = tmp_path / "config.yaml"
    config.write_bytes(b"feedback:\n  # a note indented less than the children\n    repo: a/b\n")
    assert _disable(config, capsys)[0] == 0
    assert config.read_bytes() == b"feedback:\n    drafts: off\n  # a note indented less than the children\n    repo: a/b\n"
    assert fd.yaml.safe_load(config.read_bytes())["feedback"]["drafts"] is False


@pytest.mark.skipif(fd.yaml is None, reason="needs PyYAML to check the result")
def test_disable_drafts_column_zero_comment_inside_the_block_adds_no_duplicate_key(tmp_path, capsys):
    config = tmp_path / "config.yaml"
    config.write_bytes(b"feedback:\n  repo: a/b\n# a note at column 0\n  drafts: notify\n")
    assert _disable(config, capsys)[0] == 0
    assert config.read_bytes() == b"feedback:\n  repo: a/b\n# a note at column 0\n  drafts: off\n"
    assert config.read_bytes().count(b"drafts:") == 1


@pytest.mark.parametrize("quoted", [b'"notify"', b"'quiet'"])
def test_disable_drafts_replaces_a_quoted_value(tmp_path, capsys, quoted):
    config = tmp_path / "config.yaml"
    config.write_bytes(b"feedback:\n  drafts: " + quoted + b"\n")
    assert _disable(config, capsys)[0] == 0
    assert config.read_bytes() == b"feedback:\n  drafts: off\n"


def test_disable_drafts_is_idempotent(tmp_path, capsys):
    config = tmp_path / "config.yaml"
    config.write_bytes(b'feedback:\n  drafts: notify\n  enabled: "true"\n')
    assert _disable(config, capsys)[0] == 0
    first = config.read_bytes()
    code, out, _ = _disable(config, capsys)
    assert code == 0
    assert "off -> off" in out
    assert config.read_bytes() == first
    quoted = tmp_path / "q.yaml"
    quoted.write_bytes(b'feedback:\n  drafts: "off"\n')
    assert _disable(quoted, capsys)[0] == 0
    assert quoted.read_bytes() == b'feedback:\n  drafts: "off"\n'


@pytest.mark.skipif(fd.yaml is None, reason="needs PyYAML to read the config back")
def test_disable_drafts_round_trips_through_the_config_loader(tmp_path, capsys):
    import config_loader

    config = tmp_path / "config.yaml"
    config.write_bytes(b"project:\n  name: demo\nfeedback:\n  drafts: notify\n")
    assert config_loader.get_feedback_config(fd.yaml.safe_load(config.read_bytes()))["drafts"] == "notify"
    assert _disable(config, capsys)[0] == 0
    assert config_loader.get_feedback_config(fd.yaml.safe_load(config.read_bytes()))["drafts"] == "off"


@pytest.mark.skipif(fd.yaml is None, reason="needs PyYAML to check the result")
def test_disable_drafts_never_writes_a_config_that_would_not_parse(tmp_path, capsys):
    config = tmp_path / "config.yaml"
    original = b"feedback:\n  - one\n  - two\n"
    config.write_bytes(original)
    code, out, err = _disable(config, capsys)
    assert code == 1
    assert "-> off" not in out
    assert len(err.strip().splitlines()) == 1
    assert config.read_bytes() == original


def _can_symlink(tmp_path: Path) -> bool:
    probe = tmp_path / "probe-link"
    try:
        probe.symlink_to(tmp_path)
    except (OSError, NotImplementedError):
        return False
    probe.unlink()
    return True


def test_writes_keep_a_symlink_and_change_its_target(tmp_path, capsys):
    if not _can_symlink(tmp_path):
        pytest.skip("symlinks are not available here")
    real = tmp_path / "real.yaml"
    real.write_bytes(b"feedback:\n  enabled: false\n")
    link = tmp_path / "config.yaml"
    link.symlink_to(real)
    assert run(["enable-posting", "--config", str(link)], capsys)[0] == 0
    assert link.is_symlink()
    assert real.read_bytes() == b"feedback:\n  enabled: true\n"

    directory = tmp_path / "drafts"
    target = make_draft(tmp_path / "store", "2026-01-01-draft-bug-a.md", draft_id="a1")
    directory.mkdir()
    linked = directory / target.name
    linked.symlink_to(target)
    assert run(["discard", "a1", "--feedback-dir", str(directory)], capsys)[0] == 0
    assert linked.is_symlink()
    assert fm_value(target, "status") == "discarded"


# ---------------------------------------------------------------- slugify (cross-pinned with the TypeScript slug table)


def test_slugify_lowercases_and_turns_punctuation_runs_into_one_hyphen():
    assert fd.slugify("Hello, World!") == "hello-world"


def test_slugify_trims_leading_and_trailing_hyphens():
    assert fd.slugify("  --A__b  ") == "a-b"


def test_slugify_cuts_to_40_characters():
    assert fd.slugify("a" * 50) == "a" * 40
    assert len(fd.slugify("a" * 50)) == 40


def test_slugify_strips_the_hyphen_a_cut_exposes():
    title = "a" * 39 + "!!!b"
    slug = fd.slugify(title)
    assert slug == "a" * 39
    assert not slug.endswith("-")


def test_slugify_turns_empty_results_into_untitled():
    assert fd.slugify("!!!") == "untitled"
    assert fd.slugify("") == "untitled"


# ---------------------------------------------------------------- constants


def test_cross_pinned_constants_are_single_line_literals():
    source = (SCRIPTS_DIR / "feedback_drafts.py").read_text(encoding="utf-8").splitlines()
    assert sum(1 for line in source if line.startswith("DRAFT_NAME_RE = re.compile(")) == 1
    assert sum(1 for line in source if line.startswith("FRONTMATTER_KEYS = (") and line.endswith(")")) == 1
    assert len(fd.FRONTMATTER_KEYS) == 14


# ---------------------------------------------------------------- list --table and sweep-list

TABLE_HEADER = "| Draft | Created | Kind | Title | Producer | Session |"
TABLE_SEPARATOR = "|---|---|---|---|---|---|"


def test_list_table_renders_one_queued_row(fdir, capsys):
    make_draft(fdir, "2026-10-12-draft-bug-helper-exit-code.md", created_at=iso(2)[:10] + "T08:00:00Z", title="Helper exits 1 on a | valid input")
    created = iso(2)[:10]
    code, out, _ = run(["list", "--table", "--feedback-dir", str(fdir)], capsys)
    assert code == 0
    lines = out.splitlines()
    assert lines[0] == "Queued (1)"
    assert lines[1] == ""
    assert lines[2] == TABLE_HEADER
    assert lines[3] == TABLE_SEPARATOR
    assert lines[4] == f"| `2026-10-12-draft-bug-helper-exit-code.md` | {created} | bug | Helper exits 1 on a \\| valid input | prompt | unknown |"
    run_this = run(["list", "--table", "--session-id", "unknown", "--feedback-dir", str(fdir)], capsys)[1]
    run_other = run(["list", "--table", "--session-id", "abc", "--feedback-dir", str(fdir)], capsys)[1]
    assert run_this.splitlines()[4].endswith("| this session |")
    assert run_other.splitlines()[4].endswith("| other session |")


def _session_row(fdir, capsys, *extra):
    make_draft(fdir, "2026-10-12-draft-bug-helper-exit-code.md")
    return run(["list", "--table", *extra, "--feedback-dir", str(fdir)], capsys)[1].splitlines()[4]


def test_list_table_session_cell_is_unknown_without_flag_or_variable(fdir, capsys):
    assert _session_row(fdir, capsys).endswith("| unknown |")


def test_list_table_reads_the_variable_when_the_flag_is_absent(fdir, capsys, monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "unknown")
    assert _session_row(fdir, capsys).endswith("| this session |")


def test_list_table_variable_that_differs_gives_other_session(fdir, capsys, monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "abc")
    assert _session_row(fdir, capsys).endswith("| other session |")


def test_list_table_flag_outranks_the_variable(fdir, capsys, monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "abc")
    assert _session_row(fdir, capsys, "--session-id", "unknown").endswith("| this session |")


def test_list_table_empty_variable_gives_unknown(fdir, capsys, monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "")
    assert _session_row(fdir, capsys).endswith("| unknown |")


def test_list_table_orders_expired_after_queued_and_newest_first(fdir, capsys):
    make_draft(fdir, "2026-01-01-draft-bug-older.md", draft_id="a", created_at=iso(5), title="Older queued")
    make_draft(fdir, "2026-01-01-draft-bug-newer.md", draft_id="b", created_at=iso(1), title="Newer queued")
    make_draft(fdir, "2026-01-01-draft-bug-stale.md", draft_id="c", created_at=iso(40), title="Stale one")
    code, out, _ = run(["list", "--table", "--feedback-dir", str(fdir)], capsys)
    assert code == 0
    assert out.index("Queued (2)") < out.index("Expired (1)")
    assert out.index("newer.md") < out.index("older.md") < out.index("stale.md")
    assert "Discarded" not in out


def test_list_table_with_no_drafts_says_so(fdir, capsys):
    code, out, _ = run(["list", "--table", "--feedback-dir", str(fdir)], capsys)
    assert code == 0
    assert out.strip() == f"No model drafts found in {fdir}."


def test_sweep_list_prints_candidate_fields_and_summary(fdir, capsys):
    draft = fdir / "2026-10-01-bug-posted-one.md"
    draft.write_text("hand written\n", encoding="utf-8")
    (fdir / "2026-10-01-bug-posted-one.md.posted").write_text("posted: 2026-10-02\nurl: https://example.test/issues/7\nroute: issue\n", encoding="utf-8")
    code, out, _ = run(["sweep-list", "--feedback-dir", str(fdir)], capsys)
    assert code == 0
    lines = out.splitlines()
    assert lines[0] == str(draft)
    assert lines[1] == "  posted: 2026-10-02"
    assert lines[2] == "  url: https://example.test/issues/7"
    assert lines[3] == "  route: issue"
    assert lines[-1] == "1 draft(s) already posted are eligible to archive."


def test_sweep_list_reports_orphan_and_moves_nothing(fdir, capsys):
    orphan = fdir / "2026-10-01-bug-gone.md.posted"
    orphan.write_text("posted: 2026-10-02\n", encoding="utf-8")
    (fdir / "2026-10-03-bug-unposted.md").write_text("no sidecar\n", encoding="utf-8")
    before = {p.name: p.read_bytes() for p in fdir.rglob("*")}
    code, out, _ = run(["sweep-list", "--feedback-dir", str(fdir)], capsys)
    after = {p.name: p.read_bytes() for p in fdir.rglob("*")}
    assert code == 0
    assert before == after
    assert f"orphan sidecar (left in place): {orphan}" in out
    assert out.splitlines()[-1] == "No posted drafts to archive."


def test_sweep_list_never_lists_a_model_draft(fdir, capsys):
    draft = make_draft(fdir, "2026-10-01-draft-bug-model.md", title="A model draft")
    (fdir / (draft.name + ".posted")).write_text("posted: 2026-10-02\nurl: u\nroute: issue\n", encoding="utf-8")
    code, out, _ = run(["sweep-list", "--feedback-dir", str(fdir)], capsys)
    assert code == 0
    assert str(draft) not in out
    assert "orphan" not in out
    assert out.splitlines()[-1] == "No posted drafts to archive."


# ---------------------------------------------------------------- blocked sidecar

LEAKY_LINE = "The report quotes secret.person@example.test in full."
BLOCKED_LINES = [
    ("git-remote", "Clone it from git@github.example:team/repo.git first."),
    ("absolute-path", r"It failed under C:\Users\someone\project."),
    ("email", LEAKY_LINE),
    ("handle", "Thanks to @someone-private for the report."),
]


def make_promoted(directory: Path, name: str = "2026-11-18-bug-leaky.md", line: str = LEAKY_LINE) -> Path:
    """A promoted draft: a standard draft with no frontmatter, as `promote` writes it."""
    path = directory / name
    path.write_bytes(f"### What happened\n\n{line}\n\n{fd.PROVENANCE_LINE}\n".encode())
    return path


def mark(draft: Path, capsys, *, block_class: str = "email", line: str = "3", route: str = "issue"):
    return run(["mark-blocked", "--draft", str(draft), "--class", block_class, "--line", line, "--route", route], capsys)


def sidecar_of(draft: Path) -> Path:
    return draft.with_name(draft.name + ".blocked")


def test_mark_blocked_writes_exactly_date_class_line_route_and_no_matched_text(fdir, capsys):
    draft = make_promoted(fdir)
    code, out, _ = mark(draft, capsys)
    assert code == 0
    assert str(sidecar_of(draft)) in out
    lines = sidecar_of(draft).read_text(encoding="utf-8").splitlines()
    assert [line.split(":", 1)[0] for line in lines] == ["blocked", "class", "line", "route"]
    assert re.fullmatch(r"blocked: \d{4}-\d{2}-\d{2}", lines[0])
    assert lines[1:] == ["class: email", "line: 3", "route: issue"]
    text = sidecar_of(draft).read_text(encoding="utf-8")
    assert "secret" not in text and "example.test" not in text and "@" not in text


@pytest.mark.parametrize(("block_class", "line"), BLOCKED_LINES)
def test_mark_blocked_takes_every_class_prepare_post_can_print(fdir, capsys, block_class, line):
    draft = make_promoted(fdir, line=line)
    hit = fd.scan_post_bytes(draft.read_bytes(), "owner/repo")
    assert hit is not None and hit[0] == block_class
    code, _, _ = mark(draft, capsys, block_class=hit[0], line=str(hit[1]), route="comment")
    assert code == 0
    assert f"class: {block_class}" in sidecar_of(draft).read_text(encoding="utf-8")


def test_mark_blocked_leaves_the_draft_untouched(fdir, capsys):
    draft = make_promoted(fdir)
    before = draft.read_bytes()
    mark(draft, capsys)
    assert draft.read_bytes() == before
    assert sorted(p.name for p in fdir.iterdir()) == [draft.name, draft.name + ".blocked"]


def test_mark_blocked_refuses_a_missing_draft_a_model_draft_and_a_line_below_one(fdir, capsys):
    code, _, err = mark(fdir / "2026-11-18-bug-gone.md", capsys)
    assert code == 1 and "draft not found" in err
    model = make_draft(fdir, "2026-11-18-draft-bug-model.md")
    code, _, err = mark(model, capsys)
    assert code == 1 and "never a model draft" in err
    assert not sidecar_of(model).exists()
    draft = make_promoted(fdir)
    code, _, err = mark(draft, capsys, line="0")
    assert code == 1 and "--line must be 1 or more" in err
    assert not sidecar_of(draft).exists()


@pytest.mark.parametrize("argv", [["--class", "password"], ["--route", "pull-request"]])
def test_mark_blocked_rejects_a_class_or_route_outside_the_fixed_sets(fdir, capsys, argv):
    draft = make_promoted(fdir)
    base = {"--class": "email", "--route": "issue"}
    base[argv[0]] = argv[1]
    with pytest.raises(SystemExit) as raised:
        fd.main(["mark-blocked", "--draft", str(draft), "--line", "3", "--class", base["--class"], "--route", base["--route"]])
    assert raised.value.code == 2
    capsys.readouterr()
    assert not sidecar_of(draft).exists()


def test_mark_blocked_again_replaces_the_record_and_clears_an_earlier_dismissal(fdir, capsys):
    draft = make_promoted(fdir)
    mark(draft, capsys)
    run(["dismiss-blocked", "--draft", str(draft)], capsys)
    assert fd.count_blocked(fdir) == 0
    mark(draft, capsys, block_class="handle", line="7", route="comment")
    text = sidecar_of(draft).read_text(encoding="utf-8")
    assert "dismissed" not in text
    assert "class: handle" in text and "line: 7" in text and "route: comment" in text
    assert fd.count_blocked(fdir) == 1


def test_dismiss_blocked_writes_dismissed_and_leaves_the_draft_in_place(fdir, capsys):
    draft = make_promoted(fdir)
    mark(draft, capsys)
    before = draft.read_bytes()
    code, out, _ = run(["dismiss-blocked", "--draft", str(draft)], capsys)
    assert code == 0
    assert out.startswith("dismissed ")
    assert draft.read_bytes() == before
    lines = sidecar_of(draft).read_text(encoding="utf-8").splitlines()
    assert [line.split(":", 1)[0] for line in lines] == ["blocked", "class", "line", "route", "dismissed"]
    assert re.fullmatch(r"dismissed: \d{4}-\d{2}-\d{2}", lines[-1])
    assert sum(1 for line in lines if line.startswith("dismissed:")) == 1


def test_dismiss_blocked_is_idempotent_and_exits_1_without_a_record(fdir, capsys):
    draft = make_promoted(fdir)
    code, _, err = run(["dismiss-blocked", "--draft", str(draft)], capsys)
    assert code == 1 and "no blocked record" in err
    mark(draft, capsys)
    run(["dismiss-blocked", "--draft", str(draft)], capsys)
    once = sidecar_of(draft).read_bytes()
    code, out, _ = run(["dismiss-blocked", "--draft", str(draft)], capsys)
    assert code == 0 and out.startswith("already dismissed ")
    assert sidecar_of(draft).read_bytes() == once


def test_dismiss_blocked_all_dismisses_only_the_active_drafts(fdir, capsys):
    active = make_promoted(fdir, "2026-11-18-bug-a.md")
    posted = make_promoted(fdir, "2026-11-18-bug-b.md")
    for draft in (active, posted):
        mark(draft, capsys)
    (fdir / (posted.name + ".posted")).write_text("posted: 2026-11-19\nurl: u\nroute: issue\n", encoding="utf-8")
    drafts_before = {p.name: p.read_bytes() for p in (active, posted)}
    code, out, _ = run(["dismiss-blocked", "--all", "--feedback-dir", str(fdir)], capsys)
    assert code == 0 and out.strip() == "dismissed 1 blocked draft(s)"
    assert "dismissed:" in sidecar_of(active).read_text(encoding="utf-8")
    assert "dismissed:" not in sidecar_of(posted).read_text(encoding="utf-8")
    assert {p.name: p.read_bytes() for p in (active, posted)} == drafts_before


def test_dismiss_blocked_needs_exactly_one_of_draft_and_all(fdir, capsys):
    for argv in ([], ["--all", "--draft", "x"]):
        with pytest.raises(SystemExit) as raised:
            fd.main(["dismiss-blocked", "--feedback-dir", str(fdir), *argv])
        assert raised.value.code == 2
    capsys.readouterr()


def test_count_blocked_excludes_dismissed_posted_and_orphan_records_and_writes_nothing(fdir, capsys):
    counted = make_promoted(fdir, "2026-11-18-bug-counted.md")
    dismissed = make_promoted(fdir, "2026-11-18-bug-dismissed.md")
    posted = make_promoted(fdir, "2026-11-18-bug-posted.md")
    for draft in (counted, dismissed, posted):
        mark(draft, capsys)
    run(["dismiss-blocked", "--draft", str(dismissed)], capsys)
    (fdir / (posted.name + ".posted")).write_text("posted: 2026-11-19\nurl: u\nroute: issue\n", encoding="utf-8")
    (fdir / "2026-11-18-bug-gone.md.blocked").write_text("blocked: 2026-11-18\nclass: email\nline: 1\nroute: issue\n", encoding="utf-8")
    before = {p.name: p.read_bytes() for p in fdir.iterdir()}
    assert fd.count_blocked(fdir) == 1
    assert {p.name: p.read_bytes() for p in fdir.iterdir()} == before


def test_count_blocked_on_an_absent_directory_is_zero(tmp_path):
    assert fd.count_blocked(tmp_path / "missing") == 0


def test_blocked_records_equal_blocked_list_all_json_and_write_nothing(fdir, capsys):
    active = make_promoted(fdir, "2026-11-18-bug-active.md")
    dismissed = make_promoted(fdir, "2026-11-18-bug-dismissed.md")
    posted = make_promoted(fdir, "2026-11-18-bug-posted.md")
    orphan = make_promoted(fdir, "2026-11-18-bug-orphan.md")
    for draft, block_class, line in ((active, "email", "3"), (dismissed, "handle", "7"), (posted, "git-remote", "5"), (orphan, "email", "1")):
        mark(draft, capsys, block_class=block_class, line=line)
    run(["dismiss-blocked", "--draft", str(dismissed)], capsys)
    (fdir / (posted.name + ".posted")).write_text("posted: 2026-11-19\nurl: u\nroute: issue\n", encoding="utf-8")
    orphan.unlink()
    before = {p.name: p.read_bytes() for p in fdir.iterdir()}
    records = fd.blocked_records(fdir)
    _, out, _ = run(["blocked-list", "--all", "--json", "--feedback-dir", str(fdir)], capsys)
    assert records == json.loads(out)
    assert len(records) == 3
    assert {p.name: p.read_bytes() for p in fdir.iterdir()} == before
    assert fd.blocked_records(fdir.parent / "missing") == []


def test_blocked_list_shows_active_drafts_and_all_adds_dismissed_and_posted(fdir, capsys):
    active = make_promoted(fdir, "2026-11-18-bug-a.md")
    dismissed = make_promoted(fdir, "2026-11-18-bug-b.md")
    posted = make_promoted(fdir, "2026-11-18-bug-c.md")
    for draft in (active, dismissed, posted):
        mark(draft, capsys, route="comment")
    run(["dismiss-blocked", "--draft", str(dismissed)], capsys)
    (fdir / (posted.name + ".posted")).write_text("posted: 2026-11-19\nurl: u\nroute: issue\n", encoding="utf-8")
    code, out, _ = run(["blocked-list", "--feedback-dir", str(fdir)], capsys)
    assert code == 0
    rows = out.splitlines()
    assert len(rows) == 1
    cells = rows[0].split("\t")
    assert cells[0] == str(active) and cells[1:5] == ["blocked", "email", "line 3", "comment"]
    code, out, _ = run(["blocked-list", "--all", "--feedback-dir", str(fdir)], capsys)
    assert [row.split("\t")[1] for row in out.splitlines()] == ["blocked", "dismissed", "posted"]
    assert "secret" not in out


def test_blocked_list_json_carries_the_sidecar_keys_and_no_matched_text(fdir, capsys):
    draft = make_promoted(fdir)
    mark(draft, capsys)
    code, out, _ = run(["blocked-list", "--json", "--feedback-dir", str(fdir)], capsys)
    assert code == 0
    records = json.loads(out)
    assert len(records) == 1
    record = records[0]
    assert record["draft"] == str(draft)
    assert (record["class"], record["line"], record["route"], record["dismissed"], record["posted"]) == ("email", "3", "issue", "", False)
    assert "secret" not in out


def test_blocked_list_says_so_when_nothing_is_blocked_and_writes_nothing(fdir, capsys):
    draft = make_promoted(fdir)
    before = {p.name: p.read_bytes() for p in fdir.iterdir()}
    code, out, _ = run(["blocked-list", "--feedback-dir", str(fdir)], capsys)
    assert code == 0 and out.strip() == "no blocked drafts"
    assert {p.name: p.read_bytes() for p in fdir.iterdir()} == before
    assert draft.exists()


# ---------------------------------------------------------------- blocked drafts in list and sweep-list


def blocked_promoted(directory: Path, capsys, draft_id: str, name: str) -> "tuple[Path, Path]":
    """A model draft, promoted by the real `promote`, then marked blocked by the real `mark-blocked`.

    Returns (model draft, promoted file). The title carries `name`, so each call promotes to its own file.
    """
    model = make_draft(directory, f"2026-11-18-draft-bug-{name}.md", draft_id=draft_id, title=f"Blocked {name}")
    code, out, _ = run(["promote", draft_id, "--feedback-dir", str(directory)], capsys)
    assert code == 0
    promoted = Path(out.strip())
    assert mark(promoted, capsys)[0] == 0
    return model, promoted


def post_as_comment(promoted: Path) -> Path:
    """What a comment-route post leaves: a comment draft named by `feedback_post`, and a `.posted` sidecar on it."""
    import feedback_post

    comment = promoted.with_name(feedback_post._comment_draft_name(42, promoted))
    comment.write_text("comment body\n", encoding="utf-8")
    feedback_post._marker_path(comment).write_text("posted: 2026-11-19\nurl: u\nroute: comment\n", encoding="utf-8")
    return comment


def test_list_table_groups_a_blocked_promoted_draft_after_queued(fdir, capsys):
    make_draft(fdir, "2026-01-01-draft-bug-q.md", draft_id="q1", title="Queued one")
    make_draft(fdir, "2026-01-01-draft-bug-stale.md", draft_id="s1", created_at=iso(40), title="Stale one")
    model, _ = blocked_promoted(fdir, capsys, "b1", "leaky")
    code, out, _ = run(["list", "--table", "--all", "--feedback-dir", str(fdir)], capsys)
    assert code == 0
    assert out.index("Queued (1)") < out.index("Blocked by the privacy check (1)") < out.index("Expired (1)")
    assert out.index("Blocked by the privacy check (1)") < out.index(f"`{model.name}`") < out.index("Expired (1)")
    assert "Promoted" not in out


def test_list_json_reports_a_blocked_promoted_draft_with_status_blocked_and_unchanged_keys(fdir, capsys):
    make_draft(fdir, "2026-01-01-draft-bug-q.md", draft_id="q1", title="Queued one")
    model, _ = blocked_promoted(fdir, capsys, "b1", "leaky")
    on_disk = model.read_bytes()
    code, out, _ = run(["list", "--json", "--feedback-dir", str(fdir)], capsys)
    assert code == 0
    items = {item["draft_id"]: item for item in json.loads(out)}
    assert {key: item["status"] for key, item in items.items()} == {"q1": "queued", "b1": "blocked"}
    assert list(items["b1"]) == [*fd.FRONTMATTER_KEYS, "path"]
    assert model.read_bytes() == on_disk
    assert fm_value(model, "status") == "promoted"


def test_list_drops_a_blocked_draft_once_dismissed_or_posted(fdir, capsys):
    _, kept = blocked_promoted(fdir, capsys, "k1", "kept")
    _, dismissed = blocked_promoted(fdir, capsys, "d1", "dismissed")
    _, posted = blocked_promoted(fdir, capsys, "p1", "posted")
    _, commented = blocked_promoted(fdir, capsys, "c1", "commented")
    assert fd.count_blocked(fdir) == 4
    assert run(["dismiss-blocked", "--draft", str(dismissed)], capsys)[0] == 0
    (fdir / (posted.name + ".posted")).write_text("posted: 2026-11-19\nurl: u\nroute: issue\n", encoding="utf-8")
    post_as_comment(commented)
    _, out, _ = run(["list", "--json", "--feedback-dir", str(fdir)], capsys)
    assert {item["draft_id"]: item["status"] for item in json.loads(out)} == {"k1": "blocked"}
    _, out_all, _ = run(["list", "--json", "--all", "--feedback-dir", str(fdir)], capsys)
    assert {item["draft_id"]: item["status"] for item in json.loads(out_all)} == {"k1": "blocked", "d1": "promoted", "p1": "promoted", "c1": "promoted"}
    _, table, _ = run(["list", "--table", "--feedback-dir", str(fdir)], capsys)
    assert "Blocked by the privacy check (1)" in table
    assert fd.count_blocked(fdir) == 1
    assert kept.is_file()


def test_blocked_list_counts_a_comment_route_post_as_posted(fdir, capsys):
    import feedback_post

    _, promoted = blocked_promoted(fdir, capsys, "c1", "commented")
    assert fd.count_blocked(fdir) == 1
    assert fd.was_posted(promoted) is False
    post_as_comment(promoted)
    assert fd.was_posted(promoted) is True
    assert feedback_post._was_posted(promoted) is True
    assert fd.count_blocked(fdir) == 0
    code, out, _ = run(["blocked-list", "--feedback-dir", str(fdir)], capsys)
    assert code == 0 and out.strip() == "no blocked drafts"
    _, out_all, _ = run(["blocked-list", "--all", "--feedback-dir", str(fdir)], capsys)
    assert [row.split("\t")[1] for row in out_all.splitlines()] == ["posted"]


def test_was_posted_reads_both_comment_draft_names(fdir, capsys):
    import feedback_post

    _, current = blocked_promoted(fdir, capsys, "n1", "current")
    _, older = blocked_promoted(fdir, capsys, "o1", "older")
    _, other = blocked_promoted(fdir, capsys, "x1", "other")
    # The current name keeps the promoted file's date and puts the issue number after it.
    name = feedback_post._comment_draft_name(42, current)
    assert name == f"{current.stem[:10]}-comment-42-{current.stem[11:]}.md"
    (fdir / (name + ".posted")).write_text("posted: 2026-11-19\nurl: u\nroute: comment\n", encoding="utf-8")
    # A post made before the rename put a date and the issue number in front of the whole stem.
    (fdir / f"2026-11-20-comment-42-{older.stem}.md.posted").write_text("posted: 2026-11-20\nurl: u\nroute: comment\n", encoding="utf-8")
    assert fd.was_posted(current) is True and fd.was_posted(older) is True
    # Neither sidecar belongs to the third draft.
    assert fd.was_posted(other) is False


def test_sweep_list_names_a_blocked_sidecar_and_reports_an_orphan_one(fdir, capsys):
    _, posted = blocked_promoted(fdir, capsys, "p1", "posted")
    (fdir / (posted.name + ".posted")).write_text("posted: 2026-11-19\nurl: https://example.test/issues/9\nroute: issue\n", encoding="utf-8")
    _, gone = blocked_promoted(fdir, capsys, "g1", "gone")
    gone.unlink()
    before = {p.name: p.read_bytes() for p in fdir.iterdir()}
    code, out, _ = run(["sweep-list", "--feedback-dir", str(fdir)], capsys)
    assert code == 0
    assert {p.name: p.read_bytes() for p in fdir.iterdir()} == before
    lines = out.splitlines()
    assert lines[lines.index(str(posted)) + 4] == f"  blocked sidecar: {sidecar_of(posted)}"
    assert f"orphan sidecar (left in place): {sidecar_of(gone)}" in lines
    assert lines[-1] == "1 draft(s) already posted are eligible to archive."
