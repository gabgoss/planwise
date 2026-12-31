"""The checks that no output of a task grew over its limit, and that each kept statement survived the change.

`render_checks.py` puts `size_checks` and `survival_checks` into `CHECK_SOURCES`, so this module imports that script only inside its functions.

* `size_checks(env, up)` returns one `Row` of `measure_files.py` for each output that the task creates, edits or moves, with the limit of
  `ceiling` of `plan_fields.py`. For a file that was over the limit before the work, a second `Row` in the Before block saves its size, and the
  limit is `+N`. For a folder the names come from the fact in `names_from`. The parts of a split have a row of their own. A media file counts only
  with a `cap`: without one, a list or a command that names files leaves the media files out. A folder whose names nobody can list has an item for the
  runner instead of a command.
* `survival_checks(env, up)` returns the rows on the statements that must stay, in three forms:
  - a change with `keeps`: a search for each statement in the files of `home`, or in the file behind its arrow. A folder counts with each file
    below it that has one of its `endings`. A run of blanks and line breaks counts as one blank, so a statement may stand on other lines than before.
    In a markdown file the marks of markdown, double quotes, the letter case and the level of a heading do not count, as in the rules on `keeps`.
    In any other file each sign counts. In a markdown file a heading is a whole line, and its comment, code marks and closing `#` signs do not
    count. The search stands in the Before block too when each statement is there before the work: each file that it reads is an edited one, and
    a `move`, a `split` or a `merge` leaves the statement in the file that it comes from.
  - a `copy`: each line of the section, or of the whole file, stands in the new place. When `new` gives the section another heading, its own one
    does not count. A quoted text is searched like a kept statement. The runner compares a copy of code, a long quote and any other part.
  - an edited text file from which no change cuts text: each line that went is one that a change names. An entry of a numbered list with another
    number and a table row with more cells are no lost lines, as `diff_hunk_census.py` says.
  The last two compare with the state in front of the task. That is the base commit of the session. When another task of the session writes the
  file, or no commit holds it, a command of the Before block copies the file instead.

The forms for which a command stops the runner: a file over its limit, a statement that no file of `home` holds, and a line that went, which no change
names and which is neither a renumbered entry nor a row with more cells. A copy that no command can compare and a folder without names are items for the runner.

A file that a Before command saves stands below `/tmp` with the id of the task and the number of the check in its name.

What it cannot see: a file that only an effect of another task changes; a cut that is smaller than planned, because `+0` is the lowest limit of
an edited file; a statement that survived in other words, which fails, and so does a list entry that became a sentence and one whose accented letters
changed their case; a heading that stands only in a fence, which passes; and the size of a file that moved, before the work, so its limit is the
number of the build.
"""

import posixpath
import re
import shlex
import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

from file_checks import has_ending
from plan_fields import _git, _plain, ceiling, repository_of, substitute
from render_rows import is_outputs_path, plan_text, printed_ids, session_id, task_id
from render_tables import code

HALT = ("over the limit", "HALT")
MEASURE = 'python -B "{plugin_root}/scripts/measure_files.py"'
CENSUS = 'python -B "{plugin_root}/scripts/diff_hunk_census.py"'


def _own(env):
    return task_id(env.spec, env.sprint, env.session, env.task)


def _walked(env, up):
    """(the tasks of the plan as the rules walk them, the names around the task of `env` in that walk). One render walks once."""
    from plan_fields import _walk
    kept = vars(env.rec).setdefault("kept", {})
    if "walk" not in kept:
        kept["walk"] = list(_walk(env.typed_plan, up["config"], up["site"].root))
    return kept["walk"], next(around for kind, _at, around in kept["walk"] if kind == "task" and around["task"] is env.typed_task)


def _tidy(path):
    """One spelling of a path. The slash behind a folder stays."""
    text = path.strip().replace("\\", "/")
    return posixpath.normpath(text) + ("/" if text.endswith("/") else "")


def _paths(value, env, up):
    """The files that a typed path names, as a command of the build spells them. A list fact gives several."""
    from plan_edges import paths_of
    return [_tidy(plan_text(path, env.typed_plan, f"{_own(env)}, `outputs`", env.project_root, True, env.typed_task) if "{" in path else path)
            for path in paths_of(value, up)]


