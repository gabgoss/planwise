"""Tests for atomic_replace.py, and a ratchet against bare replace, rename and
move calls in the shipped scripts.

A replace or rename of a file that another process holds open raises
`PermissionError` on Windows. The shipped helpers retry it. A bare call does
not, so the ratchet fails on every bare call outside `atomic_replace.py`."""
import ast
import errno
import os
import stat
import sys
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import artifact_upgrade
import atomic_replace
import auto_run
import backlog_index_disk
import feedback_drafts
import layout_migrate
import migrate_backlog_index
import migrate_backlog_support
import plan_chain
import reconcile_common
import resolve_anchor
import token_saver_writeback
import update_backlog
import upgrade_apply

HELPER = "atomic_replace.py"
OS_CALLS = ("replace", "rename", "renames")
MODULE_LEVEL = "<module>"

# (file, enclosing function) -> number of bare calls still there. It is empty, and it
# stays empty: move a new call onto atomic_replace and add no entry here.
KNOWN_HITS: dict = {}


def _module_names(tree: ast.AST, module: str) -> set:
    """Every name `import` binds to `module`. `import os.path` binds `os` too."""
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == module or (alias.name.startswith(module + ".") and not alias.asname):
                    names.add(alias.asname or module)
    return names


def _imported_names(tree: ast.AST, module: str, wanted: tuple) -> set:
    """Every name `from module import ...` binds to one of `wanted`."""
    return {
        alias.asname or alias.name
        for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module == module
        for alias in node.names if alias.name in wanted
    }


class _BareCalls(ast.NodeVisitor):
    """Collect the enclosing function of every bare replace, rename or move."""

    def __init__(self, tree: ast.AST):
        self.os_names = _module_names(tree, "os")
        self.shutil_names = _module_names(tree, "shutil")
        self.pathlib_names = _module_names(tree, "pathlib")
        self.path_classes = _imported_names(tree, "pathlib", ("Path",))
        # names that stand for one of the functions, so a call through them counts too
        self.aliases = _imported_names(tree, "os", OS_CALLS) | _imported_names(tree, "shutil", ("move",))
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Attribute) and self._module_call(node.value):
                self.aliases.update(target.id for target in node.targets if isinstance(target, ast.Name))
        self.scope, self.hits = [], []
        self.visit(tree)

    def _hit(self):
        self.hits.append(".".join(self.scope) or MODULE_LEVEL)

    def _scoped(self, node):
        self.scope.append(node.name)
        self.generic_visit(node)
        self.scope.pop()

    visit_FunctionDef = visit_AsyncFunctionDef = visit_ClassDef = _scoped

    def visit_ImportFrom(self, node):
        wanted = OS_CALLS if node.module == "os" else ("move",) if node.module == "shutil" else ()
        for alias in node.names:
            if alias.name in wanted:
                self._hit()

    def _module_call(self, node) -> bool:
        """`os.replace`, `os.rename`, `os.renames` or `shutil.move`, called or only referenced."""
        if not isinstance(node.value, ast.Name):
            return False
        if node.value.id in self.os_names:
            return node.attr in OS_CALLS
        return node.value.id in self.shutil_names and node.attr == "move"

    def visit_Attribute(self, node):
        if self._module_call(node):
            self._hit()
        self.generic_visit(node)

    def _path_class(self, node) -> bool:
        """`Path` or `pathlib.Path` itself, as in `Path.replace(src, dst)`."""
        if isinstance(node, ast.Name):
            return node.id in self.path_classes
        return (isinstance(node, ast.Attribute) and node.attr == "Path"
                and isinstance(node.value, ast.Name) and node.value.id in self.pathlib_names)

    def visit_Call(self, node):
        """A call through an alias, `Path.replace(src, dst)`, or a path's own `replace` or
        `rename`: one argument, or only `target=`. `str.replace` takes two, so it never
        matches."""
        func = node.func
        if isinstance(func, ast.Name) and func.id in self.aliases:
            self._hit()
        elif isinstance(func, ast.Attribute) and func.attr in ("replace", "rename") and not self._module_call(func):
            keywords = [keyword.arg for keyword in node.keywords]
            one_target = (len(node.args) == 1 and not keywords) or (not node.args and keywords == ["target"])
            if one_target or self._path_class(func.value):
                self._hit()
        self.generic_visit(node)


def bare_calls(source: str) -> list:
    return _BareCalls(ast.parse(source)).hits


def scan_scripts() -> tuple:
    """(Counter of (file, function) hits, number of files read)."""
    found, files = Counter(), 0
    for path in sorted(SCRIPTS.glob("*.py")):
        if path.name == HELPER:
            continue
        files += 1
        for function in bare_calls(path.read_text(encoding="utf-8")):
            found[(path.name, function)] += 1
    return found, files


def ratchet_problems(found, known: dict, files: int) -> list:
    if not files:
        return ["the scan read 0 files, so it proves nothing"]
    problems = []
    for key in sorted(set(found) | set(known)):
        where = f"{key[0]} {key[1]}"
        if key not in known:
            problems.append(f"{where}: {found[key]} bare call(s); use atomic_replace")
        elif key not in found:
            problems.append(f"{where}: stale entry, no bare call left; delete it from KNOWN_HITS")
        elif found[key] != known[key]:
            problems.append(f"{where}: {found[key]} bare call(s), KNOWN_HITS says {known[key]}")
    return problems


# ---------------------------------------------------------------------------
# The ratchet
# ---------------------------------------------------------------------------

def test_no_new_bare_replace_rename_or_move_in_the_shipped_scripts():
    found, files = scan_scripts()
    assert ratchet_problems(found, KNOWN_HITS, files) == []


@pytest.mark.parametrize("found,files,message", [
    ({("a.py", "f"): 1, ("b.py", "g"): 1}, 2, "b.py g: 1 bare call(s); use atomic_replace"),
    ({}, 2, "a.py f: stale entry, no bare call left; delete it from KNOWN_HITS"),
    ({("a.py", "f"): 2}, 2, "a.py f: 2 bare call(s), KNOWN_HITS says 1"),
    ({("a.py", "f"): 1}, 0, "the scan read 0 files, so it proves nothing"),
])
def test_the_ratchet_fails_on_each_wrong_state(found, files, message):
    assert ratchet_problems(Counter(found), {("a.py", "f"): 1}, files) == [message]


@pytest.mark.parametrize("source", [
    "import os\nos.replace(a, b)\n",
    "import os\nos.rename(a, b)\n",
    "import os\nos.renames(a, b)\n",
    "import shutil\nshutil.move(a, b)\n",
    "import os as system\nsystem.replace(a, b)\n",
    "import shutil as files\nfiles.move(a, b)\n",
    "from os import replace\n",
    "from os import rename\n",
    "from os import renames as again\n",
    "from shutil import move\n",
    "import os\nswap = os.replace\n",
    "tmp.replace(path)\n",
    "tmp.rename(path)\n",
    "tmp.replace(target=path)\n",
    "tmp.rename(target=path)\n",
    "import os.path\nos.replace(a, b)\n",
    "from pathlib import Path\nPath.replace(a, b)\n",
    "from pathlib import Path as P\nP.rename(a, b)\n",
    "import pathlib\npathlib.Path.rename(a, b)\n",
])
def test_the_scanner_sees_each_spelling(source):
    assert len(bare_calls(source)) == 1


