"""The checks for a task whose input has not landed.

`render_steps.py` prints the first two functions, and `render_checks.py` the third. Both import this module, so it imports them only inside its functions.

* `landed_lines(env, up)` gives the lines before step 1, or none: the items for each input. Every command runs from the project
  root in bash, and its item has a HALT. There are four kinds of items:
  * A read of a file that an earlier task writes: a search for the `part`, or without one for each text that the producer leaves in the file.
    A producer that names no text leaves the file itself. A file that may stay away counts only when it exists.
  * A read with `only_if`: the runner compares the part with the values, because a value has no fixed form in its file.
  * An output with the action `edit`: git shows no open edit, in the repository that holds the file. No task commits inside a session, so a file that an
    earlier task of the session writes is dirty on correct work. Its item shows the open edits and names these tasks instead.
  * A file that a task of an earlier sprint also writes: a search for the texts of that task. Two sprints that may run in each order get no item.
  A command searches only a sure form, which the file holds as it is typed: a heading, a symbol in the form of code (`load_rows`, `Table.load`, `load(path)`), one text in
  quotation marks or in code marks, and a name in `holds` whose `kind` is `column`, `key`, `symbol` or `status`. A `part` in other words is sure when it names one of these texts, or a
  heading that stands in the file today. Each other text describes the work, whatever the kind of its change, and so does each `new` of a design. The runner looks for it in an item without a HALT. A text is
  not sure any more when later work names a piece of it, or names a heading below which it can stand: only a heading of the same or a higher level surely stands outside of that section.
  A `new` that opens with a path names a place, so only the words behind the path count, and only for the file that it names.
* `picked_lines(env, up, n, step)` gives the lines directly behind step `n`, when the step makes the fact that names a file to edit. The runner
  leaves out a file with open edits and reports it.
* `landed_checks(env, up)` is a source of `CHECK_SOURCES`. It gives one Before row for each producer in another session, by `dispatch_preflight.py depends`,
  or for a whole session an item to read, one Before row for each report of such a producer that owes the line `**Verdict:** PASS`, and one After row for each co-writer.
* `search(words, texts, folder)` gives the command that ends with 0 when each text stands in the files, whose paths are words of bash. It accepts what `find_part` accepts. A heading
  in a file with headings needs its level and its words, and a comment, code marks, stars and closing `#` signs do not count. Any other text may run over a line break, also over the
  mark of a quote or a list in front of the next line. A symbol is searched by its bare name, because its parameters can get types.

What it cannot see: a file outside every repository, and one that git ignores, have no open edits for it. A column is searched as a word, so the
same word elsewhere in the file passes, and so does a heading in a fenced block. A file that only an effect names has no item. When a later task removes a whole function,
a quoted text of its body is still searched.
"""

import posixpath
import re
import shlex
import sys
from collections import namedtuple
from types import SimpleNamespace

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

from render_rows import plan_text, printed_ids, session_dir, task_filename, task_id
from render_shared import Written, _meet, _parts, writes_of
from render_tables import _joined, code

PASS_LINE = r"^\*\*Verdict:\*\* PASS[[:space:]]*$"
FACT_RE = re.compile(r"(?<!\{)\{fact:([^{}]+)\}(?!\})")
PRODUCER_RE = re.compile(r"[A-Z][A-Z0-9]*-S\d+-\d+(?:-(\d+[a-z]?))?$")
OPEN_RE = re.compile(r"\{(?:census|link|fact|claim):")  # a value that nobody knows before the run
RETURNS_RE = re.compile(r"(?<=\))\s*->\s*[\w.\[\], |]+:?$")  # the type behind a signature, which the file can spell in another way
CODE_NAME_RE = re.compile(r"[_$@]|::|\w\.[A-Za-z_]|[a-z][A-Z]")  # what a plain word of a sentence does not have
NAMED_KINDS = ("column", "key", "symbol", "status")  # the kinds of `holds` whose name stands in the file


# ---------------------------------------------------------------- the search for a text

# A file as `find_part` reads its headings: no byte order mark, no comment, one blank between two words, and no code mark, star or `#` around the words.
TITLES = r"-e $'s/^\xEF\xBB\xBF//' -e 's/<!--.*//; s/[[:space:]]+/ /g; s/^(#+) #* ?[`*]* ?/\1 /; s/ ?#* ?$//; s/ ?[`*]* ?$//'"
QUOTE_MARKS = "'s/^([[:space:]]*>)+//'"
LINE_MARKS = "'s/^([[:space:]]*(>|([-*+]|[0-9]+[.)])[[:space:]]))+//'"
FLAT = "tr -s ' \\t\\r\\n' ' '"
# What a command looks for. `kind` is `heading`, `text`, or `any case` for a text whose letters can be small or large.
Needle = namedtuple("Needle", "words kind")


