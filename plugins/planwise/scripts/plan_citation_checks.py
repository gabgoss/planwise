"""The checks of `plan_checks.py` on a citation that does not resolve, and on a labelled quote that its source does not hold. Each one warns.

* text-citation: a section sign in a sentence, by `check_tree` of `check_section_citations.py`, and a step of a handler, such as `run.md` Step 4.3.5, by the
  headings and the numbered items of that handler and its Parts. The trees are the installed plugin and each source tree of the plugin in which an output of the
  plan lies. A citation has to resolve in each of them. A file of the project that the sentence names counts too, and so does a section that a task writes.
* bare-line: a line number of a file without a quoted text beside it, or whose lines lack that text, by `check_file_lines`. `x.md:12`, `x.md` line 12 and
  line 12 of `x.md` are one form. A path that names no file is left out.
* text-symbol: a name with brackets or a dot in code marks that the file of the same sentence does not hold, by `check_symbols`. A name that the plan makes, one
  that the sentence adds or uses, and one that it calls absent are left out, and so is a sentence that names only text or data files.
* source-words: this Part, Part 2, above or below in a pasted text, because the words point into its source. A pasted text is a claim of the kind `quote`, a
  labelled quote, a callout or a fence whose lead-in line names a file, and each line of an Execution Input.
* quoted-block: a labelled quote of a plan file that none of its sources holds, by `check_quote_sources.py`. The sources are the `source.path` values of the
  session and the files that the same section names. The message gives the first line that differs.

`first_difference(lines, sources)` gives (the first line of a quote that differs, the line that the nearest source has there or None).

What it cannot see: a citation in a text that the build changes when it writes it, a wrong file with a name that the plugin has too, a new section that no typed
field names, a pasted text without a label or a file in front of it, and a quote inside a typed field.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import bisect
import difflib
import os
import re
from pathlib import Path

from lint_verification_gates import SEVERITY_WARNING
from plan_part_rules import PLUGIN
from plan_texts import (
    SAMPLE_FOLDER,
    TEXT_MOMENTS,
    sample,
    texts_of,
    told,
    unmarked,
    words,
)
from plan_value_checks import file_bytes

FILE_RE = re.compile(r"(?<![\w./~{}<>\\-])(?:[A-Za-z]:)?[\w.~/{}\\-]*[\w}-]\.[A-Za-z][A-Za-z0-9]{0,7}(?![\w/])")
UNKNOWN_RE = re.compile(r"[{}*?<>$]")
FILED = frozenset({"line", "item", "row", "heading", "fill", "name", "callout", "code"})  # the kinds of a line of a file

_NUMBER = r"\d+[a-z]?(?:\.\d+[a-z]?)*"
_STEPS = rf"(?P<steps>{_NUMBER}(?:(?:,\s+|\s+and\s+|,\s+and\s+|\s+or\s+)(?:Steps?\s+)?{_NUMBER}(?![\w%]))*)(?![\w%])"
_NAMED = r"(?P<file>[\w./{}-]+\.md)"
# `run.md` Step 4.3, `run.md` (Step 4.3) and `run.md`, Step 4.3. Behind a comma only a capital or a dot says that it is no step of the plan.
FILE_STEP_RE = re.compile(rf"{_NAMED}[`*]*(?:\s+\(?(?:Steps?|steps?)\s+|,\s+(?:Steps?\s+|steps?\s+(?=\d+\.\d))){_STEPS}")
STEP_FILE_RE = re.compile(rf"\b[Ss]teps?\s+{_STEPS}(?:\s+of|(?<=\d\.\d)\s+in)\s+[`*]*{_NAMED}")
STEP_HEAD_RE = re.compile(r"^#{2,6}[ \t]+[^\r\n\w]*(?:(?:Sub-?)?Steps?[ \t]+)?(\d+[a-z]?(?:\.\d+[a-z]?)*)(?![\w%])", re.IGNORECASE)
STEP_ITEM_RE = re.compile(r"^[ \t>]*(?:[-*][ \t]+)?[*_(]*(\d+[a-z]?(?:\.\d+[a-z]?)*|[a-z])[*_]*[.)]")

LINE_OF_RE = re.compile(rf"(?P<file>{FILE_RE.pattern})(?P<mark>[`*]*),?\s+\(?(?:at\s+|on\s+)?lines?\s+(?P<one>\d+)(?:\s*(?:-|\u2013|to)\s*(?P<two>\d+))?(?![\w%])")
OF_LINE_RE = re.compile(rf"\blines?\s+(?P<one>\d+)(?:\s*(?:-|\u2013|to)\s*(?P<two>\d+))?\s+(?:of|in)\s+(?P<open>[`*]*)(?P<file>{FILE_RE.pattern})", re.IGNORECASE)
HAS_LINE_RE = re.compile(r"\.[A-Za-z][A-Za-z0-9]{0,7}[`*]{0,2}:\d")

DATA = frozenset({".md", ".txt", ".json", ".jsonl", ".yaml", ".yml", ".toml", ".ini", ".csv"})  # a file of these holds no function
SYMBOL_SPAN_RE = re.compile(r"`[A-Za-z_][\w.]*(?:\(|`)")
MAKES_RE = words("add", "adds", "added", "create", "creates", "write", "writes", "define", "defines", "introduce", "introduces", "new", "rename", "renames", "import", "imports",
                 "call", "calls", "use", "uses", "replace", "replaces", "make", "makes", "move", "moves", "extract", "extracts", "build", "builds", "give", "gives", "gain", "gains",
                 "no", "not", "never", "nor", "without", "lacks", "lack", "missing", "absent", "gone", "remove", "removes", "removed", "delete", "deletes", "deleted", "drop", "drops",
                 "retired", "unlike", "instead", "implement", "implements", "become", "becomes", "cannot", "wire", "wires", "through", "by", "with", "patch", "patches", "mock", "stub")

NEW_RE = words("add", "adds", "added", "create", "creates", "define", "defines", "introduce", "introduces", "new", "rename", "renames", "implement", "implements", "extract")

POINTER_RE = re.compile(
    r"(?<![\w-])(?:this Part\b|(?<!\.md )(?<!\.md` )Parts? \d+[a-z]?\b(?! of\b)|"
    r"(?<!and )(?<!or )(?:above|below)\b(?!\s+(?:\d|~|`|\{|\$|\"|\*\*|(?:the|an?|its?|it|this|that|these|those|each|every|all|any|one|zero|average|which|them|him|her|our|your|their)\b))(?![\w-]))",
    re.IGNORECASE)
INPUT_RE = re.compile(r"[^/]*-Execution-Input(?:-Part-\d+-[^/]+)?\.md")
KINDS = ((words("EI", "Execution Input"), re.compile(r"-Execution-Input[^/]*\.md$")), (words("Orchestration"), re.compile(r"-Orchestration\.md$")),
         (words("Sprint Plan"), re.compile(r"-Sprint-Plan\.md$")), (words("Master Plan"), re.compile(r"-Master-Plan\.md$")), (words("Recovery"), re.compile(r"-Recovery\.md$")))
# `Quote the path:` is an order, and no label.
ORDER_RE = re.compile(r"^[#*_ \t>-]*quote\s+(?:the|each|every|all|a|an|it|them|this|these|any|only|no|its|their|both)\b", re.IGNORECASE)


# ---- the files that a sentence names

class _Files:
    """Where a path of a sentence stands on the disk. One object serves the run."""

    def __init__(self, plan):
        import scaffold_plan as sp
        from plan_fields import _plain
        from plan_part_rules import _plugin_above
        self.plan, self.typed, self.made, self.new, copies = plan, {}, [], set(), set()
        for _where, up, task in plan.tasks:
            for text in _paths(task):
                key = _plain(text, up).strip().replace("\\", "/")
                self.typed.setdefault(key.rstrip("/").rpartition("/")[2], []).append(key)
            for out in sp._rows(task, "outputs"):
                if sp._is_text(out.get("path")) and (copy := _plugin_above(plan.root / sp._file_key(_plain(out["path"], up), up))):
                    copies.add(copy.resolve())
                if sp._is_text(out.get("path")) and out.get("action") not in ("edit", "delete"):
                    self.new.add(_plain(out["path"], up).strip().replace("\\", "/"))
                self.made += [part["name"] for part in sp._rows(out, "holds") if sp._is_text(part.get("name"))]
            self.made += [change["new"] for change in sp._rows(task, "changes") if sp._is_text(change.get("new"))]
        self.trees = [PLUGIN.resolve(), *sorted(copies - {PLUGIN.resolve()})]
        self.repos = [repo for tree in self.trees[1:] if (repo := _repo(tree))]
        self.folders = {own.id: plan.disk.folder / own.folder for own in plan.sessions}
        self.known, self.steps, self.handlers, self.families, self.closed = {}, {}, {}, {}, {}

    def find(self, name, session=""):
        """The first file of a name, or None. A bare name counts when a typed path ends with it."""
        name = re.sub(r"^\{plugin_root\}/", "", name.strip().replace("\\", "/"))
        if (name, session) not in self.known:
            self.known[name, session] = None if UNKNOWN_RE.search(name) else self._find(name, session)
        return self.known[name, session]

    def is_new(self, name):
        """A task of the plan makes this file, so nobody can look into it yet."""
        return any(f"/{path}".endswith(f"/{name}") for path in self.new)

    def family(self, path):
        """A file with its Parts, because a sentence such as `Part-3 § 1.2` names one of them by its number."""
        if path not in self.families:
            stem = re.sub(r"-Part-\d+-.*$", "", path.stem)
            self.families[path] = [path, *(one for one in path.parent.glob("*.md") if one != path and (one.stem == stem or one.stem.startswith(f"{stem}-Part-")))]
        return self.families[path]

    def meant(self, text, name):
        """The plan files that a sentence of the plan file `name` calls by their kind, such as the Orchestration or the EI."""
        found, above = [], name.rpartition("/")[0]
        for pattern, form in KINDS:
            if pattern.search(text):
                found += [self.plan.disk.folder / one for one in self.plan.tree.names
                          if form.search(one) and f"{above}/".startswith(f"{one.rpartition('/')[0]}/" if "/" in one else "")]
        return found

    def _find(self, name, session):
        path = Path(os.path.expanduser(name))
        bases = [self.plan.root, *([self.folders[session]] if session in self.folders else []), self.plan.disk.folder, *self.repos, *self.trees]
        spots = [path] if path.is_absolute() else [base / name for base in bases]
        spots += [self.plan.root / os.path.expanduser(key) for key in self.typed.get(name.rpartition("/")[2], ()) if f"/{key}".endswith(f"/{name}")]
        return next((Path(os.path.abspath(spot)) for spot in spots if spot.is_file()), None)


def _repo(path):
    from plan_fields import repository_of
    return repository_of(path)


def _paths(value):
    """Each text of a key `path` in a value of the fields."""
    if isinstance(value, dict):
        if isinstance(value.get("path"), str):
            yield value["path"]
        for below in value.values():
            yield from _paths(below)
    elif isinstance(value, list):
        for below in value:
            yield from _paths(below)


def _from_root(plan, path):
    try:
        return Path(os.path.relpath(path, plan.root)).as_posix()
    except ValueError:  # another drive
        return ""


def _files(plan):
    return plan._once("files of the citations", lambda: _Files(plan))


def _named(text):
    """The words of a text that look like a file, in their order."""
    return list(dict.fromkeys(match[0].rstrip(".") for match in FILE_RE.finditer(text)))


def _decoded(data):
    try:
        return data.decode("utf-8-sig").replace("\r\n", "\n")
    except UnicodeDecodeError:
        return None


def _text(path):
    """The text of a file, or "" when nobody can read it. `shut` of `_Files` tells why."""
    return _decoded(file_bytes(path)[0] or b"") or ""


def _shut(plan, paths, decoded=False):
    """Those of the files that exist and that nobody can read, or with `decoded` nobody can read as UTF-8. The check that `plan` runs says so for each one."""
    found, closed = [], _files(plan).closed
    for path in dict.fromkeys(paths):
        if path not in closed:
            data, why = file_bytes(path)
            closed[path] = why, "" if why or data is None or _decoded(data) is not None else "UnicodeDecodeError"
        if why := closed[path][0] or (decoded and closed[path][1]):
            plan.incomplete(f"{_from_root(plan, path) or path.name} cannot be read: {why}")
            found.append(path)
    return found


# ---- text-citation

def _tree_name(plan, tree):
    if tree == PLUGIN.resolve():
        return "the installed plugin"
    return f"the source tree {tree.relative_to(plan.root).as_posix() if tree.is_relative_to(plan.root) else tree.as_posix()}"


def _sections(plan):
    """[(record, citation, {tree: what is wrong})] for the section signs of the authored sentences."""
    from check_section_citations import CitationCheckError, check_tree, parse_line
    from citation_titles import Headings
    signed = [record for record in plan.texts if "\u00a7" in record.text]
    if not signed:
        return []
    files, folder, found = _files(plan), Path(plan.disk.folder), {}
    headings = Headings(plan.root, [])
    here, typed, split = {}, [record for record in signed if record.kind not in FILED], {}
    for record in signed:
        here.setdefault(record.file, []).append(record)
    for tree in files.trees:
        try:
            rows = check_tree(tree, extra_roots=[folder], scan_roots=[folder], project_root=plan.root)
        except CitationCheckError:
            continue  # a tree without markdown files resolves nothing
        for row in rows:
            if not row.fails and row.verdict != "unresolved-target" or not row.citation:
                continue
            name = plan.disk.name(row.path)
            if name is None:
                continue
            if name not in split:
                split[name] = plan.tree.text(name).split("\n")
            record = _source_of(plan, here, typed, name, row, " ".join(split[name][row.line - 1].split()))
            if record is None:
                continue
            target, binding, cite = next((one for one in parse_line(record.text) if record.text[one[2].start:one[2].end].strip() == row.citation), (None, "self", None))
            if cite is None or _made(files, cite.section) or (target and (UNKNOWN_RE.search(target) or files.is_new(target))):
                continue
            own = files.find(target, record.session) if target else None
            # `check_tree` does not know the files of the project. Behind a bare sign the file can stand in the paragraph or in a field of the task.
            places = [own] if own else []
            if binding != "named":
                places += [path for text in (*_named(record.whole), *(_paths(record.task) if record.task else ())) if (path := files.find(text, record.session))]
                places = [near for path in places for near in files.family(path)] + files.meant(record.text, name)
            if _shut(plan, places):
                continue
            if any(not any(path.is_relative_to(one) for one in files.trees if one != tree) and headings.holds(path, cite, prefix_fallback=True)[0] for path in places):
                continue
            why = "no file of this name" if row.verdict == "unresolved-target" and own is None else "no such section"
            _add(found, record, " ".join(filter(None, (target, row.citation))), tree, why)
    return list(found.values())


def _add(found, record, cited, tree, why):
    found.setdefault((id(record), cited), (record, cited, {}))[2][tree] = why


def _source_of(plan, here, typed, name, row, line):
    """The sentence that holds a citation of a plan file: a sentence of this file, else a typed text that the build copied into the line."""
    own = [record for record in here.get(plan.tree.shown(name), ()) if record.kind in FILED and record.line <= row.line and row.citation in record.text and _stands(record.text, line)]
    if own:
        return max(own, key=lambda record: record.line)
    session = next((one.id for one in plan.sessions if name.startswith(f"{one.folder}/")), "")
    return next((record for record in typed if record.session in ("", session) and row.citation in record.text and _stands(record.text, line)), None)


def _stands(text, line):
    """A sentence stands in a line, or the line is one of its lines. The build writes a value in the place of `{fact:...}`."""
    pieces = [piece.strip() for piece in re.split(r"\{[^{}]*\}", " ".join(text.split()))]
    bare = line.lstrip("-*>|# ").strip()
    return all(piece in line for piece in pieces) or (len(bare) > 8 and bare in " ".join(text.split()))


def _made(files, section):
    """A task of the plan writes this section."""
    pattern = re.compile(rf"(?<![\w.]){re.escape(section)}(?![\w]|\.\d)", re.IGNORECASE)
    return any(pattern.search(text) for text in files.made)


def step_names(path):
    """The steps of a handler: its numbered headings, its numbered items, and each item below its heading, as in 4.3.5 or 4.3b."""
    found, at, fenced = set(), "", ""
    for line in _text(path).split("\n"):
        mark = line.lstrip("> ")[:3]
        if mark in ("```", "~~~") and fenced in ("", mark):
            fenced = "" if fenced else mark
        elif fenced:
            continue
        elif head := STEP_HEAD_RE.match(line):
            at = head[1].lower()
            found.add(at)
        elif line.startswith("#"):
            at = ""
        elif item := STEP_ITEM_RE.match(line):
            name = item[1].lower()
            found |= ({name} if name[0].isdigit() else set()) | ({f"{at}.{name}", f"{at}{name}" if name.isalpha() else f"{at}.{name}"} if at else set())
    return found


def _handler(files, tree, name):
    """The files of a handler and its Parts in a tree, or [] for a name that is no handler there."""
    base = name.replace("\\", "/").rpartition("/")
    if base[0] and not base[0].endswith("handlers"):
        return []
    folder, stem = tree / "handlers", re.sub(r"-Part-\d+-.*$", "", base[2].removesuffix(".md"))
    if not base[0] and any("handlers/" not in key for key in files.typed.get(base[2], ())):
        return []  # a file of the project with the name of a handler
    if tree not in files.handlers:
        files.handlers[tree] = sorted(folder.glob("*.md"))
    return [path for path in files.handlers[tree] if path.stem == stem or path.stem.startswith(f"{stem}-Part-")]


def _handler_steps(plan):
    """The same list as `_sections` gives, for the steps of a handler."""
    files, found = _files(plan), {}
    for record in plan.texts:
        if ".md" not in record.text or "tep" not in record.text:
            continue
        for match in (*FILE_STEP_RE.finditer(record.text), *STEP_FILE_RE.finditer(record.text)):
            places = {tree: _handler(files, tree, match["file"]) for tree in files.trees}
            if not any(places.values()):
                continue
            for step in re.findall(_NUMBER, match["steps"]):
                if _made(files, step):
                    continue
                for tree, paths in places.items():
                    for path in paths:
                        if path not in files.steps:
                            files.steps[path] = step_names(path)
                    steps = set().union(*(files.steps[path] for path in paths))
                    if step.lower() not in steps and not _shut(plan, paths, decoded=True):
                        _add(found, record, f"{match['file']} Step {step}", tree, "no such step" if paths else "no such handler")
    return list(found.values())


def _text_citation(plan):
    if not plan.texts:
        return
    for record, cited, faults in (*_sections(plan), *_handler_steps(plan)):
        trees = _files(plan).trees
        where = "; ".join(f"{_tree_name(plan, tree)}: {why}" for tree, why in faults.items())
        only = [tree for tree in trees if tree not in faults]
        held = f" Only {_tree_name(plan, only[0])} holds it." if only else ""
        yield told(plan, record, f"the citation {cited} does not resolve ({where}).{held} Cite a section that stands there, or name the file that holds it")


# ---- bare-line

def _colon_form(text):
    """`x.md`, lines 3 to 9 in the form `x.md:3-9`."""
    def joined(match):
        parts = match.groupdict()
        tail = f"-{parts['two']}" if parts["two"] else ""
        return f"{parts.get('open') or ''}{parts['file']}{parts.get('mark') or parts.get('open') or ''}:{parts['one']}{tail}"

    text = LINE_OF_RE.sub(joined, text)
    return re.sub(r"(:\d+(?:-\d+)?)[`*]+", r"\1", OF_LINE_RE.sub(joined, text))


BARE = "has no quoted text beside it, so nobody notices when the line moves. Quote some words of the line beside the number, or write the heading or the function in place of the number"


def _beside(text, row):
    """The text in marks that the checker took stands beside the number, in the same clause."""
    quoted, at = re.search(r'anchor "(.*)"', row.note)[1], text.replace("\u2013", "-").find(f":{row.subject.rpartition(':')[2]}")
    spots = [match.start() for match in re.finditer(re.escape(quoted), text)]
    between = min((text[spot + len(quoted):at] if spot < at else text[at:spot] for spot in spots), key=len, default="")
    return bool(spots) and "|" not in quoted and len(between) <= 30 + len(row.subject) and not re.search(r"[;|]|\.\s", between)


def _bare_line(plan):
    from check_section_citations import check_file_lines
    groups = {}
    for record in plan.texts:
        if record.kind in ("heading", "name") or record.kind == "claims.statement" and record.row.get("kind") == "quote":
            continue
        text = _colon_form(record.text)
        if HAS_LINE_RE.search(text):
            groups.setdefault(record.session, []).append((record, text))
    if not groups:
        return
    files = _files(plan)
    for session, rows in groups.items():
        lines = []
        for record, text in rows:
            if _shut(plan, [path for name in _named(text) if (path := files.find(name, session))]):
                continue
            # The checker looks below the project root only, so it gets the path from there.
            for name in _named(text):
                path = files.find(name, session)
                own = _from_root(plan, path) if path else ""
                if own and re.fullmatch(r"[A-Za-z0-9_.~/-]+", own):
                    text = re.sub(rf"(?<![\w./-]){re.escape(name)}(?=[`*]*:\d)", lambda _m, own=own: own, text)
            lines.append((record, text))
        citing = files.folders.get(session, plan.disk.folder) / "plan.md"
        found = check_file_lines("\n".join(text for _record, text in lines), citing, project_root=plan.root)[0]
        for row in found:
            record = lines[row.line - 1][0]
            if row.label == "unresolved":
                continue
            if row.label == "file-line":
                if '; anchor "' in row.note:
                    continue
                why = BARE
            elif row.label != "stale-line" and not _beside(lines[row.line - 1][1], row):
                why = BARE
            elif row.label == "stale-line":
                why = f"names a line that the file does not have: it has {row.count} lines. Correct the number"
            else:
                quoted = re.search(r'anchor "(.*)"(?: at line (\d+))?', row.note)
                why = f"stands beside {quoted[1]!r}, which " + (f"is on line {quoted[2]}. Correct the number" if quoted[2] else "the file does not hold. Quote the text of the line")
            yield told(plan, record, f"{row.subject} {why}")


# ---- text-symbol

def _text_symbol(plan):
    from check_section_citations import _FILE_EXTS, check_symbols, extract_symbols
    rows = [record for record in plan.texts if record.kind not in ("heading", "name") and SYMBOL_SPAN_RE.search(record.text)]
    if not rows:
        return
    files = _files(plan)
    made = {symbol.rpartition(".")[2] for record in plan.texts if NEW_RE.search(record.text) for _line, symbol in extract_symbols(record.text)}
    made |= {word for text in files.made for word in re.findall(r"\w+", text)}
    for record in rows:
        names = [name for name in _named(record.text) if name.rpartition(".")[2].lower() in _FILE_EXTS or files.find(name, record.session)]  # `json.dumps` is none
        sources = [path for name in names if (path := files.find(name, record.session))]
        if all(path.suffix.lower() in DATA for path in sources) or len(names) > len(sources) or MAKES_RE.search(record.text):
            continue  # a file that nobody finds may hold the name, and a name that the sentence adds stands nowhere yet
        if _shut(plan, sources):
            continue
        for row in check_symbols(record.text, sources):
            if row.label == "phantom" and row.subject.rpartition(".")[2] not in made:
                names = ", ".join(dict.fromkeys(path.name for path in sources))
                yield told(plan, record, f"`{row.subject}` does not stand in {names}, which the same sentence names. Correct the name or the file")


# ---- source-words

def _lead(lines, at):
    """The nearest line with text in front of the line with this number."""
    return next((line for line in reversed(lines[:at - 1]) if line.strip()), "")


def _pasted(plan):
    """(record, what the text is, the lines in front of it, the lines behind it) for each line that somebody took from another file."""
    for record in plan.texts:
        if record.kind == "claims.statement" and record.row.get("kind") == "quote":
            yield record, "a quote", [], []
    texts, blocks, names = {}, {}, {plan.tree.shown(name): name for name in plan.tree.names}
    for record in plan.texts_with_code:
        if record.kind in ("callout", "code") and record.file not in texts:
            name = names.get(record.file, "")
            texts[record.file] = plan.tree.text(name).split("\n") if name.endswith(".md") else []
            blocks[record.file] = _blocks(texts[record.file])
        if record.kind in ("callout", "code"):
            start, end, lead = blocks[record.file].get(record.line, (0, 0, ""))
            if start and (_named(lead) and re.search(r":[*_ \t]*$", lead) or _is_label(lead)):
                yield record, "a pasted text", texts[record.file][start:record.line - 1], texts[record.file][record.line:end - (record.kind == "code")]
    for name in plan.tree.names:
        if INPUT_RE.fullmatch(name.rpartition("/")[2]) and "Outputs" not in name.split("/"):
            lines = plan.tree.text(name).split("\n")
            heads = [0, *(k for k, line in enumerate(lines) if re.match(r"#{1,6}[ \t]", line)), len(lines)]
            for record in texts_of(plan.tree.shown(name), plan.tree.text(name), code=True):
                if POINTER_RE.search(record.text):
                    k = bisect.bisect_right(heads, record.line - 1)
                    yield record, "a section of an Execution Input", lines[heads[k - 1]:record.line - 1], lines[record.line:heads[min(k, len(heads) - 1)]]


def _blocks(lines):
    """{line number: (first line of its block, last line, the line in front of the block)} for the callouts and the fences."""
    found, k = {}, 0
    while k < len(lines):
        bare, start = lines[k].lstrip(), k
        if fence := re.match(r"(`{3,}|~{3,})", bare):
            k = next((j for j in range(k + 1, len(lines)) if lines[j].strip().startswith(fence[1]) and not lines[j].strip().strip("`~")), len(lines) - 1) + 1
        elif bare.startswith(">"):
            while k < len(lines) and lines[k].lstrip().startswith(">"):
                k += 1
        else:
            k += 1
            continue
        lead = _lead(lines, start + 1)
        found.update((number, (start + 1, k, lead)) for number in range(start + 1, k + 1))
    return found


def _is_label(line):
    from check_quote_sources import LINE_LABEL_RES
    return not ORDER_RE.match(line) and any(rx.search(line) for rx in LINE_LABEL_RES)


def _points_out(word, record, before, behind, parts):
    """The word points out of the text: no list, table or block stands on this side of it, and no Part of the same Execution Input has the number."""
    if "part" in word.lower():
        return word.lower() == "this part" and not parts or word.lower() != "this part" and word.split()[1] not in parts
    if any(_title(line) in " ".join(record.text.split()) for line in (*before, *behind) if _title(line)):
        return False  # the sentence names a heading of the same text
    rows = before if word.lower() == "above" else behind
    return not any(re.match(r"[ \t>]*(?:\||[-*+][ \t]|\d+[.)][ \t]|```|~~~)", line) for line in rows)


def _title(line):
    return line.lstrip("# ").strip() if re.match(r"#{1,6}[ \t]+\S", line) else ""


def _source_words(plan):
    parts = {}
    for name in plan.tree.names:
        if part := re.search(r"^(.*-Execution-Input)-Part-(\d+)-", plan.tree.shown(name)):
            parts.setdefault(part[1], set()).add(part[2])
    for record, kind, before, behind in _pasted(plan):
        text = unmarked(record.text)
        family = parts.get(re.sub(r"(-Execution-Input).*$", r"\1", record.file), ())
        found = list(dict.fromkeys(match[0] for match in POINTER_RE.finditer(text) if _points_out(match[0], record, before, behind, family)))
        if record.kind != "heading" and found:
            listed = ", ".join(f"'{word}'" for word in found)
            yield told(plan, record, f"{listed} in {kind} points into the file that the text comes from. Name that file and its section, or paste the text that it points to")


# ---- quoted-block

def first_difference(lines, sources):
    """The first line of a quote that differs from the source which holds most of its first lines, and the line that stands there."""
    filled, best = [line.strip() for line in lines if line.strip()], (0, None)
    for text in sources:
        held = [line.strip() for line in text.split("\n") if line.strip()]
        for k, line in enumerate(held):
            if line == filled[0]:
                same = next((n for n, (one, two) in enumerate(zip(filled, held[k:])) if one != two), min(len(filled), len(held) - k))
                if same > best[0]:
                    best = same, held[k + same] if k + same < len(held) else None
    if best[0]:
        return filled[min(best[0], len(filled) - 1)], best[1]
    near = difflib.get_close_matches(filled[0], [line.strip() for text in sources for line in text.split("\n") if line.strip()], n=1, cutoff=0.6)
    return filled[0], near[0] if near else None


def _section_around(lines, at):
    """The lines of the section that holds a line number. A heading inside a fence counts as one, which only makes the section shorter."""
    first = next((k for k in range(at - 1, -1, -1) if re.match(r"#{1,6}[ \t]", lines[k])), 0)
    return lines[first:next((k for k in range(at, len(lines)) if re.match(r"#{1,6}[ \t]", lines[k])), len(lines))]


def _sources(rows):
    return [row["source"]["path"] for row in rows if isinstance(row.get("source"), dict) and isinstance(row["source"].get("path"), str)]


def _quoted_block(plan):
    import scaffold_plan as sp
    from check_quote_sources import (
        MALFORMED_KIND,
        extract_quote_blocks,
        find_unmatched,
        normalize_text,
    )
    by_file, typed = {}, {}
    for record in plan.texts_with_code:
        if record.kind in FILED:
            by_file.setdefault(record.file, {}).setdefault(record.line, record)
    files = None
    for name in plan.tree.names:
        shown = plan.tree.shown(name)
        if shown not in by_file or not re.search(r"quote|verbatim", plan.tree.text(name), re.IGNORECASE):
            continue
        text = plan.tree.text(name)
        blocks, lines, held = [block for block in extract_quote_blocks(text) if block.kind != MALFORMED_KIND and block.text.strip()], text.split("\n"), by_file[shown]
        for block in blocks:
            record = next((held[number] for number in range(block.line, block.line + len(block.lines) + 1) if number in held), None)
            if record is None or (block.kind != "table-cell" and ORDER_RE.match(_label_of(lines, block))):
                continue
            files = files or _files(plan)
            if not typed:
                typed.update({own.id: _sources(row for task in sp._rows(own.data, "tasks") for row in sp._rows(task, "claims")) for own in plan.sessions})
                typed[""] = _sources(sp._rows(plan.spec, "items"))
            body = {line.strip() for line in block.lines}
            around = lines[block.line - 1] if block.kind == "table-cell" else " ".join(line for line in _section_around(lines, block.line) if line.strip().lstrip("> ") not in body)
            names = list(dict.fromkeys([*typed.get(record.session, ()), *typed[""], *_named(around)]))
            paths = {name: path for name in names if (path := files.find(name, record.session))}
            shut = _shut(plan, paths.values(), decoded=True)
            sources = {name: normalize_text(_text(path)) for name, path in paths.items() if path not in shut}
            if block.kind == "table-cell" and not sources:
                continue  # a column such as `Output (verbatim)` can hold a text that nobody took from a file
            plain = {f"{name} without the marks of a callout": re.sub(r"(?m)^[ \t]*> ?", "", text) for name, text in sources.items()}
            for fault in find_unmatched([block], {**sources, **plain}) if not shut else ():  # a file that nobody can read may hold the quote
                if not sources:
                    message = f"{', '.join(names)}: no such file, so nobody can compare the quote" if names else "nobody names the source of this quote"
                    yield told(plan, record, f"{message}. Write the path of its file in the line in front of it", command=fault.first_line.strip())
                    continue
                line, there = first_difference(fault.lines, plain.values())
                instead = f" The source has `{there}`." if there else ""
                yield told(plan, record, f"none of {', '.join(sources)} holds this quote. The first line that differs is `{line}`.{instead} Copy the text again, or take the label away",
                           command=fault.first_line.strip())


def _label_of(lines, block):
    return _lead(lines, block.line - 1 if block.kind == "fenced" else block.line)


# ---- the samples

def _task(section, text):
    return {"ABC-S01-01-01-Sonnet-One.md": f"# Task: One\n\n## {section}\n\n{text}\n"}


_RULES = {"docs/rules.md": "# Rules\n\n## Rows\n\nEach row has an id.\nNo row is lost.\n"}


def _step(text):
    return sample({"steps": [{"text": text}]})


def _entry(name, run, bad, good, files=None):
    held = {"files": files} if files else {}
    return {"id": name, "versions": (2,), "moments": TEXT_MOMENTS, "severity": SEVERITY_WARNING, "run": run, "bad": {**bad, **held}, "good": {**good, **held}}


CHECKS = (
    _entry("text-citation", _text_citation, _step("Do what `handlers/run.md` Step 97.3 says."), _step("Do what `handlers/run.md` Step 1.1 says.")),
    _entry("bare-line", _bare_line, _step("Read the rule at `docs/rules.md:5`."), _step("Read the rule `Each row has an id` at `docs/rules.md:5`."), _RULES),
    _entry("text-symbol", _text_symbol, _step("Read `count_rows()` of `tools/rows.py`."), _step("Read `list_rows()` of `tools/rows.py`."), {"tools/rows.py": "def list_rows():\n    pass\n"}),
    _entry("source-words", _source_words, {"tree": {**_step("Count.")["tree"], f"{SAMPLE_FOLDER.split('/')[0]}/ABC-S01-Execution-Input.md": "# Input\n\n## Rows\n\nUse the table below.\n"}},
           {"tree": {**_step("Use the table below.")["tree"], f"{SAMPLE_FOLDER.split('/')[0]}/ABC-S01-Execution-Input.md": "# Input\n\n## Rows\n\nUse the table of `docs/rules.md`.\n"}}),
    _entry("quoted-block", _quoted_block, sample({}, docs=_task("Notes for Agent", "Verbatim from `docs/rules.md`:\n\n> Each row has a name.")),
           sample({}, docs=_task("Notes for Agent", "Verbatim from `docs/rules.md`:\n\n> Each row has an id.\n> No row is lost.")), _RULES),
)