@pytest.mark.parametrize("source", [
    "from os import replace\nreplace(a, b)\nreplace(c, d)\n",
    "from shutil import move as shift\nshift(a, b)\nshift(c, d)\n",
    "import os\nswap = os.replace\nswap(a, b)\nswap(c, d)\n",
])
def test_the_scanner_counts_each_call_through_an_alias(source):
    assert len(bare_calls(source)) == 3  # the binding, then each call


@pytest.mark.parametrize("source", [
    'name.replace("a", "b")\n',
    'name.replace("a", "b", 1)\n',
    "stamp.replace(year=2000)\n",
    "import atomic_replace\natomic_replace.replace_retrying(a, b)\n",
    "from atomic_replace import replace_retrying\nswap = replace_retrying\nswap(a, b)\n",
])
def test_the_scanner_ignores_other_calls(source):
    assert bare_calls(source) == []


def test_the_scanner_names_the_enclosing_function():
    source = "import os\nclass C:\n    def m(self):\n        os.replace(a, b)\n"
    assert bare_calls(source) == ["C.m"]


# ---------------------------------------------------------------------------
# The helpers
# ---------------------------------------------------------------------------

@pytest.fixture
def pauses(monkeypatch):
    seen = []
    monkeypatch.setattr(atomic_replace.time, "sleep", seen.append)
    return seen


def _refusals(monkeypatch, simulated, name: str, errors: list):
    """Make `os.<name>` raise each error of `errors` in turn, then work."""
    real, calls, left = getattr(os, name), [], list(errors)

    def fake(src, dst):
        calls.append(dst)
        if left:
            raise simulated.error(left.pop(0))
        real(src, dst)
    monkeypatch.setattr(os, name, fake)
    return calls


def _pair(tmp_path):
    src, dst = tmp_path / "src.txt", tmp_path / "dst.txt"
    src.write_bytes(b"new")
    return src, dst


RETRIERS = [("replace", atomic_replace.replace_retrying), ("rename", atomic_replace.rename_retrying)]


@pytest.mark.parametrize("name,helper", RETRIERS)
def test_a_refusal_that_passes_is_retried(tmp_path, monkeypatch, simulated, pauses, name, helper):
    src, dst = _pair(tmp_path)
    calls = _refusals(monkeypatch, simulated, name, [PermissionError("held"), PermissionError("held")])
    helper(src, dst)
    assert dst.read_bytes() == b"new" and not src.exists()
    assert len(calls) == 3 and pauses == [atomic_replace.REPLACE_PAUSE] * 2


@pytest.mark.parametrize("name,helper", RETRIERS)
def test_a_refusal_on_every_try_raises_the_last_one(tmp_path, monkeypatch, simulated, pauses, name, helper):
    src, dst = _pair(tmp_path)
    errors = [PermissionError(f"held {n}") for n in range(atomic_replace.REPLACE_ATTEMPTS)]
    calls = _refusals(monkeypatch, simulated, name, errors)
    with pytest.raises(PermissionError) as caught:
        helper(src, dst)
    assert caught.value is errors[-1]
    assert len(calls) == atomic_replace.REPLACE_ATTEMPTS and len(pauses) == atomic_replace.REPLACE_ATTEMPTS - 1
    assert src.read_bytes() == b"new" and not dst.exists()


@pytest.mark.parametrize("name,helper", RETRIERS)
@pytest.mark.parametrize("error", [FileExistsError("there already"), OSError("disk")])
def test_any_other_error_is_raised_at_once(tmp_path, monkeypatch, simulated, pauses, name, helper, error):
    src, dst = _pair(tmp_path)
    calls = _refusals(monkeypatch, simulated, name, [error])
    with pytest.raises(type(error)) as caught:
        helper(src, dst)
    assert caught.value is error and len(calls) == 1 and pauses == []


def test_move_renames_and_retries(tmp_path, monkeypatch, simulated, pauses):
    src, dst = _pair(tmp_path)
    calls = _refusals(monkeypatch, simulated, "rename", [PermissionError("held")])
    atomic_replace.move_retrying(src, dst)
    assert dst.read_bytes() == b"new" and not src.exists() and len(calls) == 2


def test_move_copies_across_two_file_systems(tmp_path, monkeypatch, simulated, pauses):
    src, dst = _pair(tmp_path)

    def cross_device(_src, _dst):
        raise simulated.error(OSError(errno.EXDEV, "cross-device link"))
    monkeypatch.setattr(os, "rename", cross_device)
    atomic_replace.move_retrying(src, dst)
    assert dst.read_bytes() == b"new" and not src.exists() and pauses == []


def _across(monkeypatch, simulated, removals=None):
    """Make every rename cross two file systems. `removals` maps a file name to the errors
    that `os.remove` of it raises in turn."""
    real, left = os.remove, {name: list(errors) for name, errors in (removals or {}).items()}

    def cross_device(_src, _dst):
        raise simulated.error(OSError(errno.EXDEV, "cross-device link"))

    def remove(path, **kwargs):
        errors = left.get(Path(path).name)
        if errors:
            raise simulated.error(errors.pop(0))
        real(path, **kwargs)
    monkeypatch.setattr(os, "rename", cross_device)
    monkeypatch.setattr(os, "remove", remove)


def test_a_move_across_file_systems_retries_a_held_source_and_keeps_its_times(tmp_path, monkeypatch, simulated, pauses):
    src, dst = _pair(tmp_path)
    os.utime(src, (1_000_000_000, 1_000_000_000))
    _across(monkeypatch, simulated, {src.name: [PermissionError("held"), PermissionError("held")]})
    synced, real_fsync = [], os.fsync

    def fsync(handle):
        synced.append(src.exists())
        real_fsync(handle)
    monkeypatch.setattr(os, "fsync", fsync)
    atomic_replace.move_retrying(src, dst)
    assert dst.read_bytes() == b"new" and not src.exists() and pauses == [atomic_replace.REPLACE_PAUSE] * 2
    assert dst.stat().st_mtime == 1_000_000_000 and synced == [True]  # flushed while the source was there


def test_a_source_that_changes_while_it_is_held_is_kept(tmp_path, monkeypatch, simulated):
    src, dst = _pair(tmp_path)
    _across(monkeypatch, simulated, {src.name: [PermissionError("held")]})
    monkeypatch.setattr(atomic_replace.time, "sleep", lambda _seconds: src.write_bytes(b"newer"))
    with pytest.raises(OSError, match="changed while it was copied"):
        atomic_replace.move_retrying(src, dst)
    assert src.read_bytes() == b"newer" and not dst.exists()