def _title_of(text):
    """(the level, the words) of a text that is a heading, or None."""
    from plan_change_rules import _headings
    from scaffold_plan import _flat
    return next(((level, _flat(words)) for _k, level, words in _headings([text.strip()], ()) if words), None) if "\n" not in text.strip() else None


def _heading(text):
    """`_title_of` a text, also of one in quotation marks."""
    from plan_part_rules import QUOTED_RE
    quoted = QUOTED_RE.fullmatch(text.strip())
    return _title_of(quoted[1] if quoted else text)


def _is_file_name(text):
    """A text ends in the ending of a file, as `load_rows.py` does and `Table.load` does not."""
    from plan_program_texts import LANGUAGES
    from scaffold_plan import EXECUTED, MEDIA_ENDINGS, TEXT_ENDINGS
    return posixpath.splitext(text)[1].lower() in {*TEXT_ENDINGS, *MEDIA_ENDINGS, *EXECUTED, *LANGUAGES}


def _needles(text):
    """The `Needle` tuples of a text that a file must hold. One of them is enough."""
    from plan_part_rules import QUOTED_RE, SYMBOL_RE
    text = text.strip()
    quoted = QUOTED_RE.fullmatch(text)
    if title := _heading(text):
        heading = Needle(f"{'#' * title[0]} {title[1]}", "heading")
        return [heading, Needle(" ".join(quoted[1].split()), "text")] if quoted else [heading]
    if quoted:
        return [Needle(" ".join(quoted[1].split()), "text")]
    text = " ".join(RETURNS_RE.sub("", text.strip("`").strip() or text).split())
    symbol = None if _is_file_name(text) else SYMBOL_RE.fullmatch(text)
    pieces = re.split(r"::|\.", symbol[1]) if symbol else [text]
    return [Needle(text if any(piece[:1].isdigit() for piece in pieces) or not pieces[-1] else pieces[-1], "text")]


def _has_titles(word):
    """The file behind a word of bash can have headings."""
    from plan_change_rules import HEADING_FILES
    return posixpath.splitext(word.rstrip("\"'"))[1].lower() in HEADING_FILES


def _command(words, needle, folder):
    """The command that ends with 0 when one needle stands in the files, or below the folder."""
    files, hush = " ".join(words), " 2>/dev/null" if len(words) > 1 else ""

    def read(script):
        return f"find {files} -type f -exec sed -E {script} {{}} +" if folder else f"sed -E {script} {files}{hush}"

    text, option = needle.words, "a" if folder else ""
    if needle.kind == "heading" and (folder or any(map(_has_titles, words))):
        return f"{read(TITLES)} | grep -c{option}xF -- {shlex.quote(text)}"
    text = re.sub(r"^(?:>\s*)+(?=\S)", "", text)
    option += "i" if needle.kind == "any case" else ""
    whole = "w" if re.match(r"\w", text) and re.search(r"\w$", text) else ""
    # The first reading keeps the mark of a list, because the text can hold it. The second one drops it in front of a wrapped line.
    first = read("''" if " > " in text else QUOTE_MARKS)
    return f"{{ {first} | {FLAT}; echo; {read(LINE_MARKS)} | {FLAT}; }} | grep -c{option}{whole}F -- {shlex.quote(text)}"


def _search(words, wanted, folder):
    """The command for a list of texts, each one given as its needles."""
    found = []
    for needles in wanted:
        commands = list(dict.fromkeys(_command(words, needle, folder) for needle in needles))
        found.append(commands[0] if len(commands) == 1 else f"{{ {' || '.join(commands)}; }}")
    return " && ".join(dict.fromkeys(found))


def search(words, texts, folder=False):
    """The command that ends with 0 when each text stands in the files, or below the folder."""
    return _search(words, map(_needles, texts), folder)


def _asked(part, lines):
    """The needles of a typed part in the words that these lines hold, or None when they hold none."""
    from plan_part_rules import _found
    words, quoted, hits = _found(lines, part, True, "")
    if not hits:
        return None
    if quoted:
        return _needles(f'"{words}"')
    name = " ".join(words.strip().strip("`").split())
    if not _title_of(words) and (title := _title_of(lines[hits[0][0] - 1])) and name not in title[1] and name.lower() in title[1].lower():
        return [Needle(name, "any case")]  # `step 4` names the heading `### Step 4: Commit`
    return _needles(words)