def _when(out, env):
    from scaffold_plan import _is_text
    return plan_text(out["when"], env.typed_plan, f"{_own(env)}, `outputs`, `when`", env.project_root, task=env.typed_task) if _is_text(out.get("when")) else ""


def _saving(name, command, what, more):
    """The row of a command that saves a file in front of the work. It stands in the Before block only."""
    from render_checks import check_row
    row = check_row(name, command, ["exit 0"], fails="a missing file", more=[("saves", f"{what}, once, before the first edit"), *more], measured=False)
    return row._replace(after=None)


# ---------------------------------------------------------------- the size of each output

def _outputs(env, up):
    """[(output, its paths)] of the outputs that stand after the work."""
    from scaffold_plan import _is_text, _rows
    return [(out, _paths(out["path"], env, up)) for out in _rows(env.typed_task, "outputs") if _is_text(out.get("path")) and out.get("action") != "delete"]


def _is_counted(path, out):
    """The size of a file counts. A media file has no size in tokens, so it counts only with a `cap`."""
    from scaffold_plan import _has, path_kind
    return _has(out, "cap") or path_kind(path) != "media"


def _limit(env, up, out):
    """(the option of `measure_files.py`, the limit in words, whether it starts from the size before the work), or None without a limit."""
    import scaffold_plan as sp
    from plan_sizes import _sizes
    from read_limits import READ_TOKEN_WARN
    root, config = up["site"].root, up["config"]
    found = ceiling(env.typed_plan, out, root, config, tasks=_walked(env, up)[0])
    if found is None:
        # A folder has no size of its own, so each of its files has the limit of one read.
        is_read = not sp._has(out, "cap") and sp.path_kind(out["path"]) == "folder" and sp.file_kinds(out) != {"media"}
        found = (READ_TOKEN_WARN, "tokens") if is_read else None
    if found is None:
        return None
    number, unit = found
    if sp._has(out, "cap") or unit == "tokens" or out.get("action") != "edit":
        return f"--max-{unit} {number}", f"{number} {unit}", False
    more = number - round(_sizes(_walked(env, up)[0], out["path"], env.typed_task, root, config, before=True)[0])
    return f"--max-{unit} {more:+d}", f"<= the Before value {'-' if more < 0 else '+'} {abs(more)} {unit}", True


def _limits(env, up, out, paths):
    """[(a limit as `_limit` gives it, the paths that it holds for)]. In a list of files, each file that is over the limit of one read has a limit of its own."""
    import scaffold_plan as sp
    from plan_sizes import _growth, _sizes
    from read_limits import READ_TOKEN_WARN, bytes_per_token, content_class_for_path
    found, small = [], []
    single = len(_paths(out["path"], env, up)) < 2 or out.get("action") != "edit" or sp._has(out, "cap") or sp._has(out, "split")
    for path in () if single else paths:
        walk, around = _walked(env, up)
        root, config, rate = up["site"].root, up["config"], bytes_per_token(content=content_class_for_path(path))
        size = _sizes(walk, path, env.typed_task, root, config, before=True)
        grown = _growth(out, around, env.typed_task, walk, root, config, size)
        more = round(grown[0] + abs(grown[0]) / 4) if grown else 0
        if (size[0] + (grown[0] if grown else 0)) / rate < READ_TOKEN_WARN:
            small.append(path)
        else:
            found.append(((f"--max-bytes {more:+d}", f"<= the Before value {'-' if more < 0 else '+'} {abs(more)} bytes", True), [path]))
    rest = paths if single else small
    return [*([(limit, rest)] if rest and (limit := _limit(env, up, out)) else []), *found]