@pytest.mark.parametrize("error", [PermissionError("held"), KeyboardInterrupt()])
def test_a_move_across_file_systems_that_keeps_the_source_removes_its_copy(tmp_path, monkeypatch, simulated, pauses, error):
    src, dst = _pair(tmp_path)
    _across(monkeypatch, simulated, {src.name: [error] * atomic_replace.REPLACE_ATTEMPTS})
    with pytest.raises(type(error)):
        atomic_replace.move_retrying(src, dst)
    assert src.read_bytes() == b"new" and not dst.exists()


def test_a_move_across_file_systems_never_touches_a_file_that_is_there(tmp_path, monkeypatch, simulated, pauses):
    src, dst = _pair(tmp_path)
    dst.write_bytes(b"was here")
    _across(monkeypatch, simulated)
    with pytest.raises(FileExistsError):
        atomic_replace.move_retrying(src, dst)
    assert src.read_bytes() == b"new" and dst.read_bytes() == b"was here"


@pytest.mark.parametrize("error", [KeyboardInterrupt, MemoryError])
def test_a_copy_across_file_systems_that_stops_half_way_is_removed(tmp_path, monkeypatch, simulated, error):
    src, dst = _pair(tmp_path)
    _across(monkeypatch, simulated)

    def stopped(_source, target):
        target.write(b"ha")
        raise error
    monkeypatch.setattr(atomic_replace.shutil, "copyfileobj", stopped)
    with pytest.raises(error):
        atomic_replace.move_retrying(src, dst)
    assert src.read_bytes() == b"new" and not dst.exists()


def test_an_interrupt_after_the_source_is_gone_keeps_the_copy(tmp_path, monkeypatch, simulated):
    src, dst = _pair(tmp_path)
    _across(monkeypatch, simulated)
    real = os.remove

    def removed_then_interrupted(path, **kwargs):
        real(path, **kwargs)
        raise KeyboardInterrupt
    monkeypatch.setattr(os, "remove", removed_then_interrupted)
    with pytest.raises(KeyboardInterrupt):
        atomic_replace.move_retrying(src, dst)
    assert not src.exists() and dst.read_bytes() == b"new"


def test_a_copy_that_cannot_be_removed_is_named_in_the_error(tmp_path, monkeypatch, simulated, pauses):
    src, dst = _pair(tmp_path)
    held = [PermissionError(errno.EACCES, "held")] * atomic_replace.REPLACE_ATTEMPTS
    _across(monkeypatch, simulated, {src.name: held, dst.name: held})
    with pytest.raises(PermissionError) as caught:
        atomic_replace.move_retrying(src, dst)
    assert f"a copy is left at {dst}" in caught.value.strerror
    assert src.read_bytes() == b"new" and dst.exists()


def test_move_never_copies_after_a_refusal(tmp_path, monkeypatch, simulated, pauses):
    src, dst = _pair(tmp_path)
    calls = _refusals(monkeypatch, simulated, "rename", [PermissionError("held")] * atomic_replace.REPLACE_ATTEMPTS)
    with pytest.raises(PermissionError):
        atomic_replace.move_retrying(src, dst)
    assert len(calls) == atomic_replace.REPLACE_ATTEMPTS
    assert src.read_bytes() == b"new" and not dst.exists()


def test_write_text_atomic_writes_the_text_as_given(tmp_path):
    target = tmp_path / "f.txt"
    atomic_replace.write_text_atomic(target, "one\r\ntwo\né\n")
    assert target.read_bytes() == b"one\r\ntwo\n\xc3\xa9\n"
    assert [p.name for p in tmp_path.iterdir()] == ["f.txt"]


def test_remove_retries_a_refusal(tmp_path, monkeypatch, simulated, pauses):
    target, real, calls = tmp_path / "f.txt", os.remove, []
    target.write_bytes(b"x")

    def refuse_once(path):
        calls.append(path)
        if len(calls) == 1:
            raise simulated.error(PermissionError("held"))
        real(path)
    monkeypatch.setattr(os, "remove", refuse_once)
    atomic_replace.remove_retrying(target)
    assert not target.exists() and len(calls) == 2 and pauses == [atomic_replace.REPLACE_PAUSE]


@pytest.mark.parametrize("error", [PermissionError("held"), OSError("disk"), KeyboardInterrupt()])
def test_write_text_atomic_leaves_the_target_on_a_failure(tmp_path, monkeypatch, simulated, pauses, error):
    target = tmp_path / "f.txt"
    target.write_bytes(b"live")

    def refuse(_src, _dst):
        raise simulated.error(error)
    monkeypatch.setattr(os, "replace", refuse)
    with pytest.raises(type(error)):
        atomic_replace.write_text_atomic(target, "new")
    assert target.read_bytes() == b"live" and [p.name for p in tmp_path.iterdir()] == ["f.txt"]


def test_two_writes_never_share_a_temporary_file(tmp_path, monkeypatch):
    target, seen, real = tmp_path / "f.txt", [], os.replace

    def record(src, dst):
        seen.append(src)
        real(src, dst)
    monkeypatch.setattr(os, "replace", record)
    atomic_replace.write_text_atomic(target, "one")
    atomic_replace.write_text_atomic(target, "two")
    assert len(set(seen)) == 2 and all(name.endswith(".tmp") for name in seen)
    assert target.read_bytes() == b"two"


@pytest.mark.parametrize("mode", [stat.S_IREAD | stat.S_IWRITE, stat.S_IREAD])
def test_write_text_atomic_keeps_the_mode_of_the_target(tmp_path, monkeypatch, simulated, pauses, mode):
    target = tmp_path / "f.txt"
    target.write_bytes(b"live")
    os.chmod(target, mode)
    before, carried = stat.S_IMODE(target.stat().st_mode), []

    def record(src, _dst):
        carried.append(stat.S_IMODE(os.stat(src).st_mode))
        raise simulated.error(PermissionError("held"))
    monkeypatch.setattr(os, "replace", record)
    try:
        with pytest.raises(PermissionError):
            atomic_replace.write_text_atomic(target, "new")
        assert set(carried) == {before}  # the temporary file that would land has the target's mode
        assert [p.name for p in tmp_path.iterdir()] == ["f.txt"]  # even a read-only one is removed
    finally:
        os.chmod(target, stat.S_IREAD | stat.S_IWRITE)


# ---------------------------------------------------------------------------
# The writers that go through the helpers
# ---------------------------------------------------------------------------

def _state(module):
    def write(target):
        module.save_state(target, {"history": [{"event": "init"}], "note": "é"})
        return b'{\n  "history": [\n    {\n      "event": "init"\n    }\n  ],\n  "note": "\xc3\xa9",\n  "seq": 1\n}\n'
    return write


def _ledger(target):
    resolve_anchor._write_ledger_atomically(target, {"claims": []})
    return ('{\n  "claims": []\n}\n'.replace("\n", os.linesep)).encode()


def _text(function):
    def write(target):
        function(target, "one\r\ntwo\né\n")
        return b"one\r\ntwo\n\xc3\xa9\n"
    return write


# the writers that keep the mode of the file they replace
MODE_KEEPERS = [pytest.param(_text(reconcile_common.write_text_preserving_newlines), id="reconcile_common"),
                pytest.param(_text(feedback_drafts._write), id="feedback_drafts")]