# ---------------------------------------------------------------- the tasks and their files

def _own(up):
    from scaffold_plan import _numbered_id
    return _numbered_id(up, up["task"])


def _tasks(env, up):
    """(the names around each task in front of this one, in the order of the plan)."""
    from plan_conditions import _all_tasks
    kept = vars(env.rec).setdefault("kept", {})
    if "landed tasks" not in kept:
        kept["landed tasks"] = _all_tasks(env.typed_plan, up["site"].root, up["config"])
    own, before = _own(up), []
    for around in kept["landed tasks"]:
        if _own(around) == own:
            break
        before.append(around)
    return before


def _word(path, up):
    """A path as one word of bash. The `Outputs/` of another session stands below the folder of that session."""
    from render_checks import shell_word
    return shell_word(path, SimpleNamespace(sprint=up["sprint"], session=up["session"]))


def _is_folder(path):
    return path.endswith(("/", "\\"))


def _written(path, up, out=None):
    from scaffold_plan import _file_key
    return Written(_file_key(path, up), path, "", out)


def _writers(mine, before):
    """[(the names around a task, its write)] for each earlier task that leaves something at the place of `mine`."""
    found = []
    for around in before:
        for written in writes_of(around):
            if _meet(mine, written):
                if written.does.startswith("move to ") or (written.out or {}).get("action") == "delete":
                    if written.key == mine.key:
                        found = []  # nothing of the older work is left
                    continue
                found.append((around, written))
    return found


def _opens(text, up):
    """(the path, the words behind it) of a text that opens with a path, or None."""
    import scaffold_plan as sp
    from plan_fields import _plain
    names = [_plain(name, up).strip() for out in sp._rows(up["task"], "outputs") if sp._is_text(out.get("path"))
             for name in (out["path"], out.get("moved_from"), *sp._split_paths(out)) if sp._is_text(name)]
    for name in sorted(names, key=len, reverse=True):  # a path of the task can hold a blank
        spelled = r"[/\\]".join(map(re.escape, re.split(r"[/\\]", name.rstrip("/\\").removeprefix("./"))))
        if spelled and (m := re.match(rf"\s*[`\"']?(?:\./)?{spelled}[/\\]?[`\"']?(?=$|\s|::|[,;:])", text)):
            return name, text[m.end():]
    m = re.match(r"\s*[`\"']?((?:~|\.{1,2}|[A-Za-z]:)?[\w.{}@+/\\-]*\w[\w.{}@+/\\-]*?)[`\"']?(?=$|\s|::|[,;:](?:\s|$))", text)
    if m and (re.search(r"[/\\]", m[1]) or posixpath.splitext(m[1])[1].lower() in sp.TEXT_ENDINGS | sp.MEDIA_ENDINGS | sp.EXECUTED):
        return m[1], text[m.end():]
    return None


def _quoted_whole(text):
    """The whole text is one quoted text."""
    from plan_part_rules import QUOTED_RE
    text = text.strip()
    return QUOTED_RE.fullmatch(text) is not None and text[0] not in text[1:-1]


def _places(text, up, behind=False):
    """[(path, the words behind it)] of a text that names places, else []. With `behind` the path can also stand behind the words, as in `## Keys of docs/a.md`."""
    if _quoted_whole(text) and not ((one := _opens(text.strip()[1:-1], up)) and re.fullmatch(r"\s*(?:#{1,6}\s.*)?", one[1])):
        return []
    text = text.strip()[1:-1] if _quoted_whole(text) else text
    if behind and (m := re.fullmatch(r"(.*\S)\s+(?:in|of)\s+(\S+)", text.strip())) and not _opens(text, up) and (one := _opens(m[2], up)) and not one[1].strip():
        return [(one[0], m[1])]
    found, one = [], _opens(text, up)
    while one:
        path, rest = one
        cut = next((m for m in re.finditer(r"^\s*(?:[,;]|and\b)?\s*|[,;]\s*(?:and\s+)?|\s+and\s+", rest) if _opens(rest[m.end():], up)), None)
        found.append((path, (rest[:cut.start()] if cut else rest).strip(" ,;:")))
        one = _opens(rest[cut.end():], up) if cut else None
    return found