def _listed(env, up, out, folder):
    """(the paths of the files of a folder output, a command that prints them): one of the two, or neither when nobody can list them."""
    import scaffold_plan as sp
    from render_checks import _config_command, _session_folder
    name = re.sub(r"^\{fact:(.+)\}$", r"\1", str(out.get("names_from") or "").strip())
    fact, own = sp._cited(f"fact:{name}", up, env.typed_task) or {}, folder.rstrip("/")
    if isinstance(fact.get("value"), list) and fact["value"] and not sp._has(fact, "on_drift"):
        names = [_tidy(_plain(str(one), up)) for one in fact["value"]]
        return [one if one.startswith(f"{own}/") else posixpath.join(own, one) for one in names], None
    if not sp._is_text(fact.get("command")) or folder.startswith("~"):
        return [], None
    front = f"{_session_folder(env)}/{own}/" if is_outputs_path(folder) else f"{own}/"
    starts = "|".join(re.sub(r"([][.*+?()^$|#\\])", r"\\\1", start) for start in dict.fromkeys((front, f"{own}/")))
    shown = re.sub(r"([&#\\])", r"\\\1", front)
    # The command may print a name with its folder or without it.
    script = f"s/\\r$//; /^$/d; s#^(\\./)?({starts})?#{shown}#"
    command = _config_command(fact["command"].strip(), env, f"fact {name}, `command`")
    return [], f"( {command} ) | sed -E {shlex.quote(script)}"


def _measured(env, out, listing, number, option):
    """The command that measures the files which a command lists."""
    from scaffold_plan import MEDIA_ENDINGS, _has, file_kinds
    names, chosen = (f"/tmp/{_own(env)}-{word}-{number}.txt" for word in ("names", "files"))
    if _has(out, "cap"):
        return f"{listing} > {names} && {MEASURE} {option} --names {names}"
    others = f"grep -viE '[.]({'|'.join(sorted(ending[1:] for ending in MEDIA_ENDINGS))})$' {names} > {chosen}"
    measure = f"{MEASURE} {option} --names {chosen}"
    if file_kinds(out) and "media" not in file_kinds(out):
        return f"{listing} > {names} && {{ {others}; {measure}; }}"
    # A list that holds only media files is right. An empty one is not.
    return f"{listing} > {names} && if {others} || test ! -s {names}; then {measure}; fi"


def _over_today(env, up, out, folder):
    """A file of an edited folder is over the limit of one read today."""
    import scaffold_plan as sp
    from plan_sizes import _all_files
    from read_limits import READ_TOKEN_WARN, bytes_per_token, content_class_for_path
    root, key = up["site"].root, sp._file_key(folder, up)
    endings = list(sp._spec_strings(out.get("endings")))
    return out.get("action") == "edit" and any(
        (root / name).stat().st_size / bytes_per_token(content=content_class_for_path(name)) >= READ_TOKEN_WARN
        for name in _all_files(_walked(env, up)[1], root, up["config"])
        if sp._below(name, key) and sp.path_kind(name) != "media" and (not endings or has_ending(name, endings)) and (root / name).is_file())


def size_checks(env, up):
    """A source of `CHECK_SOURCES`: the size of each output beside its ceiling."""
    import scaffold_plan as sp
    from render_checks import SPLITS, Row, _built_place, check_row, shell_word
    rows, place, number = [], _built_place(env), 0
    sized = [(out, limit, held) for out, paths in _outputs(env, up) for limit, held in _limits(env, up, out, [path for path in paths if _is_counted(path, out)])]
    for out, (option, shown, grows), paths in sized:
        is_folder = sp.path_kind(paths[0]) == "folder"
        listed, command = _listed(env, up, out, paths[0]) if is_folder else ([], None)
        files = [path for path in listed if _is_counted(path, out)]
        if listed and not files:
            continue
        number, when = number + 1, _when(out, env)
        name, saved = f"size {number}", f"/tmp/{_own(env)}-size-{number}.txt"

        def row(command, end, when, name=name, shown=shown):
            return check_row(name, command, ["exit 0"], fails="a file over its limit", before=False, measured=False, more=[("limit", shown), ("when", when), *place, end])

        if is_folder:
            if (not files and not command) or (not sp._has(out, "cap") and _over_today(env, up, out, paths[0])):
                text = (f"- {name} · runner · invariant: Measure each file that the task writes in {code(paths[0])} with `measure_files.py {option}`, before the work and after it. "
                        f"Expect no file over {shown}, and no growth of a file that was over it before the work; "
                        f"{'' if sp._has(out, 'cap') else 'a picture does not count; '}over the limit: HALT")
                rows.append(Row(None, text, text))
            elif files:
                rows.append(row(f"{MEASURE} {option} {' '.join(shell_word(path, env) for path in dict.fromkeys(files))}", HALT, when))
            else:
                rows.append(row(_measured(env, out, command, number, option), HALT, when))
            continue
        files = " ".join(shell_word(path, env) for path in paths)
        if grows:
            rows.append(_saving(name, f"{MEASURE} {files} > {saved}", "the size before the work", [("when", when), *place]))
            option += f" --before {saved}"
        parts = [part for path in paths for part in _paths_of_split(out, path) if part not in paths]
        if parts:
            whole = " and ".join(filter(None, (when, "the task does not split the file")))
            rows.append(row(f"{MEASURE} {option} {files}", ("over the limit", f"write {', '.join(parts)}"), whole))
            number += 1
            rows.append(row(f"{MEASURE} {option} {' '.join(shell_word(part, env) for part in parts)}", HALT, " and ".join(filter(None, (when, SPLITS))), name=f"size {number}"))
        else:
            rows.append(row(f"{MEASURE} {option} {files}", HALT, when))
    return rows