WRITERS = [pytest.param(_state(auto_run), id="auto_run"), pytest.param(_state(plan_chain), id="plan_chain"),
           pytest.param(_ledger, id="resolve_anchor"), *MODE_KEEPERS]


@pytest.mark.parametrize("write", WRITERS)
def test_a_writer_retries_a_refusal_and_leaves_no_temporary_file(tmp_path, monkeypatch, simulated, pauses, write):
    target = tmp_path / "state.json"
    target.write_bytes(b"old")
    calls = _refusals(monkeypatch, simulated, "replace", [PermissionError("held"), PermissionError("held")])
    expected = write(target)
    assert target.read_bytes() == expected
    assert len(calls) == 3 and pauses == [atomic_replace.REPLACE_PAUSE] * 2
    assert [p.name for p in tmp_path.iterdir()] == ["state.json"]


@pytest.mark.parametrize("write", WRITERS)
def test_a_writer_refused_on_every_try_raises_and_leaves_no_temporary_file(tmp_path, monkeypatch, simulated, pauses, write):
    target = tmp_path / "state.json"
    target.write_bytes(b"old")
    calls = _refusals(monkeypatch, simulated, "replace", [PermissionError("held")] * atomic_replace.REPLACE_ATTEMPTS)
    with pytest.raises(PermissionError):
        write(target)
    assert len(calls) == atomic_replace.REPLACE_ATTEMPTS and target.read_bytes() == b"old"
    assert [p.name for p in tmp_path.iterdir()] == ["state.json"]


@pytest.mark.parametrize("write", MODE_KEEPERS)
def test_a_refused_read_only_target_leaves_no_temporary_file(tmp_path, monkeypatch, simulated, pauses, write):
    target = tmp_path / "state.json"
    target.write_bytes(b"old")
    os.chmod(target, stat.S_IREAD)
    _refusals(monkeypatch, simulated, "replace", [PermissionError("read only")] * atomic_replace.REPLACE_ATTEMPTS)
    try:
        with pytest.raises(PermissionError, match="read only"):
            write(target)
        assert target.read_bytes() == b"old"
        assert [p.name for p in tmp_path.iterdir()] == ["state.json"]  # the read-only copy is removed too
    finally:
        os.chmod(target, stat.S_IREAD | stat.S_IWRITE)


def _settings(tmp_path):
    """A project settings file, and the context `write_settings` reads."""
    target = tmp_path / ".claude" / "settings.json"
    target.parent.mkdir()
    target.write_bytes(b"{}\n")
    ctx = SimpleNamespace(
        project_root=tmp_path, user_path=tmp_path / "home" / ".claude" / "settings.json",
        logs=tmp_path / "logs", project_settings=lambda name="settings.json": target.parent / name)
    return target, ctx


def test_the_settings_writer_retries_a_refusal(tmp_path, monkeypatch, simulated, pauses):
    target, ctx = _settings(tmp_path)
    calls = _refusals(monkeypatch, simulated, "replace", [PermissionError("held"), PermissionError("held")])
    assert upgrade_apply.write_settings(target, {"env": {"A": "1"}}, ctx) == 0
    assert target.read_bytes() == b'{\n  "env": {\n    "A": "1"\n  }\n}\n'
    assert len(calls) == 3 and pauses == [atomic_replace.REPLACE_PAUSE] * 2
    assert [p.name for p in target.parent.iterdir()] == ["settings.json"]


def test_the_settings_writer_reports_a_refusal_and_leaves_no_temporary_file(tmp_path, monkeypatch, simulated, pauses, capsys):
    target, ctx = _settings(tmp_path)
    calls = _refusals(monkeypatch, simulated, "replace", [PermissionError("held")] * atomic_replace.REPLACE_ATTEMPTS)
    assert upgrade_apply.write_settings(target, {"env": {"A": "1"}}, ctx) == 1
    assert "write failed for" in capsys.readouterr().out
    assert len(calls) == atomic_replace.REPLACE_ATTEMPTS and target.read_bytes() == b"{}\n"
    assert [p.name for p in target.parent.iterdir()] == ["settings.json"]


def test_the_settings_writer_reports_the_write_error_when_the_temporary_file_is_held(tmp_path, monkeypatch, simulated, pauses,
                                                                                    capsys):
    target, ctx = _settings(tmp_path)
    _refusals(monkeypatch, simulated, "replace", [PermissionError("held target")] * atomic_replace.REPLACE_ATTEMPTS)

    def held(_path, **_kwargs):
        raise simulated.error(PermissionError("held temporary file"))
    monkeypatch.setattr(os, "remove", held)
    monkeypatch.setattr(os, "unlink", held)
    assert upgrade_apply.write_settings(target, {"env": {"A": "1"}}, ctx) == 1
    assert "held target" in capsys.readouterr().out


def test_the_settings_writer_never_shares_a_temporary_file_and_keeps_the_mode(tmp_path, monkeypatch):
    target, ctx = _settings(tmp_path)
    sources, copied, real_replace, real_copymode = [], [], os.replace, atomic_replace.shutil.copymode

    def record(src, dst):
        sources.append(os.fspath(src))
        real_replace(src, dst)

    def record_mode(src, dst):
        copied.append((os.fspath(src), os.fspath(dst)))
        real_copymode(src, dst)
    monkeypatch.setattr(os, "replace", record)
    monkeypatch.setattr(atomic_replace.shutil, "copymode", record_mode)
    assert upgrade_apply.write_settings(target, {"a": 1}, ctx) == 0
    assert upgrade_apply.write_settings(target, {"a": 2}, ctx) == 0
    assert len(set(sources)) == 2
    assert copied == [(os.fspath(target), source) for source in sources]


def test_the_settings_pre_image_is_created_for_its_owner_only(tmp_path, monkeypatch):
    target, ctx = _settings(tmp_path)
    modes, real = {}, os.open

    def record(path, flags, mode=0o777, **kwargs):
        modes[os.path.basename(path)] = mode
        return real(path, flags, mode, **kwargs)
    monkeypatch.setattr(os, "open", record)
    assert upgrade_apply.write_settings(target, {"a": 1}, ctx) == 0
    backups = list(ctx.logs.glob("*.bak"))
    assert [p.read_bytes() for p in backups] == [b"{}\n"]
    assert modes[backups[0].name] == 0o600


def test_discard_temp_removes_a_file_whose_mode_cannot_change(tmp_path, monkeypatch, simulated):
    target = tmp_path / "f.tmp"
    target.write_bytes(b"x")

    def refuse(*_args, **_kwargs):
        raise simulated.error(PermissionError("no chmod here"))
    monkeypatch.setattr(os, "chmod", refuse)
    atomic_replace.discard_temp(target)
    assert not target.exists()


def _anchored(tmp_path):
    """One file to edit and one to rename."""
    edited, source = tmp_path / "a.md", tmp_path / "b.md"
    edited.write_bytes(b"one\n")
    source.write_bytes(b"two\n")
    edits = [reconcile_common.AnchoredEdit(edited, "one", "1")]
    return edits, source, tmp_path / "c.md"