def _is_at(path, written, up):
    """A path that a text names is the file of a write, the end of its path, or a file in its folder."""
    from scaffold_plan import _below, _file_key
    key = _file_key(path, up)
    return _below(key, written.key) is not None or f"/{written.key}".endswith(f"/{key}")


def _homes(change, up):
    import scaffold_plan as sp
    return sp._home_outputs(change, up["task"], up)


def _olds(up, written):
    """The texts that a task takes out of a file. A copy takes nothing out."""
    import scaffold_plan as sp
    from plan_fields import _plain
    from plan_producer_rules import RELOCATES
    found = []
    for change in sp._rows(up["task"], "changes"):
        if not sp._is_text(change.get("old")) or change.get("kind") in ("copy", "design"):
            continue
        old, homes = _plain(change["old"], up), _homes(change, up)
        if change.get("kind") in (*RELOCATES, "remove", "shorten") and (places := _places(old, up, True)):
            found += [words for path, words in places if words and _is_at(path, written, up)]
        elif any(out is written.out for out in homes):
            new = _plain(change["new"], up) if change.get("kind") in RELOCATES and len(homes) > 1 and sp._is_text(change.get("new")) else ""
            if not any(_is_at(path, written, up) for path, _words in _places(new, up, True)):  # the text arrives there
                found.append(old)
    return found


def _is_gone(text, olds):
    from plan_part_rules import find_part
    return any(find_part([old], text, True) for old in olds)


def _is_name(text):
    """A text has a sure form: a heading, one text in quotation marks or in code marks, or a symbol in the form of code."""
    from plan_part_rules import SYMBOL_RE
    text = text.strip()
    if _title_of(text) or _quoted_whole(text) or re.fullmatch(r"`[^`]*[^`\s][^`]*`", text):
        return True
    symbol = SYMBOL_RE.fullmatch(RETURNS_RE.sub("", text))
    return bool(symbol and re.search(r"[A-Za-z_]", symbol[1]) and ("(" in text or CODE_NAME_RE.search(symbol[1])))


def _news(change, new, written, up):
    """[(text, whether its form is sure)] that a change leaves in a file."""
    from plan_fields import _plain
    from plan_producer_rules import RELOCATES
    from render_acceptance import _names_output
    from scaffold_plan import _is_text
    kind = change.get("kind")
    if kind == "design":
        return [(new, False)]
    if places := _places(new, up, kind in RELOCATES):  # the text names a place, and not what stands there
        return [(words, _is_name(words)) for path, words in places if words and _is_at(path, written, up)]
    if kind in RELOCATES:
        homes, told = _homes(change, up), " ".join(_plain(change[key], up) for key in ("old", "keeps_from") if _is_text(change.get(key)))
        givers = _names_output(told, up["task"], up)
        goals = [home for home in homes if not any(home is giver for giver in givers)] or homes
        if not any(home is written.out for home in goals):
            return []
        return [(new, len(goals) == 1 and _is_name(new))]
    return [(new, _is_name(new))]


def _is_said(text):
    """Free words around a name, such as `the Owner column`."""
    from plan_part_rules import SAID_RES
    return any(form.fullmatch(text.strip()) for form in SAID_RES) and not _title_of(text) and not _quoted_whole(text)


def _texts(up, written, root, olds=()):
    """(the texts of a sure form that the work of a task leaves in a file, the other ones), without those that later work takes out."""
    import scaffold_plan as sp
    from plan_part_rules import QUOTED_RE, find_part
    holds, changes = _parts(written, up, root)
    rows = [change for change in sp._rows(up["task"], "changes") if any(out is written.out for out in _homes(change, up))] if changes else []
    kinds = [part.get("kind") for part in sp._rows(written.out or {}, "holds") if sp._is_text(part.get("name"))]
    found = {name: _is_name(name) or (kind in NAMED_KINDS and not (name.startswith("the ") and _is_said(name)))
             for name, kind in zip(holds, kinds, strict=True) if not ("/" in name and sp._is_path_word(name))}
    for change, (_kind, new) in zip(rows, changes, strict=True):
        for text, sure in _news(change, new, written, up) if new else ():
            found[text] = found.get(text) or sure
    # The level of the highest heading that later work names, also in free words. Below it no text is sure.
    titles = {text: title[0] for text in found if (title := _heading(text))}
    cut = min([title[0] for old in olds if (title := _heading(old))]
              + [level for old in olds if not QUOTED_RE.fullmatch(old.strip()) for text, level in titles.items() if find_part([text], old)], default=7)
    kept = {text: sure and titles.get(text, 7 if cut < 7 else 0) <= cut and not any(find_part([text], old) for old in olds)
            for text, sure in found.items() if text and not OPEN_RE.search(text) and not _is_gone(text, olds)}
    return [text for text, sure in kept.items() if sure], [text for text, sure in kept.items() if not sure]