def _paths_of_split(out, path):
    from scaffold_plan import _split_paths
    return [_tidy(part) for part in _split_paths({**out, "path": path})]


# ---------------------------------------------------------------- the statements that stay

def _literal(text, env):
    """A text of the plan as the file spells it: with the value of each fact, with one blank for each run of blanks and line breaks, and without the
    mark of a quote in front of its later lines."""
    text = substitute(text, env.typed_plan, env.typed_task, True)[0]
    text = re.sub(r"(\n[ \t]*)\+(?=[ \t])", r"\1-", re.sub(r"\n[ \t]*>[ \t>]*", "\n", text))
    return re.sub(r"[ \t\r\n]+", " ", printed_ids(text, env.typed_plan)).strip(" ")


def _written_here(path, env, up):
    """Another task of the session writes the file, so the base commit is not the state in front of this task."""
    import scaffold_plan as sp
    key = sp._file_key(path, up)
    for task in sp._rows(env.typed_session, "tasks"):
        if task is env.typed_task:
            continue
        around = {**up, "task": task}
        for out in sp._rows(task, "outputs"):
            names = [out.get("path"), out.get("moved_from"), *(sp._split_paths(out) if sp._is_text(out.get("path")) else [])]
            if any(sp._below(key, sp._file_key(one, around)) is not None for name in names if sp._is_text(name) for one in _paths(name, env, around)):
                return True
    return False


def _in_base(path, env, up):
    """The base commit of the session holds the file as this task receives it."""
    import os

    from scaffold_plan import _file_key
    if "{" in path or is_outputs_path(path) or _written_here(path, env, up):
        return False
    file = up["site"].root / os.path.expanduser(_file_key(path, up))
    repository = repository_of(file)
    if repository is None:
        return False
    name = os.path.relpath(os.path.abspath(file), repository).replace(os.sep, "/")
    if file.exists():  # the index can hold a file that no commit holds, and an open edit is no part of a commit
        return bool(_git(repository, "ls-tree", "-z", "HEAD", "--", name)) and _git(repository, "diff", "--name-only", "-z", "HEAD", "--", f":(literal){name}") == []
    return not _git(repository, "check-ignore", "-z", "--stdin", text=f"{name}\0")