def test_an_anchored_rename_retries_a_refusal(tmp_path, monkeypatch, simulated, pauses):
    edits, source, renamed = _anchored(tmp_path)
    calls = _refusals(monkeypatch, simulated, "rename", [PermissionError("held"), PermissionError("held")])
    reconcile_common.apply_anchored_edits(edits, [reconcile_common.Rename(source, renamed)])
    assert renamed.read_bytes() == b"two\n" and len(calls) == 3
    assert pauses == [atomic_replace.REPLACE_PAUSE] * 2
    assert sorted(p.name for p in tmp_path.iterdir()) == ["a.md", "c.md"]


def test_an_anchored_rename_refused_on_every_try_rolls_back(tmp_path, monkeypatch, simulated, pauses):
    edits, source, renamed = _anchored(tmp_path)
    calls = _refusals(monkeypatch, simulated, "rename", [PermissionError("held")] * atomic_replace.REPLACE_ATTEMPTS)
    with pytest.raises(PermissionError):
        reconcile_common.apply_anchored_edits(edits, [reconcile_common.Rename(source, renamed)])
    assert len(calls) == atomic_replace.REPLACE_ATTEMPTS
    assert (tmp_path / "a.md").read_bytes() == b"one\n" and source.read_bytes() == b"two\n"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["a.md", "b.md"]


def test_an_anchored_rollback_rename_retries_a_refusal(tmp_path, monkeypatch, simulated, pauses):
    edits, source, renamed = _anchored(tmp_path)
    other = tmp_path / "d.md"
    other.write_bytes(b"three\n")
    real, errors = os.rename, [None, OSError("disk"), PermissionError("held")]

    def fake(src, dst):
        error = errors.pop(0) if errors else None
        if error:
            raise simulated.error(error)
        real(src, dst)
    monkeypatch.setattr(os, "rename", fake)
    with pytest.raises(OSError, match="disk"):
        reconcile_common.apply_anchored_edits(
            edits, [reconcile_common.Rename(source, renamed), reconcile_common.Rename(other, tmp_path / "e.md")])
    assert source.read_bytes() == b"two\n" and other.read_bytes() == b"three\n"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["a.md", "b.md", "d.md"]


def _index_files(tmp_path):
    """One index file that exists, one the write adds, and one it removes."""
    hub, new, stale = tmp_path / "hub.md", tmp_path / "new.md", tmp_path / "stale.md"
    hub.write_bytes(b"old hub\n")
    stale.write_bytes(b"stale\n")
    return {hub: "new hub\n", new: "shard\n"}, [stale]


def _names(folder):
    return sorted(p.name for p in folder.iterdir())


def test_the_index_writer_retries_a_refused_replace(tmp_path, monkeypatch, simulated, pauses):
    write, delete = _index_files(tmp_path)
    calls = _refusals(monkeypatch, simulated, "replace", [PermissionError("held"), PermissionError("held")])
    backlog_index_disk._atomic_write_files(write, delete)
    assert len(calls) == 4 and pauses == [atomic_replace.REPLACE_PAUSE] * 2
    assert _names(tmp_path) == ["hub.md", "new.md"] and (tmp_path / "hub.md").read_bytes() == b"new hub\n"


def test_the_index_writer_retries_a_refused_delete(tmp_path, monkeypatch, simulated, pauses):
    write, delete = _index_files(tmp_path)
    real, left = os.remove, [PermissionError("held")]

    def held_once(path):
        if Path(path).name == "stale.md" and left:
            raise simulated.error(left.pop())
        real(path)
    monkeypatch.setattr(os, "remove", held_once)
    backlog_index_disk._atomic_write_files(write, delete)
    assert not left and pauses == [atomic_replace.REPLACE_PAUSE]
    assert _names(tmp_path) == ["hub.md", "new.md"]


def test_the_index_writer_refused_on_every_try_rolls_back_and_leaves_no_temporary_file(tmp_path, monkeypatch, simulated, pauses):
    write, delete = _index_files(tmp_path)
    errors = [None, *[PermissionError("held")] * atomic_replace.REPLACE_ATTEMPTS]  # the second file is held
    real = os.replace

    def fake(src, dst):
        error = errors.pop(0) if errors else None
        if error:
            raise simulated.error(error)
        real(src, dst)
    monkeypatch.setattr(os, "replace", fake)
    with pytest.raises(PermissionError):
        backlog_index_disk._atomic_write_files(write, delete)
    assert _names(tmp_path) == ["hub.md", "stale.md"] and (tmp_path / "hub.md").read_bytes() == b"old hub\n"


def test_the_index_writer_leaves_no_temporary_file_when_a_backup_cannot_be_read(tmp_path, monkeypatch, simulated):
    write, delete = _index_files(tmp_path)

    def held(_self):
        raise simulated.error(PermissionError("held"))
    monkeypatch.setattr(Path, "read_bytes", held)
    with pytest.raises(PermissionError):
        backlog_index_disk._atomic_write_files(write, delete)
    assert _names(tmp_path) == ["hub.md", "stale.md"]


def _migrate(target):
    migrate_backlog_support.replace_all(migrate_backlog_support.stage_all([(target, "new\n")]))


def test_the_migration_commit_retries_a_refusal(tmp_path, monkeypatch, simulated, pauses):
    target = tmp_path / "item.md"
    target.write_bytes(b"old")
    calls = _refusals(monkeypatch, simulated, "replace", [PermissionError("held"), PermissionError("held")])
    _migrate(target)
    assert len(calls) == 3 and pauses == [atomic_replace.REPLACE_PAUSE] * 2
    assert _names(tmp_path) == ["item.md"] and target.read_bytes() == b"new\n"


@pytest.mark.parametrize("read_only", [False, True])
def test_the_migration_commit_refused_on_every_try_leaves_no_temporary_file(tmp_path, monkeypatch, simulated, pauses, read_only):
    target = tmp_path / "item.md"
    target.write_bytes(b"old")
    if read_only:
        os.chmod(target, stat.S_IREAD)
    calls = _refusals(monkeypatch, simulated, "replace", [PermissionError("held")] * atomic_replace.REPLACE_ATTEMPTS)
    try:
        with pytest.raises(migrate_backlog_support.ReplaceError):
            _migrate(target)
        assert len(calls) == atomic_replace.REPLACE_ATTEMPTS and target.read_bytes() == b"old"
        assert _names(tmp_path) == ["item.md"]
    finally:
        os.chmod(target, stat.S_IREAD | stat.S_IWRITE)


def _buffers(*targets):
    """A write-back buffer that changes the first line of each target."""
    buf = token_saver_writeback._Buffers()
    for target in targets:
        buf.get(target)[0] = "new"
    return buf, {"errors": [], "written": []}


def test_the_write_back_commit_retries_a_refusal(tmp_path, monkeypatch, simulated, pauses):
    target = tmp_path / "task.md"
    target.write_bytes(b"old\n")
    buf, report = _buffers(target)
    calls = _refusals(monkeypatch, simulated, "replace", [PermissionError("held"), PermissionError("held")])
    buf.commit(report)
    assert report == {"errors": [], "written": [str(target)]} and len(calls) == 3
    assert _names(tmp_path) == ["task.md"] and target.read_bytes() == b"new\n"