def _left(writers, root, extra=()):
    """[(names, write, texts, descriptions)]: what each writer leaves, without what a later one takes out. `extra` holds the texts that the task itself takes out."""
    return [(around, written, *_texts(around, written, root, [*extra, *(old for later, other in writers[k + 1:] for old in _olds(later, other))]))
            for k, (around, written) in enumerate(writers)]


def _place(mine, up, written, around):
    """(the path, the names around the task that spells it) of the narrower one of two places."""
    return (written.path, around) if len(written.key) > len(mine.key) else (mine.path, up)


def _part_of(part, mine, left, root):
    """(the names around the writer, its write, the text to name, its needles) for a typed part. The needles are None when its form is not sure."""
    from plan_change_rules import HEADING_FILES
    from plan_part_rules import find_part, text_lines
    for around, written, texts, _said in reversed(left):
        for text in texts:
            if find_part([text], part):
                return around, written, text, _asked(part, [text]) or _needles(text)
    file = root / mine.key
    titles = [line for line in text_lines(file) or () if _title_of(line)] if file.suffix.lower() in HEADING_FILES else []
    return *left[-1][:2], part, _needles(part) if _is_name(part) else _asked(part, titles)


# ---------------------------------------------------------------- the lines before step 1

def _item(what, command, halt, expect="exit 0"):
    return f"- {what}: {code(command)} \u2192 expect {expect}. Else HALT: {halt}"


def _reads(env, up, before):
    """The items of the reads: the text of an earlier task, and the values with which the task goes on."""
    import scaffold_plan as sp
    from plan_edges import paths_of
    root, place = up["site"].root, task_id(env.spec, env.sprint, env.session, env.task)

    def told(text, n):
        return " ".join(plan_text(text, env.typed_plan, f"{place}, step {n}, `reads`", root, task=up["task"]).split())

    for n, step in enumerate(sp._rows(up["task"], "steps"), 1):
        for read in sp._rows(step, "reads"):
            if not sp._is_text(read.get("path")):
                continue
            part = told(read["part"], n) if sp._is_text(read.get("part")) else ""
            values = [code(told(value, n)) for value in sp._spec_strings(read.get("only_if")) if value.strip()]
            for path in paths_of(read["path"], up):
                if OPEN_RE.search(path):
                    continue
                mine = _written(path, up)
                left = _left(_writers(mine, before), root)
                if left:
                    yield from _landed(n, mine, part, left, read, up)
                if values:
                    away = " When the file does not exist, do what the step says." if sp._is_text(read.get("if_absent")) else ""
                    yield (f"- Step {n} goes on only with {' or '.join(values)}: read {f'{part} in ' if part else ''}{code(path)}. Another value, more than one of them, a template line or no value: "
                           f"HALT, and report the value{f' of {_names([left[-1][0]], up)}' if left else ''}.{away}")


def _look(front, name, said, away=""):
    """The item for texts whose form is not sure. The runner reads the file and judges, without a HALT."""
    return (f"- {front}: open the file, and look for {_joined([code(text) for text in said])}. These words describe what {name} writes, so no command searches them.{away} "
            f"When you do not find it, report it with the name of {name}.")