def _compared(env, up, number, source, target, option, fails, when):
    """The rows that compare a file with the state of another one, or of itself, in front of the task."""
    from render_checks import _built_place, _repository_name, check_row, shell_word
    from render_waits import _in_repository
    ending = posixpath.splitext(source)[1]
    name, place = f"kept {number}", [("when", when), *_built_place(env)]
    saved = f"/tmp/{_own(env)}-kept-{number}{ending if re.fullmatch(r'[.][A-Za-z0-9]+', ending) else ''}"
    command, more = f"{CENSUS} {option} {saved} {shell_word(target, env)}", []
    rows = []
    if _in_base(source, env, up):
        repository, inside = _in_repository(source, up, up["site"].root)
        command = f"git -C {shlex.quote(repository)} cat-file --filters {{base}}:{shlex.quote(f'./{inside}')} > {saved} && {command}"
        more = [("base", f"the base commit of {_repository_name(source, up)}")]
    else:
        rows.append(_saving(name, f"cp -- {shell_word(source, env)} {saved}", "the file before the work", place))
    return [*rows, check_row(name, command, ["exit 0"], fails=fails, before=False, measured=False, more=[*more, *place])]


def _files_of(entry, change, env, around):
    """(the statement of an entry of `keeps`, the files that must hold it)."""
    from plan_change_rules import _goals, _norm, _source, _title, _words_of, _written
    from scaffold_plan import _file_key, _is_path_word, _is_text, _same_file, path_kind
    task, faults = env.typed_task, []
    written = [name for name in _written(change, task, around) if path_kind(name) != "media"]
    origin = _plain(change["keeps_from"], around) if _is_text(change.get("keeps_from")) else ""
    source = _source(change, around) if origin else None
    names = [name for member in (source[2] if isinstance(source, tuple) else []) for name in _names_below(member)]
    members, sent = _goals("", {**change, "keeps": [entry]}, task, {form(name) for name in names for form in (_title, _norm)}, faults, around)
    if faults or not sent:
        return (entry if faults else members[0]), written
    (_shown, places), = sent.values()
    if places == ["stays"]:
        old = [name for name in written if any(_is_path_word(word) and _same_file(word, name, around) for word in _words_of(origin))]
        return members[0], old or written
    return members[0], [name for name in written if _file_key(name, around) in places] or written


def _holds_today(files, change, env, around):
    """Each of these files is one that the task receives with the statement in it: an edited file, and for a statement that a change could move, the one it comes from."""
    import scaffold_plan as sp
    from plan_change_rules import RELOCATES, _words_of
    edited = {out["path"] for out in sp._rows(env.typed_task, "outputs") if out.get("action") == "edit"}
    words = [word for word in _words_of(_plain(change["keeps_from"], around)) if sp._is_path_word(word)] if sp._is_text(change.get("keeps_from")) else []
    sources = [name for name in files if any(sp._same_file(word, name, around) for word in words)]
    if not edited.issuperset(files):
        return False
    return len(sources) == len(files) if change.get("kind") in RELOCATES else bool(sources or not words)


def _is_heading(text):
    """The statement is one heading, whatever marks stand around it."""
    from plan_change_rules import _headings
    bare = re.sub(r"^[\s*`\"]+|[\s*`\"]+$", "", text)
    return len(bare.splitlines()) == 1 and any(re.search(r"[^\s#*`\"]", words) for _k, _level, words in _headings([bare], ()))


def _names_below(member):
    return [member[0], *(name for below in member[2] for name in _names_below(below))]


def _is_marked(ending):
    """A file with this ending holds markdown, whose marks do not count."""
    from plan_change_rules import HEADING_FILES
    return ending.lower() in HEADING_FILES


def _reading(files, folders, program):
    """The commands that print files, and each file below the folders that a test of `find` lets through."""
    # The empty line parts two files, because the last line of a file can lack its end.
    return "; echo; ".join([*([f"{program} {' '.join(files)}"] if files else []), *(f"find {folder} -type f {test} -exec {program} {{}} +" for folder, test in folders)])


def _named(endings):
    """The test of `find` for these endings. A name without an ending can start with a point."""
    tests = [f"-name {shlex.quote(f'*{ending}')}" if ending != "none" else "! -name '?*.*'" for ending in dict.fromkeys(endings)]
    return tests[0] if len(tests) == 1 else f"\\( {' -o '.join(tests)} \\)"