@pytest.mark.parametrize("read_only", [False, True])
def test_the_write_back_commit_refused_on_every_try_leaves_no_temporary_file(tmp_path, monkeypatch, simulated, pauses, read_only):
    target = tmp_path / "task.md"
    target.write_bytes(b"old\n")
    buf, report = _buffers(target)
    if read_only:
        os.chmod(target, stat.S_IREAD)
    calls = _refusals(monkeypatch, simulated, "replace", [PermissionError("held")] * atomic_replace.REPLACE_ATTEMPTS)
    try:
        buf.commit(report)
        assert len(calls) == atomic_replace.REPLACE_ATTEMPTS and target.read_bytes() == b"old\n"
        assert report["written"] == [] and "replace failed: held" in report["errors"][0]["error"]
        assert _names(tmp_path) == ["task.md"]
    finally:
        os.chmod(target, stat.S_IREAD | stat.S_IWRITE)


def test_the_write_back_restore_retries_a_refusal(tmp_path, monkeypatch, simulated, pauses):
    first, second = tmp_path / "a.md", tmp_path / "b.md"
    first.write_bytes(b"old a\n")
    second.write_bytes(b"old b\n")
    buf, report = _buffers(first, second)
    errors = [None, OSError("disk"), PermissionError("held")]  # the restore of the first file is refused once
    real = os.replace

    def fake(src, dst):
        error = errors.pop(0) if errors else None
        if error:
            raise simulated.error(error)
        real(src, dst)
    monkeypatch.setattr(os, "replace", fake)
    buf.commit(report)
    assert [e["error"] for e in report["errors"]] == ["replace failed: disk"]
    assert first.read_bytes() == b"old a\n" and second.read_bytes() == b"old b\n"
    assert _names(tmp_path) == ["a.md", "b.md"]


def test_the_write_back_removes_a_backup_it_could_not_finish(tmp_path, monkeypatch, simulated):
    target = tmp_path / "task.md"
    target.write_bytes(b"old\n")
    buf, report = _buffers(target)
    real, calls = token_saver_writeback.shutil.copymode, []

    def second_fails(src, dst):
        calls.append(dst)
        if len(calls) == 2:
            raise simulated.error(OSError("no mode"))
        real(src, dst)
    monkeypatch.setattr(token_saver_writeback.shutil, "copymode", second_fails)
    buf.commit(report)
    assert report["written"] == [] and report["errors"]
    assert _names(tmp_path) == ["task.md"]


def _interrupt_on(monkeypatch, calls_before: int):
    """Make `os.replace` work `calls_before` times, raise `KeyboardInterrupt` once, then work again."""
    real, done = os.replace, []

    def fake(src, dst):
        if len(done) == calls_before:
            done.append("interrupt")
            raise KeyboardInterrupt
        done.append(dst)
        real(src, dst)
    monkeypatch.setattr(os, "replace", fake)


def test_the_index_writer_rolls_back_on_an_interrupt(tmp_path, monkeypatch):
    write, delete = _index_files(tmp_path)
    _interrupt_on(monkeypatch, 1)
    with pytest.raises(KeyboardInterrupt):
        backlog_index_disk._atomic_write_files(write, delete)
    assert _names(tmp_path) == ["hub.md", "stale.md"] and (tmp_path / "hub.md").read_bytes() == b"old hub\n"


def test_the_index_roll_back_retries_a_refused_restore(tmp_path, monkeypatch, simulated, pauses):
    write, delete = _index_files(tmp_path)
    _interrupt_on(monkeypatch, 1)
    real, left = Path.write_bytes, [PermissionError("held")]

    def held_once(self, data):
        if left:
            raise simulated.error(left.pop())
        return real(self, data)
    monkeypatch.setattr(Path, "write_bytes", held_once)
    with pytest.raises(KeyboardInterrupt):
        backlog_index_disk._atomic_write_files(write, delete)
    assert not left and (tmp_path / "hub.md").read_bytes() == b"old hub\n"


def test_the_index_roll_back_tries_every_file_and_names_the_ones_it_could_not_restore(tmp_path, monkeypatch, simulated, pauses):
    write, delete = _index_files(tmp_path)
    hub, new = tmp_path / "hub.md", tmp_path / "new.md"
    real_replace, real_remove, calls = os.replace, os.remove, []

    def third_fails(src, dst):
        calls.append(dst)
        if len(calls) == 3:
            raise simulated.error(OSError("disk"))
        real_replace(src, dst)

    def new_file_is_held(path):
        if Path(path) == new:
            raise simulated.error(PermissionError("held"))
        real_remove(path)
    third = tmp_path / "third.md"
    write[third] = "third\n"
    monkeypatch.setattr(os, "replace", third_fails)
    monkeypatch.setattr(os, "remove", new_file_is_held)
    order = {new: "new\n", hub: "new hub\n", third: "third\n"}  # the held file is restored first
    with pytest.raises(backlog_index_disk.IncompleteRollback) as caught:
        backlog_index_disk._atomic_write_files(order, delete)
    assert caught.value.unrestored == [new]
    assert hub.read_bytes() == b"old hub\n" and _names(tmp_path) == ["hub.md", "new.md", "stale.md"]
    message = backlog_index_disk.write_failure_message(caught.value)
    assert "not fully rolled back" in message and str(new) in message


def test_a_full_roll_back_still_reads_as_rolled_back():
    message = backlog_index_disk.write_failure_message(PermissionError(13, "held", "hub.md"))
    assert message.startswith("Error: write failed and was rolled back (hub.md): ")


def test_the_index_writer_copies_the_mode_of_the_file_it_replaces(tmp_path, monkeypatch):
    write, delete = _index_files(tmp_path)
    copied, real = [], backlog_index_disk.shutil.copymode

    def record(src, dst):
        copied.append(Path(src).name)
        real(src, dst)
    monkeypatch.setattr(backlog_index_disk.shutil, "copymode", record)
    backlog_index_disk._atomic_write_files(write, delete)
    assert copied == ["hub.md"]  # new.md is a new file, so it keeps the umask default


@pytest.mark.skipif(os.name == "nt", reason="Windows has no owner, group and other permission bits")
def test_the_index_writer_keeps_an_existing_mode_and_gives_a_new_file_the_umask_default(tmp_path):
    write, delete = _index_files(tmp_path)
    os.chmod(tmp_path / "hub.md", 0o640)
    mask = os.umask(0o022)
    try:
        backlog_index_disk._atomic_write_files(write, delete)
    finally:
        os.umask(mask)
    assert stat.S_IMODE(os.stat(tmp_path / "hub.md").st_mode) == 0o640
    assert stat.S_IMODE(os.stat(tmp_path / "new.md").st_mode) == 0o644