def _landed(n, mine, part, left, read, up):
    """The items for a read of a file that earlier tasks write."""
    import scaffold_plan as sp
    root = up["site"].root
    if part and not OPEN_RE.search(part):
        around, written, text, needles = _part_of(part, mine, left, root)
        found = [(around, written, [text] if needles else [], [needles], [] if needles else [text])]
    else:
        found = [(around, written, texts, map(_needles, texts), said) for around, written, texts, said in left]
    commands, faults, looks = [], [], []
    for around, written, texts, needles, said in found:
        path, spelled_by = _place(mine, up, written, around)
        word, words = _word(path, spelled_by), []
        if not part and (parts := sp._split_paths(written.out or {"path": path})) and not _is_folder(path):  # each text can stand in any part of the split
            words = [_word(one, around) for one in (written.out["path"], *parts)]
        media, front = sp.path_kind(path) == "media", f"Step {n} reads {code(mine.path)}"
        command = _search(words or [word], needles, _is_folder(path)) if texts and not media else f"test -e {word}"
        away = sp._is_text(read.get("if_absent")) or sp._has(written.out or {}, "when") or sp._has(written.out or {}, "split")
        if away:
            command = f"{{ test ! -e {word} || {{ {command}; }}; }}" if len(found) > 1 else f"test ! -e {word} || {{ {command}; }}"
        commands.append(command)
        name = _names([around], up)
        faults.append(f"{name} has not written {_joined([code(text) for text in texts])}" if texts else f"{name} has not written the file")
        if said:
            looks.append(_look(front, name, said, " A file that does not exist is no fault here." if away else ""))
    return [_item(f"Step {n} reads {code(mine.path)}", " && ".join(dict.fromkeys(commands)), f"{', or '.join(dict.fromkeys(faults))}."), *looks]


def _names(ups, up):
    return _joined([printed_ids(name, up["plan"]) for name in dict.fromkeys(map(_own, ups))])


def _in_git(path, up):
    """(the front of a git command, the path behind `--`), or None for a file that no repository holds. A session file starts at the run-time plan root."""
    from plan_fields import repository_of
    from render_rows import is_outputs_path
    from render_waits import _in_repository
    from scaffold_plan import _file_key
    root = up["site"].root
    if repository_of(root / _file_key(path, up)) is None:
        return None
    if is_outputs_path(path):
        return 'git -C "{run:plan_root}"', f"{session_dir(up['sprint'], up['session'])}/{path}"
    repository, inside = _in_repository(path, up, root)
    return "git" if repository == "." else f"git -C {shlex.quote(repository)}", f"{inside}/" if _is_folder(path) else inside


def _spec(path, exclude=False):
    """A path behind `--` of git, which reads a glob in it unless the word `literal` stands in front."""
    marks = [*(["exclude"] if exclude else []), *(["literal"] if re.search(r"[*?\[]", path) else [])]
    front = f":({','.join(marks)})" if marks else ""
    return shlex.quote(front + path.replace("\\", "/"))


def _made_here(up):
    """{id of a fact that the task makes: the number of its step}. A fact that names no step is there after the last one."""
    import scaffold_plan as sp
    own, last, found = _own(up), len(sp._rows(up["task"], "steps")), {}
    for fact in sp._rows(up["plan"], "facts"):
        made = re.fullmatch(r"(\S+)(?:\s+step\s+(\d+))?", str(fact.get("made_by")).strip())
        if made and made[1] == own:
            found[str(fact.get("id"))] = int(made[2] or last)
    return found


def _facts_in(out):
    """The facts that name the file of an output."""
    import scaffold_plan as sp
    return {*FACT_RE.findall(out["path"]), *([re.sub(r"^\{fact:(.+)\}$", r"\1", out["names_from"].strip())] if sp._is_text(out.get("names_from")) else [])}


def _edits(up):
    import scaffold_plan as sp
    return [out for out in sp._rows(up["task"], "outputs") if sp._is_text(out.get("path")) and out.get("action") == "edit"]


def _clean(env, up, before):
    """The items of the files that the task edits: no open edit, or only those of earlier tasks of the session."""
    import scaffold_plan as sp
    from plan_edges import paths_of
    made, session = _made_here(up), [around for around in before if around["session"] is up["session"]]
    for out in _edits(up):
        if _facts_in(out) & made.keys():
            continue
        for path in paths_of(out["path"], up):
            if FACT_RE.search(path):  # a value that the session measures at its start
                path = plan_text(path, env.typed_plan, f"{_own(up)}, `outputs`", up["site"].root, True, up["task"])
            place = _in_git(path, up)
            if place is None:
                continue
            git, inside = place
            mine, around_it, apart = _written(path, up, out), [], []
            for around, written in _writers(mine, session):
                (apart if written.key != mine.key and len(written.key) > len(mine.key) else around_it).append((around, written))
            if around_it:
                names = _names([around for around, _written_there in around_it], up)
                yield (f"- {code(path)} holds open edits of {names}, because no task commits in a session: {code(f'{git} diff HEAD -- {_spec(inside)}')} shows them. "
                       f"HALT when it shows an edit that {names} did not make.")
                continue
            left_out = [_spec(place[1], exclude=True) for around, written in apart if (place := _in_git(written.path, around))]
            command = " ".join([f"{git} status --porcelain --", _spec(inside), *dict.fromkeys(left_out)])
            if not sp._has(out, "when") and not OPEN_RE.search(path):
                command = f"test -e {_word(path, up)} && {command}"
            if sp._is_text(out.get("names_from")):
                name = out["names_from"].strip()
                listed = plan_text(name if name.startswith("{") else f"{{fact:{name}}}", env.typed_plan, f"{_own(up)}, `names_from`", up["site"].root, task=up["task"])
                yield f"- The files that the task edits in {code(path)} are clean: {code(command)} \u2192 expect exit 0. HALT when it prints one of these files, because another session has open edits in it: {listed}"
            else:
                yield _item(f"{code(path)} is clean", command, "the file is missing, or another session has open edits in it.", "exit 0 and no output")