def _readers(names, env, up):
    """(the command that prints the markdown among these files, the one that prints the others). Each one is empty when there is no such file."""
    import scaffold_plan as sp
    from plan_change_rules import HEADING_FILES
    from render_checks import shell_word
    found = {True: ([], []), False: ([], [])}
    for name in names:
        endings = [ending for out in sp._rows(env.typed_task, "outputs") if out.get("path") == name for ending in sp._spec_strings(out.get("endings"))]
        for path in _paths(name, env, up):
            word = shell_word(path, env)
            if sp.path_kind(path) != "folder":
                found[_is_marked(posixpath.splitext(path)[1])][0].append(word)
                continue
            for marked in (True, False):
                if chosen := [ending for ending in endings if _is_marked(ending) == marked]:
                    found[marked][1].append((word, _named(chosen)))
                elif not endings:
                    found[marked][1].append((word, f"{'' if marked else '! '}{_named(sorted(HEADING_FILES))}"))
    return _reading(*found[True], "sed -- ''"), _reading(*found[False], "cat --")


# The filter `n` of the command gives a statement and a file one form: no mark of a quote in front of a line, one sign for each list and one for
# each heading, no `*`, backtick or double quote, one blank for each run of them, and small letters. `$1` is what stands for the mark of a list.
FILTER = (r"""n() ( export LC_ALL=C; sed -E "s/^[[:space:]>]*//; s/(^|[[:space:]])[*][[:space:]]+/\1- /g; s/^[+][[:space:]]+/- /; """
          r"""s/^(-|[0-9]+[.)])[[:space:]]+/$1/; s/^#+[[:space:]]+/# /" | tr -d '*`"' | tr -s '\t\r\n ' ' ' | tr '[:upper:]' '[:lower:]' | sed 's/^ //; s/ $//' )""")
# Each file is read three times: with its lists as they stand, with one sign for each entry, and as if a line went on behind the mark of a list.
FORMS = "t() { for m in '&' '- ' ''; do f | n \"$m\"; echo; done; }"

# The filter `h` gives a heading and each line of a file one form: `# ` and the words, without a comment, code marks and closing `#` signs.
HEADS = (r"""h() ( export LC_ALL=C; sed -E -e $'s/^\xEF\xBB\xBF//' -e 's/^[[:space:]>]*//; s/<!--.*//' | tr -d '*`"' | tr -s '\t\r ' ' ' | """
         r"""tr '[:upper:]' '[:lower:]' | sed -E 's/^ //; s/^#{1,6} [ #]*/# /; s/[ #]*$//' )""")


def _filtered(text):
    """A statement as the filter `n` leaves it, apart from its letters."""
    text = re.sub(r"^\+\s+", "- ", re.sub(r"(^|\s)\*\s+", r"\1- ", re.sub(r"^[\s>]*", "", text)))
    return " ".join(re.sub(r"[*`\"]", "", re.sub(r"^#+\s+", "# ", text)).split())


def _whole(text):
    # `## Row` does not stand in `## Rows`. A statement that ends in a sign has no such neighbor.
    return "-wF" if re.match(r"[\w#]|- ", text) and re.search(r"\w$", text) else "-F"


def _test_of(text, marked, plain, heading=False):
    """The command that finds the statement `$s` in the files."""
    from plan_part_rules import SYMBOL_RE
    form, tests = _filtered(text), []
    if marked and heading:
        tests.append('f | h | grep -xF -e "$(printf %s "$s" | h)"')
        marked = ""
    elif marked and form:
        numbered = ' -e "$(printf %s "$s" | n \'- \')"' if re.match(r"\d+[.)]\s+\S", form) else ""
        tests.append(f"t | grep {_whole(form)} -e \"$(printf %s \"$s\" | n '&')\"{numbered}")
        marked = ""
    if marked or plain:
        # The backticks around a whole name belong to the plan, and any other sign to the code.
        name = text.strip("`") if re.fullmatch(r"`[^`]+`", text) and SYMBOL_RE.fullmatch(text.strip("`")) and plain else text
        wanted = '"$s"' if name == text else '"$(printf %s "$s" | tr -d \'`\')"'
        reading = "; ".join(filter(None, (marked, plain)))
        tests.append(f"{f'{{ {reading}; }}' if '; ' in reading else reading} | tr -s '\\t\\r\\n ' ' ' | grep {_whole(name)} -e {wanted}")
    return f"{{ {' || '.join(tests)}; }}" if len(tests) > 1 else tests[0]