def test_the_write_back_commit_restores_on_an_interrupt(tmp_path, monkeypatch):
    first, second = tmp_path / "a.md", tmp_path / "b.md"
    first.write_bytes(b"old a\n")
    second.write_bytes(b"old b\n")
    buf, report = _buffers(first, second)
    _interrupt_on(monkeypatch, 1)
    with pytest.raises(KeyboardInterrupt):
        buf.commit(report)
    assert first.read_bytes() == b"old a\n" and second.read_bytes() == b"old b\n"
    assert _names(tmp_path) == ["a.md", "b.md"] and report["written"] == []


def test_an_interrupted_staging_leaves_no_temporary_file(tmp_path, monkeypatch):
    first, second = tmp_path / "a.md", tmp_path / "b.md"
    first.write_bytes(b"old a\n")
    second.write_bytes(b"old b\n")
    buf, report = _buffers(first, second)
    real, calls = token_saver_writeback.tempfile.mkstemp, []

    def third_is_interrupted(*args, **kwargs):
        calls.append(1)
        if len(calls) == 3:
            raise KeyboardInterrupt
        return real(*args, **kwargs)
    monkeypatch.setattr(token_saver_writeback.tempfile, "mkstemp", third_is_interrupted)
    with pytest.raises(KeyboardInterrupt):
        buf.commit(report)
    assert _names(tmp_path) == ["a.md", "b.md"]


def _replace_script(monkeypatch, simulated, errors: list):
    """Make `os.replace` raise each error of `errors` in turn, where None means it works."""
    real, left = os.replace, list(errors)

    def fake(src, dst):
        error = left.pop(0) if left else None
        if error is not None:
            raise simulated.error(error)
        real(src, dst)
    monkeypatch.setattr(os, "replace", fake)


def test_the_index_roll_back_restores_a_read_only_file_and_its_mode(tmp_path, monkeypatch, simulated, pauses):
    write, delete = _index_files(tmp_path)
    hub = tmp_path / "hub.md"
    os.chmod(hub, stat.S_IREAD)
    real = os.replace

    def replace_over_read_only(src, dst):  # POSIX allows it; Windows does not, so lift the bit first
        if Path(dst).name != "hub.md":
            raise simulated.error(OSError("disk"))
        os.chmod(dst, stat.S_IREAD | stat.S_IWRITE)
        real(src, dst)
        os.chmod(dst, stat.S_IREAD)
    monkeypatch.setattr(os, "replace", replace_over_read_only)
    try:
        with pytest.raises(OSError, match="disk") as caught:
            backlog_index_disk._atomic_write_files(write, delete)
        assert not isinstance(caught.value, backlog_index_disk.IncompleteRollback)
        assert hub.read_bytes() == b"old hub\n" and not os.stat(hub).st_mode & stat.S_IWUSR
    finally:
        os.chmod(hub, stat.S_IREAD | stat.S_IWRITE)


def test_the_index_roll_back_gives_a_removed_file_its_mode_again(tmp_path, monkeypatch, simulated, pauses):
    write, delete = _index_files(tmp_path)
    second = tmp_path / "stale2.md"
    second.write_bytes(b"stale 2\n")
    real_remove, real_chmod, modes = os.remove, os.chmod, []

    def second_is_held(path):
        if Path(path).name == "stale2.md":
            raise simulated.error(PermissionError("held"))
        real_remove(path)

    def record(path, mode):
        modes.append((Path(path).name, mode))
        real_chmod(path, mode)
    wanted = stat.S_IMODE(os.stat(delete[0]).st_mode)
    monkeypatch.setattr(os, "remove", second_is_held)
    monkeypatch.setattr(os, "chmod", record)
    with pytest.raises(PermissionError):
        backlog_index_disk._atomic_write_files(write, [*delete, second])
    assert delete[0].read_bytes() == b"stale\n" and modes[-1] != ("stale.md", stat.S_IREAD | stat.S_IWRITE)
    assert [m for name, m in modes if name == "stale.md"][-1] == wanted


def test_an_interrupted_index_write_names_the_file_it_could_not_restore(tmp_path, monkeypatch, simulated, pauses, capsys):
    write, delete = _index_files(tmp_path)
    _replace_script(monkeypatch, simulated, [None, KeyboardInterrupt()])

    def held(_self, _data):
        raise simulated.error(PermissionError("held"))
    monkeypatch.setattr(Path, "write_bytes", held)
    with pytest.raises(KeyboardInterrupt):
        backlog_index_disk._atomic_write_files(write, delete)
    assert str(tmp_path / "hub.md") in capsys.readouterr().err
    assert _names(tmp_path) == ["hub.md", "stale.md"]


def test_a_second_interrupt_does_not_stop_the_index_roll_back(tmp_path, monkeypatch, simulated, capsys):
    write, delete = _index_files(tmp_path)
    third = tmp_path / "third.md"
    third.write_bytes(b"old third\n")
    write[third] = "third\n"
    _replace_script(monkeypatch, simulated, [None, None, OSError("disk")])
    real, left = Path.write_bytes, [KeyboardInterrupt()]

    def interrupted_once(self, data):
        if left:
            raise simulated.error(left.pop())
        return real(self, data)
    monkeypatch.setattr(Path, "write_bytes", interrupted_once)
    with pytest.raises(KeyboardInterrupt):
        backlog_index_disk._atomic_write_files(write, delete)
    assert _names(tmp_path) == ["hub.md", "stale.md", "third.md"]  # new.md is removed, no temp stays
    assert str(tmp_path / "hub.md") in capsys.readouterr().err


def test_an_index_roll_back_that_cannot_look_at_a_temp_file_still_restores_the_rest(tmp_path, monkeypatch, simulated):
    write, delete = _index_files(tmp_path)
    third = tmp_path / "third.md"
    third.write_bytes(b"old third\n")
    write[third] = "third\n"
    _replace_script(monkeypatch, simulated, [None, None, OSError("disk")])
    real = Path.exists

    def refuses_the_hub_temp(self, **kwargs):
        if self.name.startswith("hub.md.") and self.name.endswith(".tmp"):
            raise simulated.error(PermissionError("no search permission"))
        return real(self, **kwargs)
    monkeypatch.setattr(Path, "exists", refuses_the_hub_temp)
    with pytest.raises(backlog_index_disk.IncompleteRollback) as caught:
        backlog_index_disk._atomic_write_files(write, delete)
    assert caught.value.unrestored == [tmp_path / "hub.md"]
    assert not (tmp_path / "new.md").is_file()


@pytest.mark.parametrize("errors", [
    pytest.param([None, KeyboardInterrupt(), PermissionError("held")], id="held"),
    pytest.param([None, OSError("disk"), KeyboardInterrupt()], id="second-interrupt"),
])
def test_an_interrupted_write_back_prints_the_backup_it_kept(tmp_path, monkeypatch, simulated, pauses, capsys, errors):
    first, second = tmp_path / "a.md", tmp_path / "b.md"
    first.write_bytes(b"old a\n")
    second.write_bytes(b"old b\n")
    buf, report = _buffers(first, second)
    held = [PermissionError("held")] * (atomic_replace.REPLACE_ATTEMPTS - 1) if errors[-1].args else []
    _replace_script(monkeypatch, simulated, [*errors, *held])
    with pytest.raises(KeyboardInterrupt):
        buf.commit(report)
    backups = [p for p in tmp_path.iterdir() if p.name.startswith(".a.md.")]
    assert len(backups) == 1 and backups[0].read_bytes() == b"old a\n"
    assert str(backups[0]) in capsys.readouterr().err
    assert second.read_bytes() == b"old b\n"