def _co_writers(env, up, before, after=False):
    """[(the names around a task of an earlier sprint, the path of this task, the command or None, the texts, the descriptions)] for each file that both write."""
    import scaffold_plan as sp
    from plan_edges import paths_of
    from plan_order_rules import _pairs
    apart, number, root, found = _pairs(env.typed_plan), up["sprint"].get("number"), up["site"].root, []
    for out in sp._rows(up["task"], "outputs"):
        if not sp._is_text(out.get("path")) or out.get("action") not in ("edit", "move"):
            continue
        source = out["moved_from"] if out["action"] == "move" and sp._is_text(out.get("moved_from")) else out["path"]
        for path in paths_of(source, up):
            if OPEN_RE.search(path):
                continue
            mine = _written(path, up, out)
            for around, written, texts, said in _left(_writers(mine, before), root, _olds(up, mine) if after else ()):
                if around["sprint"] is up["sprint"] or {number, around["sprint"].get("number")} in apart or not (texts or said):
                    continue
                at, spelled_by = _place(mine, up, written, around)
                if after and out["action"] == "move":
                    from plan_fields import _plain
                    at, spelled_by = _plain(out["path"], up).strip() + (at[len(mine.path):] if len(at) > len(mine.path) and at.startswith(mine.path) else ""), up
                paths = [at, *(sp._split_paths({**out, "path": at}) if after else ())]
                found.append((around, at, search([_word(one, spelled_by) for one in paths], texts, _is_folder(at)) if texts else None, texts, said))
    return found


def landed_lines(env, up):
    """The lines before step 1 of a task: the checks for each input."""
    before = _tasks(env, up)
    clean = list(_clean(env, up, before))
    items = [*_reads(env, up, before), *clean]
    for around, path, command, texts, said in _co_writers(env, up, before):
        name = _names([around], up)
        if said:
            items.append(_look(f"{name} writes {code(path)} first", name, said))
        if command:
            items.append(_item(f"{name} writes {code(path)} first", command, f"{name} has not written {_joined([code(text) for text in texts])}."))
    if not items:
        return []
    again = " A later dispatch of this task finds the open edits of the earlier one, so it leaves out the checks for open edits." if clean else ""
    return ["", ("Before step 1, run each check of this list from the project root in `bash`. A HALT starts no step: end with BLOCKED, and report the item and the task that it names."
                 f"{again}"), "", *dict.fromkeys(items)]


# ---------------------------------------------------------------- the choice of a step

def picked_lines(env, up, n, step):
    """The lines directly behind step `n`, when the step picks a file at run time."""
    made, before = _made_here(up), _tasks(env, up)
    session, lines = [around for around in before if around["session"] is up["session"]], []
    for out in _edits(up):
        facts = [name for name in _facts_in(out) if name in made]
        if not facts or max(made[name] for name in facts) != n:
            continue
        front = FACT_RE.split(out["path"])[0].rpartition("/")[0]
        place = _in_git(f"{front}/" if front else "./", up)
        git = place[0] if place else "git"
        repository = f" The paths start at {code(shlex.split(git)[-1])}." if git != "git" else ""
        near = [around for around in session if any(not front or written.key == front or written.key.startswith(f"{front}/") for written in writes_of(around))]
        names = _names(near, up) if near else ""
        lines.append(f"{' ' * len(f'{n}. ')}- **Test the choice:** run {code(f'{git} status --porcelain -- <each file that the step picked>')} from the project root in `bash`.{repository} It prints each file "
                     f"with open edits. Another session has changed it, so leave it out and report it.{f' An edit that {names} made in this session does not count.' if names else ''} HALT when no file is left.")
    return list(dict.fromkeys(lines))