def _search_row(env, up, number, wanted, early=False):
    """The row that searches statements, or None without one. `wanted` holds a statement, the names of its files, and whether it is a heading."""
    from render_checks import _built_place, check_row
    groups = {}
    for text, files, heading in dict.fromkeys(wanted):
        groups.setdefault(files, []).append((text, heading))
    if not groups:
        return None
    loops, filters = [], []
    for files, texts in groups.items():
        marked, plain = _readers(files, env, up)
        tests = {}
        for text, heading in texts:
            tests.setdefault(_test_of(text, marked, plain, heading), []).append(text)
        used = [parts for sign, parts in (("| n ", (FILTER, FORMS)), ("| h", (HEADS,))) if any(sign in test for test in tests)]
        filters += [part for parts in used for part in parts if part not in filters]
        if used:
            loops.append(f"f() {{ {marked}; }}")
        loops += [f"for s in {' '.join(map(shlex.quote, members))}; do {test} > /dev/null && printf '%s\\n' \"$s\" || lost=1; done" for test, members in tests.items()]
    held = sum(map(len, groups.values()))
    items = f"the {held} statements of the command" if held > 1 else "the one statement of the command"
    return check_row(f"kept {number}", "; ".join(["lost=0", *filters, *loops, "(exit $lost)"]), ["exit 0", "same as items"],
                     fails="a file without one of the statements", before=early, measured=early, more=[("items", items), *_built_place(env)])


def _today(path, around):
    """The lines of a file on the disk, whether or not the task has started, or None when an open task still writes it."""
    from plan_change_rules import _lines_before
    return _lines_before({"path": path}, {**around, "pending": True})


def _as_ended(text, texts):
    """A statement without its final point, when the point stands in none of these texts and the statement ends a line there. The rules accept both."""
    from plan_part_rules import words_form
    bare = re.sub(r"[*`\"]", "", text).rstrip(". ")
    if not text.rstrip("*`\" ").endswith(".") or not re.search(r"\w$", bare):
        return text
    form = words_form(bare.lower())
    lacks = any(re.search(form + r"[ \t|]*$", held, re.MULTILINE) for held in texts) and not any(re.search(form + r"\.", held) for held in texts)
    return re.sub(r"\.+([*`\" ]*)$", r"\1", text) if lacks else text


def _searched(env, up, around, number, change):
    """The row that searches each statement of `keeps`, or None when the list holds none."""
    import scaffold_plan as sp
    from plan_change_rules import _written
    names = [_plain(change["keeps_from"], around).split(" ")[0].strip("`\"")] if sp._is_text(change.get("keeps_from")) else []
    names = [name for name in (*names, *_written(change, env.typed_task, around)) if _is_marked(posixpath.splitext(name)[1])]
    texts = [re.sub(r"[*`\"]", "", "\n".join(lines)).lower() for name in names if (lines := _today(name, around))]
    wanted, early = [], True
    for entry in change["keeps"]:
        if re.match(r"none\s*,\s*\S", entry):
            continue
        member, files = _files_of(entry, change, env, around)
        if text := _as_ended(_literal(member, env), texts):
            wanted.append((text, tuple(files), _is_heading(member)))
            early = early and _holds_today(files, change, env, around)
    return _search_row(env, up, number, wanted, early)


LONGEST_QUOTE = 400  # letters of a quoted text that a command still shows


def _part_of(part, source, around):
    """(what the copied part of a markdown file is, its text or its level): `heading`, `quote`, or `other` for a part that no command finds."""
    from diff_hunk_census import CensusError, section_of
    from plan_change_rules import HEADING_RE
    from plan_part_rules import QUOTED_RE
    part = part.strip().strip("`").strip()
    if quoted := QUOTED_RE.fullmatch(part):
        text = quoted[1].strip()
        # Three points stand for words that the plan leaves out.
        return ("other", None) if len(text) > LONGEST_QUOTE or re.search(r"\.\.\.|\u2026", text) or not _filtered(text) else ("quote", text)
    form, lines = HEADING_RE.fullmatch(part), _today(source, around)
    if lines is None:
        return ("heading", len(form[1])) if form else ("other", None)
    try:
        return "heading", len(HEADING_RE.match(lines[section_of(lines, part)[0]])[1])
    except CensusError:
        return "other", None