MOVERS = [update_backlog.archive_item_files, update_backlog.restore_item_files]


def _item(tmp_path, mover):
    """An item file where `mover` takes it from: (backlog, archive, source, destination)."""
    backlog, archive = tmp_path / "Backlog", tmp_path / "Backlog" / "Archive"
    archive.mkdir(parents=True)
    source, target = (backlog, archive) if mover is update_backlog.archive_item_files else (archive, backlog)
    (source / "item.md").write_bytes(b"item")
    return backlog, archive, source / "item.md", target / "item.md"


@pytest.mark.parametrize("mover", MOVERS)
def test_an_item_move_retries_a_held_source(tmp_path, monkeypatch, simulated, pauses, mover):
    backlog, archive, source, target = _item(tmp_path, mover)
    calls = _refusals(monkeypatch, simulated, "rename", [PermissionError("held"), PermissionError("held")])
    [(_name, moved, _message)] = mover(backlog, archive, ["item.md"])
    assert moved and len(calls) == 3 and pauses == [atomic_replace.REPLACE_PAUSE] * 2
    assert not source.exists() and target.read_bytes() == b"item"


@pytest.mark.parametrize("mover", MOVERS)
def test_an_item_move_refused_on_every_try_is_reported_and_leaves_the_source(tmp_path, monkeypatch, simulated, pauses, mover):
    backlog, archive, source, target = _item(tmp_path, mover)
    calls = _refusals(monkeypatch, simulated, "rename", [PermissionError("held")] * atomic_replace.REPLACE_ATTEMPTS)
    [(_name, moved, message)] = mover(backlog, archive, ["item.md"])
    assert not moved and "held" in message and len(calls) == atomic_replace.REPLACE_ATTEMPTS
    assert source.read_bytes() == b"item" and not target.exists()


def _journal_file(tmp_path):
    """The journal an interrupted run leaves, written by the migration's own writer."""
    ledger = tmp_path / "ledger.json"
    migrate_backlog_index.record_pending_abbrevs(ledger, {"added": [], "matched": []})
    return ledger, ledger.read_bytes()


def test_the_journal_rename_retries_a_held_journal(tmp_path, monkeypatch, simulated, pauses):
    ledger, journal = _journal_file(tmp_path)
    calls = _refusals(monkeypatch, simulated, "rename", [PermissionError("held"), PermissionError("held")])
    renamed = migrate_backlog_index.settle_interrupted_journal(ledger)
    assert len(calls) == 3 and pauses == [atomic_replace.REPLACE_PAUSE] * 2
    assert renamed.read_bytes() == journal and _names(tmp_path) == sorted([ledger.name, renamed.name])


def test_a_journal_held_on_every_try_stays_in_place(tmp_path, monkeypatch, simulated, pauses):
    ledger, journal = _journal_file(tmp_path)
    calls = _refusals(monkeypatch, simulated, "rename", [PermissionError("held")] * atomic_replace.REPLACE_ATTEMPTS)
    with pytest.raises(PermissionError):
        migrate_backlog_index.settle_interrupted_journal(ledger)
    assert len(calls) == atomic_replace.REPLACE_ATTEMPTS
    assert _names(tmp_path) == ["ledger.json"] and ledger.read_bytes() == journal


def _verdicts(tmp_path):
    """A staged verdict cache beside the copy an earlier run retired."""
    cache, consumed = tmp_path / "verdicts.json", tmp_path / "verdicts.json.consumed"
    cache.write_bytes(b"new")
    consumed.write_bytes(b"prior")
    return cache, consumed


def test_the_verdict_cache_retire_retries_a_held_cache(tmp_path, monkeypatch, simulated, pauses):
    cache, consumed = _verdicts(tmp_path)
    calls = _refusals(monkeypatch, simulated, "replace", [PermissionError("held"), PermissionError("held")])
    artifact_upgrade._retire_verdicts_cache(cache, "consumed")
    assert len(calls) == 3 and pauses == [atomic_replace.REPLACE_PAUSE] * 2
    assert not cache.exists() and consumed.read_bytes() == b"new"


def test_a_verdict_cache_held_on_every_try_keeps_both_copies_and_warns(tmp_path, monkeypatch, simulated, pauses, capsys):
    cache, consumed = _verdicts(tmp_path)
    calls = _refusals(monkeypatch, simulated, "replace", [PermissionError("held")] * atomic_replace.REPLACE_ATTEMPTS)
    artifact_upgrade._retire_verdicts_cache(cache, "consumed")
    assert len(calls) == atomic_replace.REPLACE_ATTEMPTS
    assert cache.read_bytes() == b"new" and consumed.read_bytes() == b"prior"
    assert "could not retire consumed verdict cache" in capsys.readouterr().err


@pytest.mark.skipif(os.name != "nt", reason="a held file blocks a rename on Windows only")
@pytest.mark.parametrize("mover", MOVERS)
def test_a_held_item_is_never_left_at_both_paths(tmp_path, pauses, mover):
    backlog, archive, source, target = _item(tmp_path, mover)
    with open(source, "rb"):
        [(_name, moved, _message)] = mover(backlog, archive, ["item.md"])
    assert not moved and source.exists() and not target.exists()


@pytest.mark.skipif(os.name != "nt", reason="a held file blocks a rename on Windows only")
def test_a_held_plan_build_file_is_never_left_at_both_paths(tmp_path, pauses):
    root = tmp_path / "planwise"
    (root / "plan-build" / "Demo").mkdir(parents=True)
    held, free = root / "plan-build" / "Demo" / "held.md", root / "plan-build" / "Demo" / "free.md"
    held.write_bytes(b"held")
    free.write_bytes(b"free")
    moved = root / "Plans" / "Plan-Build" / "Demo"
    with open(held, "rb"):
        report = layout_migrate.migrate_plan_build(root, root / "Plans")
    assert report.moved == 1 and len(report.left) == 1 and "held.md" in report.left[0]
    assert held.read_bytes() == b"held" and not (moved / "held.md").exists()
    assert (moved / "free.md").read_bytes() == b"free" and not free.exists()


@pytest.mark.skipif(os.name != "nt", reason="a held file blocks a replace on Windows only")
def test_a_held_target_is_replaced_once_it_is_released(tmp_path, monkeypatch):
    src, target = _pair(tmp_path)
    target.write_bytes(b"old")
    pauses = []
    with open(target, "rb") as holder:
        with pytest.raises(PermissionError):
            os.replace(src, target)  # the control: the open handle really does block it

        def release(seconds):
            pauses.append(seconds)
            holder.close()
        monkeypatch.setattr(atomic_replace.time, "sleep", release)
        atomic_replace.replace_retrying(src, target)
    assert target.read_bytes() == b"new" and len(pauses) == 1