# ---------------------------------------------------------------- the checks of the Before and the After block

def _owes_pass(out, around):
    """An output is a report with a verdict line, and PASS is one of its words."""
    import scaffold_plan as sp

    def is_line(name):
        return re.sub(r"[*:`\s]", "", str(name)).casefold() == "verdict"

    if not sp._is_text(out.get("path")) or not out["path"].lower().endswith(".md") or out.get("action") == "delete":
        return False
    if not any(is_line(part.get("name")) and part.get("kind") != "column" for part in sp._rows(out, "holds")):
        return False
    lists = [words for verdict in sp._rows(around["task"], "verdicts") if is_line(verdict.get("name")) and (words := sp._plain_words(sp._word_list(verdict, around)))]
    return not lists or any("PASS" in words for words in lists)


def _other_values(path, around, up):
    """A step of the task reads the report and goes on with another value than PASS."""
    import scaffold_plan as sp
    from plan_edges import paths_of
    key = sp._file_key(path, around)
    return any(sp._file_key(typed, up) == key and any(value.strip() != "PASS" for value in sp._spec_strings(read.get("only_if")))
               for step in sp._rows(up["task"], "steps") for read in sp._rows(step, "reads") if sp._is_text(read.get("path")) for typed in paths_of(read["path"], up))


def _early(row):
    return row._replace(after=None)


def landed_checks(env, up):
    """A source of `CHECK_SOURCES`: the state of each producer in another session, and the marker of each co-writer."""
    import scaffold_plan as sp
    from plan_fields import _plain
    from render_checks import Row, _built_place, check_row
    from render_order import depends_of
    before, more, producers, reports = _tasks(env, up), _built_place(env), [], []
    known, own = {printed_ids(_own(around), env.typed_plan): around for around in before}, task_id(env.spec, env.sprint, env.session, env.task)
    file = f'"{{run:plan_root}}/{session_dir(env.sprint, env.session)}/{task_filename(env.spec, env.sprint, env.session, env.task)}"'
    # The Depends On line holds these entries, and the script looks each one up. A number names a task of this session.
    for name, place in dict.fromkeys((found[0], found[1]) for entry in depends_of(env, env.task) if (found := PRODUCER_RE.search(str(entry)))):
        around = known.get(name)
        if name.rpartition("-")[0] == own.rpartition("-")[0]:
            continue
        if place is None:  # a whole session, for which the script has no answer
            text = f"- producer {len(producers) + 1} \u00b7 runner \u00b7 invariant: Read the table under `## Step Completion Status` of `{name}-Recovery.md`. Expect COMPLETE in each row. Else HALT, because {name} is not complete"
            producers.append(Row(None, text, None))
            continue
        halt = ("on a miss", f"HALT, because {name} is not complete")
        command = f'python -B "{{plugin_root}}/scripts/dispatch_preflight.py" depends --candidate {file} --plan-root "{{run:plan_root}}" | grep -cE \'^complete: {name}[[:space:]]*$\''
        producers.append(_early(check_row(f"producer {len(producers) + 1}", command, ["= 1"], fails=f"a Recovery row of {name} without COMPLETE", more=[halt, *more], measured=False)))
        for out in sp._rows(around["task"], "outputs") if around else ():
            if not _owes_pass(out, around):
                continue
            path = _plain(out["path"], around).strip()
            if OPEN_RE.search(path) or _other_values(path, around, up):
                continue
            word = _word(path, around)
            command = f"{f'test ! -e {word} || ' if sp._has(out, 'when') else ''}grep -cE '{PASS_LINE}' {word}"
            halt = ("on a miss", f"HALT, because the report of {name} does not say PASS")
            reports.append(_early(check_row(f"verdict {len(reports) + 1}", command, ["exit 0"], fails="the line of the template with all of its words", more=[halt, *more], measured=False)))
    markers = []
    for around, path, command, _texts_there, said in _co_writers(env, up, before, after=True):
        name = _names([around], up)
        if command:
            markers.append(check_row(f"co-writer {len(markers) + 1}", command, ["exit 0"], fails=f"a file without a text of {name}", more=[("file", path), *more], before=False, measured=False))
        if said:
            markers.append(Row(None, None, f"- co-writer {len(markers) + 1} \u00b7 runner \u00b7 invariant: Read {code(path)}. Expect what {name} wrote there, described as {_joined([code(text) for text in said])}"))
    return [*producers, *reports, *markers]