def _is_renamed(change, part, level, around):
    """`new` gives the copied section another heading, or the same one at another level. A `new` that is only a path keeps the heading."""
    from scaffold_plan import _heading_words, _is_path_word, _is_text
    new = _plain(change["new"], around).strip().strip("`").splitlines()[0] if _is_text(change.get("new")) else ""
    form = re.search(r"(#{1,6})(\s*)([^\s#].*)$", new)
    first, _blank, rest = new.partition(" ")
    words = form[3] if form else rest if _is_path_word(first.strip("`\"")) else new
    if not words.strip("`\" "):
        return False
    same = _heading_words(words.strip("\" ")) == _heading_words(part.strip().strip("`"))
    return not same or bool(form and form[2] and len(form[1]) != level)


def _copied(env, up, around, number, change):
    """The rows of a copy: each line of the old place stands in the new one, in the same order for a section. A quoted text is searched."""
    from plan_change_rules import _written
    from render_checks import Row
    from scaffold_plan import path_kind
    old = _plain(change["old"], around).strip()
    source, part = (text.strip() for text in (old.partition(" ")[0].strip("`\""), old.partition(" ")[2]))
    source = _tidy(source)
    kind, value = _part_of(part, source, around) if part and _is_marked(posixpath.splitext(source)[1]) else ("other" if part else "file", None)
    if kind == "quote":
        rows = []
        for name in _written(change, env.typed_task, around):
            rows.append(_search_row(env, up, number + len(rows), [(_literal(value, env), (name,), False)]))
        return rows
    rows = []
    for target in (path for name in _written(change, env.typed_task, around) for path in _paths(name, env, up)):
        at = number + len({row.after.split(" · ")[0] for row in rows if row.after})
        if kind != "other" and path_kind(source) == path_kind(target) == "text":
            option = _allowed(env, up)
            if kind == "heading":
                option = f"--part={shlex.quote(_literal(part.strip('`'), env))}{' --new-heading' if _is_renamed(change, part, value, around) else ''}"
            rows += _compared(env, up, at, source, target, option, "a copy without one of the lines", "")
        else:
            what = f"{code(_literal(part, env).strip('`'))} of {code(source)}" if part else code(source)
            rows.append(Row(None, None, f"- kept {at} · runner · invariant: Compare {what} with its copy in {code(target)}. Expect each statement of the old place in the copy"))
    return rows


def _allowed(env, up):
    from render_checks import _session_folder
    copy = f"{_session_folder(env)}/{session_id(env.spec, env.sprint, env.session)}-Fields.json"
    return f'--allowed "{copy}" --task {_own(env)}'


def survival_checks(env, up):
    """A source of `CHECK_SOURCES`: each statement that a change must keep."""
    import scaffold_plan as sp
    from plan_change_rules import KEEPING
    task, rows, number, cut = env.typed_task, [], 1, set()
    changes = sp._rows(task, "changes")
    around = _walked(env, up)[1] if changes else up
    for change in changes:
        found = []
        if change.get("kind") in KEEPING:
            cut |= {sp._file_key(path, up) for out in sp._home_outputs(change, task, around) for path in _paths(out["path"], env, up)}
            if sp._is_texts(change.get("keeps")) and (row := _searched(env, up, around, number, change)):
                found = [row]
        elif change.get("kind") == "copy" and sp._is_text(change.get("old")):
            found = _copied(env, up, around, number, change)
        rows += found
        number += len([row for row in found if row.after])
    for out, paths in _outputs(env, up):
        for path in paths if out.get("action") == "edit" and not sp._has(out, "made_by") else ():
            if sp.path_kind(path) == "text" and sp._file_key(path, up) not in cut:
                rows += _compared(env, up, number, path, path, _allowed(env, up), "a line that went and that no change names", _when(out, env))
                number += 1
                cut.add(sp._file_key(path, up))
    return rows
